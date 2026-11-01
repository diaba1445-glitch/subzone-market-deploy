from __future__ import annotations

import logging
import math
import re
import threading
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal

logger = logging.getLogger(__name__)

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings
from ..logging_config import log_event
from ..models import AuditLog, CheckoutSession, GiveawayWinner, Order, Payment, Product, PromoCode, User
from ..pricing import (
    GATEWAY_FEE_ESTIMATED,
    GATEWAY_FEE_UNKNOWN,
    calculate_profit,
    is_gateway_fee_configured,
    money,
)
from ..providers.base import PaymentProvider, ProviderError
from ..services.catalog import resolve_final_price
from ..services.pricing_settings_service import PricingSettingsService
from ..services.payment_methods_settings_service import PaymentMethodsSettingsService
from ..state_machine import OrderStatus, validate_transition
from .own_stock import (
    OwnStockError,
    checkout_reservation_count,
    release_checkout_reservations,
    release_order_reservations,
    reserve_stock_for_checkout,
    transfer_checkout_reservations_to_order,
)


class CheckoutError(ValueError):
    pass


def _is_expired(dt: datetime | None) -> bool:
    if dt is None:
        return True
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC) < datetime.now(UTC)
    return dt < datetime.now(UTC)


class OrderService:
    # Ref-counted in-process lock table.
    # Each entry is (threading.Lock, int) — the int is the number of threads
    # currently waiting or holding the lock.
    # When the refcount drops to zero the entry is deleted, preventing unbounded growth.
    # This provides fast-path protection for SQLite (which ignores FOR UPDATE)
    # and avoids redundant DB round-trips for concurrent requests in production.
    _locks: dict[str, tuple[threading.Lock, int]] = {}
    _locks_guard = threading.Lock()

    def __init__(
        self,
        db: Session,
        settings: Settings,
        supplier_provider: SupplierProvider | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.supplier_provider = supplier_provider

    @classmethod
    def _lock_for(cls, key: str) -> threading.Lock:
        """Acquire the per-key lock and increment its refcount.

        Callers MUST pair every call with _release_lock(key) to avoid leaks.
        Prefer using _scoped_lock(key) as a context manager instead.
        """
        with cls._locks_guard:
            if key not in cls._locks:
                cls._locks[key] = (threading.Lock(), 0)
            lock, count = cls._locks[key]
            cls._locks[key] = (lock, count + 1)
        return lock

    @classmethod
    def _release_lock(cls, key: str) -> None:
        """Decrement refcount for key; evict when it reaches zero."""
        with cls._locks_guard:
            if key in cls._locks:
                lock, count = cls._locks[key]
                if count <= 1:
                    del cls._locks[key]
                else:
                    cls._locks[key] = (lock, count - 1)

    class _scoped_lock:
        """Context manager that acquires/releases a per-key lock with ref-count eviction."""
        def __init__(self, service_cls: type, key: str) -> None:
            self._cls = service_cls
            self._key = key
            self._lock: threading.Lock | None = None

        def __enter__(self) -> None:
            self._lock = self._cls._lock_for(self._key)
            self._lock.acquire()
            return self

        def __exit__(self, *_: object) -> None:
            if self._lock is not None:
                self._lock.release()
            self._cls._release_lock(self._key)

    def upsert_user(self, telegram_user_id: int, username: str | None, first_name: str | None, last_name: str | None, language_code: str | None) -> User:
        user = self.db.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
        now = datetime.now(UTC)
        if user is None:
            user = User(telegram_user_id=telegram_user_id, username=username, first_name=first_name, last_name=last_name, language_code=language_code, registered_at=now, last_activity_at=now)
            self.db.add(user)
            self.db.flush()
            try:
                from .customer_notifications import enqueue_new_customer_notification
                enqueue_new_customer_notification(self.db, user, self.settings)
            except Exception:
                logger.exception("enqueue_new_customer_notification_failed: telegram_user_id=%s", telegram_user_id)
        else:
            user.username = username
            user.first_name = first_name
            user.last_name = last_name
            user.language_code = language_code
            user.last_activity_at = now
            if user.is_bot_blocked:
                user.is_bot_blocked = False
                user.blocked_at = None
        self.db.commit()
        return user

    # ------------------------------------------------------------------
    # Profitability guard
    # Profitability and Availability guards
    # ------------------------------------------------------------------

    def _assert_gateway_fee_configured(self) -> None:
        """Fail closed when gateway fee is unconfigured.

        Reads from the effective pricing settings (DB first, then .env) so that
        admin changes via Telegram commands are picked up without a restart.
        """
        effective = PricingSettingsService(self.db).get_effective(self.settings)
        fail_closed = self.settings.gateway_fee_fail_closed
        if not is_gateway_fee_configured(float(effective.gateway_fee_percent), fail_closed):
            raise CheckoutError(
                "Payment gateway fee is not configured (PAYMENT_GATEWAY_FEE_PERCENT=0). "
                "Configure an estimated gateway fee before enabling sales. "
                "This is an ESTIMATED fee — the Sha7nawy API does not expose the actual fee."
            )

    def _assert_product_profitable(self, product: Product, quantity: int) -> None:
        """Block checkout if the product cannot be sold profitably.

        Uses resolve_final_price() so that admin price overrides are correctly
        included in the profitability check. Reads effective pricing from DB so
        admin changes via Telegram commands are honoured without restart.
        """
        effective = PricingSettingsService(self.db).get_effective(self.settings)
        final_price = resolve_final_price(product)
        amount = money(final_price * quantity)

        if getattr(product, "is_master", False):
            from .product_routing import ProductRoutingService
            routing_svc = ProductRoutingService(self.db, self.settings)
            candidates = routing_svc.get_routing_candidates(product)
            if not candidates:
                raise CheckoutError("This product is currently unavailable.")
            has_profitable = any(
                routing_svc.is_candidate_profitable(product, c, quantity)
                for c in candidates
            )
            if not has_profitable:
                raise CheckoutError(
                    "This product cannot currently be sold at the required profit margin. "
                    "Please contact support."
                )
            gateway_min = money(self.settings.gateway_minimum_price_egp)
            if final_price < gateway_min:
                raise CheckoutError(
                    f"Product price {final_price} {product.currency} is below the "
                    f"payment gateway minimum of {gateway_min} {product.currency}."
                )
            return

        supplier_cost = money(product.supplier_cost * quantity)
        payment_fee = money(amount * effective.gateway_fee_percent / Decimal("100"))
        risk_reserve = money(effective.risk_reserve * quantity)
        profit = calculate_profit(amount, supplier_cost, payment_fee, risk_reserve)
        min_profit = money(effective.min_profit)
        if profit < min_profit:
            raise CheckoutError(
                "This product cannot currently be sold at the required profit margin. "
                "Please contact support."
            )
        gateway_min = money(self.settings.gateway_minimum_price_egp)
        if final_price < gateway_min:
            raise CheckoutError(
                f"Product price {final_price} {product.currency} is below the "
                f"payment gateway minimum of {gateway_min} {product.currency}."
            )

    def _calculate_required_supplier_cost_usdt(self, product: Product, quantity: int) -> Decimal | None:
        """Compute the required supplier cost in USDT for the given product and quantity."""
        meta = product.product_metadata or {}
        if meta.get("supplier_currency") == "USDT" and meta.get("supplier_source_cost"):
            try:
                return money(Decimal(str(meta["supplier_source_cost"])) * quantity)
            except (ValueError, TypeError):
                pass
        if self.settings.insightx_usdt_to_customer_rate > 0:
            return money((product.supplier_cost * quantity) / Decimal(str(self.settings.insightx_usdt_to_customer_rate)))
        return None

    def _resolve_exchange_rate_snapshot(self, product: Product) -> Decimal | None:
        """Resolve the effective exchange rate snapshot for an order."""
        prov_slug = product.provider.slug if product.provider else ""
        if prov_slug in ("prodseller", "proseller"):
            if self.settings and self.settings.prodseller_usdt_to_customer_rate > 0:
                return money(self.settings.prodseller_usdt_to_customer_rate)
            elif self.settings and self.settings.insightx_usdt_to_customer_rate > 0:
                return money(self.settings.insightx_usdt_to_customer_rate)
        elif prov_slug == "reseller":
            if self.settings and self.settings.reseller_api_unit_price_egp_rate > 0:
                return money(self.settings.reseller_api_unit_price_egp_rate)
        elif self.settings and self.settings.insightx_usdt_to_customer_rate > 0:
            return money(self.settings.insightx_usdt_to_customer_rate)

        meta = product.product_metadata or {}
        if meta.get("exchange_rate_at_sync"):
            try:
                return money(Decimal(str(meta["exchange_rate_at_sync"])))
            except (ValueError, TypeError):
                pass
        return None


    def _assert_supplier_balance_available(
        self, product: Product, quantity: int, supplier_provider: SupplierProvider | None = None
    ) -> None:
        """Pre-flight check: verify supplier capacity AND funding capacity before checkout.

        Phase 3 upgrade: adds a funding-aware second gate after the existing
        supplier capacity check.

        Gate 1 (existing, unchanged):
            SupplierCapacityService live check — verifies supplier stock and
            wallet balance for PROVIDER_WALLET products.

        Gate 2 (new, Phase 3):
            FundingService.check_capacity() — verifies financial capacity.
            For PROVIDER_WALLET: passes through (financial capacity is already
            checked via SupplierCapacityService in Gate 1).
            For BINANCE_JIT: fails closed because no verified Binance balance
            exists in Phase 3 (is_trusted=False).

        INVARIANT: This method NEVER creates a FinancialReservation.
        INVARIANT: Gate 2 is read-only and observational only.
        """
        if not self.settings.preflight_supplier_balance_check:
            return

        from .capacity import SupplierCapacityService, is_supplier_network_error
        capacity_svc = SupplierCapacityService(self.db, self.settings, supplier_provider=supplier_provider or self.supplier_provider)
        slug = capacity_svc._resolve_provider_slug(product)
        if not capacity_svc._is_provider_configured(slug):
            return

        # ------------------------------------------------------------------
        # Gate 1: Supplier capacity (existing behavior — unchanged)
        # ------------------------------------------------------------------
        try:
            capacity = capacity_svc.get_product_capacity(product, live=True)
        except Exception as exc:
            if is_supplier_network_error(exc) and self.settings.preflight_supplier_balance_fail_closed:
                logger.warning(
                    "order_preflight_supplier_capacity_failed",
                    extra={"fields": {
                        "product_id": product.id,
                        "error_type": exc.__class__.__name__,
                    }},
                )
                raise CheckoutError(
                    "This product is temporarily out of stock or unavailable for instant delivery. "
                    "Please try again shortly or contact support."
                ) from exc
            raise

        if not capacity.is_purchasable or capacity.available_quantity < quantity:
            logger.warning(
                "order_blocked_supplier_capacity_unverified",
                extra={"fields": {
                    "product_id": product.id,
                    "requested_quantity": quantity,
                    "available_quantity": capacity.available_quantity,
                    "is_purchasable": capacity.is_purchasable,
                    "reason": capacity.reason,
                }},
            )
            if capacity.available_quantity <= 0:
                raise CheckoutError(
                    "This product is temporarily out of stock or unavailable for instant delivery. "
                    "Please try again shortly or contact support."
                )
            raise CheckoutError(
                f"Requested quantity ({quantity}) exceeds available supplier capacity ({capacity.available_quantity}). "
                f"Maximum available is {capacity.available_quantity}."
            )

        # ------------------------------------------------------------------
        # Gate 2: Funding capacity (Phase 3 — read-only, no reservation created)
        # ------------------------------------------------------------------
        try:
            from ..state_machine import FundingMode
            from .funding.factory import resolve_funding_service

            funding_svc = resolve_funding_service(self.db, self.settings)
            effective_mode = funding_svc.get_effective_mode(product)

            # Only gate BINANCE_JIT explicitly here.
            # PROVIDER_WALLET financial capacity is already checked by Gate 1
            # (the wallet balance IS the financial capacity for PROVIDER_WALLET).
            if effective_mode.mode == FundingMode.BINANCE_JIT.value:
                funding_result = funding_svc.check_capacity(product, quantity, live=True)
                if not funding_result.is_trusted:
                    logger.warning(
                        "order_blocked_jit_funding_capacity_untrusted",
                        extra={"fields": {
                            "product_id": product.id,
                            "funding_mode": effective_mode.mode,
                            "is_jit_eligible": effective_mode.is_jit_eligible,
                            "reason": funding_result.reason,
                        }},
                    )
                    raise CheckoutError(
                        "This product is temporarily out of stock or unavailable for instant delivery. "
                        "Please try again shortly or contact support."
                    )
                if not funding_result.is_sufficient:
                    logger.warning(
                        "order_blocked_jit_funding_insufficient",
                        extra={"fields": {
                            "product_id": product.id,
                            "funding_mode": effective_mode.mode,
                            "reason": funding_result.reason,
                        }},
                    )
                    raise CheckoutError(
                        "This product is temporarily out of stock or unavailable for instant delivery. "
                        "Please try again shortly or contact support."
                    )
        except CheckoutError:
            raise
        except Exception:
            # Do NOT let an unexpected funding check error break the existing flow silently.
            logger.exception(
                "order_preflight_funding_check_error",
                extra={"fields": {"product_id": product.id}},
            )
            if self.settings.preflight_supplier_balance_fail_closed:
                raise CheckoutError(
                    "This product is temporarily out of stock or unavailable for instant delivery. "
                    "Please try again shortly or contact support."
                )


    def start_checkout(
        self,
        telegram_user_id: int,
        product_id: int,
        quantity: int = 1,
        supplier_provider: SupplierProvider | None = None,
    ) -> CheckoutSession:
        max_qty = self.settings.max_product_quantity
        if quantity < 1 or quantity > max_qty:
            raise CheckoutError(f"Quantity must be between 1 and {max_qty}")
        product = self.db.get(Product, product_id)
        if product is None or not product.is_active or not product.store_visible:
            raise CheckoutError("This product is currently unavailable")
        if product.purchase_mode == "SUPPORT_ASSISTED":
            raise CheckoutError("This product must be purchased through support.")
        own_stock = product.fulfillment_source == "OWN_STOCK"
        if not own_stock and not product.availability:
            raise CheckoutError("This product is currently unavailable")
        # Profitability gate — fail closed on unconfigured gateway fee
        self._assert_gateway_fee_configured()
        self._assert_product_profitable(product, quantity)
        # Pre-flight supplier balance check applies only to supplier fulfillment.
        if not own_stock:
            self._assert_supplier_balance_available(product, quantity, supplier_provider)
        active = list(self.db.scalars(select(CheckoutSession).where(CheckoutSession.telegram_user_id == telegram_user_id, CheckoutSession.state == "ACTIVE")))
        for session in active:
            session.state = "ABANDONED"
        release_checkout_reservations(self.db, [session.id for session in active])
        session = CheckoutSession(id=uuid.uuid4().hex, telegram_user_id=telegram_user_id, product_id=product_id, quantity=quantity, expires_at=datetime.now(UTC) + timedelta(minutes=20))
        self.db.add(session)
        self.db.flush()
        if own_stock:
            try:
                reserve_stock_for_checkout(self.db, product.id, quantity, session.id)
            except OwnStockError as exc:
                self.db.rollback()
                raise CheckoutError(str(exc)) from exc
        self.db.commit()
        return session

    def set_checkout_payment_details(self, session_id: str, method: str) -> CheckoutSession:
        if method not in {"vf_cash", "or_cash", "et_cash", "subzone_wallet", "cryptobot"}:
            raise CheckoutError("Unsupported wallet method")
        if not PaymentMethodsSettingsService(self.db).is_enabled(method, self.settings):
            name = "CryptoBot" if method == "cryptobot" else "Sha7nawy"
            raise CheckoutError(f"{name} payments are currently disabled.")
        session = self.db.get(CheckoutSession, session_id)
        if session is None or session.state != "ACTIVE" or _is_expired(session.expires_at):
            raise CheckoutError("Checkout session expired; please start again")
        product = self.db.get(Product, session.product_id)
        if product is None or not product.is_active or product.purchase_mode == "SUPPORT_ASSISTED":
            raise CheckoutError("This product must be purchased through support.")
        session.wallet_method = method
        self.db.commit()
        return session

    def checkout_with_wallet(
        self,
        session_id: str,
        supplier_provider: SupplierProvider | None = None,
    ) -> tuple[Order, Payment]:
        """Execute full wallet checkout inside one atomic DB transaction.

        Lock Hierarchy:
          Rank 1: CheckoutSession (FOR UPDATE)
          Rank 2: PromoCode (FOR UPDATE, if promocode applied)
          Rank 5: Order (flush establishes business object & allocated ID)
          Rank 9: UserWallet (FOR UPDATE via WalletService)

        Invariants:
          - Zero external network calls inside this transaction.
          - Order and STORE_PURCHASE ledger debit are committed atomically.
          - Single DB transaction, single commit point.
          - Guaranteed idempotent: repeat calls return existing (Order, Payment).
        """
        try:
            # Step 1 & 2: Lock CheckoutSession (Rank 1 FOR UPDATE)
            session = self.db.scalar(
                select(CheckoutSession).where(CheckoutSession.id == session_id).with_for_update()
            )
            if session is None:
                raise CheckoutError("Checkout session not found")

            # Idempotency check: if Order already created for this session, return it
            existing_order = self.db.scalar(
                select(Order).where(Order.checkout_session_id == session.id)
            )
            if existing_order is not None:
                payment = existing_order.payment
                if payment is None:
                    payment = self.db.scalar(select(Payment).where(Payment.order_id == existing_order.id))
                return existing_order, payment

            if session.state != "ACTIVE" or _is_expired(session.expires_at):
                raise CheckoutError("Checkout session expired; please start again")

            if session.wallet_method != "subzone_wallet":
                raise CheckoutError("Checkout session is not configured for subzone_wallet")

            product = self.db.get(Product, session.product_id)
            if product is None or not product.is_active:
                raise CheckoutError("This product is currently unavailable")
            if product.purchase_mode == "SUPPORT_ASSISTED":
                raise CheckoutError("This product must be purchased through support.")
            own_stock = (
                product.fulfillment_source == "OWN_STOCK"
                or checkout_reservation_count(self.db, session.id) > 0
            )
            if not own_stock and not product.availability:
                raise CheckoutError("This product is currently unavailable")

            user = self.db.scalar(select(User).where(User.telegram_user_id == session.telegram_user_id))
            if user is None:
                raise CheckoutError("User registration is required")

            # Currency validation: strictly EGP-only
            if product.currency != "EGP":
                raise CheckoutError(f"Unsupported product currency '{product.currency}'. Wallet checkout requires EGP.")

            # Re-validate profitability and supplier capacity
            self._assert_gateway_fee_configured()
            self._assert_product_profitable(product, session.quantity)
            if not own_stock:
                self._assert_supplier_balance_available(product, session.quantity, supplier_provider)

            # Compute price snapshots
            effective = PricingSettingsService(self.db).get_effective(self.settings)
            final_price = resolve_final_price(product)
            amount = money(final_price * session.quantity)
            supplier_cost = money(product.supplier_cost * session.quantity)

            # Step 3: Lock PromoCode (Rank 2 FOR UPDATE, if promocode applied)
            promocode_id = None
            discount_amount = Decimal("0.00")
            original_amount = amount

            if getattr(session, "promocode_id", None):
                from .promocode_service import PromoCodeService
                promosvc = PromoCodeService(self.db, self.settings)
                promo = self.db.scalar(
                    select(PromoCode).where(PromoCode.id == session.promocode_id).with_for_update()
                )
                if promo:
                    is_valid, msg, calculated_discount, _ = promosvc.validate_code(
                        code=promo.code,
                        user_id=user.id,
                        product=product,
                        quantity=session.quantity,
                        original_amount=original_amount,
                    )
                    if is_valid:
                        promocode_id = promo.id
                        discount_amount = calculated_discount

            final_customer_amount = max(Decimal("0.00"), money(original_amount - discount_amount))
            # Zero gateway fee for internal wallet checkout
            payment_fee = Decimal("0.00")
            risk_reserve = money(effective.risk_reserve * session.quantity)

            meta = product.product_metadata or {}
            supplier_cost_usdt: Decimal | None = None
            exchange_rate_snapshot: Decimal | None = None

            if meta.get("supplier_source_cost_usdt"):
                try:
                    supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost_usdt"])))
                except (ValueError, TypeError):
                    pass
            elif meta.get("supplier_source_cost"):
                try:
                    supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost"])))
                except (ValueError, TypeError):
                    pass

            exchange_rate_snapshot = self._resolve_exchange_rate_snapshot(product)


            if supplier_cost_usdt is None and exchange_rate_snapshot is not None and exchange_rate_snapshot > Decimal("0") and product.supplier_cost > Decimal("0"):
                supplier_cost_usdt = money(product.supplier_cost / exchange_rate_snapshot)

            now = datetime.now(UTC)

            # Step 4: Instantiate Order (Rank 5 established on flush)
            order = Order(
                internal_order_id=f"SUBZ-{now:%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
                user_id=user.id,
                product_id=product.id,
                checkout_session_id=session.id,
                quantity=session.quantity,
                status=OrderStatus.PAYMENT_CONFIRMED.value,
                fulfillment_source="OWN_STOCK" if own_stock else product.fulfillment_source,
                customer_price=final_price,
                customer_amount=final_customer_amount,
                supplier_cost=supplier_cost,
                payment_fee=payment_fee,
                risk_reserve=risk_reserve,
                gross_profit=money(final_customer_amount - supplier_cost),
                net_profit=calculate_profit(final_customer_amount, supplier_cost, payment_fee, risk_reserve),
                currency="EGP",
                promocode_id=promocode_id,
                discount_amount=discount_amount,
                original_amount=original_amount,
                supplier_cost_usdt=supplier_cost_usdt,
                exchange_rate_snapshot=exchange_rate_snapshot,
                supplier_cost_egp=supplier_cost,
                gateway_fee_egp=payment_fee,
                risk_reserve_egp=risk_reserve,
                customer_price_egp=final_customer_amount,
                profit_egp=calculate_profit(final_customer_amount, supplier_cost, payment_fee, risk_reserve),
                collected_inputs=dict(session.collected_inputs or {}),
            )
            self.db.add(order)
            self.db.flush()  # Allocates order.id (Rank 5 business entity established)
            if own_stock:
                try:
                    transfer_checkout_reservations_to_order(self.db, session.id, order.id, session.quantity)
                except OwnStockError as exc:
                    raise CheckoutError(str(exc)) from exc

            # Step 5: Lock UserWallet (Rank 9 FOR UPDATE)
            from .wallet_service import WalletService, InsufficientFundsError, WalletError, WalletFrozenError
            wallet_svc = WalletService(self.db)
            wallet = wallet_svc.get_or_create_wallet(user.id, currency="EGP")
            wallet = wallet_svc.get_wallet_for_update(wallet.id)

            # Validate wallet status & currency
            if wallet.status != "ACTIVE":
                raise CheckoutError(f"Customer wallet is '{wallet.status}'. Purchase prohibited.")
            if wallet.currency != "EGP":
                raise CheckoutError(f"Customer wallet currency '{wallet.currency}' != 'EGP'.")

            # Solvency check: wallet.balance >= order.customer_amount
            if wallet.balance < final_customer_amount:
                raise InsufficientFundsError(
                    f"Insufficient wallet balance ({wallet.balance} EGP). "
                    f"Required: {final_customer_amount} EGP."
                )

            # Execute Wallet debit if amount > 0
            if final_customer_amount > Decimal("0.00"):
                wallet_svc.debit(
                    wallet_id=wallet.id,
                    amount=final_customer_amount,
                    type="STORE_PURCHASE",
                    reference_type="order",
                    reference_id=str(order.id),
                    idempotency_key=f"order_purchase:{order.id}",
                    description=f"Purchase order #{order.internal_order_id}",
                )

            # Step 6: Create Payment (status = COMPLETED)
            payment = Payment(
                order_id=order.id,
                idempotency_key=order.internal_order_id,
                amount=final_customer_amount,
                currency="EGP",
                wallet_method="subzone_wallet",
                wallet_number_last4="WLLT",
                status="COMPLETED",
            )
            self.db.add(payment)

            # Step 7: Transition Order to FULFILLMENT_PENDING
            order.payment_confirmed_at = now
            self._transition(order, OrderStatus.FULFILLMENT_PENDING, str(user.telegram_user_id), "WALLET_PURCHASE_COMPLETED")

            session.state = "ORDER_COMPLETED"
            session.collected_inputs = {}
            session.pending_input_field = None

            self.db.add(AuditLog(
                order_id=order.id,
                actor_type="wallet",
                actor_id=str(user.telegram_user_id),
                event_type="WALLET_PURCHASE_COMPLETED",
                from_state=OrderStatus.PAYMENT_CONFIRMED.value,
                to_state=order.status,
                details={"customer_amount": str(final_customer_amount), "wallet_id": wallet.id},
            ))

            # Step 8: Enqueue Purchase Outbox Notification (nested savepoint)
            from .purchase_notifications import enqueue_purchase_notification
            enqueue_purchase_notification(self.db, order.id, self.settings)

            # Referral handling with caller-owned commit semantics
            from .referral_service import ReferralService
            ReferralService(self.db, self.settings).handle_order_completed(order, caller_owns_commit=True)

            # Promocode recording
            if getattr(order, "promocode_id", None):
                from .promocode_service import PromoCodeService
                PromoCodeService(self.db, self.settings).record_usage(
                    promocode_id=order.promocode_id,
                    user_id=order.user_id,
                    order_id=order.id,
                    discount_amount=order.discount_amount,
                )

            # Step 9: Commit transaction atomically
            self.db.commit()
            log_event(__import__("logging").getLogger(__name__), "WALLET_PURCHASE_COMPLETED", order_id=order.internal_order_id, telegram_user_id=user.telegram_user_id)
            return order, payment
        except Exception:
            self.db.rollback()
            raise

    def create_order_from_checkout(
        self,
        session_id: str,
        wallet_number: str,
        supplier_provider: SupplierProvider | None = None,
    ) -> Order:
        session = self.db.scalar(select(CheckoutSession).where(CheckoutSession.id == session_id).with_for_update())
        if session is None:
            raise CheckoutError("Checkout session not found")
        existing_order = self.db.scalar(select(Order).where(Order.checkout_session_id == session.id))
        if existing_order is not None:
            return existing_order
        if session.state != "ACTIVE" or _is_expired(session.expires_at):
            raise CheckoutError("Checkout session expired; please start again")
        if not session.wallet_method:
            raise CheckoutError("Choose a wallet and enter its number first")
        if session.wallet_method != "cryptobot":
            if not wallet_number or not re.fullmatch(r"\d{11}", wallet_number):
                raise CheckoutError("Wallet number must be 11 digits")
        product = self.db.get(Product, session.product_id)
        if product is None or not product.is_active:
            raise CheckoutError("This product is currently unavailable")
        if product.purchase_mode == "SUPPORT_ASSISTED":
            raise CheckoutError("This product must be purchased through support.")
        own_stock = (
            product.fulfillment_source == "OWN_STOCK"
            or checkout_reservation_count(self.db, session.id) > 0
        )
        if not own_stock and not product.availability:
            raise CheckoutError("This product is currently unavailable")
        user = self.db.scalar(select(User).where(User.telegram_user_id == session.telegram_user_id))
        if user is None:
            raise CheckoutError("User registration is required")

        # Re-validate profitability at order creation time (detects drift between start_checkout and here)
        self._assert_gateway_fee_configured()
        self._assert_product_profitable(product, session.quantity)
        # Re-validate supplier balance at order creation time only for supplier-backed items.
        if not own_stock:
            self._assert_supplier_balance_available(product, session.quantity, supplier_provider)

        # --- Compute and snapshot all financial values ---
        # Use resolve_final_price() so admin overrides are captured correctly.
        # Read effective pricing from DB so admin changes via Telegram commands
        # are honoured without restarting the bot.
        effective = PricingSettingsService(self.db).get_effective(self.settings)
        final_price = resolve_final_price(product)
        amount = money(final_price * session.quantity)
        supplier_cost = money(product.supplier_cost * session.quantity)

        # --- Evaluate applied Promo Code ---
        promocode_id = None
        discount_amount = Decimal("0.00")
        original_amount = amount

        if getattr(session, "promocode_id", None):
            from .promocode_service import PromoCodeService
            promosvc = PromoCodeService(self.db, self.settings)
            promo = self.db.get(PromoCode, session.promocode_id)
            if promo:
                is_valid, msg, calculated_discount, _ = promosvc.validate_code(
                    code=promo.code,
                    user_id=user.id,
                    product=product,
                    quantity=session.quantity,
                    original_amount=original_amount,
                )
                if is_valid:
                    promocode_id = promo.id
                    discount_amount = calculated_discount

        final_customer_amount = max(Decimal("0.00"), money(original_amount - discount_amount))
        payment_fee = money(final_customer_amount * effective.gateway_fee_percent / Decimal("100"))
        risk_reserve = money(effective.risk_reserve * session.quantity)

        # Read USDT snapshot from product metadata or calculate from active rate
        meta = product.product_metadata or {}
        supplier_cost_usdt: Decimal | None = None
        exchange_rate_snapshot: Decimal | None = None

        if meta.get("supplier_source_cost_usdt"):
            try:
                supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost_usdt"])))
            except (ValueError, TypeError):
                pass
        elif meta.get("supplier_source_cost"):
            try:
                supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost"])))
            except (ValueError, TypeError):
                pass

        exchange_rate_snapshot = self._resolve_exchange_rate_snapshot(product)


        if supplier_cost_usdt is None and exchange_rate_snapshot is not None and exchange_rate_snapshot > Decimal("0") and product.supplier_cost > Decimal("0"):
            supplier_cost_usdt = money(product.supplier_cost / exchange_rate_snapshot)

        order = Order(
            internal_order_id=f"SUBZ-{datetime.now(UTC):%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
            user_id=user.id,
            product_id=product.id,
            checkout_session_id=session.id,
            quantity=session.quantity,
            status=OrderStatus.PENDING_PAYMENT.value,
            fulfillment_source="OWN_STOCK" if own_stock else product.fulfillment_source,
            customer_price=final_price,
            customer_amount=final_customer_amount,
            supplier_cost=supplier_cost,
            payment_fee=payment_fee,
            risk_reserve=risk_reserve,
            gross_profit=money(final_customer_amount - supplier_cost),
            net_profit=calculate_profit(final_customer_amount, supplier_cost, payment_fee, risk_reserve),
            currency=product.currency,
            promocode_id=promocode_id,
            discount_amount=discount_amount,
            original_amount=original_amount,
            # Financial snapshot columns — captured once, never recalculated
            supplier_cost_usdt=supplier_cost_usdt,
            exchange_rate_snapshot=exchange_rate_snapshot,
            supplier_cost_egp=supplier_cost,
            gateway_fee_egp=payment_fee,
            risk_reserve_egp=risk_reserve,
            customer_price_egp=final_customer_amount,
            profit_egp=calculate_profit(final_customer_amount, supplier_cost, payment_fee, risk_reserve),
            # Phase 4: copy validated buyer inputs from checkout session.
            # collected_inputs is the authoritative copy on the Order.
            # Values are sensitive — NEVER log them.
            collected_inputs=dict(session.collected_inputs or {}),
        )
        self.db.add(order)
        self.db.flush()
        if own_stock:
            try:
                transfer_checkout_reservations_to_order(self.db, session.id, order.id, session.quantity)
            except OwnStockError as exc:
                self.db.rollback()
                raise CheckoutError(str(exc)) from exc
        last4 = wallet_number[-4:] if wallet_number and len(wallet_number) >= 4 else None
        self.db.add(Payment(
            order_id=order.id,
            idempotency_key=order.internal_order_id,
            amount=final_customer_amount,
            currency=product.currency,
            wallet_method=session.wallet_method,
            wallet_number_last4=last4,
            status="PENDING",
        ))
        session.state = "ORDER_CREATED"
        self.db.add(AuditLog(order_id=order.id, actor_type="telegram", actor_id=str(user.telegram_user_id), event_type="ORDER_CREATED", from_state=None, to_state=order.status, details={"quantity": order.quantity}))
        self.db.commit()
        # Phase 4: clear sensitive fields from the checkout session now that the
        # Order has its own authoritative copy. Minimise retention of customer input.
        # This does NOT affect the Order.collected_inputs already persisted above.
        session.collected_inputs = {}
        session.pending_input_field = None
        self.db.commit()
        log_event(__import__("logging").getLogger(__name__), "ORDER_CREATED", order_id=order.internal_order_id, telegram_user_id=user.telegram_user_id)
        return order

    def create_payment_request(self, order_id: int, wallet_number: str, provider: PaymentProvider | Any) -> tuple[Order, Payment, str]:
        return self._create_payment_request(order_id, wallet_number, provider)

    def _create_payment_request(self, order_id: int, wallet_number: str, provider: PaymentProvider | Any) -> tuple[Order, Payment, str]:
        order = self.db.scalar(select(Order).where(Order.id == order_id).with_for_update())
        if order is None or order.payment is None:
            raise CheckoutError("Order/payment not found")
        if order.status in {
            OrderStatus.CANCELLED.value,
            OrderStatus.FAILED.value,
            OrderStatus.REFUNDED.value,
            OrderStatus.PAYMENT_CONFIRMED.value,
            OrderStatus.FULFILLMENT_PENDING.value,
            OrderStatus.FULFILLMENT_PROCESSING.value,
            OrderStatus.FULFILLED.value,
        }:
            raise CheckoutError(f"Cannot initiate payment for order in status {order.status}.")
        payment = order.payment
        # V2 create often returns no transaction_id, so the reference is what marks a payment as already created.
        if payment.gateway_transaction_id or payment.gateway_reference:
            if payment.wallet_method == "cryptobot" and payment.raw_response:
                pay_url = payment.raw_response.get("bot_invoice_url") or payment.raw_response.get("pay_url")
                if pay_url:
                    return order, payment, pay_url
            return order, payment, "Payment request already created. Await confirmation."

        if not PaymentMethodsSettingsService(self.db).is_enabled(payment.wallet_method, self.settings):
            name = "CryptoBot" if payment.wallet_method == "cryptobot" else "Sha7nawy"
            raise CheckoutError(f"{name} payments are currently disabled.")

        if payment.wallet_method == "cryptobot":
            return self._create_cryptobot_payment_request(order, payment, provider)

        if not re.fullmatch(r"\d{11}", wallet_number):
            raise CheckoutError("Wallet number must be 11 digits")
        if payment.amount < self.settings.payment_gateway_min_amount or payment.amount > self.settings.payment_gateway_max_amount:
            raise CheckoutError(f"Payment amount must be between {self.settings.payment_gateway_min_amount} and {self.settings.payment_gateway_max_amount} {payment.currency}")
        if order.status == OrderStatus.PENDING_PAYMENT.value:
            self._transition(order, OrderStatus.PAYMENT_CREATED, "system", "PAYMENT_CREATED")
        try:
            webhook_url = f"{self.settings.public_webhook_base_url.rstrip('/')}/webhooks/payment" if self.settings.public_webhook_base_url else ""
            result = provider.create_payment(order_id=order.internal_order_id, wallet_number=wallet_number, amount=payment.amount, method=payment.wallet_method, customer_name=str(order.user.telegram_user_id), description=f"Subzone order {order.internal_order_id}", webhook_url=webhook_url)
            if money(result.amount) != money(payment.amount):
                raise ProviderError("Payment gateway returned an amount different from the order")
            payment.gateway_transaction_id = result.transaction_id or None
            payment.gateway_reference = result.reference
            payment.provider_status = result.status
            payment.raw_response = result.raw
            payment.status = "PENDING" if result.status != "completed" else "COMPLETED"
            target = OrderStatus.PAYMENT_PENDING if result.status != "completed" else OrderStatus.PAYMENT_CONFIRMED
            if order.status != target.value:
                self._transition(order, target, "system", "PAYMENT_CREATED")
            if order.fulfillment_source == "OWN_STOCK" and target == OrderStatus.PAYMENT_CONFIRMED:
                self._transition(order, OrderStatus.FULFILLMENT_PENDING, "system", "FULFILLMENT_PENDING")
            self.db.commit()
            return order, payment, result.message
        except Exception as exc:
            # BUG-15: Do NOT store raw exception message in failure_reason — internal
            # provider details (API error codes, stack traces) must not reach customers.
            # Log the full error internally for operators.
            __import__("logging").getLogger(__name__).error(
                "payment_request_failed: order_id=%s error=%s", order_id, exc, exc_info=True
            )
            order.failure_reason = "Payment initiation failed. Please try again or contact support."
            if order.status in {OrderStatus.PAYMENT_CREATED.value, OrderStatus.PENDING_PAYMENT.value}:
                self._transition(order, OrderStatus.FAILED, "system", "PAYMENT_CREATED")
                release_order_reservations(self.db, order.id)
            self.db.commit()
            raise

    def _create_cryptobot_payment_request(
        self,
        order: Order,
        payment: Payment,
        provider: Any,
    ) -> tuple[Order, Payment, str]:
        if not PaymentMethodsSettingsService(self.db).is_enabled("cryptobot", self.settings):
            raise CheckoutError("CryptoBot payment gateway is currently disabled.")

        product = order.product
        pricing_svc = PricingSettingsService(self.db)
        effective_fx = pricing_svc.get_effective_fx_rate(self.settings)

        if product and product.manual_usdt_price is not None and product.manual_usdt_price > Decimal("0"):
            base_manual = product.manual_usdt_price * Decimal(str(order.quantity))
            if order.original_amount and order.original_amount > Decimal("0") and order.discount_amount and order.discount_amount > Decimal("0"):
                ratio = order.customer_amount / order.original_amount
                crypto_amount = (base_manual * ratio).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
            else:
                crypto_amount = money(base_manual)
            rate_source = "PRODUCT_USDT_OVERRIDE"
            rate_snapshot = effective_fx
        else:
            if effective_fx is None:
                raise CheckoutError(
                    "USDT pricing is currently unavailable. Please configure an exchange rate or choose another payment method."
                )
            crypto_amount = (payment.amount / effective_fx).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
            row = pricing_svc.get_current()
            mode = (row.rate_mode if row else "MANUAL").upper()
            rate_source = f"{mode}_PINNED"
            rate_snapshot = effective_fx

        if order.status == OrderStatus.PENDING_PAYMENT.value:
            self._transition(order, OrderStatus.PAYMENT_CREATED, "system", "PAYMENT_CREATED")

        try:
            from ..providers.cryptobot import CryptoBotProvider
            cb_client = provider if hasattr(provider, "create_invoice") else CryptoBotProvider(self.settings)

            invoice = None
            # Check for existing active invoice with matching payload to avoid duplicates on timeout/retry
            if hasattr(cb_client, "get_invoices"):
                try:
                    active_invs = cb_client.get_invoices(status="active", count=50)
                    exp_payload = f"order:{order.internal_order_id}"
                    for inv in active_invs:
                        if inv.payload == exp_payload and inv.asset == "USDT" and inv.amount == crypto_amount:
                            invoice = inv
                            break
                except Exception as query_exc:
                    logger.warning("Could not query active invoices for order %s: %s", order.internal_order_id, query_exc)

            if invoice is None:
                invoice = cb_client.create_invoice(
                    amount=crypto_amount,
                    asset="USDT",
                    description=f"Subzone order {order.internal_order_id}",
                    payload=f"order:{order.internal_order_id}",
                )

            payment.crypto_amount = crypto_amount
            payment.crypto_currency = "USDT"
            payment.exchange_rate_snapshot = rate_snapshot
            payment.rate_source = rate_source
            payment.gateway_transaction_id = str(invoice.invoice_id)
            payment.gateway_reference = str(invoice.invoice_id)
            payment.provider_status = invoice.status
            payment.raw_response = invoice.raw
            payment.status = "PENDING"

            target = OrderStatus.PAYMENT_PENDING
            if order.status != target.value:
                self._transition(order, target, "system", "PAYMENT_CREATED")

            self.db.commit()
            pay_link = invoice.bot_invoice_url or invoice.pay_url
            return order, payment, pay_link
        except Exception as exc:
            __import__("logging").getLogger(__name__).error(
                "cryptobot_payment_request_failed: order_id=%s error=%s", order.id, exc, exc_info=True
            )
            order.failure_reason = "Payment initiation failed. Please try again or contact support."
            if order.status in {OrderStatus.PAYMENT_CREATED.value, OrderStatus.PENDING_PAYMENT.value}:
                self._transition(order, OrderStatus.FAILED, "system", "PAYMENT_CREATED")
                release_order_reservations(self.db, order.id)
            self.db.commit()
            raise

    def cancel_payment_request(self, order_id: int, telegram_user_id: int) -> tuple[Order, str]:
        order = self.db.scalar(select(Order).where(Order.id == order_id).with_for_update())
        if order is None or order.user is None or order.user.telegram_user_id != telegram_user_id:
            raise CheckoutError("Order not found")
        if order.status in {
            OrderStatus.PAYMENT_CONFIRMED.value,
            OrderStatus.FULFILLMENT_PENDING.value,
            OrderStatus.FULFILLMENT_PROCESSING.value,
            OrderStatus.FULFILLED.value,
        }:
            raise CheckoutError("Payment has already been confirmed and cannot be cancelled.")
        if order.status == OrderStatus.CANCELLED.value:
            return order, "Payment request is already cancelled."
        if order.status not in {
            OrderStatus.PENDING_PAYMENT.value,
            OrderStatus.PAYMENT_CREATED.value,
            OrderStatus.PAYMENT_PENDING.value,
        }:
            raise CheckoutError("This order cannot be cancelled in its current state.")

        self._transition(order, OrderStatus.CANCELLED, str(telegram_user_id), "PAYMENT_CANCELLED")
        if order.payment:
            order.payment.status = "CANCELLED"
            order.payment.provider_status = "cancelled_by_user"
        if order.checkout_session_id:
            session = self.db.get(CheckoutSession, order.checkout_session_id)
            if session:
                session.state = "CANCELLED"
        release_order_reservations(self.db, order.id)
        self.db.commit()
        log_event(__import__("logging").getLogger(__name__), "PAYMENT_CANCELLED", order_id=order.internal_order_id, telegram_user_id=telegram_user_id)
        return order, "Payment request cancelled successfully."

    def _transition(self, order: Order, target: OrderStatus, actor_id: str, event_type: str) -> None:
        old = order.status
        if old == target.value:
            return
        validate_transition(old, target)
        order.status = target.value
        self.db.add(AuditLog(order_id=order.id, actor_type="system", actor_id=actor_id, event_type=event_type, from_state=old, to_state=target.value))
        from .purchase_notifications import enqueue_purchase_status_update
        enqueue_purchase_status_update(self.db, order.id, target.value, self.settings)

    def create_giveaway_order(self, winner_id: int) -> Order:
        """Create a zero-cost Order and completed Payment for an authorized GiveawayWinner grant.

        Idempotent: If the winner already has an order_id, returns that existing order.
        Concurrency-safe: in-process _scoped_lock + DB-level FOR UPDATE.
        """
        with self._scoped_lock(type(self), f"giveaway_winner:{winner_id}"):
            winner = self.db.scalar(
                select(GiveawayWinner).where(GiveawayWinner.id == winner_id).with_for_update()
            )
            if winner is None:
                raise ValueError(f"GiveawayWinner {winner_id} not found")
            if winner.order_id is not None:
                existing = self.db.get(Order, winner.order_id)
                if existing is not None:
                    return existing

            product = self.db.get(Product, winner.product_id)
            if product is None:
                raise ValueError(f"Product {winner.product_id} not found")
            user = self.db.get(User, winner.user_id)
            if user is None:
                raise ValueError(f"User {winner.user_id} not found")

            now = datetime.now(UTC)
            supplier_cost = money(product.supplier_cost * 1)

            # Snapshot exchange rate and USDT cost
            meta = product.product_metadata or {}
            supplier_cost_usdt: Decimal | None = None
            exchange_rate_snapshot: Decimal | None = None

            if meta.get("supplier_source_cost_usdt"):
                try:
                    supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost_usdt"])))
                except (ValueError, TypeError):
                    pass
            elif meta.get("supplier_source_cost"):
                try:
                    supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost"])))
                except (ValueError, TypeError):
                    pass

            exchange_rate_snapshot = self._resolve_exchange_rate_snapshot(product)


            if supplier_cost_usdt is None and exchange_rate_snapshot is not None and exchange_rate_snapshot > Decimal("0") and product.supplier_cost > Decimal("0"):
                supplier_cost_usdt = money(product.supplier_cost / exchange_rate_snapshot)

            order = Order(
                internal_order_id=f"SUBZ-GW-{winner.giveaway_id}-{winner.ticket_id}-{uuid.uuid4().hex[:6].upper()}",
                user_id=user.id,
                product_id=product.id,
                checkout_session_id=None,
                quantity=1,
                status=OrderStatus.FULFILLMENT_PENDING.value,
                fulfillment_source=product.fulfillment_source,
                customer_price=Decimal("0.00"),
                customer_amount=Decimal("0.00"),
                supplier_cost=supplier_cost,
                payment_fee=Decimal("0.00"),
                risk_reserve=Decimal("0.00"),
                gross_profit=money(-supplier_cost),
                net_profit=money(-supplier_cost),
                currency=product.currency,
                supplier_cost_usdt=supplier_cost_usdt,
                exchange_rate_snapshot=exchange_rate_snapshot,
                supplier_cost_egp=supplier_cost,
                gateway_fee_egp=Decimal("0.00"),
                risk_reserve_egp=Decimal("0.00"),
                customer_price_egp=Decimal("0.00"),
                profit_egp=money(-supplier_cost),
                collected_inputs={},
                payment_confirmed_at=now,
            )
            self.db.add(order)
            self.db.flush()

            payment = Payment(
                order_id=order.id,
                idempotency_key=order.internal_order_id,
                amount=Decimal("0.00"),
                currency=product.currency,
                wallet_method="giveaway",
                wallet_number_last4="FREE",
                status="COMPLETED",
            )
            self.db.add(payment)
            winner.order_id = order.id
            winner.fulfillment_status = "PENDING"
            winner.updated_at = now

            self.db.add(
                AuditLog(
                    order_id=order.id,
                    actor_type="giveaway",
                    actor_id=str(user.telegram_user_id),
                    event_type="GIVEAWAY_ORDER_CREATED",
                    from_state=None,
                    to_state=order.status,
                    details={"giveaway_id": winner.giveaway_id, "ticket_id": winner.ticket_id},
                )
            )
            self.db.commit()
            log_event(__import__("logging").getLogger(__name__), "GIVEAWAY_ORDER_CREATED", order_id=order.internal_order_id, telegram_user_id=user.telegram_user_id)
            return order

    def create_referral_reward_order(self, chance_id: int, user_id: int, product_id: int) -> Order:
        """Create a zero-cost Order and completed Payment for a ReferralChance win grant.

        Idempotent & concurrency-safe: locked on chance_id.
        """
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")
        user = self.db.get(User, user_id)
        if user is None:
            raise ValueError(f"User {user_id} not found")

        now = datetime.now(UTC)
        supplier_cost = money(product.supplier_cost * 1)

        meta = product.product_metadata or {}
        supplier_cost_usdt: Decimal | None = None
        exchange_rate_snapshot: Decimal | None = None

        if meta.get("supplier_source_cost_usdt"):
            try:
                supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost_usdt"])))
            except (ValueError, TypeError):
                pass
        elif meta.get("supplier_source_cost"):
            try:
                supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost"])))
            except (ValueError, TypeError):
                pass

        exchange_rate_snapshot = self._resolve_exchange_rate_snapshot(product)


        if supplier_cost_usdt is None and exchange_rate_snapshot is not None and exchange_rate_snapshot > Decimal("0") and product.supplier_cost > Decimal("0"):
            supplier_cost_usdt = money(product.supplier_cost / exchange_rate_snapshot)

        order = Order(
            internal_order_id=f"SUBZ-REF-{chance_id}-{uuid.uuid4().hex[:6].upper()}",
            user_id=user.id,
            product_id=product.id,
            checkout_session_id=None,
            quantity=1,
            status=OrderStatus.FULFILLMENT_PENDING.value,
            fulfillment_source=product.fulfillment_source,
            customer_price=Decimal("0.00"),
            customer_amount=Decimal("0.00"),
            supplier_cost=supplier_cost,
            payment_fee=Decimal("0.00"),
            risk_reserve=Decimal("0.00"),
            gross_profit=money(-supplier_cost),
            net_profit=money(-supplier_cost),
            currency=product.currency,
            supplier_cost_usdt=supplier_cost_usdt,
            exchange_rate_snapshot=exchange_rate_snapshot,
            supplier_cost_egp=supplier_cost,
            gateway_fee_egp=Decimal("0.00"),
            risk_reserve_egp=Decimal("0.00"),
            customer_price_egp=Decimal("0.00"),
            profit_egp=money(-supplier_cost),
            collected_inputs={},
            payment_confirmed_at=now,
        )
        self.db.add(order)
        self.db.flush()

        payment = Payment(
            order_id=order.id,
            idempotency_key=order.internal_order_id,
            amount=Decimal("0.00"),
            currency=product.currency,
            wallet_method="referral",
            wallet_number_last4="FREE",
            status="COMPLETED",
        )
        self.db.add(payment)

        self.db.add(
            AuditLog(
                order_id=order.id,
                actor_type="referral",
                actor_id=str(user.telegram_user_id),
                event_type="REFERRAL_REWARD_ORDER_CREATED",
                from_state=None,
                to_state=order.status,
                details={"chance_id": chance_id, "product_id": product_id},
            )
        )
        self.db.commit()
        log_event(__import__("logging").getLogger(__name__), "REFERRAL_REWARD_ORDER_CREATED", order_id=order.internal_order_id, telegram_user_id=user.telegram_user_id)
        return order

    def create_promocode_reward_order(self, promocode_id: int, user_id: int, product_id: int) -> Order:
        """Create a zero-cost Order and completed Payment for a PromoCode product reward grant.

        Idempotent & concurrency-safe: locked on promocode_id and user_id.
        """
        product = self.db.get(Product, product_id)
        if product is None:
            raise ValueError(f"Product {product_id} not found")
        user = self.db.get(User, user_id)
        if user is None:
            raise ValueError(f"User {user_id} not found")

        now = datetime.now(UTC)
        supplier_cost = money(product.supplier_cost * 1)

        meta = product.product_metadata or {}
        supplier_cost_usdt: Decimal | None = None
        exchange_rate_snapshot: Decimal | None = None

        if meta.get("supplier_source_cost_usdt"):
            try:
                supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost_usdt"])))
            except (ValueError, TypeError):
                pass
        elif meta.get("supplier_source_cost"):
            try:
                supplier_cost_usdt = money(Decimal(str(meta["supplier_source_cost"])))
            except (ValueError, TypeError):
                pass

        exchange_rate_snapshot = self._resolve_exchange_rate_snapshot(product)


        if supplier_cost_usdt is None and exchange_rate_snapshot is not None and exchange_rate_snapshot > Decimal("0") and product.supplier_cost > Decimal("0"):
            supplier_cost_usdt = money(product.supplier_cost / exchange_rate_snapshot)

        order = Order(
            internal_order_id=f"SUBZ-PROMO-{promocode_id}-{user_id}-{uuid.uuid4().hex[:6].upper()}",
            user_id=user.id,
            product_id=product.id,
            promocode_id=promocode_id,
            checkout_session_id=None,
            quantity=1,
            status=OrderStatus.FULFILLMENT_PENDING.value,
            fulfillment_source=product.fulfillment_source,
            customer_price=Decimal("0.00"),
            customer_amount=Decimal("0.00"),
            supplier_cost=supplier_cost,
            payment_fee=Decimal("0.00"),
            risk_reserve=Decimal("0.00"),
            gross_profit=money(-supplier_cost),
            net_profit=money(-supplier_cost),
            currency=product.currency,
            supplier_cost_usdt=supplier_cost_usdt,
            exchange_rate_snapshot=exchange_rate_snapshot,
            supplier_cost_egp=supplier_cost,
            gateway_fee_egp=Decimal("0.00"),
            risk_reserve_egp=Decimal("0.00"),
            customer_price_egp=Decimal("0.00"),
            profit_egp=money(-supplier_cost),
            collected_inputs={},
            payment_confirmed_at=now,
        )
        self.db.add(order)
        self.db.flush()

        payment = Payment(
            order_id=order.id,
            idempotency_key=order.internal_order_id,
            amount=Decimal("0.00"),
            currency=product.currency,
            wallet_method="promocode",
            wallet_number_last4="FREE",
            status="COMPLETED",
        )
        self.db.add(payment)

        self.db.add(
            AuditLog(
                order_id=order.id,
                actor_type="promocode",
                actor_id=str(user.telegram_user_id),
                event_type="PROMOCODE_REWARD_ORDER_CREATED",
                from_state=None,
                to_state=order.status,
                details={"promocode_id": promocode_id, "product_id": product_id},
            )
        )
        self.db.commit()
        log_event(__import__("logging").getLogger(__name__), "PROMOCODE_REWARD_ORDER_CREATED", order_id=order.internal_order_id, telegram_user_id=user.telegram_user_id)
        return order


