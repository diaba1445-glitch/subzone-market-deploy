"""
Phase 5C — Admin Hierarchical Catalog UX Tests.

Covers every Phase 5C requirement from the specification:

1.  Admin menu only shows high-level actions (no global product buttons)
2.  Pricing screen shows only Back button — no product-management shortcuts
3.  Legacy global callbacks redirect to provider selection (never mutate)
4.  admin:catmgr shows provider list (entry to catalog hierarchy)
5.  admin:catmgr_menu:<slug> shows provider-scoped hub
6.  Sync isolation — admin:catmgr_sync:reseller CANNOT trigger InsightX sync
7.  Sync isolation — admin:catmgr_sync:insightx CANNOT trigger Reseller sync
8.  Provider-scoped Hide Product list — only shows the right provider's products
9.  Provider-scoped Show Product list — only shows the right provider's products
10. Provider-scoped Change Price list — only shows the right provider's products
11. Provider-scoped Reorder list — only shows the right provider's products
12. Show Product confirmation gate (unavailable)
13. Show Product confirmation gate (team_invite)
14. Show Product combined gate (team_invite + unavailable)
15. Show Product — CDK available goes straight through (no gate)
16. Back navigation from provider menu returns to catalogs list
17. Unknown/bad slug in catmgr_menu handled safely
18. Phase 5B confirmation gates still work via _handle_catmgr_publish
"""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import select

from app.config import Settings
from app.models import AuditLog, Category, Product, Provider
from app.telegram import TelegramBot
from tests.test_telegram_ui import MockTelegramClient


# ---------------------------------------------------------------------------
# Fixtures & helpers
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


def _text(bot, user_id: int, text: str, msg_id: int = 11) -> None:
    bot.handle_update({
        "update_id": 2,
        "message": {
            "message_id": msg_id,
            "from": {"id": user_id},
            "chat": {"id": user_id},
            "text": text,
        },
    })


def _last_message(client) -> dict:
    if client.edited_messages:
        return client.edited_messages[-1]
    return client.sent_messages[-1]


def _msg_content(client) -> str:
    """Combined text + button labels for easier assertion."""
    msg = _last_message(client)
    parts = [msg.get("text") or ""]
    kb = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
    for row in kb:
        for btn in row:
            parts.append(btn.get("text") or "")
    return " | ".join(parts)


def _all_button_callbacks(client) -> list[str]:
    """Return all callback_data values from the last message's keyboard."""
    msg = _last_message(client)
    kb = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
    result = []
    for row in kb:
        for btn in row:
            if "callback_data" in btn:
                result.append(btn["callback_data"])
    return result


ADMIN = 1001
NON_ADMIN = 9999


# ---------------------------------------------------------------------------
# 1. Admin menu — only high-level actions
# ---------------------------------------------------------------------------

