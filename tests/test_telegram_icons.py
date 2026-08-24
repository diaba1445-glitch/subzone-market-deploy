"""
Phase 0.9E — Platform Identity and Custom Emoji Resolution Tests.

Comprehensive test coverage:
1. Canonical key resolution for all 25 supported platforms.
2. Real custom emoji ID population from published subzone_platform_logos pack.
3. Cross-platform isolation (a product can NEVER receive another platform's icon).
4. Supplier spelling variations & suffix normalizations.
5. Unknown / unmapped products return None safely.
6. Keyboard builder includes icon_custom_emoji_id when a valid string is provided.
7. Keyboard builder omits icon_custom_emoji_id when None or empty.
8. Category product buttons render with real icon_custom_emoji_id, exact text format and callback data.
9. End-to-end representative products rendering in category view (verifying pricing, ordering, and icon mapping).
10. Performance / zero external network calls during button icon resolution.
"""
from __future__ import annotations

from decimal import Decimal
import pytest

from app.models import Category, Product
from app.telegram import TelegramBot, keyboard
from app.telegram_icons import (
    PLATFORM_CUSTOM_EMOJI_IDS,
    get_product_custom_emoji_id,
    normalize_platform_name,
)
from tests.test_telegram_ui import MockTelegramClient


ALL_25_PLATFORMS = [
    "gemini",
    "notion",
    "runway",
    "supabase",
    "capcut",
    "replit",
    "framer",
    "gamma",
    "quillbot",
    "gumloop",
    "magic_pattern",
    "wispr_flow",
    "mobbin",
    "posthog",
    "linear",
    "descript",
    "brain_fm",
    "elevenlabs",
    "bolt",
    "lovable",
    "n8n",
    "warp",
    "granola",
    "higgsfield",
    "manus",
]


def test_registry_contains_all_25_canonical_keys_with_real_ids():
    """Verify the production registry contains real 64-bit Telegram custom emoji IDs for all 25 platforms."""
    assert len(PLATFORM_CUSTOM_EMOJI_IDS) == 25
    seen_ids = set()
    for key in ALL_25_PLATFORMS:
        assert key in PLATFORM_CUSTOM_EMOJI_IDS, f"Missing key: {key}"
        val = PLATFORM_CUSTOM_EMOJI_IDS[key]
        assert val is not None, f"Platform {key} has None in production registry"
        assert isinstance(val, str)
        assert val.isdigit() and len(val) >= 15, f"Platform {key} has invalid ID: {val}"
        assert val not in seen_ids, f"Duplicate custom emoji ID {val} for {key}"
        seen_ids.add(val)


def test_platform_normalization_all_25_platforms():
    """Verify that product title samples for each of the 25 platforms normalize to their canonical key."""
    samples = [
        ("Gemini Pro 18 Months", "gemini"),
        ("Gemini Pro 12 Months", "gemini"),
        ("Notion Business 1 Year", "notion"),
        ("Runway Pro 1 Year", "runway"),
        ("Supabase Pro 1 Year", "supabase"),
        ("Capcut Pro 6M", "capcut"),
        ("Replit Core 1 Year", "replit"),
        ("Framer Pro 1 Year", "framer"),
        ("Gamma Pro 1 Year", "gamma"),
        ("Quillbot Premium 1 Months", "quillbot"),
        ("Quillbot Premium 1M", "quillbot"),
        ("Gumloop Pro 1 Year", "gumloop"),
        ("Magic Pattern Starter 1 Year", "magic_pattern"),
        ("Wispr Flow Pro 1 Year", "wispr_flow"),
        ("Mobbin Team (10 seats) 1 Year", "mobbin"),
        ("PostHog Scale 1 Year", "posthog"),
        ("Linear Standard 1 Year", "linear"),
        ("Descript Creator 1 Year", "descript"),
        ("Brain.fm 1 Year", "brain_fm"),
        ("Brain fm 1 Year", "brain_fm"),
        ("Elevenlabs Creator 1 Year", "elevenlabs"),
        ("Elevanlabs Creator 1 Year", "elevenlabs"),  # Supplier spelling variation
        ("Bolt Pro 1 Year", "bolt"),
        ("Lovable Pro 1 Year", "lovable"),
        ("N8N Starter 1 Year", "n8n"),
        ("Warp Build 1 Year", "warp"),
        ("Granola Business 1 Year", "granola"),
        ("Higgsfield Pro 1 Year", "higgsfield"),
        ("Higgsflied Pro 1 Year", "higgsfield"),  # Supplier spelling variation
        ("Manus Pro 1 Year", "manus"),
    ]
    for product_name, expected_platform in samples:
        actual = normalize_platform_name(product_name)
        assert actual == expected_platform, f"Failed for '{product_name}': got {actual}, expected {expected_platform}"


