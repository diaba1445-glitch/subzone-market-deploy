"""app/services/broadcast_draft_service.py

Service governing automated broadcast message creation, preset template customization,
event coalescing (data freshness), and admin approval workflow.
"""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import AdminAuditLog, AdminUser, BroadcastDraft, BroadcastPreset, Category, Product, User
from ..pricing import money
from ..services.admin_audit import log_admin_audit
from ..telegram import TelegramApiError, TelegramClient, get_bot_username

logger = logging.getLogger(__name__)

# Canonical default templates
DEFAULT_PRESETS: dict[str, dict[str, str]] = {
    "NEW_PRODUCT": {
        "name": "New Product Launch",
        "template_text": (
            "🚀 <b>NEW ARRIVAL IN STORE!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "We are excited to announce that <b>{product_name}</b> is now available in our store!\n\n"
            "💰 <b>Price:</b> <b>{current_price} {currency}</b>\n"
            "📦 <b>Category:</b> {category_name}\n"
            "⚡ <b>Delivery:</b> {delivery_type}\n"
            "🟢 <b>Available:</b> {available_stock}\n\n"
            "<i>Tap below to grab yours immediately!</i>"
        ),
        "button_text_template": "🛒 Order Now ({current_price} {currency})",
    },
    "PRICE_DROP": {
        "name": "Price Drop Alert",
        "template_text": (
            "🔥 <b>PRICE DROP ALERT!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "Great news! The price for <b>{product_name}</b> has just been reduced!\n\n"
            "💰 <b>Price:</b> <s>{old_price} {currency}</s> ➡️ <b>{current_price} {currency}</b> ({discount_percent}% OFF)\n"
            "📦 <b>Category:</b> {category_name}\n"
            "⚡ <b>Delivery:</b> {delivery_type}\n"
            "🟢 <b>Available:</b> {available_stock}\n\n"
            "<i>Limited time pricing — grab it before stock runs out!</i>"
        ),
        "button_text_template": "🔥 Get Deal ({current_price} {currency})",
    },
    "BACK_IN_STOCK": {
        "name": "Back In Stock Alert",
        "template_text": (
            "⚡ <b>BACK IN STOCK!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "By popular demand, <b>{product_name}</b> is back in stock and ready for delivery!\n\n"
            "💰 <b>Price:</b> <b>{current_price} {currency}</b>\n"
            "📦 <b>Category:</b> {category_name}\n"
            "⚡ <b>Delivery:</b> {delivery_type}\n"
            "🟢 <b>Available:</b> {available_stock}\n\n"
            "<i>Available now with instant processing!</i>"
        ),
        "button_text_template": "⚡ Order Now ({current_price} {currency})",
    },
    "PROMOTION": {
        "name": "Special Promotion",
        "template_text": (
            "🎉 <b>SPECIAL ANNOUNCEMENT</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "{promotion_text}\n\n"
            "<i>Browse our full catalog in the bot menu!</i>"
        ),
        "button_text_template": "🛍️ Browse Store",
    },
}


