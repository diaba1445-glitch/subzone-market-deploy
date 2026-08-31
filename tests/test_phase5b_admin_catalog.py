"""
Phase 5B — Admin Provider Catalog Management Tests.

Covers every point from the 13-item implementation checklist:
1.  Admin access — all catmgr callbacks require admin
2.  Provider isolation — InsightX and Reseller products never mixed
3.  Callback parsing — malformed/short callbacks fall back safely
4.  Product list — includes hidden, unavailable; deterministic order
5.  Status indicators — correct precedence
6.  Product detail — shows correct fields; never exposes credentials
7.  Publish flow — ownership check, AuditLog, unavailable warning
8.  Unpublish flow — ownership check, AuditLog
9.  team_invite confirmation gate — no mutation without confirm
10. team_invite cancel — no mutation
11. Unavailable product warning on publish
12. Back navigation / page preservation
13. Customer store unchanged
14. /catalog_audit completely removed
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.config import Settings
from app.models import AuditLog, Category, Product, Provider
from app.telegram import TelegramBot
from tests.test_telegram_ui import MockTelegramClient


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def bot_setup(db):
    settings = Settings(
        telegram_bot_token="test:token",
        admin_telegram_ids=[1001],
        markup_percent="20.0",
        min_profit_egp="0.0",
        gateway_fee_percent="2.0",
        gateway_minimum_price_egp="5.0",
        risk_reserve_egp="0.0",
    )
    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)
    return settings, client, bot, db


def _make_provider(db, slug: str, name: str, provider_id: int) -> Provider:
    prov = Provider(id=provider_id, slug=slug, name=name, is_active=True)
    db.add(prov)
    db.flush()
    return prov


def _make_product(
    db,
    provider,
    name: str = "Test Product",
    price=None,
    available: bool = True,
    visible: bool = True,
    product_type: str = "cdk",
    supplier_id: str | None = None,
):
    if price is None:
        price = Decimal("100.00")
    cat = db.scalar(select(Category))
    if cat is None:
        cat = Category(slug="test", name="Test")
        db.add(cat)
        db.flush()
    meta = {}
    if product_type != "cdk":
        meta = {"supplier_raw": {"reseller_product_type": product_type}}
    p = Product(
        provider_id=provider.id,
        supplier_product_id=supplier_id or f"sup-{name[:8]}",
        name=name,
        category=cat,
        supplier_cost=Decimal("50.00"),
        customer_price=price,
        suggested_price=price,
        currency="EGP",
        availability=available,
        store_visible=visible,
        is_active=True,
        product_metadata=meta,
    )
    db.add(p)
    db.flush()
    return p


def _callback(bot, user_id: int, data: str, msg_id: int = 10) -> None:
    bot.handle_update({
        "update_id": 1,
        "callback_query": {
            "id": "cb1",
            "from": {"id": user_id},
            "message": {"message_id": msg_id, "chat": {"id": user_id}},
            "data": data,
        },
    })


def _last_message(client) -> dict:
    if client.edited_messages:
        return client.edited_messages[-1]
    return client.sent_messages[-1]


def _msg_content(client) -> str:
    """Return a single string combining the message text AND all inline button
    labels, so tests can search for product names regardless of which field
    the renderer placed them in."""
    msg = _last_message(client)
    parts = [msg.get("text") or ""]
    kb = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
    for row in kb:
        for btn in row:
            parts.append(btn.get("text") or "")
    return " | ".join(parts)


# ---------------------------------------------------------------------------
# 1. Admin Access
# ---------------------------------------------------------------------------

class TestAdminAccess:
    def test_catmgr_non_admin_ignored(self, bot_setup):
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, prov)
        db.commit()
        _callback(bot, 9999, "admin:catmgr")
        if client.sent_messages or client.edited_messages:
            last = _last_message(client)
            assert "Provider Catalog" not in last.get("text", "")

    def test_catmgr_pub_non_admin_no_mutation(self, bot_setup):
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, prov, visible=False)
        db.commit()
        _callback(bot, 9999, f"admin:catmgr_pub:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is False

    def test_catmgr_hide_non_admin_no_mutation(self, bot_setup):
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, prov, visible=True)
        db.commit()
        _callback(bot, 9999, f"admin:catmgr_hide:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is True

    def test_admin_menu_has_catalog_button(self, bot_setup):
        _, client, bot, db = bot_setup
        bot.handle_update({
            "update_id": 1,
            "message": {"message_id": 1, "chat": {"id": 1001}, "from": {"id": 1001}, "text": "/admin"},
        })
        msg = client.sent_messages[-1]
        all_cb = [btn["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for btn in row]
        assert "admin:catmgr" in all_cb


# ---------------------------------------------------------------------------
# 2. Provider Isolation
# ---------------------------------------------------------------------------

class TestProviderIsolation:
    def test_insightx_products_only_under_insightx(self, bot_setup):
        _, client, bot, db = bot_setup
        ix  = _make_provider(db, "insightx", "InsightX", 1)
        res = _make_provider(db, "reseller",  "Reseller",  2)
        _make_product(db, ix,  name="InsightX Product")
        _make_product(db, res, name="Reseller Product")
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        content = _msg_content(client)
        assert "InsightX Product" in content
        assert "Reseller Product" not in content

    def test_reseller_products_only_under_reseller(self, bot_setup):
        _, client, bot, db = bot_setup
        ix  = _make_provider(db, "insightx", "InsightX", 1)
        res = _make_provider(db, "reseller",  "Reseller",  2)
        _make_product(db, ix,  name="InsightX Product")
        _make_product(db, res, name="Reseller Product")
        db.commit()
        _callback(bot, 1001, "admin:catmgr:reseller:1")
        content = _msg_content(client)
        assert "Reseller Product" in content
        assert "InsightX Product" not in content

    def test_provider_selection_shows_all_providers(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        _make_provider(db, "reseller", "Reseller", 2)
        db.commit()
        _callback(bot, 1001, "admin:catmgr")
        content = _msg_content(client)
        assert "InsightX" in content
        assert "Reseller" in content

    def test_publish_insightx_product_via_reseller_slug_rejected(self, bot_setup):
        _, client, bot, db = bot_setup
        ix  = _make_provider(db, "insightx", "InsightX", 1)
        _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, ix, visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is False
        msg = _last_message(client)
        text = msg["text"].lower()
        assert "mismatch" in text or "not found" in text

    def test_hide_reseller_product_via_insightx_slug_rejected(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, visible=True)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_hide:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is True


# ---------------------------------------------------------------------------
# 3. Callback Parsing Safety
# ---------------------------------------------------------------------------

class TestCallbackParsingSafety:
    def test_malformed_slug_page_callback_falls_back(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx")  # missing page
        msg = _last_message(client)
        assert "Catalog" in msg["text"]

    def test_malformed_prod_callback_falls_back(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        _callback(bot, 1001, "admin:catmgr_prod:abc:insightx")  # non-int, missing page
        msg = _last_message(client)
        assert "Catalog" in msg["text"]

    def test_unknown_product_id_returns_error(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "reseller", "Reseller", 2)
        db.commit()
        _callback(bot, 1001, "admin:catmgr_pub:99999:reseller:1")
        msg = _last_message(client)
        text = msg["text"].lower()
        assert "not found" in text or "mismatch" in text

    def test_unknown_provider_slug_in_product_list(self, bot_setup):
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, 1001, "admin:catmgr:nonexistent:1")
        msg = _last_message(client)
        assert "Unknown" in msg["text"] or "inactive" in msg["text"].lower()

    def test_pub_confirm_prefix_routed_before_pub(self, bot_setup):
        """admin:catmgr_pub_confirm: must NOT match admin:catmgr_pub: route."""
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, product_type="team_invite", visible=False)
        db.commit()
        # confirm path should publish directly without warning
        _callback(bot, 1001, f"admin:catmgr_pub_confirm:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is True

    def test_negative_page_clamped_to_one(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, ix)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:-5")
        # Should not crash and should show some InsightX-related content
        content = _msg_content(client)
        assert "InsightX" in content


# ---------------------------------------------------------------------------
# 4. Product List Completeness
# ---------------------------------------------------------------------------

class TestProductListCompleteness:
    def test_list_includes_hidden_products(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, ix, name="Visible Product",  visible=True)
        _make_product(db, ix, name="Hidden Product",   visible=False)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        assert "Hidden Product" in _msg_content(client)

    def test_list_includes_unavailable_products(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, ix, name="Available Product",   available=True)
        _make_product(db, ix, name="Unavailable Product", available=False)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        assert "Unavailable Product" in _msg_content(client)

    def test_empty_provider_catalog_shows_message(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        msg = _last_message(client)
        assert "No products" in msg["text"]

    def test_list_does_not_expose_secrets(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        p = _make_product(db, ix)
        p.product_metadata = {"supplier_raw": {"api_key": "SECRET123"}, "token": "BEARER_XYZ"}
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        content = _msg_content(client)
        assert "SECRET123" not in content
        assert "BEARER_XYZ" not in content


# ---------------------------------------------------------------------------
# 5. Status Indicators
# ---------------------------------------------------------------------------

class TestStatusIndicators:
    def test_visible_available_shows_checkmark(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, ix, visible=True, available=True, product_type="cdk")
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        assert "\u2705" in _msg_content(client)  # \u2705

    def test_visible_unavailable_shows_warning(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, ix, visible=True, available=False)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        assert "\u26a0\ufe0f" in _msg_content(client)  # \u26a0\ufe0f

    def test_hidden_cdk_shows_hidden_icon(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, ix, name="HiddenCDK", visible=False, product_type="cdk", available=True)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        assert "\U0001f648" in _msg_content(client)  # \U0001f648

    def test_hidden_cdk_unavailable_shows_combined_icon(self, bot_setup):
        """Hidden CDK that is also unavailable must show 🙈⚠️."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, ix, visible=False, available=False, product_type="cdk")
        db.commit()
        _callback(bot, 1001, "admin:catmgr:insightx:1")
        content = _msg_content(client)
        assert "\U0001f648" in content and "\u26a0\ufe0f" in content  # 🙈 and ⚠️

    def test_hidden_team_invite_shows_lock_icon(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        _make_product(db, res, visible=False, product_type="team_invite", available=True)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:reseller:1")
        assert "\U0001f512" in _msg_content(client)  # \U0001f512

    def test_hidden_team_invite_unavailable_shows_combined_icon(self, bot_setup):
        """Hidden team_invite that is also unavailable must show 🔒⚠️."""
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        _make_product(db, res, visible=False, product_type="team_invite", available=False)
        db.commit()
        _callback(bot, 1001, "admin:catmgr:reseller:1")
        content = _msg_content(client)
        assert "\U0001f512" in content and "\u26a0\ufe0f" in content  # 🔒 and ⚠️

    def test_status_icon_static_method_precedence(self):
        class FakeProd:
            def __init__(self, visible, available):
                self.store_visible = visible
                self.availability  = available
                self.product_metadata = {}
        # All 6 distinct states
        assert TelegramBot._catmgr_status_icon(FakeProd(False, False), "team_invite") == "\U0001f512\u26a0\ufe0f"  # 🔒⚠️
        assert TelegramBot._catmgr_status_icon(FakeProd(False, True),  "team_invite") == "\U0001f512"           # 🔒
        assert TelegramBot._catmgr_status_icon(FakeProd(False, False), "cdk")         == "\U0001f648\u26a0\ufe0f" # 🙈⚠️
        assert TelegramBot._catmgr_status_icon(FakeProd(False, True),  "cdk")         == "\U0001f648"           # 🙈
        assert TelegramBot._catmgr_status_icon(FakeProd(True,  False), "cdk")         == "\u26a0\ufe0f"          # ⚠️
        assert TelegramBot._catmgr_status_icon(FakeProd(True,  True),  "cdk")         == "\u2705"                # ✅
        assert TelegramBot._catmgr_status_icon(FakeProd(True,  True),  "team_invite") == "\u2705"                # ✅


# ---------------------------------------------------------------------------
# 6. Product Detail
# ---------------------------------------------------------------------------

class TestProductDetail:
    def test_detail_shows_name_provider_price_and_status(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, name="Gemini AI", price=Decimal("250.00"),
                             available=True, visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_prod:{prod.id}:reseller:1")
        t = _last_message(client)["text"]
        assert "Gemini AI" in t
        assert "Reseller" in t
        assert "250" in t
        assert "\U0001f648" in t or "Hidden" in t  # 🙈

    def test_detail_shows_team_invite_label(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, name="Adobe", product_type="team_invite", visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_prod:{prod.id}:reseller:1")
        t = _last_message(client)["text"]
        assert "team_invite" in t
        assert "\U0001f512" in t or "buyer inputs" in t  # 🔒

    def test_detail_never_exposes_api_key(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix)
        prod.product_metadata = {"supplier_raw": {"api_key": "secret_key_xyz"}}
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_prod:{prod.id}:insightx:1")
        assert "secret_key_xyz" not in _last_message(client)["text"]

    def test_detail_unknown_product_shows_error(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "reseller", "Reseller", 2)
        db.commit()
        _callback(bot, 1001, "admin:catmgr_prod:99999:reseller:1")
        t = _last_message(client)["text"].lower()
        assert "not found" in t or "mismatch" in t

    def test_detail_visible_product_shows_remove_button(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, visible=True)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_prod:{prod.id}:insightx:1")
        msg = _last_message(client)
        cbs = [b["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for b in row]
        assert any("catmgr_hide" in c for c in cbs)
        assert not any("catmgr_pub" in c and "confirm" not in c for c in cbs)

    def test_detail_hidden_product_shows_publish_button(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_prod:{prod.id}:insightx:1")
        msg = _last_message(client)
        cbs = [b["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for b in row]
        assert any("catmgr_pub:" in c for c in cbs)
        assert not any("catmgr_hide" in c for c in cbs)


# ---------------------------------------------------------------------------
# 7. Publish Flow
# ---------------------------------------------------------------------------

class TestPublishFlow:
    def test_publish_cdk_sets_visible_and_writes_audit(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is True
        audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "PRODUCT_SHOWN"))
        assert audit is not None
        assert audit.actor_id == "1001"

    def test_publish_already_visible_is_idempotent(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, visible=True)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is True
        audits = list(db.scalars(select(AuditLog).where(AuditLog.event_type == "PRODUCT_SHOWN")))
        assert len(audits) == 0  # no change, no audit

    def test_publish_unavailable_product_shows_confirmation_no_mutation(self, bot_setup):
        """Publishing an unavailable CDK product must show confirmation BEFORE any mutation."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, visible=False, available=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:insightx:1")
        db.refresh(prod)
        # No mutation before confirmation
        assert prod.store_visible is False
        t = _last_message(client)["text"].lower()
        assert "unavailable" in t or "supplier" in t
        # Confirm button must be present
        cbs = [b["callback_data"] for row in _last_message(client)["reply_markup"]["inline_keyboard"] for b in row]
        assert any("catmgr_pub_confirm" in c for c in cbs)

    def test_publish_unavailable_product_confirm_publishes(self, bot_setup):
        """After confirmation, an unavailable CDK product is published."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, visible=False, available=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub_confirm:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is True
        audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "PRODUCT_SHOWN"))
        assert audit is not None


# ---------------------------------------------------------------------------
# 8. Unpublish Flow
# ---------------------------------------------------------------------------

class TestUnpublishFlow:
    def test_unpublish_sets_hidden_and_writes_audit(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, visible=True)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_hide:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is False
        audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "PRODUCT_HIDDEN"))
        assert audit is not None

    def test_unpublish_does_not_affect_availability(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, visible=True, available=True)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_hide:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.availability is True

    def test_unpublish_already_hidden_is_idempotent(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_hide:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is False
        audits = list(db.scalars(select(AuditLog).where(AuditLog.event_type == "PRODUCT_HIDDEN")))
        assert len(audits) == 0


# ---------------------------------------------------------------------------
# 9 & 10. team_invite Confirmation Gate
# ---------------------------------------------------------------------------

class TestTeamInviteGate:
    def test_pub_without_confirm_shows_warning_no_mutation(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, name="Adobe CC", product_type="team_invite", visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is False
        t = _last_message(client)["text"].lower()
        assert "team_invite" in t or "buyer inputs" in t
        cbs = [b["callback_data"] for row in _last_message(client)["reply_markup"]["inline_keyboard"] for b in row]
        assert any("catmgr_pub_confirm" in c for c in cbs)

    def test_pub_confirm_publishes_team_invite(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, product_type="team_invite", visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub_confirm:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is True
        audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "PRODUCT_SHOWN"))
        assert audit is not None

    def test_cancel_after_warning_performs_no_mutation(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, product_type="team_invite", visible=False)
        db.commit()
        # Step 1: pub → warning (no mutation)
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is False
        # Step 2: cancel → go back to list
        _callback(bot, 1001, "admin:catmgr:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is False

    def test_cdk_available_pub_publishes_directly_no_confirmation(self, bot_setup):
        """CDK + available product must publish directly without any confirmation screen."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, product_type="cdk", visible=False, available=True)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is True  # published immediately, no gate

    def test_team_invite_unavailable_shows_combined_warning_no_mutation(self, bot_setup):
        """team_invite + unavailable must produce a SINGLE combined confirmation screen."""
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, name="Adobe CC",
                             product_type="team_invite", visible=False, available=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:reseller:1")
        db.refresh(prod)
        # No mutation before confirmation
        assert prod.store_visible is False
        t = _last_message(client)["text"].lower()
        # Combined warning must mention BOTH problems
        assert "buyer" in t or "team_invite" in t or "inputs" in t
        assert "unavailable" in t or "supplier" in t
        # Exactly ONE confirm button
        cbs = [b["callback_data"] for row in _last_message(client)["reply_markup"]["inline_keyboard"] for b in row]
        assert sum(1 for c in cbs if "catmgr_pub_confirm" in c) == 1

    def test_team_invite_unavailable_confirm_publishes(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, product_type="team_invite", visible=False, available=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub_confirm:{prod.id}:reseller:1")
        db.refresh(prod)
        assert prod.store_visible is True
        audit = db.scalar(select(AuditLog).where(AuditLog.event_type == "PRODUCT_SHOWN"))
        assert audit is not None


# ---------------------------------------------------------------------------
# 12. Back Navigation / Page Preservation
# ---------------------------------------------------------------------------

class TestBackNavigation:
    def test_product_detail_back_button_preserves_page(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_prod:{prod.id}:insightx:3")
        msg = _last_message(client)
        cbs = [b["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for b in row]
        assert "admin:catmgr:insightx:3" in cbs

    def test_publish_back_button_preserves_slug_and_page(self, bot_setup):
        _, client, bot, db = bot_setup
        res = _make_provider(db, "reseller", "Reseller", 2)
        prod = _make_product(db, res, visible=False)
        db.commit()
        _callback(bot, 1001, f"admin:catmgr_pub:{prod.id}:reseller:2")
        msg = _last_message(client)
        cbs = [b["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for b in row]
        assert "admin:catmgr:reseller:2" in cbs

    def test_provider_list_has_admin_menu_back(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        _callback(bot, 1001, "admin:catmgr")
        msg = _last_message(client)
        cbs = [b["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for b in row]
        assert "admin_menu" in cbs


# ---------------------------------------------------------------------------
# 13. Customer Store Regression
# ---------------------------------------------------------------------------

class TestCustomerStoreRegression:
    def test_store_query_shows_products_from_both_providers(self, bot_setup):
        from app.services.catalog import CatalogService
        _, client, bot, db = bot_setup
        ix  = _make_provider(db, "insightx", "InsightX", 1)
        res = _make_provider(db, "reseller",  "Reseller",  2)
        cat = Category(slug="all", name="All")
        db.add(cat)
        db.flush()
        ix_p  = _make_product(db, ix,  name="IX Product",  visible=True, available=True)
        res_p = _make_product(db, res, name="Res Product", visible=True, available=True)
        ix_p.category  = cat
        res_p.category = cat
        db.commit()
        svc     = CatalogService(db, settings=bot.settings)
        results = svc.list_products(cat.id)
        names   = [p.name for p in results]
        assert "IX Product" in names
        assert "Res Product" in names

    def test_hidden_products_not_shown_to_customers(self, bot_setup):
        from app.services.catalog import CatalogService
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        cat = Category(slug="all", name="All")
        db.add(cat)
        db.flush()
        vis = _make_product(db, ix, name="Visible", visible=True,  available=True)
        hid = _make_product(db, ix, name="Hidden",  visible=False, available=True)
        vis.category = cat
        hid.category = cat
        db.commit()
        svc     = CatalogService(db, settings=bot.settings)
        results = svc.list_products(cat.id)
        names   = [p.name for p in results]
        assert "Visible" in names
        assert "Hidden" not in names


# ---------------------------------------------------------------------------
# 14. /catalog_audit Completely Removed
# ---------------------------------------------------------------------------

class TestCatalogAuditRemoved:
    def test_cmd_catalog_audit_method_absent(self):
        assert not hasattr(TelegramBot, "_cmd_catalog_audit"), (
            "_cmd_catalog_audit still present — must be removed"
        )

    def test_catalog_audit_string_absent_from_source(self):
        import inspect
        from app import telegram as tg_module
        src = inspect.getsource(tg_module)
        assert "/catalog_audit" not in src

    def test_catalog_audit_command_silently_falls_through(self, bot_setup):
        _, client, bot, db = bot_setup
        bot.handle_update({
            "update_id": 1,
            "message": {
                "message_id": 1, "chat": {"id": 1001},
                "from": {"id": 1001}, "text": "/catalog_audit",
            },
        })
        if client.sent_messages:
            assert "CATALOG AUDIT" not in client.sent_messages[-1].get("text", "").upper()


# ---------------------------------------------------------------------------
# 15. Manage Products -> Product Detail -> Change Price Workflow
# ---------------------------------------------------------------------------

class TestProductDetailPriceChange:
    def test_product_detail_has_change_price_button(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="Bolt Pro 1 Year", price=Decimal("1495.00"), visible=True)
        db.commit()

        _callback(bot, 1001, f"admin:catmgr_prod:{prod.id}:insightx:1")
        msg = _last_message(client)
        cbs = [b["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for b in row]
        assert f"admin:catmgr_prod_price:{prod.id}:insightx:1" in cbs
        assert not any("catmgr_prod_resetprice" in c for c in cbs)

    def test_product_detail_price_change_full_lifecycle(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="Bolt Pro 1 Year", price=Decimal("1495.00"), visible=True)
        db.commit()

        # 1. Admin taps '💰 Change Price'
        _callback(bot, 1001, f"admin:catmgr_prod_price:{prod.id}:insightx:1")
        msg1 = client.edited_messages[-1] if client.edited_messages else client.sent_messages[-1]
        assert "Change Product Price" in msg1["text"]
        assert "Bolt Pro 1 Year" in msg1["text"]
        cbs1 = [b["callback_data"] for row in msg1["reply_markup"]["inline_keyboard"] for b in row]
        assert f"admin:catmgr_prod:{prod.id}:insightx:1" in cbs1

        # 2. Admin sends new price: 1600
        bot.handle_update({
            "update_id": 100,
            "message": {
                "message_id": 101, "chat": {"id": 1001},
                "from": {"id": 1001}, "text": "1600",
            },
        })
        msg2 = client.sent_messages[-1]
        assert "Confirm Price Change" in msg2["text"]
        assert "1600" in msg2["text"]
        cbs2 = [b["callback_data"] for row in msg2["reply_markup"]["inline_keyboard"] for b in row]
        assert f"admin:catmgr_priceconf:{prod.id}:insightx:1" in cbs2
        assert f"admin:catmgr_prod:{prod.id}:insightx:1" in cbs2

        # 3. Admin clicks confirm
        _callback(bot, 1001, f"admin:catmgr_priceconf:{prod.id}:insightx:1")
        msg3 = client.edited_messages[-1] if client.edited_messages else client.sent_messages[-1]
        assert "Price Updated" in msg3["text"]
        assert "1600" in msg3["text"]

        # Verify DB product override
        db.refresh(prod)
        assert prod.customer_price_override_egp == Decimal("1600.00")

        # 4. View product detail again -> shows (Manual Override) and '🔄 Reset Price' button
        _callback(bot, 1001, f"admin:catmgr_prod:{prod.id}:insightx:1")
        msg4 = client.edited_messages[-1] if client.edited_messages else client.sent_messages[-1]
        assert "1600" in msg4["text"]
        assert "Manual Override" in msg4["text"]
        cbs4 = [b["callback_data"] for row in msg4["reply_markup"]["inline_keyboard"] for b in row]
        assert f"admin:catmgr_prod_resetprice:{prod.id}:insightx:1" in cbs4

        # 5. Admin clicks '🔄 Reset Price'
        _callback(bot, 1001, f"admin:catmgr_prod_resetprice:{prod.id}:insightx:1")
        msg5 = client.edited_messages[-1] if client.edited_messages else client.sent_messages[-1]
        db.refresh(prod)
        assert prod.customer_price_override_egp is None
        assert "Manual Override" not in msg5["text"]
        cbs5 = [b["callback_data"] for row in msg5["reply_markup"]["inline_keyboard"] for b in row]
        assert not any("catmgr_prod_resetprice" in c for c in cbs5)

    def test_non_admin_cannot_trigger_product_detail_price_change(self, bot_setup):
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="Bolt Pro 1 Year", price=Decimal("1495.00"), visible=True)
        db.commit()

        # Non-admin clicks price change prompt
        _callback(bot, 9999, f"admin:catmgr_prod_price:{prod.id}:insightx:1")
        assert len(client.sent_messages) == 0

        # Non-admin clicks reset price
        _callback(bot, 9999, f"admin:catmgr_prod_resetprice:{prod.id}:insightx:1")
        assert len(client.sent_messages) == 0
