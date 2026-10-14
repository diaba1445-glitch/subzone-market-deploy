"""app/providers/cryptobot.py

CryptoBot (Crypto Pay API) payment gateway integration.
Supports:
  - Invoice creation with USDT amounts, expiration TTL, and custom payloads
  - Invoice status queries via getInvoices
  - HMAC-SHA256 webhook signature verification against raw request bytes
  - Testnet and mainnet base URL routing
  - Structured error handling and safe credential-free logging
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import hmac
import logging
from typing import Any

import httpx

from ..config import Settings
from .base import (
    ProviderContractError,
    ProviderError,
    ProviderNotConfigured,
)

logger = logging.getLogger(__name__)

MAINNET_BASE_URL = "https://pay.crypt.bot/api/"
TESTNET_BASE_URL = "https://testnet-pay.crypt.bot/api/"


@dataclass(frozen=True)
class CryptoInvoiceResult:
    """Standardized representation of a CryptoBot invoice."""
    invoice_id: int
    status: str
    asset: str
    amount: Decimal
    pay_url: str
    hash: str = ""
    bot_invoice_url: str = ""
    mini_app_invoice_url: str = ""
    web_app_invoice_url: str = ""
    description: str = ""
    payload: str = ""
    expiration_date: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class CryptoBotProvider:
    """Official Crypto Pay API client adapter."""

    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.settings = settings
        self.client = client or httpx.Client(timeout=settings.cryptobot_timeout_seconds)

    @property
    def base_url(self) -> str:
        net = (self.settings.cryptobot_network or "mainnet").strip().lower()
        return TESTNET_BASE_URL if net == "testnet" else MAINNET_BASE_URL

    def _ensure_configured(self) -> None:
        if not self.settings.cryptobot_is_configured():
            raise ProviderNotConfigured("CryptoBot API token is not configured")

    def _headers(self) -> dict[str, str]:
        self._ensure_configured()
        return {
            "Crypto-Pay-API-Token": self.settings.cryptobot_api_token,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _request(self, method: str, endpoint: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self.base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        headers = self._headers()
        if "headers" in kwargs:
            headers.update(kwargs.pop("headers"))

        token_len = len(self.settings.cryptobot_api_token)
        token_suffix = self.settings.cryptobot_api_token[-4:] if token_len >= 4 else "...."
        logger.info(
            "cryptobot_api_request: method=%s endpoint=%s network=%s token_suffix=...%s",
            method,
            endpoint,
            self.settings.cryptobot_network,
            token_suffix,
        )

        try:
            response = self.client.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise ProviderError(f"CryptoBot request failed: {exc.__class__.__name__}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            logger.warning(
                "cryptobot_non_json_response: status=%d content_type=%r",
                response.status_code,
                response.headers.get("content-type", "(none)"),
            )
            raise ProviderContractError("CryptoBot returned non-JSON data") from exc

        if not isinstance(payload, dict):
            raise ProviderContractError("CryptoBot returned an unexpected response structure")

        if response.status_code >= 400 or payload.get("ok") is False:
            err = payload.get("error") or {}
            err_code = err.get("code") if isinstance(err, dict) else None
            err_name = err.get("name") if isinstance(err, dict) else str(err)

            safe_payload = {
                "ok": payload.get("ok"),
                "error_code": err_code,
                "error_name": err_name,
            }
            logger.warning(
                "cryptobot_response_error: status=%d error_name=%s error_code=%s",
                response.status_code,
                err_name,
                err_code,
            )
            raise ProviderError(
                f"CryptoBot rejected request ({response.status_code}): {err_name or 'Unknown error'}",
                status_code=response.status_code,
                code=str(err_code) if err_code is not None else None,
                supplier_message=err_name,
                raw=safe_payload,
            )

        return payload

    def get_me(self) -> dict[str, Any]:
        """Verify token and retrieve bot application metadata."""
        data = self._request("GET", "getMe")
        return data.get("result") or {}

    def create_invoice(
        self,
        *,
        amount: Decimal,
        asset: str = "USDT",
        description: str = "",
        payload: str = "",
        expires_in: int | None = None,
    ) -> CryptoInvoiceResult:
        """Create a new payment invoice on Crypto Pay."""
        if amount <= Decimal("0") or not amount.is_finite():
            raise ValueError(f"Invoice amount must be positive and finite (got {amount})")

        amount_str = f"{amount:.2f}"
        ttl = expires_in if expires_in is not None else self.settings.cryptobot_invoice_expire_seconds

        body: dict[str, Any] = {
            "asset": asset.upper(),
            "amount": amount_str,
            "description": description[:1024] if description else "Subzone Market payment",
            "payload": payload[:4096] if payload else "",
            "expires_in": ttl,
        }

        resp = self._request("POST", "createInvoice", json=body)
        res = resp.get("result")
        if not isinstance(res, dict):
            raise ProviderContractError("CryptoBot createInvoice response missing result object")

        return self._parse_invoice_result(res)

    def get_invoices(
        self,
        *,
        invoice_ids: list[int] | None = None,
        status: str | None = None,
        count: int = 100,
    ) -> list[CryptoInvoiceResult]:
        """Query existing invoices by ID or status."""
        params: dict[str, Any] = {"count": count}
        if invoice_ids:
            params["invoice_ids"] = ",".join(str(i) for i in invoice_ids)
        if status:
            params["status"] = status

        resp = self._request("GET", "getInvoices", params=params)
        res = resp.get("result") or {}
        items = res.get("items") or []
        return [self._parse_invoice_result(item) for item in items if isinstance(item, dict)]

    def get_invoice(self, invoice_id: int) -> CryptoInvoiceResult | None:
        """Fetch a single invoice by its ID."""
        invoices = self.get_invoices(invoice_ids=[invoice_id], count=1)
        return invoices[0] if invoices else None

    def verify_webhook_signature(self, raw_body: bytes, signature_header: str | None) -> bool:
        """Verify the HMAC-SHA256 signature from Crypto Pay API.

        Crypto Pay algorithm:
          1. secret = sha256(bot_token)
          2. check_signature = hmac_sha256(raw_request_body, secret)
          3. compare(check_signature, signature_header)
        """
        token = self.settings.cryptobot_api_token
        if not token or not signature_header or not raw_body:
            return False

        secret = hashlib.sha256(token.encode("utf-8")).digest()
        computed = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(computed.lower(), signature_header.strip().lower())

    @staticmethod
    def _parse_invoice_result(data: dict[str, Any]) -> CryptoInvoiceResult:
        try:
            amt = Decimal(str(data.get("amount") or "0.00"))
        except Exception:
            amt = Decimal("0.00")

        return CryptoInvoiceResult(
            invoice_id=int(data["invoice_id"]),
            status=str(data.get("status") or ""),
            hash=str(data.get("hash") or ""),
            asset=str(data.get("asset") or "USDT"),
            amount=amt,
            pay_url=str(data.get("pay_url") or data.get("bot_invoice_url") or ""),
            bot_invoice_url=str(data.get("bot_invoice_url") or data.get("pay_url") or ""),
            mini_app_invoice_url=str(data.get("mini_app_invoice_url") or ""),
            web_app_invoice_url=str(data.get("web_app_invoice_url") or ""),
            description=str(data.get("description") or ""),
            payload=str(data.get("payload") or ""),
            expiration_date=data.get("expiration_date"),
            raw=data,
        )
