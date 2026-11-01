"""app/services/deposit_service.py

Domain service for Wallet Deposits via Payment Gateway (Sha7nawy).
Handles:
  - Deposit request creation and input validation
  - Provider abstraction interaction (create_payment, get_payment_status)
  - Strict idempotency checking via client_idempotency_key
  - Isolated deposit retrieval, listing, and cancellation
  - Canonical deposit completion and wallet ledger crediting
  - Resilient status refresh against missing/delayed webhooks
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal
import logging
import math
import re
import secrets
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..logging_config import log_event
from ..models import PaymentEvent, User, UserWallet, WalletDeposit, WalletTransaction, utc_now
from ..pricing import money
from ..providers.base import PaymentProvider, ProviderError, ProviderRateLimitError
from .notifications import NotificationService
from .payment_methods_settings_service import PaymentMethodsSettingsService
from .wallet_service import WalletService, quantize_money
from ..i18n import resolve_lang, t_deposit_confirmed, t_deposit_failed_notice

logger = logging.getLogger(__name__)

MIN_DEPOSIT_EGP = Decimal("5.00")
MAX_DEPOSIT_EGP = Decimal("10000.00")
ALLOWED_WALLET_METHODS = frozenset({"vf_cash", "or_cash", "et_cash", "cryptobot"})
DEPOSIT_COOLDOWN_SECONDS = 120


class DepositError(Exception):
    """Base exception for deposit operations."""
    pass


class DepositCooldownError(DepositError):
    """Raised when customer attempts to create a new deposit while 2-minute cooldown is active."""

    def __init__(self, message: str, retry_after_seconds: int) -> None:
        super().__init__(message)
        self.message = message
        self.retry_after_seconds = max(1, retry_after_seconds)


class DepositNotFoundError(DepositError):
    """Raised when deposit is not found or customer isolation fails."""
    pass


class InvalidDepositAmountError(DepositError):
    """Raised when deposit amount is invalid or outside limits."""
    pass


class InvalidDepositMethodError(DepositError):
    """Raised when wallet method is invalid."""
    pass


class InvalidDepositPhoneError(DepositError):
    """Raised when wallet phone number is invalid."""
    pass


class DepositStateError(DepositError):
    """Raised when deposit is not in the required state for an operation."""
    pass


class DepositConcurrentError(DepositError):
    """Raised when a customer already has an active PENDING deposit."""
    pass


class DepositDailyCapExceededError(DepositError):
    """Raised when the rolling 24h deposit cap would be exceeded."""
    pass


class DepositIdempotencyConflictError(DepositError):
    """Raised when client idempotency key is reused with conflicting parameters."""
    pass


class DepositService:
    def __init__(
        self,
        db: Session,
        settings: Settings | None = None,
        notifications: NotificationService | None = None,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.notifications = notifications

    def create_deposit_request(
        self,
        customer_id: int,
        amount: Decimal | str | int | float,
        wallet_method: str,
        wallet_number: str,
        client_idempotency_key: str,
        provider: PaymentProvider,
    ) -> tuple[WalletDeposit, str]:
        """Validate, initiate gateway payment, and persist a pending WalletDeposit."""
        # 1. Amount validation & quantization
        try:
            q_amount = quantize_money(amount)
        except Exception as exc:
            raise InvalidDepositAmountError(f"Invalid monetary amount '{amount}': {exc}") from exc

        min_amt = Decimal(str(self.settings.payment_gateway_min_amount)) if self.settings else MIN_DEPOSIT_EGP
        max_amt = Decimal(str(self.settings.payment_gateway_max_amount)) if self.settings else MAX_DEPOSIT_EGP
        min_amt = max(min_amt, MIN_DEPOSIT_EGP)

        if q_amount < min_amt:
            raise InvalidDepositAmountError(f"Deposit amount must be at least {min_amt:.2f} EGP")
        if q_amount > max_amt:
            raise InvalidDepositAmountError(f"Deposit amount cannot exceed {max_amt:.2f} EGP")

        # 2. Wallet method validation
        norm_method = (wallet_method or "").strip().lower()
        if norm_method not in ALLOWED_WALLET_METHODS:
            raise InvalidDepositMethodError(
                f"Invalid wallet method '{wallet_method}'. Must be one of: {', '.join(sorted(ALLOWED_WALLET_METHODS))}"
            )
        if not PaymentMethodsSettingsService(self.db).is_enabled(norm_method, self.settings):
            provider_name = "CryptoBot" if norm_method == "cryptobot" else "Sha7nawy"
            raise InvalidDepositMethodError(f"{provider_name} deposits are currently disabled.")

        # 3. Egyptian mobile phone validation (only for mobile wallet methods)
        clean_phone = str(wallet_number or "").strip()
        last4: str | None = None
        if norm_method == "cryptobot":
            clean_phone = ""
            last4 = None
        else:
            if not re.match(r"^01[0125][0-9]{8}$", clean_phone):
                raise InvalidDepositPhoneError(
                    "Invalid Egyptian wallet number. Must be an 11-digit mobile number starting with 010, 011, 012, or 015."
                )
            last4 = clean_phone[-4:]

        # 4. Customer and Wallet resolution
        customer = self.db.get(User, customer_id)
        if customer is None:
            raise DepositNotFoundError(f"Customer {customer_id} does not exist")

        wallet_svc = WalletService(self.db)
        wallet_svc.get_or_create_wallet(customer_id, "EGP")
        wallet = wallet_svc.get_customer_wallet_for_update(customer_id, "EGP")
        if wallet.status != "ACTIVE":
            raise DepositStateError(f"Wallet is '{wallet.status}'. Deposits are prohibited.")

        # 5. Idempotency pre-check
        clean_key = str(client_idempotency_key or "").strip()
        if not clean_key:
            raise DepositError("Client idempotency key is required")

        existing = self.db.scalar(
            select(WalletDeposit).where(
                WalletDeposit.customer_id == customer_id,
                WalletDeposit.client_idempotency_key == clean_key,
            )
        )
        if existing is not None:
            matches_last4 = (existing.wallet_number_last4 == last4) or (norm_method == "cryptobot" and existing.wallet_number_last4 is None)
            if (
                money(existing.amount) == money(q_amount)
                and existing.wallet_method == norm_method
                and matches_last4
                and existing.customer_id == customer_id
            ):
                pay_url = None
                if existing.wallet_method == "cryptobot" and existing.raw_response:
                    pay_url = existing.raw_response.get("bot_invoice_url") or existing.raw_response.get("pay_url")
                return existing, pay_url or "Existing deposit request returned"
            raise DepositIdempotencyConflictError(
                f"Idempotency key '{clean_key}' already used with conflicting deposit parameters."
            )

        # 5b. Authoritative 2-minute deposit cooldown
        # After any deposit creation, the customer must wait DEPOSIT_COOLDOWN_SECONDS before creating another.
        # This is strictly enforced under the wallet row lock to prevent race conditions.
        # Note: Idempotency retries with the SAME key are handled above in step 5, so safe retries are NOT blocked.
        latest_deposit = self.db.scalar(
            select(WalletDeposit)
            .where(
                WalletDeposit.customer_id == customer_id,
                WalletDeposit.client_idempotency_key != clean_key,
            )
            .order_by(WalletDeposit.created_at.desc())
            .limit(1)
        )
        if latest_deposit and latest_deposit.created_at:
            dep_created = latest_deposit.created_at
            if dep_created.tzinfo is None:
                dep_created = dep_created.replace(tzinfo=UTC)
            elapsed = (datetime.now(UTC) - dep_created).total_seconds()
            if elapsed < DEPOSIT_COOLDOWN_SECONDS:
                remaining_seconds = max(1, int(math.ceil(DEPOSIT_COOLDOWN_SECONDS - elapsed)))
                raise DepositCooldownError(
                    f"Please wait {remaining_seconds} seconds before creating another deposit request.",
                    retry_after_seconds=remaining_seconds,
                )

        # 5c. Concurrent PENDING deposit guard (GAP-05)
        # A customer may not open a second PENDING deposit while one is already in flight
        # (different idempotency key). This prevents duplicate gateway debits when the
        # webhook races or the customer retaps rapidly.
        active_pending = self.db.scalar(
            select(WalletDeposit).where(
                WalletDeposit.customer_id == customer_id,
                WalletDeposit.status == "PENDING",
                WalletDeposit.client_idempotency_key != clean_key,
            ).limit(1)
        )
        if active_pending is not None:
            raise DepositConcurrentError(
                "You already have a pending deposit in progress. "
                "Please wait for it to complete or cancel it before creating a new one."
            )

        # 5d. Rolling 24h deposit cap (GAP-15)
        # Sum of PENDING + COMPLETED deposits in the last 24 hours must not exceed the cap.
        from datetime import timedelta
        _24h_ago = datetime.now(UTC) - timedelta(hours=24)
        daily_cap = Decimal(str(getattr(self.settings, "deposit_daily_cap_egp", "10000.00")))
        recent_total = self.db.scalar(
            select(func.coalesce(func.sum(WalletDeposit.amount), Decimal("0.00"))).where(
                WalletDeposit.customer_id == customer_id,
                WalletDeposit.status.in_(["PENDING", "COMPLETED"]),
                WalletDeposit.created_at >= _24h_ago,
            )
        ) or Decimal("0.00")
        if recent_total + q_amount > daily_cap:
            remaining = max(daily_cap - recent_total, Decimal("0.00"))
            raise InvalidDepositAmountError(
                f"Rolling 24-hour deposit limit of {daily_cap:.2f} EGP reached. "
                f"You may deposit up to {remaining:.2f} EGP more today."
            )

        # 6. Call Payment Provider
        internal_deposit_id = f"DEP-{secrets.token_hex(6).upper()}"

        if norm_method == "cryptobot":
            from .pricing_settings_service import PricingSettingsService
            pricing_svc = PricingSettingsService(self.db)
            effective_fx = pricing_svc.get_effective_fx_rate(self.settings)
            if effective_fx is None:
                raise DepositError("Crypto payments are currently unavailable (no active exchange rate).")

            crypto_amount = (q_amount / effective_fx).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
            row = pricing_svc.get_current()
            mode = (row.rate_mode if row else "MANUAL").upper()
            rate_source = f"{mode}_PINNED"

            try:
                from ..providers.cryptobot import CryptoBotProvider
                cb_client = provider if hasattr(provider, "create_invoice") else CryptoBotProvider(self.settings)

                invoice = None
                if hasattr(cb_client, "get_invoices"):
                    try:
                        active_invs = cb_client.get_invoices(status="active", count=50)
                        exp_payload = f"deposit:{internal_deposit_id}"
                        for inv in active_invs:
                            if inv.payload == exp_payload and inv.asset == "USDT" and inv.amount == crypto_amount:
                                invoice = inv
                                break
                    except Exception as query_exc:
                        logger.warning("Could not query active invoices for deposit %s: %s", internal_deposit_id, query_exc)

                if invoice is None:
                    invoice = cb_client.create_invoice(
                        amount=crypto_amount,
                        asset="USDT",
                        description=f"Subzone wallet deposit {internal_deposit_id}",
                        payload=f"deposit:{internal_deposit_id}",
                    )
            except Exception as exc:
                logger.warning(
                    "Failed to create CryptoBot deposit %s (customer %d): %s",
                    internal_deposit_id,
                    customer_id,
                    exc,
                    exc_info=True,
                )
                raise DepositError(f"CryptoBot invoice creation failed: {exc}") from exc

            deposit = WalletDeposit(
                internal_deposit_id=internal_deposit_id,
                customer_id=customer_id,
                wallet_id=wallet.id,
                amount=q_amount,
                currency="EGP",
                status="PENDING",
                wallet_method="cryptobot",
                wallet_number_last4=None,
                deposit_amount_crypto=crypto_amount,
                crypto_asset="USDT",
                exchange_rate_snapshot=effective_fx,
                rate_source=rate_source,
                gateway_transaction_id=str(invoice.invoice_id),
                gateway_reference=str(invoice.invoice_id),
                provider_status=invoice.status,
                raw_response=invoice.raw,
                client_idempotency_key=clean_key,
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            self.db.add(deposit)
            self.db.flush()
            try:
                self.db.commit()
            except IntegrityError:
                self.db.rollback()
                existing = self.db.scalar(
                    select(WalletDeposit).where(
                        WalletDeposit.customer_id == customer_id,
                        WalletDeposit.client_idempotency_key == clean_key,
                    )
                )
                if existing is not None:
                    return existing, "Existing deposit request returned"
                raise

            log_event(
                logger,
                "WALLET_DEPOSIT_INITIATED",
                deposit_id=deposit.internal_deposit_id,
                customer_id=customer_id,
                amount=str(q_amount),
                wallet_method="cryptobot",
                crypto_amount=str(crypto_amount),
            )
            return deposit, invoice.bot_invoice_url or invoice.pay_url

        webhook_url = (
            f"{self.settings.public_webhook_base_url.rstrip('/')}/webhooks/payment"
            if self.settings.public_webhook_base_url
            else ""
        )

        try:
            result = provider.create_payment(
                order_id=internal_deposit_id,
                wallet_number=clean_phone,
                amount=q_amount,
                method=norm_method,
                customer_name=str(customer.telegram_user_id),
                description=f"Subzone wallet deposit {internal_deposit_id}",
                webhook_url=webhook_url,
            )
            if money(result.amount) != money(q_amount):
                raise ProviderError("Payment gateway returned an amount different from the deposit request")
        except ProviderRateLimitError as exc:
            logger.warning(
                "Payment gateway rate limit for deposit %s (customer %d): %s",
                internal_deposit_id,
                customer_id,
                exc,
            )
            raise DepositCooldownError(
                message=str(exc) or "You cannot repeat the operation except after two minutes.",
                retry_after_seconds=exc.retry_after_seconds,
            ) from exc
        except Exception as exc:
            logger.warning(
                "Failed to create payment gateway request for deposit %s (customer %d): %s",
                internal_deposit_id,
                customer_id,
                exc,
                exc_info=True,
            )
            raise

        # 7. Persist WalletDeposit
        deposit = WalletDeposit(
            internal_deposit_id=internal_deposit_id,
            customer_id=customer_id,
            wallet_id=wallet.id,
            amount=q_amount,
            currency="EGP",
            status="PENDING" if result.status != "completed" else "COMPLETED",
            wallet_method=norm_method,
            wallet_number_last4=clean_phone[-4:],
            gateway_transaction_id=result.transaction_id or None,
            gateway_reference=result.reference,
            provider_status=result.status,
            raw_response=result.raw,
            client_idempotency_key=clean_key,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        self.db.add(deposit)
        self.db.flush()

        # If gateway returned immediately completed (rare/test mock scenario)
        if result.status == "completed":
            self.complete_deposit(deposit, claimed_amount=result.amount)

        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            existing = self.db.scalar(
                select(WalletDeposit).where(
                    WalletDeposit.customer_id == customer_id,
                    WalletDeposit.client_idempotency_key == clean_key,
                )
            )
            if existing is not None:
                return existing, "Existing deposit request returned"
            raise
        log_event(
            logger,
            "WALLET_DEPOSIT_CREATED",
            deposit_id=internal_deposit_id,
            customer_id=customer_id,
            amount=str(q_amount),
            wallet_method=norm_method,
            gateway_tx_id=result.transaction_id,
        )
        return deposit, result.message

    def get_deposit(self, deposit_id: int, customer_id: int) -> WalletDeposit:
        """Isolated retrieval of deposit for authenticated customer."""
        deposit = self.db.scalar(
            select(WalletDeposit).where(
                WalletDeposit.id == deposit_id,
                WalletDeposit.customer_id == customer_id,
            )
        )
        if deposit is None:
            raise DepositNotFoundError(f"Deposit with id {deposit_id} not found")
        return deposit

    def list_deposits(
        self,
        customer_id: int,
        page: int = 1,
        page_size: int = 20,
        status_filter: str | None = None,
    ) -> tuple[list[WalletDeposit], int]:
        """Paginated listing of customer's deposits with customer isolation."""
        q = select(WalletDeposit).where(WalletDeposit.customer_id == customer_id)
        if status_filter:
            norm_status = status_filter.strip().upper()
            # BUG-09: Validate against the allowed set — reject invalid values instead
            # of silently returning an empty list.
            _VALID_DEPOSIT_STATUSES = {"PENDING", "COMPLETED", "FAILED", "CANCELLED"}
            if norm_status not in _VALID_DEPOSIT_STATUSES:
                from fastapi import HTTPException, status as http_status
                raise HTTPException(
                    status_code=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid status filter '{status_filter}'. Allowed values: {sorted(_VALID_DEPOSIT_STATUSES)}",
                )
            q = q.where(WalletDeposit.status == norm_status)

        total = self.db.scalar(select(func.count()).select_from(q.subquery())) or 0
        offset = (page - 1) * page_size
        deposits = list(
            self.db.scalars(
                q.order_by(WalletDeposit.created_at.desc())
                .offset(offset)
                .limit(page_size)
            )
        )
        return deposits, total

    def cancel_deposit(self, deposit_id: int, customer_id: int) -> WalletDeposit:
        """Cancel a pending deposit if not yet confirmed by gateway."""
        deposit = self.db.scalar(
            select(WalletDeposit)
            .where(
                WalletDeposit.id == deposit_id,
                WalletDeposit.customer_id == customer_id,
            )
            .with_for_update()
        )
        if deposit is None:
            raise DepositNotFoundError(f"Deposit with id {deposit_id} not found")

        if deposit.status == "COMPLETED":
            raise DepositStateError("Payment has already been confirmed and cannot be cancelled.")
        if deposit.status == "CANCELLED":
            return deposit
        if deposit.status != "PENDING":
            raise DepositStateError(f"Deposit in status '{deposit.status}' cannot be cancelled.")

        deposit.status = "CANCELLED"
        deposit.failure_reason = "Cancelled by customer"
        deposit.updated_at = utc_now()
        self.db.commit()
        log_event(
            logger,
            "WALLET_DEPOSIT_CANCELLED",
            deposit_id=deposit.internal_deposit_id,
            customer_id=customer_id,
        )
        return deposit

    def refresh_deposit_status(
        self,
        deposit_id: int,
        customer_id: int,
        provider: PaymentProvider,
    ) -> tuple[WalletDeposit, str]:
        """Query gateway to reconcile status against missing/delayed webhooks."""
        deposit = self.db.scalar(
            select(WalletDeposit)
            .where(
                WalletDeposit.id == deposit_id,
                WalletDeposit.customer_id == customer_id,
            )
            .with_for_update()
        )
        if deposit is None:
            raise DepositNotFoundError(f"Deposit with id {deposit_id} not found")

        if deposit.status == "COMPLETED":
            return deposit, "Deposit is already completed"
        if deposit.status in {"CANCELLED", "FAILED"}:
            return deposit, f"Deposit is {deposit.status}"
        if not deposit.gateway_reference:
            return deposit, "No gateway reference associated with this deposit"

        try:
            # V2: status endpoint uses reference, not transaction ID.
            if deposit.gateway_reference:
                status_result = provider.get_payment_status(reference=deposit.gateway_reference)
            else:
                # V1_LEGACY_FALLBACK: deposits created before V2 migration may lack gateway_reference.
                # Log safely and skip polling; these will be resolved via webhook.
                # TODO: remove after migration window.
                logger.info(
                    "deposit_poll_legacy_v1_no_reference: deposit_id=%s — skipping V2 status poll",
                    deposit.internal_deposit_id,
                )
                return deposit, "Legacy deposit without reference — cannot poll V2 status"
        except Exception as exc:
            logger.warning(
                "Gateway status check failed for deposit %s: %s",
                deposit.internal_deposit_id,
                exc,
            )
            return deposit, "Unable to query payment gateway at this time"

        deposit.provider_status = status_result.status
        deposit.raw_response = status_result.raw

        if status_result.status == "completed":
            if money(status_result.amount) != money(deposit.amount):
                raise DepositError("Gateway amount does not match deposit amount")
            self.complete_deposit(deposit, claimed_amount=status_result.amount)
            self.db.commit()
            return deposit, "Deposit confirmed and credited to your wallet"
        elif status_result.status in {"failed", "rejected", "cancelled"}:
            deposit.status = "FAILED"
            deposit.failure_reason = f"Payment was {status_result.status} by gateway"
            deposit.updated_at = utc_now()
            self.db.commit()
            # Notify customer that the deposit could not be processed.
            # notify_deposit() is idempotent: polling retries won't duplicate the message.
            if self.notifications and deposit.customer:
                telegram_uid = deposit.customer.telegram_user_id
                if telegram_uid:
                    user_lang = resolve_lang(deposit.customer.language_code)
                    msg = t_deposit_failed_notice(user_lang, float(deposit.amount))
                    try:
                        self.notifications.notify_deposit(
                            telegram_user_id=telegram_uid,
                            idempotency_key=f"deposit:{deposit.internal_deposit_id}:FAILED",
                            notification_type="DEPOSIT_FAILED",
                            text=msg,
                        )
                    except Exception as exc:
                        logger.warning(
                            "Failed to record/send deposit failure notification for deposit %s: %s",
                            deposit.internal_deposit_id,
                            exc,
                        )
            return deposit, f"Payment was {status_result.status} by gateway"

        deposit.updated_at = utc_now()
        self.db.commit()
        return deposit, "Payment is still pending authorization on your phone"

    def complete_deposit(
        self,
        deposit: WalletDeposit,
        claimed_amount: Decimal | None = None,
        event: PaymentEvent | None = None,
    ) -> WalletTransaction:
        """Canonical completion: credits wallet ledger and updates deposit state."""
        if deposit.status == "COMPLETED":
            # Idempotent return of existing transaction if already completed
            if deposit.wallet_tx_id:
                tx = self.db.get(WalletTransaction, deposit.wallet_tx_id)
                if tx:
                    return tx

        if claimed_amount is not None and money(claimed_amount) != money(deposit.amount):
            raise DepositError(
                f"Claimed amount {claimed_amount} does not match deposit amount {deposit.amount}"
            )

        wallet_svc = WalletService(self.db)
        tx = wallet_svc.credit(
            wallet_id=deposit.wallet_id,
            amount=deposit.amount,
            type="WALLET_DEPOSIT",
            reference_type="WALLET_DEPOSIT",
            reference_id=deposit.internal_deposit_id,
            idempotency_key=deposit.client_idempotency_key,
            description=f"Deposit via {deposit.wallet_method}",
            metadata={
                "gateway_tx_id": deposit.gateway_transaction_id,
                "gateway_reference": deposit.gateway_reference,
            },
        )

        deposit.status = "COMPLETED"
        deposit.completed_at = utc_now()
        deposit.updated_at = utc_now()
        deposit.wallet_tx_id = tx.id

        # Send Telegram push notification with idempotency via NotificationDelivery.
        # Using notify_deposit() ensures that webhook retries, polling races, and
        # application restarts never deliver a duplicate "Deposit Confirmed" message.
        if self.notifications and deposit.customer:
            telegram_uid = deposit.customer.telegram_user_id
            if telegram_uid:
                user_lang = resolve_lang(deposit.customer.language_code)
                msg = t_deposit_confirmed(
                    user_lang,
                    float(deposit.amount),
                    balance_after=float(tx.balance_after),
                )
                try:
                    self.notifications.notify_deposit(
                        telegram_user_id=telegram_uid,
                        idempotency_key=f"deposit:{deposit.internal_deposit_id}:COMPLETED",
                        notification_type="DEPOSIT_COMPLETED",
                        text=msg,
                    )
                except Exception as exc:
                    logger.warning(
                        "Failed to record/send deposit confirmation notification for deposit %s: %s",
                        deposit.internal_deposit_id,
                        exc,
                    )

        log_event(
            logger,
            "WALLET_DEPOSIT_CONFIRMED",
            deposit_id=deposit.internal_deposit_id,
            customer_id=deposit.customer_id,
            amount=str(deposit.amount),
            wallet_tx_id=tx.id,
            new_balance=str(tx.balance_after),
        )
        return tx

    def get_deposit_cooldown_remaining_seconds(self, customer_id: int) -> int:
        """Calculate authoritative remaining cooldown seconds for a customer's deposits.

        Returns 0 if no cooldown is active, otherwise the integer seconds remaining (1..120).
        """
        latest = self.db.scalar(
            select(WalletDeposit)
            .where(WalletDeposit.customer_id == customer_id)
            .order_by(WalletDeposit.created_at.desc())
            .limit(1)
        )
        if not latest or not latest.created_at:
            return 0
        dep_created = latest.created_at
        if dep_created.tzinfo is None:
            dep_created = dep_created.replace(tzinfo=UTC)
        elapsed = (datetime.now(UTC) - dep_created).total_seconds()
        if elapsed < DEPOSIT_COOLDOWN_SECONDS:
            return max(1, int(math.ceil(DEPOSIT_COOLDOWN_SECONDS - elapsed)))
        return 0