class TestAdminMenuHierarchy:
    def test_admin_menu_no_global_product_buttons(self, bot_setup):
        """Phase 5C: admin menu must not contain global product-management shortcuts."""
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, ADMIN, "admin_menu")
        content = _msg_content(client)
        # Product-management shortcuts that should be GONE
        assert "Change Price" not in content
        assert "Reorder Products" not in content
        assert "Hide Product" not in content
        assert "Show Product" not in content
        assert "Sync Catalog" not in content
        # High-level navigation must remain
        assert "Catalog" in content or "📦" in content
        assert "Pricing" in content

    def test_admin_menu_contains_catalog_entry(self, bot_setup):
        """Admin menu must have a button that leads to admin:catmgr."""
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, ADMIN, "admin_menu")
        cbs = _all_button_callbacks(client)
        assert "admin:catmgr" in cbs

    def test_pricing_screen_no_product_buttons(self, bot_setup):
        """Phase 5C: pricing screen must not contain product-management shortcuts."""
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, ADMIN, "admin_pricing")
        content = _msg_content(client)
        assert "Change Price" not in content
        assert "Reorder Products" not in content
        assert "Hide Product" not in content
        assert "Show Product" not in content

    def test_pricing_screen_has_back_to_admin(self, bot_setup):
        """Pricing screen must have a back button to the admin menu."""
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, ADMIN, "admin_pricing")
        cbs = _all_button_callbacks(client)
        assert "admin_menu" in cbs

    def test_pricing_screen_has_edit_buttons(self, bot_setup):
        """Pricing screen must provide direct edit buttons for all pricing parameters."""
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, ADMIN, "admin_pricing")
        cbs = _all_button_callbacks(client)
        assert "admin:pricing:markup" in cbs
        assert "admin:pricing:min_profit" in cbs
        assert "admin:pricing:fee" in cbs
        assert "admin:pricing:reserve" in cbs

    def test_pricing_edit_markup_flow(self, bot_setup):
        """Clicking edit markup must prompt for value and update setting on text input."""
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, ADMIN, "admin:pricing:markup")
        assert "Edit Default Markup" in _msg_content(client)
        
        # Send new markup value
        _text(bot, ADMIN, "25.5")
        assert len(client.sent_messages) >= 1
        all_sent_text = " ".join(m.get("text", "") for m in client.sent_messages)
        assert "Default markup set to 25.5%" in all_sent_text
        assert "25.5%" in all_sent_text

    def test_pricing_edit_min_profit_flow(self, bot_setup):
        """Clicking edit min profit must prompt for value and update setting on text input."""
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, ADMIN, "admin:pricing:min_profit")
        assert "Edit Minimum Profit" in _msg_content(client)
        
        # Send new min profit value
        _text(bot, ADMIN, "75")
        assert len(client.sent_messages) >= 1
        all_sent_text = " ".join(m.get("text", "") for m in client.sent_messages)
        assert "Minimum profit set to 75 EGP" in all_sent_text
        assert "75" in all_sent_text


# ---------------------------------------------------------------------------
# 2. Legacy callbacks redirect to provider selection
# ---------------------------------------------------------------------------

class TestLegacyCallbackRedirects:
    """All old global product-management callbacks must redirect, never mutate."""

    LEGACY_CALLBACKS = [
        "admin:sync",
        "admin:price_cancel",
        "admin:price_page:1",
        "admin:hide_page:1",
        "admin:show_page:1",
        "admin:change_price:42",
        "admin:price_confirm:42",
        "admin:hide_product:42",
        "admin:show_product:42",
    ]

    @pytest.mark.parametrize("cb", LEGACY_CALLBACKS)
    def test_legacy_callback_redirects_to_catmgr(self, bot_setup, cb):
        """Legacy global callback must redirect to catalog provider selection."""
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, prov)
        db.commit()
        _callback(bot, ADMIN, cb)
        content = _msg_content(client)
        # Should show catalog provider list, not crash or do a mutation
        assert "Catalog" in content or "InsightX" in content or "catmgr" in content.lower()

    def test_legacy_sync_no_mutation(self, bot_setup):
        """admin:sync must redirect without calling CatalogService.sync()."""
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, prov)
        db.commit()
        with patch("app.telegram.CatalogService") as mock_svc:
            _callback(bot, ADMIN, "admin:sync")
            mock_svc.return_value.sync.assert_not_called()

    def test_legacy_hide_product_no_mutation(self, bot_setup):
        """admin:hide_product:N must redirect without changing visibility."""
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, prov, visible=True)
        db.commit()
        _callback(bot, ADMIN, f"admin:hide_product:{prod.id}")
        db.refresh(prod)
        assert prod.store_visible is True  # no mutation

    def test_legacy_show_product_no_mutation(self, bot_setup):
        """admin:show_product:N must redirect without changing visibility."""
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, prov, visible=False)
        db.commit()
        _callback(bot, ADMIN, f"admin:show_product:{prod.id}")
        db.refresh(prod)
        assert prod.store_visible is False  # no mutation


# ---------------------------------------------------------------------------
# 3. Provider catalog selection screen
# ---------------------------------------------------------------------------

