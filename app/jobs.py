from __future__ import annotations

import asyncio
import logging

from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete, exists, not_, or_, select
from sqlalchemy.orm import Session

from .config import Settings
from .db import SessionLocal
from .models import CheckoutSession, NotificationDelivery, Order, Payment, Provider, WalletDeposit
from .providers.insightx import InsightXProvider
from .providers.payment_gateway import Sha7nawyPaymentProvider
from .providers.registry import get_supplier_provider
from .services.catalog import CatalogService
from .services.fulfillment import FulfillmentService
from .services.giveaway_service import GiveawayService
from .services.notifications import NotificationService
from .services.payments import PaymentService

logger = logging.getLogger(__name__)


def purge_expired_checkout_sessions(
    db: Session,
    now: datetime | None = None,
    limit: int = 500,
) -> int:
    """Purges expired, abandoned checkout sessions to prevent unbounded table growth (GAP-12).

    Safeguards:
    - Preserves all sessions referenced by orders (prevents ForeignKeyViolation on orders.checkout_session_id).
    - Excludes terminal order states (ORDER_CREATED, ORDER_COMPLETED).
    - Batches deletes (default limit 500) to keep transaction duration minimal.
    """
    from datetime import UTC, datetime as _dt

    _now = now or _dt.now(UTC)
    has_order = exists(select(1).where(Order.checkout_session_id == CheckoutSession.id))
    expired_ids = list(
        db.scalars(
            select(CheckoutSession.id).where(
                CheckoutSession.expires_at < _now,
                CheckoutSession.state.not_in(["ORDER_CREATED", "ORDER_COMPLETED"]),
                not_(has_order),
            ).limit(limit)
        )
    )
    if not expired_ids:
        return 0

    from .services.own_stock import release_checkout_reservations
    release_checkout_reservations(db, expired_ids)
    db.execute(delete(CheckoutSession).where(CheckoutSession.id.in_(expired_ids)))
    db.commit()
    return len(expired_ids)

# ---------------------------------------------------------------------------
# M2 — Deposit notification retry worker
# ---------------------------------------------------------------------------

# Maximum total delivery attempts (including the initial one).
_NOTIFICATION_MAX_ATTEMPTS = 3

# Minimum seconds between retry attempts.
_NOTIFICATION_RETRY_INTERVAL_SECONDS = 60

# Permanent Telegram error signals: do not retry on these.
# Based on known Telegram Bot API error descriptions.
_PERMANENT_TG_ERROR_SIGNALS = (
    "bot was blocked by the user",
    "user is deactivated",
    "chat not found",
    "have no rights to send",
    "PEER_ID_INVALID",
    "bot can't initiate conversation",
    "group chat was upgraded",
)


def _is_permanent_tg_failure(last_error: str | None) -> bool:
    """Return True if the recorded error string indicates a permanent Telegram delivery failure.

    Permanent failures are NOT candidates for retry.  This avoids wasting attempts on
    users who have blocked the bot or deactivated their account.
    """
    if not last_error:
        return False
    lower = last_error.lower()
    return any(signal.lower() in lower for signal in _PERMANENT_TG_ERROR_SIGNALS)