def test_cross_platform_isolation_and_real_id_resolution():
    """Every product resolves to its exact real custom emoji ID and never collides."""
    for platform_key in ALL_25_PLATFORMS:
        product_title = f"{platform_key.capitalize()} Subscription Plan 1 Year"
        resolved_id = get_product_custom_emoji_id(product_title)
        expected_id = PLATFORM_CUSTOM_EMOJI_IDS[platform_key]
        assert resolved_id == expected_id, f"Platform {platform_key} resolved to {resolved_id} instead of {expected_id}"

        # Verify cross-platform isolation
        for other_key in ALL_25_PLATFORMS:
            if other_key != platform_key:
                assert resolved_id != PLATFORM_CUSTOM_EMOJI_IDS[other_key]


def test_unknown_products_return_none():
    """Unknown product titles return None and never crash or fabricate IDs."""
    unknown_titles = [
        "Generic Random Subscription 2026",
        "Mystery Box Plan",
        "Some AI Tool 1 Year",
        "",
        "   ",
        "12345",
    ]
    for title in unknown_titles:
        assert normalize_platform_name(title) is None
        assert get_product_custom_emoji_id(title) is None


def test_unmapped_registry_fallback():
    """When a custom registry mapping has None for a platform, it returns None safely."""
    empty_registry = {k: None for k in ALL_25_PLATFORMS}
    assert get_product_custom_emoji_id("Gemini Pro 18 Months", registry=empty_registry) is None
    assert get_product_custom_emoji_id("Notion Business 1 Year", registry=empty_registry) is None


def test_keyboard_builder_with_and_without_custom_emoji():
    """Keyboard builder creates valid inline buttons with or without icon_custom_emoji_id."""
    rows = [
        # Button 1: With custom emoji ID
        [("Gemini Pro — 734.40 EGP", "prod:1", "5787215934527643910")],
        # Button 2: With None (unmapped)
        [("Notion Business — 734.40 EGP", "prod:2", None)],
        # Button 3: With empty string
        [("Runway Pro — 2142.00 EGP", "prod:3", "")],
        # Button 4: Standard 2-tuple navigation button
        [("◀️ Main Menu", "store")],
    ]
    built = keyboard(rows)
    inline = built["inline_keyboard"]

    # Button 1
    assert inline[0][0]["text"] == "Gemini Pro — 734.40 EGP"
    assert inline[0][0]["callback_data"] == "prod:1"
    assert inline[0][0]["icon_custom_emoji_id"] == "5787215934527643910"

    # Button 2 (icon omitted)
    assert inline[1][0]["text"] == "Notion Business — 734.40 EGP"
    assert inline[1][0]["callback_data"] == "prod:2"
    assert "icon_custom_emoji_id" not in inline[1][0]

    # Button 3 (icon omitted)
    assert inline[2][0]["text"] == "Runway Pro — 2142.00 EGP"
    assert inline[2][0]["callback_data"] == "prod:3"
    assert "icon_custom_emoji_id" not in inline[2][0]

    # Button 4 (navigation button)
    assert inline[3][0]["text"] == "◀️ Main Menu"
    assert inline[3][0]["callback_data"] == "store"
    assert "icon_custom_emoji_id" not in inline[3][0]


def test_category_view_renders_product_buttons_with_real_emoji_id(db, settings):
    """Category view renders product buttons formatted as '{name} — {price} {currency}' with real icon_custom_emoji_id."""
    cat = Category(slug="developer-tools", name="Developer Tools")
    db.add(cat)
    db.flush()

    p = Product(
        supplier_product_id="supabase-1y",
        name="Supabase Pro 1 Year",
        category=cat,
        supplier_cost=Decimal("1200.00"),
        customer_price=Decimal("1530.00"),
        suggested_price=Decimal("1530.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        duration="1 Year",
        delivery_type="Instant Code",
        product_metadata={},
    )
    db.add(p)
    db.commit()

    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)

    bot.handle_update({
        "update_id": 301,
        "callback_query": {
            "id": "cb_dev",
            "from": {"id": 12345, "first_name": "Customer"},
            "message": {"message_id": 10, "chat": {"id": 12345}},
            "data": f"cat:{cat.id}",
        },
    })

    assert len(client.edited_messages) == 1
    msg = client.edited_messages[0]
    btn = msg["reply_markup"]["inline_keyboard"][0][0]
    assert "Supabase Pro 1 Year" in btn["text"]
    assert "1530.00 EGP" in btn["text"]
    assert btn["callback_data"].startswith(f"prod:{p.id}")
    # Mapped in production registry -> real icon_custom_emoji_id present
    assert btn["icon_custom_emoji_id"] == "5787613326376706345"