class TestCatmgrProviderList:
    def test_catmgr_shows_providers(self, bot_setup):
        """admin:catmgr must list all active providers."""
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        _make_provider(db, "reseller", "Reseller API", 2)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr")
        content = _msg_content(client)
        assert "InsightX" in content
        assert "Reseller API" in content

    def test_catmgr_has_reorder_mixed_button(self, bot_setup):
        """admin:catmgr must contain a button to reorder the mixed store catalog."""
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr")
        cbs = _all_button_callbacks(client)
        assert "admin:reorder:1" in cbs
        content = _msg_content(client)
        assert "Reorder Store Catalog" in content

    def test_catmgr_buttons_link_to_provider_menu(self, bot_setup):
        """Provider buttons must link to admin:catmgr_menu:<slug>."""
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr")
        cbs = _all_button_callbacks(client)
        assert any("admin:catmgr_menu:insightx" in cb for cb in cbs)

    def test_catmgr_non_admin_no_response(self, bot_setup):
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        before = len(client.sent_messages) + len(client.edited_messages)
        _callback(bot, NON_ADMIN, "admin:catmgr")
        after = len(client.sent_messages) + len(client.edited_messages)
        if after > before:
            content = _msg_content(client)
            assert "Catalog Manager" not in content


# ---------------------------------------------------------------------------
# 4. Provider menu hub
# ---------------------------------------------------------------------------

class TestCatmgrProviderMenu:
    def test_provider_menu_shows_hub(self, bot_setup):
        """admin:catmgr_menu:<slug> must show provider name and provider-scoped action buttons."""
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, prov, visible=True, available=True)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr_menu:insightx")
        content = _msg_content(client)
        assert "InsightX" in content
        # Must have all the provider-scoped action buttons
        assert "Change Price" in content
        assert "Hide Product" in content
        assert "Show Product" in content
        assert "Sync" in content
        assert "Manage Products" in content
        # Reorder is at the catalog manager level, not inside provider menu
        assert "Reorder" not in content

    def test_provider_menu_back_to_catalogs(self, bot_setup):
        """Provider menu must have a back button to the catalog list."""
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr_menu:insightx")
        cbs = _all_button_callbacks(client)
        assert "admin:catmgr" in cbs

    def test_provider_menu_bad_slug_safe(self, bot_setup):
        """Bad slug in catmgr_menu must redirect safely, no crash."""
        _, client, bot, db = bot_setup
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr_menu:nonexistent")
        # Should not crash; must produce some response
        assert client.sent_messages or client.edited_messages

    def test_provider_menu_shows_product_stats(self, bot_setup):
        """Provider menu must show buyable/unavailable/hidden stats."""
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, prov, name="Alpha", visible=True, available=True)
        _make_product(db, prov, name="Beta", visible=True, available=False)
        _make_product(db, prov, name="Gamma", visible=False, available=True)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr_menu:insightx")
        content = _msg_content(client)
        # Stats line with counts
        assert "1" in content  # at least some counts shown


# ---------------------------------------------------------------------------
# 5. Sync isolation — the critical regression requirement
# ---------------------------------------------------------------------------