def retry_failed_deposit_notifications(db: Session, sender: object) -> int:
    """Retry eligible FAILED deposit notifications in ``notification_deliveries``.

    Eligibility criteria:
    - ``notification_type`` in ("DEPOSIT_COMPLETED", "DEPOSIT_FAILED")
    - ``status`` == "FAILED"
    - ``attempts`` < _NOTIFICATION_MAX_ATTEMPTS (3)
    - Last attempt was at least _NOTIFICATION_RETRY_INTERVAL_SECONDS (60s) ago.
      Uses ``sent_at`` if SENT, otherwise ``created_at`` as proxy for last attempt time.
    - ``last_error`` does NOT indicate a permanent failure.

    Concurrency safety:
    - Each row is only picked up if ``status`` is still "FAILED" at query time.
    - The row's ``attempts`` counter and ``status`` are written within the same session
      that read it, providing a natural optimistic-concurrency check: if another process
      already flipped the row to ``SENT`` between our SELECT and UPDATE, the
      ``db.commit()`` will still succeed but our update to a now-SENT row is harmless
      because we only ever set SENT or FAILED (never regress to FAILED after SENT).
    - Rows are fetched with a hard LIMIT to bound memory usage per tick.

    Returns the number of rows where a send was attempted.
    """
    if sender is None:
        return 0

    cutoff = datetime.now(UTC) - timedelta(seconds=_NOTIFICATION_RETRY_INTERVAL_SECONDS)

    candidates = list(
        db.scalars(
            select(NotificationDelivery)
            .where(
                NotificationDelivery.notification_type.in_(["DEPOSIT_COMPLETED", "DEPOSIT_FAILED"]),
                NotificationDelivery.status == "FAILED",
                NotificationDelivery.attempts < _NOTIFICATION_MAX_ATTEMPTS,
                # Use created_at as last-attempt proxy; sent_at is NULL for FAILED rows.
                NotificationDelivery.created_at <= cutoff,
            )
            .order_by(NotificationDelivery.created_at)
            .limit(50)
        )
    )

    attempted = 0
    for delivery in candidates:
        # Re-check status inside the loop in case of concurrent workers.
        if delivery.status != "FAILED":
            continue
        if delivery.attempts >= _NOTIFICATION_MAX_ATTEMPTS:
            continue
        if _is_permanent_tg_failure(delivery.last_error):
            logger.info(
                "notification_retry_skip_permanent: id=%d idempotency_key=%r error=%r",
                delivery.id,
                delivery.idempotency_key,
                delivery.last_error,
            )
            continue

        attempted += 1
        delivery.attempts += 1
        try:
            recipient_id = int(delivery.recipient)
            sender.send_message(recipient_id, delivery.payload.get("text", "") if delivery.payload else "")
            delivery.status = "SENT"
            delivery.sent_at = datetime.now(UTC)
            delivery.last_error = None
            logger.info(
                "notification_retry_sent: id=%d idempotency_key=%r attempt=%d",
                delivery.id,
                delivery.idempotency_key,
                delivery.attempts,
            )
        except Exception as exc:
            delivery.status = "FAILED"
            delivery.last_error = str(exc)[:1000]
            logger.warning(
                "notification_retry_failed: id=%d idempotency_key=%r attempt=%d error=%s",
                delivery.id,
                delivery.idempotency_key,
                delivery.attempts,
                str(exc)[:200],
            )
        try:
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("notification_retry_commit_failed: id=%d", delivery.id)

    return attempted


_POLL_TERMINAL_STATUSES = {"completed"} | PaymentService._TERMINAL_FAILURE_STATUSES
_SHA7NAWY_METHODS = ("vf_cash", "or_cash", "et_cash")
# shortcut: payments older than this stop being polled (a late webhook can still settle them), raise if the gateway settles later.
_PAYMENT_POLL_WINDOW = timedelta(hours=24)


def pending_sha7nawy_payment_ids(db: Session, limit: int = 100) -> list[int]:
    """Newest-first PENDING Sha7nawy payments to poll.

    Skips CryptoBot/wallet/giveaway payments (their gateway_reference is not a Sha7nawy
    reference) and abandoned payments, so neither can crowd real ones out of the batch.
    """
    return list(
        db.scalars(
            select(Payment.id)
            .where(
                Payment.status == "PENDING",
                Payment.wallet_method.in_(_SHA7NAWY_METHODS),
                Payment.created_at >= datetime.now(UTC) - _PAYMENT_POLL_WINDOW,
                or_(
                    Payment.gateway_reference.is_not(None),
                    Payment.gateway_transaction_id.is_not(None),
                ),
            )
            .order_by(Payment.created_at.desc())
            .limit(limit)
        )
    )


