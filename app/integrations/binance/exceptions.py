"""app/integrations/binance/exceptions.py — Binance Pay API exception hierarchy.

All exceptions are fail-closed:
    BinancePayError          Base — any Binance API problem.
    BinancePayAuthError      401/403/signature/timestamp/API-key failures.
    BinancePayRateLimitError 429 Too Many Requests.
    BinancePayServerError    5xx server-side errors.
    BinancePayTimeoutError   Connection timeout / DNS / network failure.
    BinancePayResponseError  Malformed JSON / missing required fields /
                             unexpected response structure.
    BinancePayInvalidBalance Balance value is null, non-numeric, negative,
                             NaN, or Infinity.

SECURITY: These exceptions must never include API secrets, request
signatures, or authentication headers in their messages.
"""

from __future__ import annotations


class BinancePayError(Exception):
    """Base class for all Binance Pay API errors.

    Attributes:
        error_code:    Binance business error code string (e.g. "400002"),
                       or None for transport-level errors.
        safe_message:  Sanitized message safe for logging/storage.
                       Must NOT contain credentials, keys, or signatures.
    """

    def __init__(self, safe_message: str, *, error_code: str | None = None) -> None:
        super().__init__(safe_message)
        self.error_code = error_code
        self.safe_message = safe_message


class BinancePayAuthError(BinancePayError):
    """Authentication / authorization failure.

    Raised for:
      - HTTP 401 / 403
      - Business error codes: 400002 (INVALID_SIGNATURE),
        400003 (INVALID_TIMESTAMP), 400004 (INVALID_API_KEY_OR_IP),
        400203 (INVALID_ACCOUNT_STATUS)

    These errors indicate a configuration or credential problem.
    System must fail-closed — do not fall back to cached balance.
    """


class BinancePayRateLimitError(BinancePayError):
    """HTTP 429 Too Many Requests.

    The Binance API has a request rate limit. On 429, fail-closed and
    do not retry immediately. The balance service cache should absorb
    most concurrent catalog requests (stampede protection).
    """


class BinancePayServerError(BinancePayError):
    """Binance server-side error (HTTP 5xx).

    Transient in nature. Fail-closed; do not treat as a valid zero balance.
    """


class BinancePayTimeoutError(BinancePayError):
    """Network-level failure: connection timeout, DNS failure, or
    connection refused.

    Fail-closed; cached value (if within TTL) may be used for non-live
    catalog reads. Live checkout reads must fail-closed.
    """


class BinancePayResponseError(BinancePayError):
    """Unexpected / malformed response structure.

    Raised when:
      - JSON decoding fails
      - Required fields (status, code, data) are missing or null
      - Returned asset/currency does not match configured currency
      - Business status is FAIL (non-SUCCESS)

    Fail-closed; do not interpret as a zero or positive balance.
    """


class BinancePayInvalidBalance(BinancePayError):
    """Balance value is present but invalid.

    Raised for:
      - null / None balance
      - Non-numeric string (e.g. "abc")
      - NaN or Infinity
      - Negative balance

    These must NEVER be silently converted to zero.
    Fail-closed.
    """


# ---------------------------------------------------------------------------
# Phase 5 — Payout-specific exceptions
# ---------------------------------------------------------------------------


class BinancePayoutNotConfiguredError(BinancePayError):
    """Raised when payout initiation is attempted but settings.binance_payout_is_configured()
    returns False.  This covers missing credentials, disabled flag, and fee policy gate.
    """


class BinancePayoutPreflightError(BinancePayError):
    """Raised when payout-specific preconditions fail before any DB write.

    Examples:
      - Provider slug not in BINANCE_JIT_SUPPORTED_SLUGS
      - Provider.binance_uid is empty or None
      - Provider is inactive
      - Reservation is not PENDING
      - Reservation is already payout_locked
      - Reservation amount mismatch
    """


class BinancePayoutStateError(BinancePayError):
    """Raised when an invalid payout state transition is attempted.

    Examples:
      - Attempting to transition SUCCESS → any
      - Attempting to transition FAILED → any (new row required)
      - Attempting new payout while UNKNOWN/PENDING attempt exists
    """

