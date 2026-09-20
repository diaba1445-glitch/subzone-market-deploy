"""tests/test_phase4_binance_balance.py — Phase 4: Binance Balance Integration Tests.

Test classes:
  TestBinancePayClientAuth       — HMAC-SHA512 signature, nonce, headers
  TestBinancePayClientEndpoint   — Request structure, body, URL
  TestBinancePayClientErrors     — HTTP and business-level error handling
  TestDecimalValidation          — Balance value edge cases
  TestBinanceBalanceServiceCache — TTL, stale, refresh, concurrent deduplication
  TestBinanceBalanceServiceTrust — Trust semantics (zero vs unknown)
  TestFinancialCapacityFormula   — Capacity formula correctness
  TestReservationIntegration     — PENDING/RELEASED/EXPIRED reservation effects
  TestCrossProviderGlobalPool    — Single global Binance pool
  TestProviderWalletNoBindance   — PROVIDER_WALLET isolation
  TestResellerUnsupported        — Reseller JIT remains excluded
  TestNoReservationCreated       — Zero side effects from capacity checks
  TestNoPhase5Code               — Static: no payout / no transfer code
  TestAdminDiagnostics           — Diagnostics endpoint correctness

Security invariants verified throughout:
  - No secrets in exception messages
  - No credentials in test output
  - No payout / no reservation creation
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
import requests as requests_lib

from app.integrations.binance.client import BinancePayClient, _AUTH_ERROR_CODES
from app.integrations.binance.exceptions import (
    BinancePayAuthError,
    BinancePayError,
    BinancePayInvalidBalance,
    BinancePayRateLimitError,
    BinancePayResponseError,
    BinancePayServerError,
    BinancePayTimeoutError,
)
from app.integrations.binance.models import BinanceBalanceResponse
from app.services.binance_balance import (
    BinanceBalanceService,
    BinanceSnapshot,
    FinancialCapacityResult,
    _reset_cache,
)
from app.services.funding.binance_jit import BinanceJitFunding
from app.services.funding.base import FundingCapacityResult
from app.state_machine import FundingMode


# ---------------------------------------------------------------------------
# Helpers / Fixtures
# ---------------------------------------------------------------------------

def _make_settings(
    *,
    api_key: str = "test_key",
    api_secret: str = "test_secret",
    base_url: str = "https://bpay.binanceapi.com",
    timeout: float = 10.0,
    cache_ttl: int = 30,
    stale_seconds: int = 60,
    safety_reserve: float = 10.0,
    wallet_type: str = "FUNDING_WALLET",
    currency: str = "USDT",
) -> MagicMock:
    s = MagicMock()
    s.binance_pay_api_key = api_key
    s.binance_pay_api_secret = api_secret
    s.binance_pay_api_base_url = base_url
    s.binance_pay_api_timeout_seconds = timeout
    s.binance_balance_cache_ttl_seconds = cache_ttl
    s.binance_balance_stale_seconds = stale_seconds
    s.binance_safety_reserve_usdt = safety_reserve
    s.binance_balance_wallet_type = wallet_type
    s.binance_balance_currency = currency
    s.binance_is_configured.return_value = True
    return s


def _make_success_response(balance: str = "1000.00", asset: str = "USDT") -> dict:
    return {
        "status": "SUCCESS",
        "code": "000000",
        "data": {
            "asset": asset,
            "balance": balance,
        },
    }


def _make_fail_response(code: str = "400002", message: str = "Invalid signature") -> dict:
    return {
        "status": "FAIL",
        "code": code,
        "errorMessage": message,
    }


def _mock_http_response(status_code: int, json_data: dict | None = None, raises=None):
    """Build a mock requests.Response."""
    resp = MagicMock(spec=requests_lib.Response)
    resp.status_code = status_code
    if json_data is not None:
        resp.json.return_value = json_data
    if raises:
        resp.json.side_effect = raises
    return resp


@pytest.fixture(autouse=True)
def reset_balance_cache():
    """Reset the module-level Binance balance cache before each test."""
    _reset_cache()
    yield
    _reset_cache()


# ---------------------------------------------------------------------------
# TestBinancePayClientAuth
# ---------------------------------------------------------------------------

class TestBinancePayClientAuth:
    """Verify HMAC-SHA512 authentication per official Binance Pay spec."""

    def test_signature_deterministic_known_inputs(self):
        """Deterministic test: fixed inputs must produce the exact expected signature.

        Payload format (official Binance Pay spec):
            f"{timestamp}\\n{nonce}\\n{body}\\n"

        Signature: HMAC-SHA512(secret, payload).hexdigest().upper()
        """
        secret = "test_secret_key_for_deterministic_test"
        timestamp = 1700000000000
        nonce = "abcdef1234567890abcdef1234567890"  # 32 chars
        body = '{"wallet":"FUNDING_WALLET","currency":"USDT"}'

        payload = f"{timestamp}\n{nonce}\n{body}\n"
        expected_sig = hmac.new(
            secret.encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha512,
        ).hexdigest().upper()

        settings = _make_settings(api_secret=secret)
        client = BinancePayClient(settings)
        actual_sig = client._build_signature(
            timestamp=timestamp,
            nonce=nonce,
            body_str=body,
            secret=secret,
        )

        assert actual_sig == expected_sig
        assert len(actual_sig) == 128  # SHA-512 hex = 128 chars
        assert actual_sig == actual_sig.upper()

    def test_signature_payload_uses_newline_delimiter(self):
        """Verify the payload is {timestamp}\\n{nonce}\\n{body}\\n, not concatenated."""
        secret = "s3cr3t"
        timestamp = 1234567890000
        nonce = "n" * 32
        body = "{}"

        # Wrong (old) format: nonce + timestamp + body
        wrong_payload = f"{nonce}{timestamp}{body}"
        wrong_sig = hmac.new(
            secret.encode("utf-8"),
            wrong_payload.encode("utf-8"),
            hashlib.sha512,
        ).hexdigest().upper()

        # Correct format
        correct_payload = f"{timestamp}\n{nonce}\n{body}\n"
        correct_sig = hmac.new(
            secret.encode("utf-8"),
            correct_payload.encode("utf-8"),
            hashlib.sha512,
        ).hexdigest().upper()

        settings = _make_settings(api_secret=secret)
        client = BinancePayClient(settings)
        actual = client._build_signature(
            timestamp=timestamp, nonce=nonce, body_str=body, secret=secret
        )

        # Must match correct format, not wrong format
        assert actual == correct_sig
        assert actual != wrong_sig

    def test_nonce_is_32_characters(self):
        settings = _make_settings()
        client = BinancePayClient(settings)
        nonce = client._generate_nonce()
        assert len(nonce) == 32

    def test_nonce_is_non_empty(self):
        settings = _make_settings()
        client = BinancePayClient(settings)
        nonce = client._generate_nonce()
        assert nonce
        assert nonce.strip()

    def test_nonces_are_unique_across_calls(self):
        settings = _make_settings()
        client = BinancePayClient(settings)
        nonces = {client._generate_nonce() for _ in range(100)}
        assert len(nonces) == 100  # All unique

    def test_signature_differs_with_different_secrets(self):
        timestamp = 1700000000000
        nonce = "a" * 32
        body = "{}"

        s1 = _make_settings(api_secret="secret1")
        s2 = _make_settings(api_secret="secret2")
        c1 = BinancePayClient(s1)
        c2 = BinancePayClient(s2)

        sig1 = c1._build_signature(timestamp=timestamp, nonce=nonce, body_str=body, secret="secret1")
        sig2 = c2._build_signature(timestamp=timestamp, nonce=nonce, body_str=body, secret="secret2")
        assert sig1 != sig2

    def test_secret_does_not_appear_in_exception_message(self):
        """Security: API secret must not leak into exception messages."""
        secret = "super_secret_api_key_12345"
        settings = _make_settings(api_secret=secret)
        client = BinancePayClient(settings)

        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(401, {})
            try:
                client.get_balance(wallet_type="FUNDING_WALLET", currency="USDT")
            except BinancePayError as exc:
                assert secret not in str(exc)
                assert secret not in exc.safe_message


# ---------------------------------------------------------------------------
# TestBinancePayClientEndpoint
# ---------------------------------------------------------------------------

class TestBinancePayClientEndpoint:
    """Verify request structure: URL, body, headers."""

    def test_posts_to_correct_url(self):
        settings = _make_settings(base_url="https://bpay.binanceapi.com")
        client = BinancePayClient(settings)

        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(200, _make_success_response())
            client.get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

        call_args = mock_post.call_args
        url = call_args[0][0]
        assert url == "https://bpay.binanceapi.com/binancepay/openapi/balance"

    def test_body_uses_wallet_key_not_wallettype(self):
        """Request body must use 'wallet' not 'walletType'."""
        settings = _make_settings()
        client = BinancePayClient(settings)

        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(200, _make_success_response())
            client.get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

        call_args = mock_post.call_args
        sent_body = json.loads(call_args[1]["data"])

        assert "wallet" in sent_body
        assert "walletType" not in sent_body
        assert sent_body["wallet"] == "FUNDING_WALLET"

    def test_body_includes_currency(self):
        settings = _make_settings()
        client = BinancePayClient(settings)

        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(200, _make_success_response())
            client.get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

        sent_body = json.loads(mock_post.call_args[1]["data"])
        assert sent_body["currency"] == "USDT"

    def test_all_five_required_headers_present(self):
        settings = _make_settings(api_key="my_key")
        client = BinancePayClient(settings)

        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(200, _make_success_response())
            client.get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

        headers = mock_post.call_args[1]["headers"]
        assert "Content-Type" in headers
        assert headers["Content-Type"] == "application/json"
        assert "BinancePay-Timestamp" in headers
        assert "BinancePay-Nonce" in headers
        assert "BinancePay-Certificate-SN" in headers
        assert headers["BinancePay-Certificate-SN"] == "my_key"
        assert "BinancePay-Signature" in headers

    def test_api_key_never_in_signature_field(self):
        """Security: The Certificate-SN header holds the API key; the
        Signature field must NOT contain the API key itself."""
        api_key = "binance_api_key_value"
        settings = _make_settings(api_key=api_key)
        client = BinancePayClient(settings)

        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(200, _make_success_response())
            client.get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

        headers = mock_post.call_args[1]["headers"]
        # The signature is a hex string — should not contain the key text
        assert api_key not in headers["BinancePay-Signature"]

    def test_wallet_type_from_argument(self):
        settings = _make_settings()
        client = BinancePayClient(settings)

        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(200, _make_success_response())
            client.get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

        sent_body = json.loads(mock_post.call_args[1]["data"])
        assert sent_body["wallet"] == "FUNDING_WALLET"


# ---------------------------------------------------------------------------
# TestBinancePayClientErrors
# ---------------------------------------------------------------------------

class TestBinancePayClientErrors:
    """HTTP and business-level error handling — all must fail-closed."""

    def _client(self):
        return BinancePayClient(_make_settings())

    def test_http_401_raises_auth_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(401, {})
            with pytest.raises(BinancePayAuthError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_http_403_raises_auth_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(403, {})
            with pytest.raises(BinancePayAuthError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_http_429_raises_rate_limit_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(429, {})
            with pytest.raises(BinancePayRateLimitError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_http_500_raises_server_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(500, {})
            with pytest.raises(BinancePayServerError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_http_503_raises_server_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(503, {})
            with pytest.raises(BinancePayServerError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_timeout_raises_timeout_error(self):
        from requests.exceptions import Timeout
        with patch("requests.post", side_effect=Timeout()):
            with pytest.raises(BinancePayTimeoutError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_connection_error_raises_timeout_error(self):
        from requests.exceptions import ConnectionError
        with patch("requests.post", side_effect=ConnectionError()):
            with pytest.raises(BinancePayTimeoutError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_malformed_json_raises_response_error(self):
        with patch("requests.post") as mock_post:
            resp = MagicMock(spec=requests_lib.Response)
            resp.status_code = 200
            resp.json.side_effect = ValueError("not json")
            mock_post.return_value = resp
            with pytest.raises(BinancePayResponseError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_business_fail_status_raises_response_error(self):
        """HTTP 200 with status=FAIL must NOT be treated as success."""
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(
                200, _make_fail_response("400000", "Business error")
            )
            with pytest.raises(BinancePayResponseError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_business_fail_400002_invalid_signature_raises_auth_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(
                200, _make_fail_response("400002", "Invalid signature")
            )
            with pytest.raises(BinancePayAuthError) as exc_info:
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")
            assert exc_info.value.error_code == "400002"

    def test_business_fail_400003_invalid_timestamp_raises_auth_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(
                200, _make_fail_response("400003", "Invalid timestamp")
            )
            with pytest.raises(BinancePayAuthError) as exc_info:
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")
            assert exc_info.value.error_code == "400003"

    def test_business_fail_400004_invalid_api_key_raises_auth_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(
                200, _make_fail_response("400004", "Invalid API key or IP")
            )
            with pytest.raises(BinancePayAuthError) as exc_info:
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")
            assert exc_info.value.error_code == "400004"

    def test_business_fail_400203_invalid_account_status_raises_auth_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(
                200, _make_fail_response("400203", "Invalid account status")
            )
            with pytest.raises(BinancePayAuthError) as exc_info:
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")
            assert exc_info.value.error_code == "400203"

    def test_missing_data_field_raises_response_error(self):
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(
                200, {"status": "SUCCESS", "code": "000000"}
            )
            with pytest.raises(BinancePayResponseError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_wrong_asset_currency_raises_response_error(self):
        """If Binance returns BTC instead of USDT, fail-closed."""
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(
                200, _make_success_response(balance="1000", asset="BTC")
            )
            with pytest.raises(BinancePayResponseError):
                self._client().get_balance(wallet_type="FUNDING_WALLET", currency="USDT")

    def test_error_message_does_not_contain_secret(self):
        """Security: exception messages must not expose API secret."""
        secret = "secret_abc123xyz"
        client = BinancePayClient(_make_settings(api_secret=secret))
        with patch("requests.post") as mock_post:
            mock_post.return_value = _mock_http_response(401, {})
            with pytest.raises(BinancePayAuthError) as exc_info:
                client.get_balance(wallet_type="FUNDING_WALLET", currency="USDT")
            assert secret not in str(exc_info.value)
            assert secret not in exc_info.value.safe_message


# ---------------------------------------------------------------------------
# TestDecimalValidation
# ---------------------------------------------------------------------------

class TestDecimalValidation:
    """Balance value parsing — all invalid values must fail-closed."""

    def _parse(self, raw):
        return BinancePayClient._parse_balance(raw)

    def test_valid_string_decimal(self):
        assert self._parse("1000.50") == Decimal("1000.50")

    def test_valid_integer(self):
        assert self._parse(500) == Decimal("500")

    def test_valid_zero(self):
        assert self._parse("0") == Decimal("0")
        assert self._parse(0) == Decimal("0")

    def test_null_raises_invalid_balance(self):
        with pytest.raises(BinancePayInvalidBalance):
            self._parse(None)

    def test_empty_string_raises_invalid_balance(self):
        with pytest.raises(BinancePayInvalidBalance):
            self._parse("")

    def test_non_numeric_string_raises_invalid_balance(self):
        with pytest.raises(BinancePayInvalidBalance):
            self._parse("abc")

    def test_nan_raises_invalid_balance(self):
        with pytest.raises(BinancePayInvalidBalance):
            self._parse("NaN")

    def test_infinity_raises_invalid_balance(self):
        with pytest.raises(BinancePayInvalidBalance):
            self._parse("Infinity")

    def test_negative_raises_invalid_balance(self):
        with pytest.raises(BinancePayInvalidBalance):
            self._parse("-100")

    def test_negative_decimal_raises_invalid_balance(self):
        with pytest.raises(BinancePayInvalidBalance):
            self._parse(Decimal("-0.01"))


# ---------------------------------------------------------------------------
# TestBinanceBalanceServiceCache
# ---------------------------------------------------------------------------

class TestBinanceBalanceServiceCache:
    """Cache TTL, stale threshold, refresh, and concurrent deduplication."""

    def _svc(self, settings=None, db=None):
        if settings is None:
            settings = _make_settings()
        if db is None:
            db = MagicMock()
            db.add = MagicMock()
            db.flush = MagicMock()
        return BinanceBalanceService(db, settings)

    def _mock_client_balance(self, svc, balance: str = "1000.00"):
        """Patch _client.get_balance to return a successful response."""
        resp = BinanceBalanceResponse(
            balance_usdt=Decimal(balance),
            wallet_type="FUNDING_WALLET",
            currency="USDT",
            binance_status="SUCCESS",
            binance_code="000000",
        )
        svc._client = MagicMock()
        svc._client.get_balance.return_value = resp
        return svc._client

    def test_first_call_fetches_from_api(self):
        svc = self._svc()
        mock = self._mock_client_balance(svc, "500.00")
        snap = svc.get_balance(live=False)
        assert snap.is_trusted
        assert snap.balance_usdt == Decimal("500.00")
        mock.get_balance.assert_called_once()

    def test_second_call_within_ttl_uses_cache(self):
        svc = self._svc()
        mock = self._mock_client_balance(svc, "500.00")
        svc.get_balance(live=False)
        svc.get_balance(live=False)
        # Second call should NOT hit Binance again
        assert mock.get_balance.call_count == 1

    def test_fresh_snapshot_is_is_fresh_true(self):
        svc = self._svc()
        self._mock_client_balance(svc, "200.00")
        snap = svc.get_balance(live=False)
        assert snap.is_fresh is True

    def test_stale_snapshot_is_trusted_false_for_live_read(self):
        """After stale threshold, live=True reads must return untrusted."""
        import app.services.binance_balance as mod

        settings = _make_settings(cache_ttl=30, stale_seconds=60)
        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        svc = BinanceBalanceService(db, settings)

        # Prime cache with a trusted snapshot
        svc._client = MagicMock()
        svc._client.get_balance.return_value = BinanceBalanceResponse(
            balance_usdt=Decimal("300.00"),
            wallet_type="FUNDING_WALLET",
            currency="USDT",
            binance_status="SUCCESS",
            binance_code="000000",
        )
        svc.get_balance(live=False)  # warms cache

        # Now force the last_refresh_at to be way in the past (beyond stale)
        stale_time = datetime.now(UTC) - timedelta(seconds=120)
        with mod._cache_lock:
            mod._last_refresh_at = stale_time

        # Client should fail on refresh attempt to force stale path
        svc._client.get_balance.side_effect = BinancePayTimeoutError("forced timeout")

        snap = svc.get_balance(live=True)
        # After stale, refresh failed, live=True → untrusted
        assert not snap.is_trusted

    def test_api_failure_returns_untrusted_snapshot(self):
        svc = self._svc()
        svc._client = MagicMock()
        svc._client.get_balance.side_effect = BinancePayTimeoutError("timeout")
        snap = svc.get_balance(live=False)
        assert not snap.is_trusted
        assert snap.balance_usdt is None

    def test_concurrent_refresh_single_api_call(self):
        """Multiple simultaneous get_balance() calls must result in only ONE API call."""
        settings = _make_settings()
        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        svc = BinanceBalanceService(db, settings)

        call_count = [0]
        call_lock = threading.Lock()
        results = []

        def slow_api(**kwargs):
            with call_lock:
                call_count[0] += 1
            time.sleep(0.05)
            return BinanceBalanceResponse(
                balance_usdt=Decimal("1000"),
                wallet_type="FUNDING_WALLET",
                currency="USDT",
                binance_status="SUCCESS",
                binance_code="000000",
            )

        svc._client = MagicMock()
        svc._client.get_balance.side_effect = slow_api

        threads = [
            threading.Thread(target=lambda: results.append(svc.get_balance(live=False)))
            for _ in range(5)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # All threads get a result
        assert len(results) == 5
        # Due to the lock, only 1 Binance API call should have been made
        assert call_count[0] == 1


# ---------------------------------------------------------------------------
# TestBinanceBalanceServiceTrust
# ---------------------------------------------------------------------------

class TestBinanceBalanceServiceTrust:
    """Trust semantics — zero balance must be distinguishable from unknown."""

    def _svc(self):
        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        return BinanceBalanceService(db, _make_settings())

    def test_verified_zero_balance_is_trusted(self):
        """A successful Binance response with balance=0 → trusted=True, balance=0."""
        svc = self._svc()
        svc._client = MagicMock()
        svc._client.get_balance.return_value = BinanceBalanceResponse(
            balance_usdt=Decimal("0"),
            wallet_type="FUNDING_WALLET",
            currency="USDT",
            binance_status="SUCCESS",
            binance_code="000000",
        )
        snap = svc.get_balance(live=True)
        assert snap.is_trusted is True
        assert snap.balance_usdt == Decimal("0")

    def test_api_failure_is_untrusted_not_zero(self):
        """API failure must produce trusted=False, balance_usdt=None, NOT zero."""
        svc = self._svc()
        svc._client = MagicMock()
        svc._client.get_balance.side_effect = BinancePayAuthError("auth failed")
        snap = svc.get_balance(live=True)
        assert snap.is_trusted is False
        assert snap.balance_usdt is None
        # safe_balance returns 0 but callers must check is_trusted
        assert snap.safe_balance == Decimal("0")

    def test_verified_zero_and_api_failure_are_distinguishable(self):
        """The two cases MUST be distinguishable via is_trusted."""
        svc_zero = self._svc()
        svc_zero._client = MagicMock()
        svc_zero._client.get_balance.return_value = BinanceBalanceResponse(
            balance_usdt=Decimal("0"),
            wallet_type="FUNDING_WALLET",
            currency="USDT",
            binance_status="SUCCESS",
            binance_code="000000",
        )
        snap_zero = svc_zero.get_balance()

        _reset_cache()

        svc_fail = self._svc()
        svc_fail._client = MagicMock()
        svc_fail._client.get_balance.side_effect = BinancePayTimeoutError("timeout")
        snap_fail = svc_fail.get_balance()

        assert snap_zero.is_trusted is True
        assert snap_fail.is_trusted is False
        # Both have safe_balance=0 but trust is different
        assert snap_zero.safe_balance == snap_fail.safe_balance == Decimal("0")


# ---------------------------------------------------------------------------
# TestFinancialCapacityFormula
# ---------------------------------------------------------------------------

class TestFinancialCapacityFormula:
    """Financial capacity formula: Available = balance - reservations - reserve."""

    def _setup(
        self,
        balance: str,
        reservations: str,
        reserve: str,
        cost: str,
    ):
        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        settings = _make_settings(safety_reserve=float(reserve))
        svc = BinanceBalanceService(db, settings)

        svc._client = MagicMock()
        svc._client.get_balance.return_value = BinanceBalanceResponse(
            balance_usdt=Decimal(balance),
            wallet_type="FUNDING_WALLET",
            currency="USDT",
            binance_status="SUCCESS",
            binance_code="000000",
        )

        reservation_svc = MagicMock()
        reservation_svc.get_active_reserved_usdt.return_value = Decimal(reservations)

        from app.services.provider_funding_settings_service import EffectiveProviderFundingSettings
        effective = EffectiveProviderFundingSettings(
            funding_mode="BINANCE_JIT",
            binance_safety_reserve_usdt=Decimal(reserve),
            source="test",
        )
        settings_svc = MagicMock()
        settings_svc.get_effective.return_value = effective

        result = svc.get_financial_capacity(
            supplier_cost_usdt=Decimal(cost),
            reservation_svc=reservation_svc,
            settings_svc=settings_svc,
            live=False,
        )
        return result

    def test_standard_formula(self):
        """Balance=1000, Reservations=200, Reserve=100, Cost=10 → capacity=70."""
        result = self._setup("1000", "200", "100", "10")
        assert result.is_trusted
        assert result.available_usdt == Decimal("700")
        assert result.capacity == 70

    def test_available_clamped_to_zero_when_overcommitted(self):
        """Balance=100, Reservations=80, Reserve=30 → available=0, capacity=0, trusted=True."""
        result = self._setup("100", "80", "30", "10")
        assert result.is_trusted
        assert result.available_usdt == Decimal("0")
        assert result.capacity == 0

    def test_zero_verified_balance_trusted_zero_capacity(self):
        """Balance=0 (verified) → trusted=True, capacity=0."""
        result = self._setup("0", "0", "10", "10")
        assert result.is_trusted
        assert result.capacity == 0

    def test_untrusted_balance_returns_zero_capacity_untrusted(self):
        """API failure → capacity=0, trusted=False."""
        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        settings = _make_settings()
        svc = BinanceBalanceService(db, settings)
        svc._client = MagicMock()
        svc._client.get_balance.side_effect = BinancePayTimeoutError("timeout")

        reservation_svc = MagicMock()
        reservation_svc.get_active_reserved_usdt.return_value = Decimal("0")
        settings_svc = MagicMock()

        result = svc.get_financial_capacity(
            supplier_cost_usdt=Decimal("10"),
            reservation_svc=reservation_svc,
            settings_svc=settings_svc,
            live=True,
        )
        assert not result.is_trusted
        assert result.capacity == 0
        assert result.available_usdt == Decimal("0")

    def test_fractional_division_floors_down(self):
        """Available=105, Cost=10 → capacity=10 (not 10.5 or 11)."""
        result = self._setup("205", "0", "100", "10")
        assert result.capacity == 10  # floor(105/10)

    def test_decimal_arithmetic_not_float(self):
        """Verify Decimal is used, not float."""
        result = self._setup("1000.12345678", "0.00000002", "10.00000000", "15.50")
        assert isinstance(result.available_usdt, Decimal)
        assert isinstance(result.balance_usdt, Decimal)


# ---------------------------------------------------------------------------
# TestReservationIntegration
# ---------------------------------------------------------------------------

class TestReservationIntegration:
    """Phase 2 reservation statuses correctly affect available capital."""

    def _capacity_with_reservation(
        self,
        balance: str,
        active_reserved: str,
        cost: str = "10",
        reserve: str = "0",
    ) -> FinancialCapacityResult:
        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        settings = _make_settings(safety_reserve=float(reserve))
        svc = BinanceBalanceService(db, settings)
        svc._client = MagicMock()
        svc._client.get_balance.return_value = BinanceBalanceResponse(
            balance_usdt=Decimal(balance),
            wallet_type="FUNDING_WALLET",
            currency="USDT",
            binance_status="SUCCESS",
            binance_code="000000",
        )

        from app.services.provider_funding_settings_service import EffectiveProviderFundingSettings
        reservation_svc = MagicMock()
        reservation_svc.get_active_reserved_usdt.return_value = Decimal(active_reserved)

        effective = EffectiveProviderFundingSettings(
            funding_mode="BINANCE_JIT",
            binance_safety_reserve_usdt=Decimal(reserve),
            source="test",
        )
        settings_svc = MagicMock()
        settings_svc.get_effective.return_value = effective

        return svc.get_financial_capacity(
            supplier_cost_usdt=Decimal(cost),
            reservation_svc=reservation_svc,
            settings_svc=settings_svc,
            live=False,
        )

    def test_pending_reservation_reduces_capacity(self):
        """PENDING reservation of 200 USDT reduces available capital."""
        result = self._capacity_with_reservation(balance="1000", active_reserved="200", cost="10")
        assert result.available_usdt == Decimal("800")
        assert result.capacity == 80

    def test_zero_active_reservations_full_balance_available(self):
        """No reservations → full balance minus reserve is available."""
        result = self._capacity_with_reservation(balance="500", active_reserved="0", cost="10")
        assert result.available_usdt == Decimal("500")
        assert result.capacity == 50

    def test_no_reservation_created_by_capacity_check(self):
        """Capacity check must create zero financial reservations."""
        from app.services.reservation_service import ReservationService
        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        settings = _make_settings()
        svc = BinanceBalanceService(db, settings)
        svc._client = MagicMock()
        svc._client.get_balance.return_value = BinanceBalanceResponse(
            balance_usdt=Decimal("1000"),
            wallet_type="FUNDING_WALLET",
            currency="USDT",
            binance_status="SUCCESS",
            binance_code="000000",
        )

        reservation_svc = MagicMock(spec=ReservationService)
        reservation_svc.get_active_reserved_usdt.return_value = Decimal("0")

        from app.services.provider_funding_settings_service import EffectiveProviderFundingSettings
        effective = EffectiveProviderFundingSettings(
            funding_mode="BINANCE_JIT",
            binance_safety_reserve_usdt=Decimal("10"),
            source="test",
        )
        settings_svc = MagicMock()
        settings_svc.get_effective.return_value = effective

        svc.get_financial_capacity(
            supplier_cost_usdt=Decimal("15"),
            reservation_svc=reservation_svc,
            settings_svc=settings_svc,
        )

        # create_reservation must NOT have been called
        reservation_svc.create_reservation.assert_not_called()


# ---------------------------------------------------------------------------
# TestCrossProviderGlobalPool
# ---------------------------------------------------------------------------

class TestCrossProviderGlobalPool:
    """Both InsightX and ProdSeller draw from the same global Binance pool."""

    def test_both_providers_see_same_pool(self):
        """With 1000 USDT balance and 100 USDT reservations and 100 USDT reserve,
        both InsightX (cost=10) and ProdSeller (cost=20) share 800 USDT pool."""
        balance = "1000"
        reservations = "100"
        reserve = "100"
        # Shared pool = 1000 - 100 - 100 = 800

        from app.services.provider_funding_settings_service import EffectiveProviderFundingSettings

        def _make_result(cost: str) -> FinancialCapacityResult:
            _reset_cache()
            db = MagicMock()
            db.add = MagicMock()
            db.flush = MagicMock()
            settings = _make_settings(safety_reserve=float(reserve))
            svc = BinanceBalanceService(db, settings)
            svc._client = MagicMock()
            svc._client.get_balance.return_value = BinanceBalanceResponse(
                balance_usdt=Decimal(balance),
                wallet_type="FUNDING_WALLET",
                currency="USDT",
                binance_status="SUCCESS",
                binance_code="000000",
            )
            reservation_svc = MagicMock()
            reservation_svc.get_active_reserved_usdt.return_value = Decimal(reservations)
            effective = EffectiveProviderFundingSettings(
                funding_mode="BINANCE_JIT",
                binance_safety_reserve_usdt=Decimal(reserve),
                source="test",
            )
            settings_svc = MagicMock()
            settings_svc.get_effective.return_value = effective
            return svc.get_financial_capacity(
                supplier_cost_usdt=Decimal(cost),
                reservation_svc=reservation_svc,
                settings_svc=settings_svc,
                live=False,
            )

        insightx = _make_result(cost="10")   # 800 / 10 = 80
        prodseller = _make_result(cost="20")  # 800 / 20 = 40

        # Both see the SAME available_usdt pool
        assert insightx.available_usdt == Decimal("800")
        assert prodseller.available_usdt == Decimal("800")

        # Capacity differs only because cost differs
        assert insightx.capacity == 80
        assert prodseller.capacity == 40


# ---------------------------------------------------------------------------
# TestProviderWalletNoBindance
# ---------------------------------------------------------------------------

class TestProviderWalletNoBindance:
    """PROVIDER_WALLET mode must NEVER invoke Binance APIs."""

    def test_provider_wallet_check_capacity_does_not_call_binance(self):
        """ProviderWalletFunding.check_capacity() must not trigger Binance calls."""
        from app.services.funding.provider_wallet import ProviderWalletFunding

        db = MagicMock()
        settings = _make_settings()

        # Ensure BinanceBalanceService is not instantiated from provider_wallet path
        with patch("app.services.binance_balance.BinanceBalanceService") as mock_cls:
            svc = ProviderWalletFunding(db, settings)
            product = MagicMock()
            product.provider = MagicMock()
            product.provider.slug = "insightx"

            # ProviderWalletFunding delegates to SupplierCapacityService
            with patch("app.services.capacity.SupplierCapacityService") as cap_mock:
                cap_instance = MagicMock()
                cap_mock.return_value = cap_instance
                cap_instance.check_capacity.return_value = MagicMock(
                    available_usdt=Decimal("100"),
                    is_sufficient=True,
                    is_trusted=True,
                )
                try:
                    svc.check_capacity(product, 1)
                except Exception:
                    pass  # We just care Binance was not called

            mock_cls.assert_not_called()


# ---------------------------------------------------------------------------
# TestResellerUnsupported
# ---------------------------------------------------------------------------

class TestResellerUnsupported:
    """Reseller JIT remains excluded from Phase 4."""

    def test_reseller_jit_fails_closed(self):
        db = MagicMock()
        settings = _make_settings()
        svc = BinanceJitFunding(db, settings)

        product = MagicMock()
        product.provider = MagicMock()
        product.provider.slug = "reseller"
        product.provider.binance_uid = "uid123"

        result = svc.check_capacity(product, 1, live=False)
        assert not result.is_sufficient
        assert not result.is_trusted
        assert result.funding_mode == FundingMode.BINANCE_JIT.value
        assert "reseller" in result.reason.lower()

    def test_reseller_get_effective_mode_not_eligible(self):
        db = MagicMock()
        settings = _make_settings()
        svc = BinanceJitFunding(db, settings)

        product = MagicMock()
        product.provider = MagicMock()
        product.provider.slug = "reseller"
        product.provider.binance_uid = "uid123"

        mode = svc.get_effective_mode(product)
        assert not mode.is_jit_eligible


# ---------------------------------------------------------------------------
# TestNoReservationCreated
# ---------------------------------------------------------------------------

class TestNoReservationCreated:
    """Phase 4 capacity checks MUST create zero reservations."""

    def test_binance_balance_service_get_balance_no_reservation(self):
        """BinanceBalanceService.get_balance() creates no reservation."""
        from app.services.reservation_service import ReservationService
        with patch.object(ReservationService, "create_reservation") as mock_create:
            db = MagicMock()
            db.add = MagicMock()
            db.flush = MagicMock()
            svc = BinanceBalanceService(db, _make_settings())
            svc._client = MagicMock()
            svc._client.get_balance.return_value = BinanceBalanceResponse(
                balance_usdt=Decimal("500"),
                wallet_type="FUNDING_WALLET",
                currency="USDT",
                binance_status="SUCCESS",
                binance_code="000000",
            )
            svc.get_balance()
            mock_create.assert_not_called()

    def test_binance_jit_check_capacity_no_reservation(self):
        """BinanceJitFunding.check_capacity() creates no reservation."""
        from app.services.reservation_service import ReservationService
        with patch.object(ReservationService, "create_reservation") as mock_create:
            db = MagicMock()
            settings = _make_settings()
            svc = BinanceJitFunding(db, settings)

            product = MagicMock()
            product.provider = MagicMock()
            product.provider.slug = "insightx"
            product.provider.binance_uid = "uid123"
            product.cost_usdt = Decimal("15.00")

            with patch("app.services.binance_balance.BinanceBalanceService") as mock_svc_cls:
                mock_svc = MagicMock()
                mock_svc_cls.return_value = mock_svc
                mock_svc.get_financial_capacity.return_value = FinancialCapacityResult(
                    available_usdt=Decimal("500"),
                    balance_usdt=Decimal("600"),
                    active_reservations_usdt=Decimal("0"),
                    safety_reserve_usdt=Decimal("10"),
                    capacity=33,
                    is_trusted=True,
                    reason="test",
                )
                svc.check_capacity(product, 1, live=False)
            mock_create.assert_not_called()


# ---------------------------------------------------------------------------
# TestNoPhase5Code
# ---------------------------------------------------------------------------

class TestNoPhase5Code:
    """Static analysis: Phase 4 files must not contain payout/transfer code."""

    PHASE4_FILES = [
        "app/integrations/binance/client.py",
        "app/integrations/binance/exceptions.py",
        "app/integrations/binance/models.py",
        "app/services/binance_balance.py",
        "app/services/funding/binance_jit.py",
    ]

    FORBIDDEN_PATTERNS = [
        "binance_transfer",
        "binance_payout",
        "payout_service",
        "BinancePayoutService",
        "BinanceTransferService",
        "/binancepay/openapi/transfer",
        "/binancepay/openapi/payout",
        "create_payout",
    ]

    def _read(self, rel_path: str) -> str:
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, rel_path), encoding="utf-8") as f:
            return f.read()

    def test_no_payout_in_client(self):
        # Phase 5 architectural invariant:
        # The shared BinancePayClient may legitimately contain payout methods
        # (added in Phase 5: initiate_payout, query_payout).
        # What must NOT happen is the Phase-4-only balance/capacity components
        # importing or calling payout service operations.
        # This test verifies the Phase-4 service boundary:
        #   binance_balance.py  -> must not import BinancePayoutService
        #   binance_jit.py      -> must not import BinancePayoutService
        # If they do, they would bypass the write-ahead transaction safety.
        for rel_path in (
            "app/services/binance_balance.py",
            "app/services/funding/binance_jit.py",
        ):
            src = self._read(rel_path)
            assert "BinancePayoutService" not in src, (
                f"Phase-4 component {rel_path} must not import BinancePayoutService"
            )
            assert "initiate_payout" not in src, (
                f"Phase-4 component {rel_path} must not call initiate_payout()"
            )
            assert "payout_reconciliation" not in src, (
                f"Phase-4 component {rel_path} must not reference payout_reconciliation"
            )

    def test_no_payout_in_binance_balance_service(self):
        src = self._read("app/services/binance_balance.py")
        for pattern in self.FORBIDDEN_PATTERNS:
            assert pattern not in src, f"Found forbidden pattern '{pattern}' in binance_balance.py"

    def test_no_payout_in_binance_jit_funding(self):
        src = self._read("app/services/funding/binance_jit.py")
        for pattern in self.FORBIDDEN_PATTERNS:
            assert pattern not in src, f"Found forbidden pattern '{pattern}' in binance_jit.py"

    def test_no_float_balance_fallback(self):
        """No fake unlimited balance fallback allowed."""
        for rel_path in self.PHASE4_FILES:
            src = self._read(rel_path)
            assert "999999" not in src, f"Fake balance in {rel_path}"
            assert 'float("inf")' not in src, f"Infinity balance in {rel_path}"

    def test_no_create_reservation_in_check_capacity(self):
        """check_capacity must not call create_reservation."""
        src = self._read("app/services/funding/binance_jit.py")
        # The word "create_reservation" should not appear in check_capacity
        # (it's fine if it appears in comments referencing Phase 2 design)
        lines = src.split("\n")
        in_check_capacity = False
        for line in lines:
            if "def check_capacity" in line:
                in_check_capacity = True
            elif in_check_capacity and line.startswith("    def "):
                in_check_capacity = False
            if in_check_capacity and "create_reservation(" in line and not line.strip().startswith("#"):
                raise AssertionError(f"create_reservation() call found in check_capacity: {line}")


# ---------------------------------------------------------------------------
# TestAdminDiagnostics
# ---------------------------------------------------------------------------

class TestAdminDiagnostics:
    """Admin balance diagnostics endpoint returns correct sanitized fields."""

    def test_diagnostics_response_structure(self):
        """Verify the endpoint returns all expected keys."""
        from app.admin.funding import get_balance_diagnostics

        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        settings = _make_settings()

        with (
            patch("app.services.provider_funding_settings_service.ProviderFundingSettingsService.get_effective") as mock_get_effective,
            patch("app.services.binance_balance.BinanceBalanceService.get_balance") as mock_get_balance,
            patch("app.services.reservation_service.ReservationService.get_active_reserved_usdt") as mock_reserved,
        ):
            from app.services.provider_funding_settings_service import EffectiveProviderFundingSettings
            effective = EffectiveProviderFundingSettings(
                funding_mode="BINANCE_JIT",
                binance_safety_reserve_usdt=Decimal("10"),
                source="test",
            )
            mock_get_effective.return_value = effective

            snap = BinanceSnapshot(
                balance_usdt=Decimal("1000"),
                wallet_type="FUNDING_WALLET",
                currency="USDT",
                verified_at=datetime.now(UTC),
                is_trusted=True,
                is_fresh=True,
                error_code=None,
                error_message=None,
            )
            mock_get_balance.return_value = snap
            mock_reserved.return_value = Decimal("200")

            admin = MagicMock()
            result = get_balance_diagnostics(db=db, settings=settings, admin=admin)

        expected_keys = {
            "funding_mode", "binance_configured", "wallet_type", "currency",
            "verified_balance_usdt", "active_reservations_usdt", "safety_reserve_usdt",
            "available_capital_usdt", "last_verified_at", "is_fresh", "is_trusted",
            "error_code", "error_message",
        }
        assert expected_keys == set(result.keys())

    def test_diagnostics_no_credentials_in_response(self):
        """Security: API key and secret must never appear in response."""
        from app.admin.funding import get_balance_diagnostics

        api_key = "real_api_key_value_xyz"
        api_secret = "real_api_secret_value_abc"
        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        settings = _make_settings(api_key=api_key, api_secret=api_secret)

        with (
            patch("app.services.provider_funding_settings_service.ProviderFundingSettingsService.get_effective") as mock_get_effective,
            patch("app.services.binance_balance.BinanceBalanceService.get_balance") as mock_get_balance,
            patch("app.services.reservation_service.ReservationService.get_active_reserved_usdt") as mock_reserved,
        ):
            from app.services.provider_funding_settings_service import EffectiveProviderFundingSettings
            effective = EffectiveProviderFundingSettings(
                funding_mode="BINANCE_JIT",
                binance_safety_reserve_usdt=Decimal("10"),
                source="test",
            )
            mock_get_effective.return_value = effective
            snap = BinanceSnapshot(
                balance_usdt=None,
                wallet_type="FUNDING_WALLET",
                currency="USDT",
                verified_at=None,
                is_trusted=False,
                is_fresh=False,
                error_code="TIMEOUT",
                error_message="Connection timed out",
            )
            mock_get_balance.return_value = snap
            mock_reserved.return_value = Decimal("0")

            admin = MagicMock()
            result = get_balance_diagnostics(db=db, settings=settings, admin=admin)

        result_str = str(result)
        assert api_key not in result_str
        assert api_secret not in result_str

    def test_diagnostics_untrusted_available_is_none(self):
        """When balance is untrusted, available_capital_usdt must be null."""
        from app.admin.funding import get_balance_diagnostics

        db = MagicMock()
        db.add = MagicMock()
        db.flush = MagicMock()
        settings = _make_settings()

        with (
            patch("app.services.provider_funding_settings_service.ProviderFundingSettingsService.get_effective") as mock_get_effective,
            patch("app.services.binance_balance.BinanceBalanceService.get_balance") as mock_get_balance,
            patch("app.services.reservation_service.ReservationService.get_active_reserved_usdt") as mock_reserved,
        ):
            from app.services.provider_funding_settings_service import EffectiveProviderFundingSettings
            effective = EffectiveProviderFundingSettings(
                funding_mode="BINANCE_JIT",
                binance_safety_reserve_usdt=Decimal("10"),
                source="test",
            )
            mock_get_effective.return_value = effective
            snap = BinanceSnapshot(
                balance_usdt=None,
                wallet_type="FUNDING_WALLET",
                currency="USDT",
                verified_at=None,
                is_trusted=False,
                is_fresh=False,
                error_code="TIMEOUT",
                error_message="Timed out",
            )
            mock_get_balance.return_value = snap
            mock_reserved.return_value = Decimal("0")

            admin = MagicMock()
            result = get_balance_diagnostics(db=db, settings=settings, admin=admin)

        assert result["available_capital_usdt"] is None
        assert result["verified_balance_usdt"] is None