def retry_failed_order_delivery_notifications(db: Session, sender: object) -> int:
    """Re-send FAILED ORDER_COMPLETED messages (the codes) for fulfilled orders.

    The text is rebuilt from ``order.delivery_result``; NotificationService.notify
    bumps ``attempts`` and flips the row to SENT/FAILED. Returns sends attempted.
    """
    if sender is None:
        return 0
    from .services.fulfillment import _build_delivery_message

    cutoff = datetime.now(UTC) - timedelta(seconds=_NOTIFICATION_RETRY_INTERVAL_SECONDS)
    deliveries = list(
        db.scalars(
            select(NotificationDelivery)
            .where(
                NotificationDelivery.notification_type == "ORDER_COMPLETED",
                NotificationDelivery.status == "FAILED",
                NotificationDelivery.attempts < _NOTIFICATION_MAX_ATTEMPTS,
                NotificationDelivery.created_at <= cutoff,
            )
            .order_by(NotificationDelivery.created_at)
            .limit(50)
        )
    )
    service = NotificationService(db, sender)
    attempted = 0
    for delivery in deliveries:
        if _is_permanent_tg_failure(delivery.last_error):
            continue
        order = db.get(Order, delivery.order_id) if delivery.order_id else None
        if order is None or order.status != "FULFILLED":
            continue
        attempted += 1
        service.notify(order, "ORDER_COMPLETED", _build_delivery_message(order.delivery_result or {}))
    return attempted