class BroadcastDraftService:
    """Manages preset broadcast templates and the lifecycle of approval-gated drafts."""

    def __init__(self, db: Session, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or get_settings()

    def get_or_create_default_presets(self) -> list[BroadcastPreset]:
        """Ensure all standard preset templates exist in database with defaults."""
        presets = list(self.db.scalars(select(BroadcastPreset).order_by(BroadcastPreset.id.asc())))
        existing_types = {p.event_type for p in presets}

        created = False
        updated = False
        for event_type, data in DEFAULT_PRESETS.items():
            if event_type not in existing_types:
                p = BroadcastPreset(
                    event_type=event_type,
                    name=data["name"],
                    template_text=data["template_text"],
                    button_text_template=data["button_text_template"],
                    is_enabled=True,
                )
                self.db.add(p)
                created = True
            else:
                p = next((x for x in presets if x.event_type == event_type), None)
                if (
                    p
                    and "{available_stock}" not in p.template_text
                    and "{available_quantity}" not in p.template_text
                    and "{stock_amount}" not in p.template_text
                ):
                    if "{delivery_type}\n\n" in p.template_text:
                        p.template_text = p.template_text.replace(
                            "{delivery_type}\n\n",
                            "{delivery_type}\n🟢 <b>Available:</b> {available_stock}\n\n",
                        )
                        updated = True
                    elif "{delivery_type}\n" in p.template_text:
                        p.template_text = p.template_text.replace(
                            "{delivery_type}\n",
                            "{delivery_type}\n🟢 <b>Available:</b> {available_stock}\n",
                        )
                        updated = True

        if created or updated:
            self.db.commit()
            presets = list(self.db.scalars(select(BroadcastPreset).order_by(BroadcastPreset.id.asc())))

        return presets

    def get_preset(self, event_type: str) -> BroadcastPreset | None:
        """Fetch a specific preset by event_type, seeding defaults if needed."""
        preset = self.db.scalar(select(BroadcastPreset).where(BroadcastPreset.event_type == event_type))
        if preset is None and event_type in DEFAULT_PRESETS:
            self.get_or_create_default_presets()
            preset = self.db.scalar(select(BroadcastPreset).where(BroadcastPreset.event_type == event_type))
        return preset

    def update_preset(
        self,
        event_type: str,
        name: str | None = None,
        template_text: str | None = None,
        button_text_template: str | None = None,
        is_enabled: bool | None = None,
    ) -> BroadcastPreset:
        """Update customized copy or enabled status for a preset."""
        preset = self.get_preset(event_type)
        if preset is None:
            raise ValueError(f"Preset for {event_type} not found")

        if name is not None:
            preset.name = name.strip()
        if template_text is not None:
            preset.template_text = template_text.strip()
        if button_text_template is not None:
            preset.button_text_template = button_text_template.strip()
        if is_enabled is not None:
            preset.is_enabled = is_enabled

        self.db.commit()
        self.db.refresh(preset)
        return preset

    def reset_preset(self, event_type: str) -> BroadcastPreset:
        """Reset a preset template to canonical default copy."""
        defaults = DEFAULT_PRESETS.get(event_type)
        if not defaults:
            raise ValueError(f"Unknown preset event_type: {event_type}")

        preset = self.get_preset(event_type)
        if preset:
            preset.name = defaults["name"]
            preset.template_text = defaults["template_text"]
            preset.button_text_template = defaults["button_text_template"]
            self.db.commit()
            self.db.refresh(preset)
            return preset

        # If didn't exist, create it
        p = BroadcastPreset(
            event_type=event_type,
            name=defaults["name"],
            template_text=defaults["template_text"],
            button_text_template=defaults["button_text_template"],
            is_enabled=True,
        )
        self.db.add(p)
        self.db.commit()
        self.db.refresh(p)
        return p

    # -----------------------------------------------------------------------
    # Template Interpolation
    # -----------------------------------------------------------------------

    def _render(self, template: str, context: dict[str, Any]) -> str:
        """Safely interpolate context variables into template string."""
        text = template
        for k, v in context.items():
            text = text.replace(f"{{{k}}}", str(v))
        return text

    def _get_product_available_quantity(self, product: Product) -> int:
        """Calculate effective available stock for broadcast presentation."""
        if not product.is_active or not product.store_visible or not product.availability:
            return 0
        if product.stock_override is not None:
            return max(0, product.stock_override)
        try:
            from .effective_capacity import EffectiveCapacityService

            effective_svc = EffectiveCapacityService(self.db, self.settings)
            cap = effective_svc.get_effective_capacity(product, live=False)
            if cap and cap.is_purchasable:
                return max(0, cap.effective_quantity)
            return 0
        except Exception as exc:
            logger.warning("broadcast_calculate_stock_failed product_id=%s exc=%s", product.id, exc)
            return 1 if product.availability else 0

    def _get_product_context(
        self,
        product: Product,
        old_price: Decimal | None = None,
        promotion_text: str | None = None,
    ) -> dict[str, Any]:
        category_name = "General"
        if product.category_id:
            cat = self.db.get(Category, product.category_id)
            if cat:
                category_name = cat.name

        current_price = product.customer_price or Decimal("0.00")
        currency = product.currency or "EGP"

        discount_percent = 0
        if old_price is not None and old_price > current_price and old_price > 0:
            discount_percent = round(float((old_price - current_price) / old_price * 100))

        delivery_type_display = "Instant Delivery"
        if getattr(product, "delivery_type", None) == "manual":
            delivery_type_display = "Manual Delivery"

        avail_qty = self._get_product_available_quantity(product)
        if avail_qty >= 1_000_000:
            available_stock_display = "In Stock"
        elif avail_qty > 0:
            available_stock_display = f"{avail_qty} in stock"
        else:
            available_stock_display = "Out of Stock"

        miniapp_url = self.settings.get_effective_miniapp_url()
        bot_username = self._get_bot_username()

        if miniapp_url:
            separator = "&" if "?" in miniapp_url else "?"
            deep_link = f"{miniapp_url}{separator}product_id={product.id}"
            store_link = miniapp_url
        else:
            deep_link = f"https://t.me/{bot_username}?start=prod_{product.id}" if bot_username else "https://t.me/"
            store_link = f"https://t.me/{bot_username}?start=store" if bot_username else "https://t.me/"

        # Product image: prioritizes explicit product cover image, with automatic platform visual fallback
        image_url = product.broadcast_image_url

        return {
            "product_name": product.display_name,
            "current_price": f"{current_price:.2f}",
            "old_price": f"{old_price:.2f}" if old_price is not None else f"{current_price:.2f}",
            "currency": currency,
            "discount_percent": discount_percent,
            "category_name": category_name,
            "delivery_type": delivery_type_display,
            "available_stock": available_stock_display,
            "available_quantity": avail_qty,
            "stock_amount": avail_qty,
            "promotion_text": promotion_text or "",
            "deep_link": deep_link,
            "store_link": store_link,
            "image_url": image_url,
        }

    def _get_bot_username(self) -> str:
        """Helper to get bot username from settings or environment."""
        return get_bot_username(self.settings)

    # -----------------------------------------------------------------------
    # Event Handlers (Trigger Hooks)
    # -----------------------------------------------------------------------

    def on_product_created(self, product: Product) -> BroadcastDraft | None:
        """Triggered when a new product is added and made visible in store."""
        if not product.is_active or not product.store_visible:
            return None

        preset = self.get_preset("NEW_PRODUCT")
        if not preset or not preset.is_enabled:
            return None

        # Check for existing pending draft for this product to avoid duplicates
        existing = self.db.scalar(
            select(BroadcastDraft).where(
                BroadcastDraft.product_id == product.id,
                BroadcastDraft.status == "PENDING_APPROVAL",
            )
        )

        ctx = self._get_product_context(product)
        msg_text = self._render(preset.template_text, ctx)
        btn_text = self._render(preset.button_text_template, ctx)

        if existing:
            # Update in-place
            existing.event_type = "NEW_PRODUCT"
            existing.message_text = msg_text
            existing.button_text = btn_text
            existing.button_url = ctx["deep_link"]
            existing.image_url = ctx["image_url"]
            existing.snapshot_data = {
                "product_name": product.display_name,
                "current_price": str(product.customer_price),
                "category_id": product.category_id,
                "available_stock": ctx["available_quantity"],
            }
            existing.updated_at = datetime.now(UTC)
            self.db.commit()
            self.db.refresh(existing)
            logger.info("Updated existing pending draft for product %s (NEW_PRODUCT)", product.id)
            return existing

        draft = BroadcastDraft(
            event_type="NEW_PRODUCT",
            product_id=product.id,
            status="PENDING_APPROVAL",
            message_text=msg_text,
            image_url=ctx["image_url"],
            button_text=btn_text,
            button_url=ctx["deep_link"],
            snapshot_data={
                "product_name": product.display_name,
                "current_price": str(product.customer_price),
                "category_id": product.category_id,
                "available_stock": ctx["available_quantity"],
            },
        )
        self.db.add(draft)
        self.db.commit()
        self.db.refresh(draft)
        logger.info("Created new broadcast draft #%s for product %s (NEW_PRODUCT)", draft.id, product.id)
        return draft

    def on_price_changed(
        self, product: Product, old_price: Decimal, new_price: Decimal
    ) -> BroadcastDraft | None:
        """Triggered when customer price is reduced."""
        if not product.is_active or not product.store_visible:
            return None

        # Only trigger for price DROPS
        if new_price >= old_price:
            return None

        preset = self.get_preset("PRICE_DROP")
        if not preset or not preset.is_enabled:
            return None

        ctx = self._get_product_context(product, old_price=old_price)
        msg_text = self._render(preset.template_text, ctx)
        btn_text = self._render(preset.button_text_template, ctx)

        # Freshness / Coalescing Gate: Update existing pending draft if one exists
        existing = self.db.scalar(
            select(BroadcastDraft).where(
                BroadcastDraft.product_id == product.id,
                BroadcastDraft.status == "PENDING_APPROVAL",
            )
        )

        if existing:
            existing.event_type = "PRICE_DROP"
            existing.message_text = msg_text
            existing.button_text = btn_text
            existing.button_url = ctx["deep_link"]
            existing.image_url = ctx["image_url"] or existing.image_url
            existing.snapshot_data = {
                "product_name": product.display_name,
                "old_price": str(old_price),
                "new_price": str(new_price),
                "discount_percent": ctx["discount_percent"],
                "category_id": product.category_id,
                "available_stock": ctx["available_quantity"],
            }
            existing.updated_at = datetime.now(UTC)
            self.db.commit()
            self.db.refresh(existing)
            logger.info("Updated pending draft #%s with new price drop: %s -> %s", existing.id, old_price, new_price)
            return existing

        draft = BroadcastDraft(
            event_type="PRICE_DROP",
            product_id=product.id,
            status="PENDING_APPROVAL",
            message_text=msg_text,
            image_url=ctx["image_url"],
            button_text=btn_text,
            button_url=ctx["deep_link"],
            snapshot_data={
                "product_name": product.display_name,
                "old_price": str(old_price),
                "new_price": str(new_price),
                "discount_percent": ctx["discount_percent"],
                "category_id": product.category_id,
                "available_stock": ctx["available_quantity"],
            },
        )
        self.db.add(draft)
        self.db.commit()
        self.db.refresh(draft)
        logger.info("Created PRICE_DROP broadcast draft #%s for product %s", draft.id, product.id)
        return draft

    def on_stock_replenished(self, product: Product) -> BroadcastDraft | None:
        """Triggered when a previously unavailable product becomes available."""
        if not product.is_active or not product.store_visible or not product.availability:
            return None

        preset = self.get_preset("BACK_IN_STOCK")
        if not preset or not preset.is_enabled:
            return None

        ctx = self._get_product_context(product)
        msg_text = self._render(preset.template_text, ctx)
        btn_text = self._render(preset.button_text_template, ctx)

        existing = self.db.scalar(
            select(BroadcastDraft).where(
                BroadcastDraft.product_id == product.id,
                BroadcastDraft.status == "PENDING_APPROVAL",
            )
        )

        if existing:
            existing.event_type = "BACK_IN_STOCK"
            existing.message_text = msg_text
            existing.button_text = btn_text
            existing.button_url = ctx["deep_link"]
            existing.image_url = ctx["image_url"] or existing.image_url
            existing.snapshot_data = {
                "product_name": product.display_name,
                "current_price": str(product.customer_price),
                "restocked_at": datetime.now(UTC).isoformat(),
                "available_stock": ctx["available_quantity"],
            }
            existing.updated_at = datetime.now(UTC)
            self.db.commit()
            self.db.refresh(existing)
            return existing

        draft = BroadcastDraft(
            event_type="BACK_IN_STOCK",
            product_id=product.id,
            status="PENDING_APPROVAL",
            message_text=msg_text,
            image_url=ctx["image_url"],
            button_text=btn_text,
            button_url=ctx["deep_link"],
            snapshot_data={
                "product_name": product.display_name,
                "current_price": str(product.customer_price),
                "restocked_at": datetime.now(UTC).isoformat(),
                "available_stock": ctx["available_quantity"],
            },
        )
        self.db.add(draft)
        self.db.commit()
        self.db.refresh(draft)
        return draft

    def on_promotion_updated(self, promo_text: str) -> BroadcastDraft | None:
        """Triggered when the promotions banner is updated."""
        preset = self.get_preset("PROMOTION")
        if not preset or not preset.is_enabled:
            return None

        miniapp_url = self.settings.get_effective_miniapp_url()
        bot_username = self._get_bot_username()
        store_link = miniapp_url if miniapp_url else (f"https://t.me/{bot_username}?start=store" if bot_username else "https://t.me/")

        ctx = {
            "promotion_text": promo_text.strip(),
            "store_link": store_link,
            "deep_link": store_link,
        }
        msg_text = self._render(preset.template_text, ctx)
        btn_text = self._render(preset.button_text_template, ctx)

        existing = self.db.scalar(
            select(BroadcastDraft).where(
                BroadcastDraft.event_type == "PROMOTION",
                BroadcastDraft.status == "PENDING_APPROVAL",
            )
        )

        if existing:
            existing.message_text = msg_text
            existing.button_text = btn_text
            existing.button_url = store_link
            existing.snapshot_data = {"promo_text": promo_text[:200]}
            existing.updated_at = datetime.now(UTC)
            self.db.commit()
            self.db.refresh(existing)
            return existing

        draft = BroadcastDraft(
            event_type="PROMOTION",
            product_id=None,
            status="PENDING_APPROVAL",
            message_text=msg_text,
            button_text=btn_text,
            button_url=store_link,
            snapshot_data={"promo_text": promo_text[:200]},
        )
        self.db.add(draft)
        self.db.commit()
        self.db.refresh(draft)
        return draft

    def on_product_archived_or_hidden(self, product_id: int) -> int:
        """Retire/supersede any pending drafts for an archived or hidden product."""
        pending_drafts = list(
            self.db.scalars(
                select(BroadcastDraft).where(
                    BroadcastDraft.product_id == product_id,
                    BroadcastDraft.status == "PENDING_APPROVAL",
                )
            )
        )
        for draft in pending_drafts:
            draft.status = "SUPERSEDED"
            data = draft.snapshot_data or {}
            data["superseded_reason"] = "Product archived or hidden"
            draft.snapshot_data = data
            draft.updated_at = datetime.now(UTC)

        if pending_drafts:
            self.db.commit()
            logger.info("Superseded %s pending drafts for product %s", len(pending_drafts), product_id)
        return len(pending_drafts)

    # -----------------------------------------------------------------------
    # Admin Operations
    # -----------------------------------------------------------------------

    def refresh_draft(self, draft_id: int) -> BroadcastDraft:
        """Re-evaluate live product data and re-render template for a draft."""
        draft = self.db.get(BroadcastDraft, draft_id)
        if not draft:
            raise ValueError(f"Draft {draft_id} not found")

        if not draft.product_id:
            # Cannot re-render without linked product (e.g. general promotion)
            draft.updated_at = datetime.now(UTC)
            self.db.commit()
            return draft

        product = self.db.get(Product, draft.product_id)
        if not product or not product.is_active or not product.store_visible:
            draft.status = "SUPERSEDED"
            data = draft.snapshot_data or {}
            data["superseded_reason"] = "Product no longer active or visible"
            draft.snapshot_data = data
            self.db.commit()
            self.db.refresh(draft)
            return draft

        preset = self.get_preset(draft.event_type)
        if not preset:
            return draft

        # Extract old price if this was a price drop
        old_price = None
        snap = draft.snapshot_data or {}
        if snap.get("old_price"):
            try:
                old_price = Decimal(str(snap["old_price"]))
            except Exception:
                pass

        ctx = self._get_product_context(product, old_price=old_price)
        draft.message_text = self._render(preset.template_text, ctx)
        draft.button_text = self._render(preset.button_text_template, ctx)
        draft.button_url = ctx["deep_link"]
        draft.image_url = ctx["image_url"]

        snap["current_price"] = str(product.customer_price)
        snap["product_name"] = product.display_name
        snap["available_stock"] = ctx["available_quantity"]
        draft.snapshot_data = snap
        draft.updated_at = datetime.now(UTC)
        self.db.commit()
        self.db.refresh(draft)
        return draft

    def approve_and_send(
        self,
        draft_id: int,
        admin_user: AdminUser,
        client_ip: str = "unknown",
    ) -> dict[str, Any]:
        """Validate live product parity, execute mass broadcast, update status, and log audit."""
        draft = self.db.get(BroadcastDraft, draft_id)
        if not draft:
            raise ValueError(f"Draft {draft_id} not found")
        if draft.status != "PENDING_APPROVAL":
            raise ValueError(f"Draft {draft_id} cannot be approved (status: {draft.status})")

        # Sanity check if linked to a product
        if draft.product_id:
            product = self.db.get(Product, draft.product_id)
            if not product or not product.is_active or not product.store_visible:
                draft.status = "SUPERSEDED"
                self.db.commit()
                raise ValueError("Product is no longer active or visible in store. Draft was superseded.")

        # Audience list
        user_ids = list(
            self.db.scalars(
                select(User.telegram_user_id)
                .where(User.telegram_user_id.is_not(None))
                .distinct()
            )
        )
        total = len(user_ids)
        if total == 0:
            draft.status = "SENT"
            draft.reviewed_at = datetime.now(UTC)
            draft.reviewed_by = admin_user.id
            draft.sent_stats = {"total": 0, "sent": 0, "failed": 0}
            self.db.commit()
            return {"success": True, "total": 0, "sent": 0, "failed": 0}

        # Reply markup
        reply_markup = None
        if draft.button_text and draft.button_url:
            clean_text = draft.button_text.strip()
            clean_url = draft.button_url.strip()
            miniapp_base = self.settings.get_effective_miniapp_url()
            if miniapp_base:
                import re
                m = re.search(r"[?&](?:start|startapp)=prod_(\d+)", clean_url)
                if m:
                    clean_url = f"{miniapp_base}?product_id={m.group(1)}"
            if clean_url.startswith("https://") and not clean_url.startswith("https://t.me/"):
                button_obj = {"text": clean_text, "web_app": {"url": clean_url}}
            else:
                button_obj = {"text": clean_text, "url": clean_url}
            reply_markup = {
                "inline_keyboard": [[button_obj]]
            }

        tg_client = TelegramClient(self.settings)
        sent_count = 0
        fail_count = 0
        photo_payload = draft.image_url.strip() if draft.image_url else None
        if not photo_payload and draft.product_id:
            product = self.db.get(Product, draft.product_id)
            if product and product.broadcast_image_url:
                photo_payload = product.broadcast_image_url.strip()
                draft.image_url = photo_payload
                self.db.commit()
        photo_fallback_text = False

        for target_id in user_ids:
            try:
                if photo_payload and not photo_fallback_text:
                    try:
                        tg_client.send_photo(
                            target_id,
                            photo=photo_payload,
                            caption=draft.message_text,
                            reply_markup=reply_markup,
                        )
                    except Exception as photo_err:
                        err_str = str(photo_err)
                        if "failed to get HTTP URL content" in err_str or "404" in err_str or "not found" in err_str.lower():
                            logger.warning("Draft broadcast photo failed for target %s, falling back to text: %s", target_id, photo_err)
                            photo_fallback_text = True
                            tg_client.send_message(
                                target_id,
                                text=draft.message_text,
                                reply_markup=reply_markup,
                            )
                        else:
                            raise
                else:
                    tg_client.send_message(
                        target_id,
                        text=draft.message_text,
                        reply_markup=reply_markup,
                    )
                sent_count += 1
            except TelegramApiError as exc:
                logger.warning("broadcast_draft_failed target=%s exc=%s", target_id, exc)
                fail_count += 1
            except Exception as exc:
                logger.error("broadcast_draft_error target=%s exc=%s", target_id, exc, exc_info=True)
                fail_count += 1

            # Pacing (~25 msgs/sec)
            time.sleep(0.04)

        # Mark sent
        draft.status = "SENT"
        draft.reviewed_at = datetime.now(UTC)
        draft.reviewed_by = admin_user.id
        draft.sent_stats = {
            "total": total,
            "sent": sent_count,
            "failed": fail_count,
        }
        self.db.commit()
        self.db.refresh(draft)

        # Log admin audit
        log_admin_audit(
            db=self.db,
            action="ADMIN_BROADCAST_APPROVED",
            admin_user_id=admin_user.id,
            resource_type="broadcast_draft",
            resource_id=str(draft.id),
            details={
                "draft_id": draft.id,
                "event_type": draft.event_type,
                "product_id": draft.product_id,
                "total": total,
                "sent": sent_count,
                "failed": fail_count,
            },
            ip_address=client_ip,
        )

        return {
            "success": True,
            "draft_id": draft.id,
            "total": total,
            "sent": sent_count,
            "failed": fail_count,
        }