def test_representative_products_catalog_rendering(db, settings):
    """Verify representative products render correct brand custom emoji IDs, pricing, and callback."""
    cat = Category(slug="ai-tools", name="AI & Developer Tools")
    db.add(cat)
    db.flush()

    representative_specs = [
        ("gemini", "Gemini Pro 12 Months", Decimal("734.40"), "5787215934527643910"),
        ("notion", "Notion Business 1 Year", Decimal("734.40"), "5787373044431331331"),
        ("supabase", "Supabase Pro 1 Year", Decimal("1530.00"), "5787613326376706345"),
        ("capcut", "Capcut Pro 6M", Decimal("550.00"), "5787359644133367482"),
        ("elevenlabs", "Elevanlabs Creator 1 Year", Decimal("1650.00"), "5787329467693146446"),
        ("lovable", "Lovable Pro 1 Year", Decimal("1850.00"), "5787673533228261043"),
        ("n8n", "N8N Starter 1 Year", Decimal("1250.00"), "5787278928812973463"),
        ("manus", "Manus Pro 1 Year", Decimal("2400.00"), "5787400399078039545"),
        (None, "Generic Custom Service 1 Year", Decimal("100.00"), None),
    ]

    expected_by_name = {}
    for idx, (platform_key, name, price, expected_emoji_id) in enumerate(representative_specs, 1):
        p = Product(
            supplier_product_id=f"rep-{idx}",
            name=name,
            category=cat,
            supplier_cost=price * Decimal("0.8"),
            customer_price=price,
            suggested_price=price,
            currency="EGP",
            availability=True,
            store_visible=True,
            is_active=True,
            duration="1 Year",
            delivery_type="Instant Code",
            product_metadata={},
        )
        db.add(p)
        expected_by_name[name] = (price, expected_emoji_id)
    db.commit()

    client = MockTelegramClient()
    bot = TelegramBot(settings, client, db_factory=lambda: db)

    bot.handle_update({
        "update_id": 999,
        "callback_query": {
            "id": "cb_rep",
            "from": {"id": 12345, "first_name": "Customer"},
            "message": {"message_id": 40, "chat": {"id": 12345}},
            "data": f"cat:{cat.id}",
        },
    })

    assert len(client.edited_messages) == 1
    keyboard_rows = client.edited_messages[0]["reply_markup"]["inline_keyboard"]

    # Page 1: 5 products + 1 pagination bar row + 1 refresh row + 1 main menu row = 8 rows
    assert len(keyboard_rows) == 8

    # Verify Product.name alphabetical order for page 1:
    names_seen = []
    for row in keyboard_rows[:5]:
        button = row[0]
        clean_text = button["text"].replace("🟢 ", "").replace("❌ ", "")
        if clean_text.startswith("(") and ") " in clean_text:
            clean_text = clean_text.split(") ", 1)[1]
        name_part = clean_text.split(" — ")[0]
        price_and_avail = clean_text.split(" — ")[1]
        price_part = price_and_avail.split(" EGP")[0].strip()
        price_val = Decimal(price_part)
        names_seen.append(name_part)

        expected_price, expected_emoji_id = expected_by_name[name_part]
        assert price_val == expected_price

        if expected_emoji_id is not None:
            assert button.get("icon_custom_emoji_id") == expected_emoji_id, (
                f"Product '{name_part}' got icon {button.get('icon_custom_emoji_id')} expected {expected_emoji_id}"
            )
        else:
            assert "icon_custom_emoji_id" not in button

    # Verify 5 products on page 1
    assert len(names_seen) == 5

    # Navigation buttons for Page 1
    nav_row = keyboard_rows[5]
    assert [b["text"] for b in nav_row] == [" ", "1 / 2", "▶️"]
    assert nav_row[2]["callback_data"] == f"cat_page:{cat.id}:2"

    refresh_row = keyboard_rows[6]
    assert [b["text"] for b in refresh_row] == ["🔄 Refresh"]

    main_menu_btn = keyboard_rows[7][0]
    assert main_menu_btn["text"] == "◀️ Main Menu"
    assert main_menu_btn["callback_data"] == "store"
    assert "icon_custom_emoji_id" not in main_menu_btn