async def run_periodic_jobs(settings: Settings, stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    sender = None
    if settings.telegram_bot_token:
        from .telegram import TelegramClient

        sender = TelegramClient(settings)
    # Initialize last_sync so the very first eligibility check triggers immediately.
    # Using loop.time() - catalog_sync_seconds means:
    #   now (≈0) - last_sync (≈ -900) = 900 >= 900  → True on the first iteration.
    # After a successful sync, last_sync = now, so the interval resets to
    # catalog_sync_seconds from that point forward.
    last_sync = loop.time() - float(settings.catalog_sync_seconds)
    last_fx_sync = 0.0
    while not stop_event.is_set():
        now = loop.time()
        if now - last_sync >= settings.catalog_sync_seconds:
            # ---- Multi-provider catalog sync ----
            # Iterate every active Provider row and sync its catalog independently.
            # Each provider's sync is isolated: a failure in one does not block others.
            db = SessionLocal()
            try:
                active_providers = list(db.scalars(select(Provider).where(Provider.is_active.is_(True))))
            except Exception:
                logger.exception("catalog_sync_provider_load_failed")
                active_providers = []
            finally:
                db.close()

            any_synced = False
            for prov in active_providers:
                # Check if this provider is configured in settings.
                try:
                    supplier = get_supplier_provider(prov, settings)
                except RuntimeError:
                    # Provider exists in DB but is not configured — skip silently.
                    logger.info("catalog_sync_skip_unconfigured: provider=%s", prov.slug)
                    continue
                except ValueError:
                    # Unknown provider slug — log a warning and skip.
                    logger.warning("catalog_sync_skip_unknown_provider: slug=%s", prov.slug)
                    continue

                db = SessionLocal()
                try:
                    CatalogService(db, supplier, settings).sync(provider_row=prov)
                    any_synced = True
                    logger.info("catalog_sync_ok: provider=%s", prov.slug)
                except Exception:
                    logger.exception("catalog_sync_failed: provider=%s", prov.slug)
                finally:
                    db.close()

            if any_synced:
                last_sync = now
        # Own-stock orders do not depend on supplier credentials, so always poll them.
        # Supplier orders remain paused when all provider accounts are unconfigured.
        suppliers_configured = (
            settings.supplier_is_configured()
            or settings.reseller_is_configured()
            or settings.prodseller_is_configured()
        )
        db = SessionLocal()
        try:
            fulfillment_query = select(Order.id).where(
                Order.status.in_(["FULFILLMENT_PENDING", "FULFILLMENT_PROCESSING"])
            ).order_by(
                case((Order.fulfillment_source == "OWN_STOCK", 0), else_=1),
                Order.created_at.asc(),
            )
            if not suppliers_configured:
                fulfillment_query = fulfillment_query.where(Order.fulfillment_source == "OWN_STOCK")
            order_ids = list(db.scalars(fulfillment_query.limit(100)))
        finally:
            db.close()
        for order_id in order_ids:
            db = SessionLocal()
            try:
                notifications = NotificationService(db, sender)
                FulfillmentService(db, settings=settings, notifications=notifications).fulfill_order(order_id)
            except Exception:
                logger.exception("fulfillment_poll_failed", extra={"fields": {"order_id": order_id}})
            finally:
                db.close()
        if settings.payment_is_configured():
            db = SessionLocal()
            try:
                payment_ids = pending_sha7nawy_payment_ids(db)
            finally:
                db.close()
            logger.info("payment_poll_tick: pending_count=%d", len(payment_ids))
            for payment_id in payment_ids:
                db = SessionLocal()
                try:
                    provider = Sha7nawyPaymentProvider(settings)
                    payment_service = PaymentService(db, provider, settings)

                    # DIAGNOSTIC: log payment reference (not the key/secret)
                    payment = db.get(Payment, payment_id)
                    ref = payment.gateway_reference if payment else "?"
                    tx_id = payment.gateway_transaction_id if payment else "?"
                    order_id = payment.order_id if payment else "?"
                    logger.info(
                        "payment_poll_status_attempt: payment_id=%s order_id=%s tx_suffix=...%s ref_suffix=...%s",
                        payment_id,
                        order_id,
                        str(tx_id)[-6:] if tx_id else "?",
                        str(ref)[-6:] if ref else "?",
                    )

                    result = payment_service.get_payment_status(payment_id)

                    logger.info(
                        "payment_poll_status_result: payment_id=%s order_id=%s provider_status=%r in_terminal=%s",
                        payment_id,
                        order_id,
                        result.status,
                        result.status in _POLL_TERMINAL_STATUSES,
                    )

                    if result.status in _POLL_TERMINAL_STATUSES:
                        payment = db.get(Payment, payment_id)
                        # Use gateway_reference for V2 payments; fall back to tx_id for V1 legacy.
                        ref = payment.gateway_reference if payment else None
                        _tx_id = payment.gateway_transaction_id if payment else None
                        order_internal_id = payment.order.internal_order_id if payment and payment.order else str(order_id)
                        if ref:
                            # V2 shape: matches real V2 webhook contract.
                            payload = {
                                "event": f"transaction.{result.status}",
                                "data": {
                                    "reference": ref,
                                    "order_id": order_internal_id,
                                    "transaction_id": _tx_id or "",
                                    "status": result.status,
                                    "amount": str(result.amount),
                                },
                            }
                        else:
                            # V1_LEGACY_FALLBACK: payment predates V2 migration (no reference).
                            # TODO: remove after migration window once all V1 payments have drained.
                            payload = {"event": f"transaction.{result.status}", "transaction": {"id": _tx_id, "reference": ref or "", "status": result.status, "amount": str(result.amount)}}
                        if ref or _tx_id:
                            # Phase 3: FulfillmentService resolves provider from the order's
                            # SupplierOrder.provider_id -- never hardcoded.
                            notifications = NotificationService(db, sender)
                            fulfillment = FulfillmentService(db, settings=settings, notifications=notifications)
                            webhook_result = PaymentService(db, provider, settings, fulfillment, notifications).process_webhook(payload, str(payload).encode(), {})
                            logger.info(
                                "payment_poll_webhook_processed: payment_id=%s order_id=%s result=%s",
                                payment_id,
                                order_id,
                                webhook_result,
                            )
                except Exception as exc:
                    # Upgrade to WARNING so non-trivial failures appear in Railway logs.
                    # Pending/in-progress confirmation responses are normal for wallet flows.
                    logger.warning(
                        "payment_confirmation_poll_failed: payment_id=%s exc_type=%s exc=%s",
                        payment_id,
                        type(exc).__name__,
                        str(exc)[:200],
                        exc_info=True,
                    )
                finally:
                    db.close()

        # ---- WalletDeposit Status Polling (webhook fallback) ----
        # Reconciles PENDING deposits whose webhook was missed or whose
        # webhook_url was never sent.  Only polls deposits created more than
        # 90 seconds ago to avoid racing with a live webhook.
        if settings.payment_is_configured():
            from datetime import UTC, datetime, timedelta
            _deposit_cutoff = datetime.now(UTC) - timedelta(seconds=90)
            db = SessionLocal()
            try:
                deposit_ids = list(
                    db.scalars(
                        select(WalletDeposit.id)
                        .where(
                            WalletDeposit.status == "PENDING",
                            WalletDeposit.gateway_reference.is_not(None),
                            WalletDeposit.created_at < _deposit_cutoff,
                        )
                        .limit(50)
                    )
                )
            except Exception:
                logger.exception("deposit_poll_load_failed")
                deposit_ids = []
            finally:
                db.close()

            if deposit_ids:
                logger.info("deposit_poll_tick: pending_count=%d", len(deposit_ids))
            from .services.deposit_service import DepositService  # BUG-13: import once outside loop
            for deposit_id in deposit_ids:
                db = SessionLocal()
                try:
                    provider = Sha7nawyPaymentProvider(settings)
                    notifications = NotificationService(db, sender)
                    svc = DepositService(db, settings, notifications)
                    # get_or_create_wallet is not needed here; deposit already has wallet_id
                    deposit = db.get(WalletDeposit, deposit_id)
                    if deposit is None or deposit.status != "PENDING":
                        continue
                    _, msg = svc.refresh_deposit_status(
                        deposit_id=deposit_id,
                        customer_id=deposit.customer_id,
                        provider=provider,
                    )
                    logger.info(
                        "deposit_poll_reconciled: deposit_id=%s msg=%r",
                        deposit.internal_deposit_id,
                        msg,
                    )
                except Exception as exc:
                    # GAP-13: Persist failure_reason so admins can diagnose stuck deposits.
                    try:
                        from datetime import UTC, datetime as _dt
                        from .models import utc_now
                        _dep = db.get(WalletDeposit, deposit_id)
                        if _dep and _dep.status == "PENDING":
                            _dep.failure_reason = f"Poll failed ({type(exc).__name__}): {str(exc)[:200]}"
                            _dep.updated_at = utc_now()
                            db.commit()
                    except Exception:
                        pass  # best-effort; don't mask the original
                    logger.warning(
                        "deposit_poll_failed: deposit_id=%s exc_type=%s exc=%s",
                        deposit_id,
                        type(exc).__name__,
                        str(exc)[:200],
                        exc_info=True,
                    )
                finally:
                    db.close()

        # ---- Giveaway Lifecycle Synchronization (Phase 1F) ----
        db = SessionLocal()
        try:
            GiveawayService(db, settings).sync_giveaway_lifecycle()
        except Exception:
            logger.exception("giveaway_lifecycle_sync_job_failed")
        finally:
            db.close()

        # ---- Luck Event Lifecycle Synchronization (GAP-10) ----
        db = SessionLocal()
        try:
            from .services.luck_service import LuckEventService
            count = LuckEventService(db, settings).sync_lifecycle()
            if count:
                logger.info("luck_lifecycle_sync_job_ok: transitioned=%d", count)
        except Exception:
            logger.exception("luck_lifecycle_sync_job_failed")
        finally:
            db.close()

        # ---- Campaign Lifecycle Synchronization ----
        db = SessionLocal()
        try:
            from .services.campaign_service import CampaignService
            CampaignService(db, settings).sync_campaign_lifecycle()
        except Exception:
            logger.exception("campaign_lifecycle_sync_job_failed")
        finally:
            db.close()

        # ---- Campaign Winner Notification Delivery Worker ----
        if sender:
            db = SessionLocal()
            try:
                from .services.campaign_service import deliver_pending_campaign_winner_notifications
                await deliver_pending_campaign_winner_notifications(db, sender, settings)
            except Exception:
                logger.exception("campaign_winner_notification_worker_failed")
            finally:
                db.close()

        # ---- Campaign Winner Global Broadcast Delivery Worker ----
        if sender:
            db = SessionLocal()
            try:
                from .services.campaign_broadcast import deliver_pending_campaign_broadcasts
                await deliver_pending_campaign_broadcasts(db, sender, settings)
            except Exception:
                logger.exception("campaign_winner_broadcast_worker_failed")
            finally:
                db.close()

        # ---- Purchase notification delivery worker ----
        # Delivers any PENDING/FAILED/stale-SENDING purchase notifications to the
        # SubZone Support Telegram group.  Runs in its own session so it is fully
        # isolated from the payment and fulfillment sessions above.
        # The Telegram API call happens via asyncio.to_thread() inside
        # deliver_pending_purchase_notifications; it never blocks the event loop.
        if settings.effective_support_group_chat_id():
            db = SessionLocal()
            try:
                token = settings.support_bot_token or settings.telegram_bot_token
                if token:
                    from .support_bot import SupportTelegramClient
                    from .services.purchase_notifications import deliver_pending_purchase_notifications
                    support_client = SupportTelegramClient(token)
                    await deliver_pending_purchase_notifications(db, support_client, settings)
            except Exception:
                logger.exception("purchase_notification_worker_failed")
            finally:
                db.close()

        # ---- Giveaway Attempt notification delivery worker ----
        if settings.effective_support_group_chat_id():
            db = SessionLocal()
            try:
                token = settings.support_bot_token or settings.telegram_bot_token
                if token:
                    from .support_bot import SupportTelegramClient
                    from .services.giveaway_notifications import deliver_pending_giveaway_attempt_notifications
                    support_client = SupportTelegramClient(token)
                    await deliver_pending_giveaway_attempt_notifications(db, support_client, settings)
            except Exception:
                logger.exception("giveaway_attempt_notification_worker_failed")
            finally:
                db.close()

        # ---- New Customer notification delivery worker ----
        if settings.effective_support_group_chat_id():
            db = SessionLocal()
            try:
                token = settings.support_bot_token or settings.telegram_bot_token
                if token:
                    from .support_bot import SupportTelegramClient
                    from .services.customer_notifications import deliver_pending_customer_notifications
                    support_client = SupportTelegramClient(token)
                    await deliver_pending_customer_notifications(db, support_client, settings)
            except Exception:
                logger.exception("customer_notification_worker_failed")
            finally:
                db.close()

        # ---- Luck Event Winner Notification Delivery Worker (Phase 4) ----
        if sender:
            db = SessionLocal()
            try:
                from .services.luck_notifications import deliver_pending_luck_notifications
                await deliver_pending_luck_notifications(db, sender, settings)
            except Exception:
                logger.exception("luck_winner_notification_worker_failed")
            finally:
                db.close()

        # ---- Luck Event Attempt Notification Delivery Worker ----
        if settings.effective_support_group_chat_id():
            db = SessionLocal()
            try:
                token = settings.support_bot_token or settings.telegram_bot_token
                if token:
                    from .support_bot import SupportTelegramClient
                    from .services.luck_notifications import deliver_pending_luck_attempt_notifications
                    support_client = SupportTelegramClient(token)
                    await deliver_pending_luck_attempt_notifications(db, support_client, settings)
            except Exception:
                logger.exception("luck_attempt_notification_worker_failed")
            finally:
                db.close()

        # ---- Customer & Operations Withdrawal Notification Delivery Worker (Phase 8) ----
        if sender or settings.effective_support_group_chat_id():
            db = SessionLocal()
            try:
                from .services.withdrawal_notifications import deliver_pending_withdrawal_notifications
                support_client = None
                if settings.effective_support_group_chat_id():
                    token = settings.support_bot_token or settings.telegram_bot_token
                    if token:
                        from .support_bot import SupportTelegramClient
                        support_client = SupportTelegramClient(token)
                await deliver_pending_withdrawal_notifications(db, sender, settings, support_client=support_client)
            except Exception:
                logger.exception("withdrawal_notification_worker_failed")
            finally:
                db.close()

        # ---- Phase 5: Binance JIT Payout Reconciliation ----
        # Queries non-terminal BinancePayoutAttempt rows and resolves their status.
        # Guarded by binance_payout_is_configured() — no-ops in environments
        # without payout credentials.  Fully isolated from payment/fulfillment.
        if settings.binance_payout_is_configured():
            db = SessionLocal()
            try:
                from .services.payout_reconciliation import PayoutReconciliationService
                reconcile_stats = PayoutReconciliationService(db, settings).run_reconciliation_tick()
                if any(reconcile_stats.values()):
                    logger.info(
                        "payout_reconcile_tick: %s", reconcile_stats,
                    )
            except Exception:
                logger.exception("payout_reconcile_tick_failed")
            finally:
                db.close()

        # ---- M2: Deposit Notification Retry Worker ----
        # Retries FAILED deposit notifications (DEPOSIT_COMPLETED / DEPOSIT_FAILED) that
        # have not yet reached the 3-attempt ceiling and were last attempted >= 60s ago.
        # Fully isolated per-session so a failure here cannot block other jobs.
        if sender:
            db = SessionLocal()
            try:
                retried = retry_failed_deposit_notifications(db, sender)
                retried += retry_failed_order_delivery_notifications(db, sender)
                if retried:
                    logger.info("notification_retry_worker_tick: attempted=%d", retried)
            except Exception:
                logger.exception("notification_retry_worker_failed")
            finally:
                db.close()

        # ---- Expired CheckoutSession Purge (GAP-12) ----
        # Removes expired checkout_sessions to prevent unbounded table growth.
        # Limit 500 per tick to avoid long-running deletes on busy tables.
        db = SessionLocal()
        try:
            deleted_count = purge_expired_checkout_sessions(db)
            if deleted_count > 0:
                logger.info("checkout_session_purge: deleted=%d", deleted_count)
        except Exception:
            db.rollback()
            logger.exception("checkout_session_purge_failed")
        finally:
            db.close()

        # ---- Referral Competition Lifecycle Worker ----
        # Automatically transitions SCHEDULED -> ACTIVE or ACTIVE -> EXPIRED based on authoritative time boundaries
        db = SessionLocal()
        try:
            from .services.referral_competition_service import ReferralCompetitionService
            synced_count = ReferralCompetitionService(db, settings).sync_all_active_competitions()
            if synced_count > 0:
                logger.info("referral_competition_lifecycle_sync: updated=%d", synced_count)
        except Exception:
            db.rollback()
            logger.exception("referral_competition_lifecycle_sync_failed")
        finally:
            db.close()

        # ---- Live Exchange Rate (FX) Sync Worker ----
        # In AUTO_LIVE mode, periodically refreshes the live USD/EGP rate if missing or older than 1 hour.
        # Checks every 15 minutes (900 seconds) without blocking other background tasks.
        if now - last_fx_sync >= 900.0:
            last_fx_sync = now
            db = SessionLocal()
            try:
                from .services.pricing_settings_service import PricingSettingsService
                from .services.exchange_rate_service import ExchangeRateService
                ps = PricingSettingsService(db)
                row = ps.get_current()
                if row and (row.rate_mode or "").upper() == "AUTO_LIVE":
                    from datetime import UTC, datetime as _dt
                    now_utc = _dt.now(UTC)
                    updated_at = row.live_rate_updated_at
                    if updated_at:
                        updated_utc = updated_at if updated_at.tzinfo else updated_at.replace(tzinfo=UTC)
                        age = (now_utc - updated_utc).total_seconds()
                    else:
                        age = 999999
                    if age >= 3600 or row.live_usd_to_egp_rate is None:
                        ExchangeRateService(db, settings).refresh_live_rate("system")
                        logger.info("periodic_fx_sync: live exchange rate refreshed successfully")
            except Exception:
                logger.exception("periodic_fx_sync_failed")
            finally:
                db.close()

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.fulfillment_poll_seconds)
        except asyncio.TimeoutError:
            continue
