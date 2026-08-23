from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

import httpx

from ..config import Settings
from .base import PaymentCreateResult, PaymentStatusResult, ProviderContractError, ProviderError, ProviderNotConfigured

logger = logging.getLogger(__name__)


class Sha7nawyPaymentProvider:
    """Adapter for the documented Sha7nawy Gate collection.

    The provider intentionally keeps credentials out of request bodies, logs, and
    Telegram-facing data. The gateway uses the raw key in Authorization, as shown
    by the supplied Postman collection.
    """

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.payment_gateway_timeout_seconds)

    def _ensure_configured(self) -> None:
        if not self.settings.payment_is_configured():
            raise ProviderNotConfigured("Payment gateway credentials/base URL are not configured")

    def _url(self, path: str) -> str:
        return f"{self.settings.payment_gateway_base_url.rstrip('/')}/{path.lstrip('/')}"

    def _request(self, method: str, path: str, *, secret: bool = False, **kwargs: Any) -> dict[str, Any]:
        self._ensure_configured()
        headers = dict(kwargs.pop("headers", {}))
        headers.setdefault("Accept", "application/json")
        key = self.settings.payment_gateway_secret_key if secret else self.settings.payment_gateway_public_key
        headers["Authorization"] = key

        # DIAGNOSTIC: safe pre-request log — never prints the key value
        key_len = len(key) if key else 0
        key_suffix = key[-4:] if key_len >= 4 else ("(too short)" if key_len else "(empty)")
        logger.info(
            "payment_gateway_request: method=%s endpoint=%s auth_type=%s key_len=%d key_suffix=...%s",
            method,
            self._url(path),
            "secret" if secret else "public",
            key_len,
            key_suffix,
        )

        try:
            response = self.client.request(method, self._url(path), headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Payment gateway request failed: {exc.__class__.__name__}") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            # DIAGNOSTIC: safe non-JSON response log — no keys, no auth, no wallet numbers
            _body_raw = response.text or ""
            _body_prefix = _body_raw[:400].replace("\n", " ").replace("\r", "")
            logger.warning(
                "payment_gateway_non_json_response: "
                "method=%s status=%d content_type=%r final_url=%r body_prefix=%r",
                method,
                response.status_code,
                response.headers.get("content-type", "(none)"),
                str(response.url),
                _body_prefix,
            )
            raise ProviderContractError("Payment gateway returned non-JSON data") from exc
        if not isinstance(payload, dict):
            raise ProviderContractError("Payment gateway returned an unexpected response")
        if response.status_code >= 400 or payload.get("status") is False:
            # DIAGNOSTIC: safe failure log — strip any credential-bearing keys before logging
            _SENSITIVE = {"token", "key", "secret", "authorization", "password", "api_key", "access_token"}
            safe_payload = {k: v for k, v in payload.items() if k.lower() not in _SENSITIVE}
            logger.warning(
                "payment_gateway_response_error: status=%d safe_payload=%s",
                response.status_code,
                safe_payload,
            )
            raise ProviderError(f"Payment gateway rejected request ({response.status_code})")
        return payload


    @staticmethod
    def _data(payload: dict[str, Any]) -> dict[str, Any]:
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ProviderContractError("Payment gateway response has no object data field")
        return data

    @staticmethod
    def _amount(value: Any) -> Decimal:
        try:
            return Decimal(str(value))
        except Exception as exc:
            raise ProviderContractError("Payment gateway returned an invalid amount") from exc

    def create_payment(self, *, wallet_number: str, amount: Decimal, method: str, client: str, details: str, webhook_url: str) -> PaymentCreateResult:
        numeric_amount: int | float = int(amount) if amount == int(amount) else float(amount)
        body: dict[str, Any] = {
            "number": wallet_number,
            "amount": numeric_amount,
            "method": method,
            "client": client,
            "details": details,
        }
        if webhook_url:
            body["webhook_url"] = webhook_url
        payload = self._request("POST", "/api/payment/create", json=body)
        data = self._data(payload)
        transaction_id = str(data.get("id") or "")
        reference = str(data.get("reference") or "")
        if not transaction_id or not reference:
            raise ProviderContractError("Payment create response is missing id/reference")
        return PaymentCreateResult(
            transaction_id=transaction_id,
            reference=reference,
            status=str(data.get("status") or "pending").lower(),
            amount=self._amount(data.get("amount")),
            message=str(payload.get("message") or "Payment request created"),
            raw=payload,
        )

    def confirm_payment(self, *, reference: str) -> PaymentStatusResult:
        payload = self._request("POST", "/api/payment/confirm", json={"ref_code": reference})
        return self._status_from_payload(payload)

    def get_payment_status(self, *, transaction_id: str) -> PaymentStatusResult:
        # Production endpoint confirmed from https://gate.sha7nawy.com/api-documentation
        # Canonical "مسار الطلب" (Request Path) field shows GET /api/payment/{transaction_id}.
        # The Postman collection (base_url=localhost:8000) documented /api/payment/info/{id}
        # which does not exist on the production host gate.sha7nawy.com.
        payload = self._request("GET", f"/api/payment/{transaction_id}", secret=True)
        return self._status_from_payload(payload, transaction_id=transaction_id)

    def _status_from_payload(self, payload: dict[str, Any], transaction_id: str | None = None) -> PaymentStatusResult:
        data = self._data(payload)
        tx_id = str(data.get("id") or transaction_id or "")
        if not tx_id:
            raise ProviderContractError("Payment status response is missing transaction id")
        return PaymentStatusResult(
            transaction_id=tx_id,
            reference=str(data.get("reference")) if data.get("reference") is not None else None,
            status=str(data.get("status") or "unknown").lower(),
            amount=self._amount(data.get("amount")),
            raw=payload,
        )

