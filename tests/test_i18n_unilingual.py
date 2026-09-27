"""Unit tests verifying strict unilingual bot messaging and localization (i18n).

Ensures that:
1. resolve_lang correctly identifies Arabic vs English/other codes across strings, dicts, and DB objects.
2. BUTTON_LABELS contains strictly single-language button labels (no Arabic/English mixing in the same button).
3. All message templates return 100% unilingual text:
   - English ("en") contains 0 Arabic characters.
   - Arabic ("ar") contains Arabic characters and no bilingual separators.
4. TelegramBot._get_user_lang resolves language accurately from update payload and DB fallback.
5. Referral welcome and referrer notifications respect independent language preferences of both users.
6. Withdrawal, luck, deposit, and campaign notification builders deliver strictly unilingual messages.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.i18n import (
    BUTTON_LABELS,
    resolve_lang,
    t_btn,
    t_campaign_winner_notification,
    t_deposit_amount_prompt,
    t_deposit_cancelled,
    t_deposit_confirmed,
    t_deposit_failed_notice,
    t_deposit_init,
    t_deposit_invalid_amount,
    t_deposit_invalid_phone,
    t_deposit_method_prompt,
    t_deposit_phone_prompt,
    t_giveaway_completed_broadcast,
    t_luck_arena_screen,
    t_luck_notification_lost,
    t_luck_notification_won,
    t_market_miniapp_text,
    t_product_deep_link,
    t_referral_welcome_active_gw,
    t_referral_welcome_global_gw,
    t_referral_welcome_lucky_box,
    t_referrer_notification_gw,
    t_referrer_notification_lucky_box,
    t_store_header,
    t_tickets_screen,
    t_wallet_dashboard,
    t_withdrawal_notification,
)
from app.services.withdrawal_notifications import (
    NOTIFICATION_TYPE_WITHDRAWAL_APPROVED,
    NOTIFICATION_TYPE_WITHDRAWAL_CANCELLED,
    NOTIFICATION_TYPE_WITHDRAWAL_FAILED,
    NOTIFICATION_TYPE_WITHDRAWAL_PAID,
    NOTIFICATION_TYPE_WITHDRAWAL_REJECTED,
    NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED,
    _format_customer_withdrawal_message,
)

ARABIC_REGEX = re.compile(r"[\u0600-\u06FF]")
LATIN_REGEX = re.compile(r"[A-Za-z]")


class DummyUser:
    def __init__(self, language_code: str | None) -> None:
        self.language_code = language_code


# ---------------------------------------------------------------------------
# 1. Test resolve_lang
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "input_val, expected",
    [
        ("ar", "ar"),
        ("AR", "ar"),
        ("ar-EG", "ar"),
        ("ar-SA", "ar"),
        ("ar_AE", "ar"),
        ("arabic", "ar"),
        ("en", "en"),
        ("EN", "en"),
        ("en-US", "en"),
        ("fr", "en"),
        ("es", "en"),
        ("ru", "en"),
        ("de", "en"),
        ("", "en"),
        (None, "en"),
        ({"language_code": "ar"}, "ar"),
        ({"language_code": "ar-EG"}, "ar"),
        ({"language_code": "en"}, "en"),
        ({"language_code": "fr"}, "en"),
        ({"language_code": None}, "en"),
        ({}, "en"),
        (DummyUser("ar"), "ar"),
        (DummyUser("ar-SA"), "ar"),
        (DummyUser("en"), "en"),
        (DummyUser(None), "en"),
    ],
)
def test_resolve_lang(input_val: Any, expected: str) -> None:
    assert resolve_lang(input_val) == expected


# ---------------------------------------------------------------------------
# 2. Test BUTTON_LABELS Catalog and t_btn
# ---------------------------------------------------------------------------

def test_button_labels_catalog_integrity() -> None:
    """Ensure all buttons have both ar and en, and are strictly unilingual."""
    for key, translations in BUTTON_LABELS.items():
        assert "ar" in translations, f"Button '{key}' missing Arabic translation"
        assert "en" in translations, f"Button '{key}' missing English translation"

        ar_text = translations["ar"]
        en_text = translations["en"]

        # Arabic button must contain Arabic characters
        assert ARABIC_REGEX.search(ar_text), f"Arabic button '{key}' has no Arabic characters: {ar_text}"
        # Arabic button must NOT contain English letters
        assert not LATIN_REGEX.search(ar_text), f"Arabic button '{key}' contains Latin characters: {ar_text}"

        # English button must NOT contain Arabic characters
        assert not ARABIC_REGEX.search(en_text), f"English button '{key}' contains Arabic characters: {en_text}"

        # Neither button should contain bilingual pipe '|' or ' / '
        assert "|" not in ar_text and " / " not in ar_text, f"Arabic button '{key}' has separator: {ar_text}"
        assert "|" not in en_text and " / " not in en_text, f"English button '{key}' has separator: {en_text}"


def test_t_btn_helper() -> None:
    assert t_btn("main_menu", "ar") == "🏠 القائمة الرئيسية"
    assert t_btn("main_menu", "en") == "🏠 Main Menu"
    assert t_btn("open_market_miniapp", "ar") == "🛍️ فتح المتجر 🚀"
    assert t_btn("open_market_miniapp", "en") == "🛍️ Open Market 🚀"
    assert t_btn("unknown_key", "ar", fallback="Fallback") == "Fallback"


# ---------------------------------------------------------------------------
# 3. Test All Message Templates (Zero Arabic in English, Valid Arabic in Arabic)
# ---------------------------------------------------------------------------

ALL_TEMPLATES: list[tuple[str, Any, dict[str, Any]]] = [
    ("t_store_header", t_store_header, {}),
    ("t_market_miniapp_text", t_market_miniapp_text, {}),
    ("t_product_deep_link", t_product_deep_link, {"product_name": "Test Product", "price": "100.00", "currency": "EGP"}),
    ("t_referral_welcome_active_gw_cred", t_referral_welcome_active_gw, {"referrer_display": "Ahmed", "gw_name": "Weekly Draw", "prize_details": "1000 EGP", "reward_credited": True}),
    ("t_referral_welcome_active_gw_nocred", t_referral_welcome_active_gw, {"referrer_display": "Ahmed", "gw_name": "Weekly Draw", "prize_details": "1000 EGP", "reward_credited": False}),
    ("t_referral_welcome_global_gw_cred", t_referral_welcome_global_gw, {"referrer_display": "Ahmed", "reward_credited": True}),
    ("t_referral_welcome_global_gw_nocred", t_referral_welcome_global_gw, {"referrer_display": "Ahmed", "reward_credited": False}),
    ("t_referral_welcome_lucky_box", t_referral_welcome_lucky_box, {"referrer_display": "Ahmed"}),
    ("t_referrer_notification_gw_cred", t_referrer_notification_gw, {"friend_display": "Mohamed", "gw_name": "Mega Draw", "reward_credited": True}),
    ("t_referrer_notification_gw_nocred", t_referrer_notification_gw, {"friend_display": "Mohamed", "gw_name": None, "reward_credited": False}),
    ("t_referrer_notification_lucky_box_box", t_referrer_notification_lucky_box, {"friend_display": "Mohamed", "earned_box": True}),
    ("t_referrer_notification_lucky_box_nobox", t_referrer_notification_lucky_box, {"friend_display": "Mohamed", "earned_box": False}),
    ("t_wallet_dashboard", t_wallet_dashboard, {"balance_str": "250.00", "locked_str": "0.00"}),
    ("t_deposit_init", t_deposit_init, {}),
    ("t_deposit_amount_prompt", t_deposit_amount_prompt, {}),
    ("t_deposit_method_prompt", t_deposit_method_prompt, {"amount": 50.0}),
    ("t_deposit_phone_prompt", t_deposit_phone_prompt, {"wallet_name": "Vodafone Cash", "amount": 50.0}),
    ("t_deposit_invalid_amount", t_deposit_invalid_amount, {}),
    ("t_deposit_invalid_phone", t_deposit_invalid_phone, {}),
    ("t_deposit_confirmed_bal", t_deposit_confirmed, {"amount": 100.0, "balance_after": 200.0}),
    ("t_deposit_confirmed_nobal", t_deposit_confirmed, {"amount": 100.0, "balance_after": None}),
    ("t_deposit_failed_notice", t_deposit_failed_notice, {"amount": 100.0}),
    ("t_deposit_cancelled", t_deposit_cancelled, {"internal_id": "DEP-12345"}),
    ("t_tickets_screen", t_tickets_screen, {"available_tickets": 5}),
    ("t_luck_arena_screen", t_luck_arena_screen, {}),
    ("t_luck_notification_won", t_luck_notification_won, {"prize_amount": "50.00", "currency": "EGP"}),
    ("t_luck_notification_lost", t_luck_notification_lost, {"tickets_burned": 2}),
    ("t_withdrawal_notification_req", t_withdrawal_notification, {"status": "REQUESTED", "internal_id": "WTH-01", "amount": "100.00", "currency": "EGP", "dest_type": "Vodafone Cash", "dest_masked": "010****1234"}),
    ("t_withdrawal_notification_app", t_withdrawal_notification, {"status": "APPROVED", "internal_id": "WTH-01", "amount": "100.00", "currency": "EGP", "dest_type": "Vodafone Cash", "dest_masked": "010****1234"}),
    ("t_withdrawal_notification_paid", t_withdrawal_notification, {"status": "PAID", "internal_id": "WTH-01", "amount": "100.00", "currency": "EGP", "dest_type": "Vodafone Cash", "dest_masked": "010****1234"}),
    ("t_withdrawal_notification_rej", t_withdrawal_notification, {"status": "REJECTED", "internal_id": "WTH-01", "amount": "100.00", "currency": "EGP", "dest_type": "Vodafone Cash", "dest_masked": "010****1234"}),
    ("t_withdrawal_notification_canc", t_withdrawal_notification, {"status": "CANCELLED", "internal_id": "WTH-01", "amount": "100.00", "currency": "EGP", "dest_type": "Vodafone Cash", "dest_masked": "010****1234"}),
    ("t_withdrawal_notification_fail", t_withdrawal_notification, {"status": "FAILED", "internal_id": "WTH-01", "amount": "100.00", "currency": "EGP", "dest_type": "Vodafone Cash", "dest_masked": "010****1234"}),
    ("t_giveaway_completed_broadcast", t_giveaway_completed_broadcast, {"gw_name": "Eid Draw", "prizes_delivered": 5, "total_prizes": 5, "participants": 20, "entries": 40}),
    ("t_campaign_winner_notification", t_campaign_winner_notification, {"campaign_title": "Summer Fest", "prize_title": "1 Year Netflix", "claim_ref": "CLM-9988"}),
]


@pytest.mark.parametrize("name,fn,kwargs", ALL_TEMPLATES)
def test_templates_strict_unilingual(name: str, fn: Any, kwargs: dict[str, Any]) -> None:
    en_msg = fn("en", **kwargs)
    ar_msg = fn("ar", **kwargs)

    # 1. English message must NOT contain any Arabic characters
    assert not ARABIC_REGEX.search(en_msg), f"Template '{name}' (en) contains Arabic characters: {en_msg}"

    # 2. Arabic message MUST contain Arabic characters
    assert ARABIC_REGEX.search(ar_msg), f"Template '{name}' (ar) contains NO Arabic characters: {ar_msg}"

    # 3. Neither message should have bilingual pipe '|' or ' / '
    assert "|" not in en_msg and " / " not in en_msg, f"Template '{name}' (en) has bilingual separator: {en_msg}"
    assert "|" not in ar_msg and " / " not in ar_msg, f"Template '{name}' (ar) has bilingual separator: {ar_msg}"


# ---------------------------------------------------------------------------
# 4. Test Customer Withdrawal Notification Helper
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "event_type, status_keyword_en, status_keyword_ar",
    [
        (NOTIFICATION_TYPE_WITHDRAWAL_REQUESTED, "Received", "استلام"),
        (NOTIFICATION_TYPE_WITHDRAWAL_APPROVED, "Approved", "الموافقة"),
        (NOTIFICATION_TYPE_WITHDRAWAL_PAID, "Completed", "تحويل"),
        (NOTIFICATION_TYPE_WITHDRAWAL_REJECTED, "Rejected", "رفض"),
        (NOTIFICATION_TYPE_WITHDRAWAL_CANCELLED, "Cancelled", "إلغاء"),
        (NOTIFICATION_TYPE_WITHDRAWAL_FAILED, "Failed", "تعذر"),
    ],
)
def test_format_customer_withdrawal_message(event_type: str, status_keyword_en: str, status_keyword_ar: str) -> None:
    payload = {
        "amount": "500.00",
        "currency": "EGP",
        "destination_type": "Vodafone Cash",
        "destination_account_masked": "010****5678",
        "internal_id": "WTH-2026-0001",
    }

    en_msg = _format_customer_withdrawal_message(event_type, payload, lang="en")
    ar_msg = _format_customer_withdrawal_message(event_type, payload, lang="ar")

    assert status_keyword_en in en_msg
    assert not ARABIC_REGEX.search(en_msg)
    assert "|" not in en_msg

    assert status_keyword_ar in ar_msg
    assert ARABIC_REGEX.search(ar_msg)
    assert "|" not in ar_msg


# ---------------------------------------------------------------------------
# 5. Test TelegramBot Language Resolution Helper
# ---------------------------------------------------------------------------

def test_telegram_bot_get_user_lang() -> None:
    from app.telegram import TelegramBot

    bot = TelegramBot.__new__(TelegramBot)

    # 1. User payload dict with Arabic language_code
    assert bot._get_user_lang(None, 12345, {"language_code": "ar"}) == "ar"
    assert bot._get_user_lang(None, 12345, {"language_code": "ar-EG"}) == "ar"

    # 2. User payload dict with English or other language_code
    assert bot._get_user_lang(None, 12345, {"language_code": "en"}) == "en"
    assert bot._get_user_lang(None, 12345, {"language_code": "fr"}) == "en"

    # 3. User payload dict missing language_code, fallback to DB
    mock_db = MagicMock()
    mock_db.scalar.return_value = "ar"
    assert bot._get_user_lang(mock_db, 12345, {}) == "ar"

    mock_db.scalar.return_value = "en"
    assert bot._get_user_lang(mock_db, 12345, None) == "en"

    mock_db.scalar.return_value = None
    assert bot._get_user_lang(mock_db, 12345, None) == "en"
