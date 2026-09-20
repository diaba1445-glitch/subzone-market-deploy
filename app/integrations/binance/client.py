"""app/integrations/binance/client.py — Binance Pay Merchant API HTTP client.

Implements authenticated requests to the Binance Pay Merchant API using the
official HMAC-SHA512 signing scheme.

## Authentication (Binance Pay official format)

    timestamp = current Unix milliseconds (integer)
    nonce     = cryptographically random 32-character string
    body      = compact JSON string of the request body
    payload   = f"{timestamp}\\n{nonce}\\n{body}\\n"
    signature = HMAC-SHA512(secret_key, payload).hexdigest().upper()

Headers sent with every request:
    Content-Type:              application/json
    BinancePay-Timestamp:      str(timestamp)
    BinancePay-Nonce:          nonce
    BinancePay-Certificate-SN: api_key        (identifies the merchant)
    BinancePay-Signature:      signature

## Timestamp note

Binance Pay strictly validates that the request timestamp is within a
narrow window of Binance server time (typically ±1 second for merchant
APIs). If the local server clock is out of sync, requests will fail with
400003 (INVALID_TIMESTAMP). This is treated as a fail-closed auth error.

## Security

API credentials are injected at construction time and are NEVER:
  - Logged (not even partially)
  - Included in exception messages
  - Persisted to the database
  - Returned in any API response

## Balance endpoint

    POST /binancepay/openapi/balance
    Body: {"wallet": "<wallet_type>", "currency": "<currency>"}

Response validation is multi-layer:
  1. HTTP status code check
  2. Business-level status/code check (HTTP 200 ≠ business success)
  3. Data field presence check
  4. Currency/asset match check
  5. Balance value type/range check
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import secrets
import time
from decimal import Decimal, DecimalException, InvalidOperation
from typing import TYPE_CHECKING, Any

import requests
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import Timeout as RequestsTimeout

from .exceptions import (
    BinancePayAuthError,
    BinancePayError,
    BinancePayInvalidBalance,
    BinancePayRateLimitError,
    BinancePayResponseError,
    BinancePayServerError,
    BinancePayTimeoutError,
)
from .models import BinanceBalanceResponse

if TYPE_CHECKING:
    from ...config import Settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Business error codes that map to auth failures
# ---------------------------------------------------------------------------

_AUTH_ERROR_CODES: frozenset[str] = frozenset({
    "400002",  # INVALID_SIGNATURE
    "400003",  # INVALID_TIMESTAMP
    "400004",  # INVALID_API_KEY_OR_IP
    "400203",  # INVALID_ACCOUNT_STATUS
})

# Binance Pay balance endpoint path
_BALANCE_PATH = "/binancepay/openapi/balance"

# Phase 5 — Payout API endpoint paths
_PAYOUT_TRANSFER_PATH = "/binancepay/openapi/payout/transfer"
_PAYOUT_QUERY_PATH    = "/binancepay/openapi/payout/query"

# Expected business success indicators
_BINANCE_SUCCESS_STATUS = "SUCCESS"
_BINANCE_SUCCESS_CODE = "000000"


class BinancePayClient:
    """Authenticated Binance Pay Merchant API HTTP client.

    Responsibilities:
      - HMAC-SHA512 request signing
      - HTTP transport with timeout
      - Multi-layer response validation
      - Fail-closed error translation

    This class is intentionally thin — it only handles HTTP and validation.
    Business logic (caching, reservation accounting, capacity calculation)
    belongs in BinanceBalanceService.

    Args:
        settings: Application settings containing credentials and base URL.
                  Must have binance_is_configured() == True before calls.
    """

    def __init__(self, settings: "Settings") -> None:
        self._settings = settings

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_balance(
        self,
        *,
        wallet_type: str,
        currency: str,
    ) -> BinanceBalanceResponse:
        """Query the Binance Pay funding wallet balance.

        Args:
            wallet_type: Wallet to query (e.g. "FUNDING_WALLET").
            currency:    Asset/currency to extract (e.g. "USDT").

        Returns:
            BinanceBalanceResponse with validated balance_usdt.

        Raises:
            BinancePayAuthError:      Authentication/authorization failure.
            BinancePayRateLimitError: HTTP 429.
            BinancePayServerError:    HTTP 5xx.
            BinancePayTimeoutError:   Timeout/connection failure.
            BinancePayResponseError:  Malformed response / business failure.
            BinancePayInvalidBalance: Balance present but invalid.
        """
        body: dict[str, str] = {
            "wallet": wallet_type,
            "currency": currency,
        }
        url = self._settings.binance_pay_api_base_url.rstrip("/") + _BALANCE_PATH
        response_data = self._signed_post(url, body)
        return self._parse_balance_response(response_data, currency=currency, wallet_type=wallet_type)

    def initiate_payout(self, body: dict) -> dict:
        """Submit a payout transfer request to Binance Pay.

        Phase 5 — uses dedicated payout API credentials (BINANCE_PAYOUT_API_KEY /
        BINANCE_PAYOUT_API_SECRET), separate from Phase 4 balance credentials.

        Args:
            body: Fully constructed payout request body (requestId, batchName,
                  currency, totalAmount, totalNumber, transferDetailList).

        Returns:
            Raw parsed JSON response dict.  Semantic interpretation
            (ACCEPTED/FAILED/UNKNOWN) is performed by BinancePayoutService.

        Raises:
            BinancePayTimeoutError:   Network timeout or connection error.
            BinancePayServerError:    HTTP 5xx.
            BinancePayAuthError:      HTTP 401/403 or auth business code.
            BinancePayRateLimitError: HTTP 429.
            BinancePayError:          Other HTTP 4xx errors.

        SECURITY: payout API secret is NEVER logged, persisted, or returned.
        """
        url = self._settings.binance_pay_api_base_url.rstrip("/") + _PAYOUT_TRANSFER_PATH
        return self._signed_post_payout(url, body)

    def query_payout(self, body: dict) -> dict:
        """Query the status of a submitted payout batch.

        Phase 5 — uses dedicated payout API credentials.

        Args:
            body: Query request body (requestId, detailStatus as list).

        Returns:
            Raw parsed JSON response dict.

        Raises:
            BinancePayTimeoutError:   Network timeout.
            BinancePayServerError:    HTTP 5xx.
            BinancePayAuthError:      Auth failure.
            BinancePayRateLimitError: HTTP 429.
            BinancePayError:          Other HTTP 4xx.
        """
        url = self._settings.binance_pay_api_base_url.rstrip("/") + _PAYOUT_QUERY_PATH
        return self._signed_post_payout(url, body)



    # ------------------------------------------------------------------
    # Signing
    # ------------------------------------------------------------------

    def _generate_nonce(self) -> str:
        """Generate a cryptographically random 32-character nonce.

        Uses secrets.token_hex(16) which returns a 32-character lowercase
        hex string. Each call produces a unique nonce.
        """
        return secrets.token_hex(16)  # 32 hex characters

    def _build_signature(
        self,
        *,
        timestamp: int,
        nonce: str,
        body_str: str,
        secret: str,
    ) -> str:
        """Compute HMAC-SHA512 signature per official Binance Pay spec.

        Payload format (newline-delimited with trailing newline):
            "{timestamp}\\n{nonce}\\n{body}\\n"

        The signature is the hex digest of HMAC-SHA512, uppercased.

        Args:
            timestamp: Unix milliseconds as integer.
            nonce:     32-character random string.
            body_str:  Compact JSON body string.
            secret:    API secret key (never logged).

        Returns:
            Uppercase hex HMAC-SHA512 signature string.
        """
        payload = f"{timestamp}\n{nonce}\n{body_str}\n"
        return hmac.new(
            secret.encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha512,
        ).hexdigest().upper()

    # ------------------------------------------------------------------
    # HTTP transport
    # ------------------------------------------------------------------

    def _signed_post(
        self,
        url: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """Sign and POST a request to the Binance Pay API.

        Returns parsed JSON response dict.

        SECURITY: api_key and api_secret are used but never logged.
        """
        api_key = self._settings.binance_pay_api_key
        api_secret = self._settings.binance_pay_api_secret
        timeout = self._settings.binance_pay_api_timeout_seconds

        timestamp = int(time.time() * 1000)
        nonce = self._generate_nonce()
        body_str = json.dumps(body, separators=(",", ":"), ensure_ascii=True)
        signature = self._build_signature(
            timestamp=timestamp,
            nonce=nonce,
            body_str=body_str,
            secret=api_secret,
        )

        headers = {
            "Content-Type": "application/json",
            "BinancePay-Timestamp": str(timestamp),
            "BinancePay-Nonce": nonce,
            "BinancePay-Certificate-SN": api_key,
            "BinancePay-Signature": signature,
        }

        try:
            response = requests.post(
                url,
                data=body_str,
                headers=headers,
                timeout=timeout,
            )
        except RequestsTimeout:
            logger.warning("binance_pay_timeout url=%s", url)
            raise BinancePayTimeoutError(
                f"Binance Pay request timed out after {timeout}s"
            )
        except RequestsConnectionError as exc:
            logger.warning("binance_pay_connection_error url=%s", url)
            raise BinancePayTimeoutError(
                f"Binance Pay connection error: {type(exc).__name__}"
            )

        return self._handle_http_response(response)

    def _signed_post_payout(
        self,
        url: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """Sign and POST using dedicated payout API credentials.

        Phase 5: Uses BINANCE_PAYOUT_API_KEY / BINANCE_PAYOUT_API_SECRET,
        which are separate from the Phase 4 balance credentials.
        Authentication format is identical (HMAC-SHA512).

        SECURITY: payout api_key and api_secret are NEVER logged.
        """
        api_key    = self._settings.binance_payout_api_key
        api_secret = self._settings.binance_payout_api_secret
        timeout    = self._settings.binance_pay_api_timeout_seconds

        timestamp = int(time.time() * 1000)
        nonce     = self._generate_nonce()
        body_str  = json.dumps(body, separators=(",", ":"), ensure_ascii=True)
        signature = self._build_signature(
            timestamp=timestamp,
            nonce=nonce,
            body_str=body_str,
            secret=api_secret,
        )

        headers = {
            "Content-Type":              "application/json",
            "BinancePay-Timestamp":      str(timestamp),
            "BinancePay-Nonce":          nonce,
            "BinancePay-Certificate-SN": api_key,
            "BinancePay-Signature":      signature,
        }

        try:
            response = requests.post(
                url,
                data=body_str,
                headers=headers,
                timeout=timeout,
            )
        except RequestsTimeout:
            logger.warning("binance_payout_timeout url=%s", url)
            raise BinancePayTimeoutError(
                f"Binance Payout request timed out after {timeout}s"
            )
        except RequestsConnectionError as exc:
            logger.warning("binance_payout_connection_error url=%s", url)
            raise BinancePayTimeoutError(
                f"Binance Payout connection error: {type(exc).__name__}"
            )

        return self._handle_http_response(response)

    def _handle_http_response(self, response: requests.Response) -> dict[str, Any]:
        """Translate HTTP status codes to typed exceptions.

        NOTE: HTTP 200 does NOT guarantee a successful business response.
        That is validated separately in _parse_balance_response.
        """
        status_code = response.status_code

        if status_code in (401, 403):
            logger.warning("binance_pay_auth_error status=%s", status_code)
            raise BinancePayAuthError(
                f"Binance Pay authentication failed (HTTP {status_code})",
                error_code=str(status_code),
            )

        if status_code == 429:
            logger.warning("binance_pay_rate_limit")
            raise BinancePayRateLimitError(
                "Binance Pay rate limit exceeded (HTTP 429)",
                error_code="429",
            )

        if status_code >= 500:
            logger.warning("binance_pay_server_error status=%s", status_code)
            raise BinancePayServerError(
                f"Binance Pay server error (HTTP {status_code})",
                error_code=str(status_code),
            )

        if status_code >= 400:
            logger.warning("binance_pay_client_error status=%s", status_code)
            raise BinancePayError(
                f"Binance Pay request error (HTTP {status_code})",
                error_code=str(status_code),
            )

        # Parse JSON
        try:
            data = response.json()
        except Exception:
            logger.warning("binance_pay_json_error status=%s", status_code)
            raise BinancePayResponseError(
                f"Binance Pay returned non-JSON response (HTTP {status_code})"
            )

        if not isinstance(data, dict):
            raise BinancePayResponseError(
                "Binance Pay response is not a JSON object"
            )

        return data

    # ------------------------------------------------------------------
    # Response parsing and validation
    # ------------------------------------------------------------------

    def _parse_balance_response(
        self,
        data: dict[str, Any],
        *,
        currency: str,
        wallet_type: str,
    ) -> BinanceBalanceResponse:
        """Validate and parse the Binance balance response body.

        Validation layers:
          1. Business status check: status == "SUCCESS" and code == "000000"
          2. data field presence
          3. asset/currency match
          4. balance value type and range

        Args:
            data:        Parsed JSON response body.
            currency:    Expected currency (e.g. "USDT").
            wallet_type: Wallet that was queried.

        Returns:
            BinanceBalanceResponse on full validation success.

        Raises:
            BinancePayAuthError:      Auth-related business codes.
            BinancePayResponseError:  Business FAIL or structural issues.
            BinancePayInvalidBalance: Valid structure but invalid balance.
        """
        binance_status = data.get("status", "")
        binance_code = str(data.get("code", ""))
        error_msg = data.get("errorMessage", "")

        # Layer 1: Business-level status check
        if binance_status != _BINANCE_SUCCESS_STATUS or binance_code != _BINANCE_SUCCESS_CODE:
            # Check for auth-specific business codes
            if binance_code in _AUTH_ERROR_CODES:
                logger.warning(
                    "binance_pay_business_auth_error code=%s", binance_code
                )
                raise BinancePayAuthError(
                    f"Binance Pay authentication error (code={binance_code})",
                    error_code=binance_code,
                )

            logger.warning(
                "binance_pay_business_failure status=%s code=%s",
                binance_status,
                binance_code,
            )
            raise BinancePayResponseError(
                f"Binance Pay business failure (status={binance_status}, code={binance_code})",
                error_code=binance_code,
            )

        # Layer 2: data field presence
        payload = data.get("data")
        if payload is None:
            raise BinancePayResponseError(
                "Binance Pay response missing 'data' field"
            )
        if not isinstance(payload, dict):
            raise BinancePayResponseError(
                "Binance Pay response 'data' is not an object"
            )

        # Layer 3: Currency/asset match
        returned_asset = payload.get("asset") or payload.get("currency", "")
        if str(returned_asset).upper() != currency.upper():
            logger.warning(
                "binance_pay_currency_mismatch expected=%s got=%s",
                currency,
                returned_asset,
            )
            raise BinancePayResponseError(
                f"Binance Pay returned asset '{returned_asset}' "
                f"but expected '{currency}'"
            )

        # Layer 4: Balance value validation
        raw_balance = payload.get("balance")
        balance_usdt = self._parse_balance(raw_balance)

        logger.info(
            "binance_pay_balance_ok wallet=%s currency=%s balance=<redacted>",
            wallet_type,
            currency,
        )

        return BinanceBalanceResponse(
            balance_usdt=balance_usdt,
            wallet_type=wallet_type,
            currency=currency.upper(),
            binance_status=binance_status,
            binance_code=binance_code,
        )

    @staticmethod
    def _parse_balance(raw: Any) -> Decimal:
        """Parse and validate a raw balance value.

        Args:
            raw: Raw value from the JSON response.

        Returns:
            Non-negative Decimal balance.

        Raises:
            BinancePayInvalidBalance: If the value is null, non-numeric,
                                      NaN, Infinity, or negative.
        """
        if raw is None:
            raise BinancePayInvalidBalance(
                "Binance Pay balance is null — treating as unknown"
            )

        try:
            value = Decimal(str(raw))
        except (DecimalException, InvalidOperation, ValueError, TypeError):
            raise BinancePayInvalidBalance(
                f"Binance Pay balance is not a valid number: {type(raw).__name__}"
            )

        # Reject NaN and Infinity
        if not value.is_finite():
            raise BinancePayInvalidBalance(
                "Binance Pay balance is NaN or Infinity — treating as unknown"
            )

        # Reject negative
        if value < Decimal("0"):
            raise BinancePayInvalidBalance(
                f"Binance Pay balance is negative ({value}) — treating as unknown"
            )

        return value
