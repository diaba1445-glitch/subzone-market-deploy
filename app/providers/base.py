from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None, supplier_message: str | None = None, raw: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.supplier_message = supplier_message
        self.raw = raw


class ProviderNotConfigured(ProviderError):
    pass


class ProviderContractError(ProviderError):
    pass


class ProviderRateLimitError(ProviderError):
    """Provider rejected the request due to upstream rate limiting or cooldown.

    Carries `retry_after_seconds` (default: 120) and optional upstream error `code` (e.g. SH-4030).
    """

    def __init__(
        self,
        message: str = "Rate limit cooldown active",
        *,
        retry_after_seconds: int = 120,
        status_code: int | None = 429,
        code: str | None = "RATE_LIMIT_COOLDOWN",
        supplier_message: str | None = None,
        raw: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            code=code,
            supplier_message=supplier_message,
            raw=raw,
        )
        self.retry_after_seconds = max(1, retry_after_seconds)



class InsufficientBalanceError(ProviderError):
    """Provider rejected the order because the reseller wallet has insufficient funds.

    This is a terminal condition — the order must not be automatically retried.
    The admin must top up the provider balance and manually trigger a retry.
    """
    pass


class InvalidInputError(ProviderError):
    """Provider rejected the order because buyer-supplied input is invalid.

    Non-retryable without corrected input from the buyer.
    """
    pass


class InvalidProductError(ProviderError):
    """Provider rejected the order because the product_id is invalid or unavailable.

    Non-retryable without a catalog resync.
    """
    pass


class AuthenticationError(ProviderError):
    """Provider rejected the request due to authentication failure.

    Indicates a configuration problem (wrong/expired API key).
    Non-retryable without key rotation.
    """
    pass


_COMPLETED_STATUS_ALIASES = {"completed", "success", "successful", "paid", "captured"}


def normalize_payment_status(status: Any) -> str:
    """Lower-case a gateway status and fold success aliases into "completed"."""
    value = str(status or "").strip().lower()
    return "completed" if value in _COMPLETED_STATUS_ALIASES else value


@dataclass(frozen=True)
class PaymentCreateResult:
    transaction_id: str
    reference: str
    status: str
    amount: Decimal
    message: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class PaymentStatusResult:
    transaction_id: str
    reference: str | None
    status: str
    amount: Decimal
    raw: dict[str, Any]


@dataclass(frozen=True)
class SupplierOrderResult:
    supplier_order_id: str | None
    status: str
    delivery_result: dict[str, Any] | None
    raw: dict[str, Any]


class PaymentProvider(Protocol):
    def create_payment(self, *, order_id: str, wallet_number: str, amount: Decimal, method: str, customer_name: str, description: str, webhook_url: str) -> PaymentCreateResult: ...
    def confirm_payment(self, *, reference: str) -> PaymentStatusResult: ...
    def get_payment_status(self, *, reference: str) -> PaymentStatusResult: ...


class SupplierProvider(Protocol):
    def get_products(self) -> list[dict[str, Any]]: ...
    def get_product(self, product_id: str) -> dict[str, Any]: ...
    def get_balance(self) -> dict[str, Any]: ...
    def create_order(
        self,
        product_id: str,
        quantity: int,
        idempotency_key: str,
        *,
        inputs: dict[str, Any] | None = None,
    ) -> SupplierOrderResult: ...
    def get_order(self, order_id: str) -> SupplierOrderResult: ...
    def get_orders(self) -> list[dict[str, Any]]: ...


@runtime_checkable
class InputCorrectionCapable(Protocol):
    """Capability protocol for providers that support buyer-input correction.

    Implemented by ResellerAPIProvider.
    NOT implemented by InsightXProvider — InsightX has no input-correction concept.

    Usage in FulfillmentService:
        if isinstance(supplier, InputCorrectionCapable):
            supplier.resubmit_order_input(...)
    """

    def resubmit_order_input(
        self,
        supplier_order_id: str,
        inputs: dict[str, Any],
    ) -> SupplierOrderResult: ...