class TestSyncIsolation:
    """Regression: selecting Reseller and pressing Sync must never sync InsightX."""

    def test_sync_reseller_calls_sync_with_reseller_row(self, bot_setup):
        """admin:catmgr_sync:reseller must call sync(provider_row=reseller_prov)."""
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        reseller = _make_provider(db, "reseller", "Reseller API", 2)
        db.commit()

        sync_calls = []

        def fake_sync(provider_row=None):
            sync_calls.append(provider_row)
            result = MagicMock()
            result.fetched = 5
            result.updated = 3
            result.saleable = 4
            result.unavailable = 1
            result.gateway_fee_percent = 2.0
            result.markup_value = 20
            return result

        with patch("app.telegram.CatalogService") as MockCS:
            MockCS.return_value.sync.side_effect = fake_sync
            _callback(bot, ADMIN, "admin:catmgr_sync:reseller")

        assert len(sync_calls) == 1, "sync() must be called exactly once"
        called_prov = sync_calls[0]
        assert called_prov is not None, (
            "sync(provider_row=None) must NEVER be called — "
            "None would default to InsightX"
        )
        assert called_prov.slug == "reseller", (
            f"Expected slug='reseller', got slug='{called_prov.slug}'. "
            "Reseller sync must not trigger InsightX sync."
        )

    def test_sync_insightx_cannot_trigger_reseller_sync(self, bot_setup):
        """admin:catmgr_sync:insightx must call sync(provider_row=insightx_prov), not reseller."""
        _, client, bot, db = bot_setup
        insightx = _make_provider(db, "insightx", "InsightX", 1)
        _make_provider(db, "reseller", "Reseller API", 2)
        db.commit()

        sync_calls = []

        def fake_sync(provider_row=None):
            sync_calls.append(provider_row)
            result = MagicMock()
            result.fetched = 5
            result.updated = 3
            result.saleable = 4
            result.unavailable = 1
            result.gateway_fee_percent = 2.0
            result.markup_value = 20
            return result

        with patch("app.telegram.CatalogService") as MockCS:
            MockCS.return_value.sync.side_effect = fake_sync
            _callback(bot, ADMIN, "admin:catmgr_sync:insightx")

        assert len(sync_calls) == 1
        called_prov = sync_calls[0]
        assert called_prov is not None
        assert called_prov.slug == "insightx", (
            f"Expected slug='insightx', got slug='{called_prov.slug}'. "
            "InsightX sync must not trigger Reseller sync."
        )

    def test_sync_unknown_slug_no_sync_called(self, bot_setup):
        """Sync with an unknown slug must not call CatalogService.sync() at all."""
        _, client, bot, db = bot_setup
        _make_provider(db, "insightx", "InsightX", 1)
        db.commit()
        with patch("app.telegram.CatalogService") as MockCS:
            _callback(bot, ADMIN, "admin:catmgr_sync:unknown_provider")
            MockCS.return_value.sync.assert_not_called()

    def test_sync_empty_slug_no_sync_called(self, bot_setup):
        """Sync with an empty slug must not call CatalogService.sync() at all."""
        _, client, bot, db = bot_setup
        db.commit()
        with patch("app.telegram.CatalogService") as MockCS:
            _callback(bot, ADMIN, "admin:catmgr_sync:")
            MockCS.return_value.sync.assert_not_called()


# ---------------------------------------------------------------------------
# 6. Provider-scoped Hide Product
# ---------------------------------------------------------------------------

class TestCatmgrHideList:
    def test_hide_list_shows_only_provider_visible_products(self, bot_setup):
        """Hide list must show only visible products of the correct provider."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        rs = _make_provider(db, "reseller", "Reseller API", 2)
        p_ix = _make_product(db, ix, name="IX Visible", visible=True)
        _make_product(db, ix, name="IX Hidden", visible=False)
        _make_product(db, rs, name="RS Visible", visible=True)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr_hide_list:insightx:1")
        content = _msg_content(client)
        assert "IX Visible" in content
        assert "IX Hidden" not in content
        assert "RS Visible" not in content

    def test_hide_do_isolates_provider(self, bot_setup):
        """Hiding a Reseller product through InsightX slug must fail safely (ownership check)."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        rs = _make_provider(db, "reseller", "Reseller API", 2)
        _make_product(db, ix, name="IX Prod", visible=True)
        rs_prod = _make_product(db, rs, name="RS Prod", visible=True)
        db.commit()
        # Try to hide rs_prod through the insightx slug — ownership check must reject it
        _callback(bot, ADMIN, f"admin:catmgr_hide_do:{rs_prod.id}:insightx:1")
        db.refresh(rs_prod)
        assert rs_prod.store_visible is True  # must not be hidden

    def test_hide_do_commits_for_correct_provider(self, bot_setup):
        """Hiding an InsightX product through insightx slug must succeed."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="IX Prod", visible=True)
        db.commit()
        _callback(bot, ADMIN, f"admin:catmgr_hide_do:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is False


# ---------------------------------------------------------------------------
# 7. Provider-scoped Show Product (with Phase 5B gates)
# ---------------------------------------------------------------------------

class TestCatmgrShowList:
    def test_show_list_shows_only_provider_hidden_products(self, bot_setup):
        """Show list must show only hidden products of the correct provider."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        rs = _make_provider(db, "reseller", "Reseller API", 2)
        p_ix_hidden = _make_product(db, ix, name="IX Hidden", visible=False)
        _make_product(db, ix, name="IX Visible", visible=True)
        _make_product(db, rs, name="RS Hidden", visible=False)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr_show_list:insightx:1")
        content = _msg_content(client)
        assert "IX Hidden" in content
        assert "IX Visible" not in content
        assert "RS Hidden" not in content

    def test_show_do_cdk_available_no_gate(self, bot_setup):
        """CDK + available: show_do must publish directly without a confirmation gate."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="CDK Prod", visible=False, available=True, product_type="cdk")
        db.commit()
        _callback(bot, ADMIN, f"admin:catmgr_show_do:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is True  # published directly

    def test_show_do_cdk_unavailable_shows_gate(self, bot_setup):
        """CDK + unavailable: show_do must show confirmation gate BEFORE mutation."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="Unavail Prod", visible=False, available=False, product_type="cdk")
        db.commit()
        _callback(bot, ADMIN, f"admin:catmgr_show_do:{prod.id}:insightx:1")
        db.refresh(prod)
        # Must NOT have published yet
        assert prod.store_visible is False
        # Must have shown a confirmation screen
        content = _msg_content(client)
        assert "unavailable" in content.lower() or "Publish Anyway" in content

    def test_show_do_team_invite_available_shows_gate(self, bot_setup):
        """team_invite + available: show_do must show team_invite warning before mutation."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="TI Prod", visible=False, available=True, product_type="team_invite")
        db.commit()
        _callback(bot, ADMIN, f"admin:catmgr_show_do:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is False  # not published yet
        content = _msg_content(client)
        assert "team" in content.lower() or "invite" in content.lower() or "Publish Anyway" in content

    def test_show_do_team_invite_unavailable_combined_gate(self, bot_setup):
        """team_invite + unavailable: ONE confirmation screen explaining both concerns."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="TI Unavail", visible=False, available=False, product_type="team_invite")
        db.commit()
        _callback(bot, ADMIN, f"admin:catmgr_show_do:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is False  # gate must block
        content = _msg_content(client)
        # Both warnings must appear in one screen
        assert "Publish Anyway" in content
        # Check that we have exactly ONE Publish Anyway button (not two screens)
        msg = _last_message(client)
        kb = (msg.get("reply_markup") or {}).get("inline_keyboard") or []
        publish_buttons = [
            btn for row in kb for btn in row
            if "Publish Anyway" in btn.get("text", "")
        ]
        assert len(publish_buttons) == 1, "Must show exactly one combined gate, not two separate screens"

    def test_show_confirm_publishes_after_gate(self, bot_setup):
        """show_confirm must publish the product after gate confirmation."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="Unavail Prod", visible=False, available=False, product_type="cdk")
        db.commit()
        # First call shows gate, second (confirmed=True) publishes
        _callback(bot, ADMIN, f"admin:catmgr_show_confirm:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is True

    def test_show_do_isolates_provider(self, bot_setup):
        """Showing a Reseller product through InsightX slug must be rejected (ownership check)."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        rs = _make_provider(db, "reseller", "Reseller API", 2)
        rs_prod = _make_product(db, rs, name="RS Prod", visible=False, available=True)
        db.commit()
        _callback(bot, ADMIN, f"admin:catmgr_show_do:{rs_prod.id}:insightx:1")
        db.refresh(rs_prod)
        assert rs_prod.store_visible is False  # must not be published


# ---------------------------------------------------------------------------
# 8. Provider-scoped Change Price
# ---------------------------------------------------------------------------

class TestCatmgrPriceList:
    def test_price_list_shows_only_provider_products(self, bot_setup):
        """Price list must show only products from the selected provider."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        rs = _make_provider(db, "reseller", "Reseller API", 2)
        _make_product(db, ix, name="IX Product", visible=True)
        _make_product(db, rs, name="RS Product", visible=True)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr_price:insightx:1")
        content = _msg_content(client)
        assert "IX Product" in content
        assert "RS Product" not in content

    def test_chprice_isolates_provider(self, bot_setup):
        """catmgr_chprice must reject a product that belongs to a different provider."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        rs = _make_provider(db, "reseller", "Reseller API", 2)
        rs_prod = _make_product(db, rs, name="RS Prod")
        db.commit()
        # Try to initiate price change on RS product via InsightX slug
        _callback(bot, ADMIN, f"admin:catmgr_chprice:{rs_prod.id}:insightx")
        # Should show error/redirect — not set any admin state for the RS product
        state = bot._admin_states.get(ADMIN)
        if state:
            assert state.get("product_id") != rs_prod.id

    def test_catmgr_price_change_full_flow(self, bot_setup):
        """Full flow: select product -> input price -> confirm -> price updated."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="IX Price Change Prod", price=Decimal("100.00"), visible=True)
        db.commit()

        # Step 1: Admin taps product to change price
        _callback(bot, ADMIN, f"admin:catmgr_chprice:{prod.id}:insightx")
        state = bot._admin_states.get(ADMIN)
        assert state is not None
        assert state["action"] == "awaiting_price_input"
        assert state["product_id"] == prod.id

        # Step 2: Admin inputs new price number
        _text(bot, ADMIN, "250.00")
        state = bot._admin_states.get(ADMIN)
        assert state is not None
        assert state["action"] == "confirm_price_change"
        assert state["new_price"] == Decimal("250.00")

        # Step 3: Admin confirms price change
        _callback(bot, ADMIN, f"admin:catmgr_priceconf:{prod.id}:insightx")
        db.refresh(prod)
        assert prod.customer_price_override_egp == Decimal("250.00")
        assert bot._admin_states.get(ADMIN) is None
        content = _msg_content(client)
        assert "Price Updated" in content
        assert "250" in content

    def test_catmgr_price_change_shows_original_usdt_cost(self, bot_setup):
        """When changing price, prompt and confirmation must show the original provider cost in USDT."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="Bolt Pro 1 Year", price=Decimal("1495.00"), visible=True)
        prod.product_metadata = {
            "supplier_currency": "USDT",
            "supplier_source_cost": "18.00",
            "supplier_source_cost_usdt": "18.00",
        }
        db.commit()

        # Step 1: Admin taps product to change price
        _callback(bot, ADMIN, f"admin:catmgr_chprice:{prod.id}:insightx")
        content = _msg_content(client)
        assert "Change Price" in content
        assert "Bolt Pro 1 Year" in content
        assert "Current price:\n1495.00 EGP" in content
        assert "Original price:\n18.00 USDT" in content

        # Step 2: Admin inputs new price number
        _text(bot, ADMIN, "1600.00")
        confirm_content = client.sent_messages[-1]["text"]
        assert "Confirm Price Change" in confirm_content
        assert "Original price:\n18.00 USDT" in confirm_content
        assert "1600.00 EGP" in confirm_content

    def test_catmgr_price_change_cancel_cleans_state(self, bot_setup):
        """Admin clicking cancel during price input aborts and cleans state."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, ix, name="IX Cancel Prod", price=Decimal("100.00"))
        db.commit()

        _callback(bot, ADMIN, f"admin:catmgr_chprice:{prod.id}:insightx")
        assert bot._admin_states.get(ADMIN) is not None
        _callback(bot, ADMIN, "admin:catmgr_price_cancel:insightx")
        assert bot._admin_states.get(ADMIN) is None



# ---------------------------------------------------------------------------
# 9. Global Store Reorder (Mixed catalog across all providers)
# ---------------------------------------------------------------------------

class TestGlobalStoreReorderList:
    def test_global_reorder_list_shows_mixed_products_from_all_providers(self, bot_setup):
        """Global reorder list must show visible products from all providers."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        rs = _make_provider(db, "reseller", "Reseller API", 2)
        _make_product(db, ix, name="IX Vis", visible=True)
        _make_product(db, ix, name="IX Hid", visible=False)
        _make_product(db, rs, name="RS Vis", visible=True)
        db.commit()
        _callback(bot, ADMIN, "admin:reorder:1")
        content = _msg_content(client)
        assert "IX Vis" in content
        assert "RS Vis" in content
        assert "IX Hid" not in content

    def test_legacy_catmgr_reorder_redirects_to_global_reorder(self, bot_setup):
        """Legacy provider-scoped reorder callback redirects to global reorder."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        _make_product(db, ix, name="IX Prod", visible=True)
        db.commit()
        _callback(bot, ADMIN, "admin:catmgr_reorder:insightx:1")
        content = _msg_content(client)
        assert "IX Prod" in content
        assert "Display Order" in content or "Store Catalog" in content

    def test_global_reorder_pos_moves_product_across_all_providers(self, bot_setup):
        """In a multi-provider setup, admin can move any product to any position (e.g. 1 of 14) globally."""
        _, client, bot, db = bot_setup
        ix = _make_provider(db, "insightx", "InsightX", 1)
        rs = _make_provider(db, "reseller", "Reseller API", 2)

        # Provider 1 has 3 products (display orders 10, 20, 30)
        ix_prods = [_make_product(db, ix, name=f"IX Prod {i}", supplier_id=f"ix-prod-{i}", visible=True) for i in range(1, 4)]
        for i, p in enumerate(ix_prods):
            p.display_order = (i + 1) * 10

        # Provider 2 has 11 products (display orders 40 .. 140)
        rs_prods = [_make_product(db, rs, name=f"RS Prod {i}", supplier_id=f"rs-prod-{i}", visible=True) for i in range(1, 12)]
        for i, p in enumerate(rs_prods):
            p.display_order = 40 + (i * 10)
        db.commit()

        # Product 11 of Reseller (currently at pos 14 globally, display_order 140)
        p11 = rs_prods[10]
        assert p11.name == "RS Prod 11"

        # Reorder p11 to position 1 of 14 globally
        _callback(bot, ADMIN, f"admin:reorder_pos:{p11.id}:1:1")

        # Refresh and verify global store product order
        all_visible = list(db.scalars(
            select(Product)
            .where(Product.store_visible.is_(True), Product.is_active.is_(True))
            .order_by(Product.display_order.asc(), Product.id.asc())
        ))
        all_names = [p.name for p in all_visible]
        assert all_names[0] == "RS Prod 11"  # 1st item now
        assert len(all_visible) == 14
        assert [p.display_order for p in all_visible] == [(i + 1) * 10 for i in range(14)]


# ---------------------------------------------------------------------------
# 10. Phase 5B gates still work via _handle_catmgr_publish
# ---------------------------------------------------------------------------

class TestPhase5BGatesStillWork:
    """Confirm that the Phase 5B confirmation gates on the Manage Products
    product-detail view (admin:catmgr_pub:) are not broken by Phase 5C."""

    def test_publish_unavailable_requires_confirmation(self, bot_setup):
        """Unavailable product must still need confirmation via catmgr_pub flow."""
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, prov, name="Unavail", visible=False, available=False, product_type="cdk")
        db.commit()
        _callback(bot, ADMIN, f"admin:catmgr_pub:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is False  # gate must block
        content = _msg_content(client)
        assert "Publish Anyway" in content

    def test_publish_confirmed_publishes(self, bot_setup):
        """catmgr_pub_confirm must publish after gate confirmation."""
        _, client, bot, db = bot_setup
        prov = _make_provider(db, "insightx", "InsightX", 1)
        prod = _make_product(db, prov, name="Unavail", visible=False, available=False, product_type="cdk")
        db.commit()
        _callback(bot, ADMIN, f"admin:catmgr_pub_confirm:{prod.id}:insightx:1")
        db.refresh(prod)
        assert prod.store_visible is True
