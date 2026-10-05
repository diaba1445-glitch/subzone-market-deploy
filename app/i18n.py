"""SubZone Market Localization Module (i18n)

Centralized internationalization for customer-facing bot messages, buttons,
and notification templates. Supports strict single-language delivery:
- Arabic ("ar") when user language code starts with "ar" (e.g., ar, ar-EG, ar-SA)
- English ("en") for all other languages or when language code is unset.
"""

from __future__ import annotations

from decimal import Decimal
import html
from typing import Any


def resolve_lang(user_or_code: Any = None) -> str:
    """Resolve a Telegram user object, dict, DB User instance, or string code to 'ar' or 'en'.

    Rules:
      - If language_code starts with 'ar' (case-insensitive) -> 'ar'
      - Otherwise -> 'en'
    """
    raw: str | None = None
    if isinstance(user_or_code, str):
        raw = user_or_code
    elif isinstance(user_or_code, dict):
        raw = str(user_or_code.get("language_code") or "")
    elif hasattr(user_or_code, "language_code"):
        raw = str(getattr(user_or_code, "language_code") or "")

    code = (raw or "").strip().lower()
    return "ar" if code.startswith("ar") else "en"


# ---------------------------------------------------------------------------
# Button Labels Catalog
# ---------------------------------------------------------------------------

BUTTON_LABELS: dict[str, dict[str, str]] = {
    # Store navigation
    "open_market_miniapp": {
        "ar": "🛍️ فتح المتجر 🚀",
        "en": "🛍️ Open Market 🚀",
    },
    "open_store_miniapp": {
        "ar": "🛍️ فتح المتجر 🚀",
        "en": "🛍️ Open Store 🚀",
    },
    "browse_store": {
        "ar": "🛍️ تصفح المتجر",
        "en": "🛍️ Browse Store",
    },
    "store_menu": {
        "ar": "🛍️ المتجر",
        "en": "🛍️ Store Menu",
    },
    "main_menu": {
        "ar": "🏠 القائمة الرئيسية",
        "en": "🏠 Main Menu",
    },
    "my_orders": {
        "ar": "📦 طلباتي",
        "en": "📦 My Orders",
    },
    "view_my_orders": {
        "ar": "📦 عرض طلباتي",
        "en": "📦 View My Orders",
    },
    "payment_methods": {
        "ar": "💳 طرق الدفع",
        "en": "💳 Payment Methods",
    },
    "promotions": {
        "ar": "🏷️ العروض والخصومات",
        "en": "🏷️ Promotions",
    },
    "giveaways": {
        "ar": "🎁 السحوبات",
        "en": "🎁 Giveaways",
    },
    "view_giveaways": {
        "ar": "🎁 عرض السحوبات",
        "en": "🎁 View Giveaways",
    },
    "open_giveaways_miniapp": {
        "ar": "🎁 فتح السحوبات 🚀",
        "en": "🎁 Open Giveaways 🚀",
    },
    "open_active_giveaway_miniapp": {
        "ar": "🎁 فتح فعالية السحب 🚀",
        "en": "🎁 Open Giveaway 🚀",
    },
    "my_account": {
        "ar": "👤 حسابي",
        "en": "👤 My Account",
    },
    "support": {
        "ar": "📞 الدعم الفني",
        "en": "📞 Support",
    },
    "cancel": {
        "ar": "◀️ إلغاء",
        "en": "◀️ Cancel",
    },
    "back": {
        "ar": "◀️ رجوع",
        "en": "◀️ Back",
    },
    "wallet": {
        "ar": "💼 المحفظة",
        "en": "💼 Wallet",
    },
    "my_wallet": {
        "ar": "💼 محفظتي",
        "en": "💼 My Wallet",
    },
    "open_wallet": {
        "ar": "💼 فتح المحفظة",
        "en": "💼 Open Wallet",
    },
    "deposit_funds": {
        "ar": "➕ إيداع رصيد",
        "en": "➕ Deposit Funds",
    },
    "referral_hub": {
        "ar": "👥 برنامج الدعوات",
        "en": "👥 Referral Hub",
    },
    "pick_lucky_number": {
        "ar": "🎟 اختيار رقم الحظ",
        "en": "🎟 Pick Lucky Number",
    },
    "vf_cash": {
        "ar": "🔴 فودافون كاش",
        "en": "🔴 Vodafone Cash",
    },
    "or_cash": {
        "ar": "🟠 أورنج كاش",
        "en": "🟠 Orange Cash",
    },
    "et_cash": {
        "ar": "🟡 اتصالات كاش",
        "en": "🟡 Etisalat Cash",
    },
    "custom_amount": {
        "ar": "✏️ مبلغ مخصص",
        "en": "✏️ Custom Amount",
    },
    "refresh": {
        "ar": "🔄 تحديث",
        "en": "🔄 Refresh",
    },
}


def t_btn(key: str, lang: str, fallback: str = "") -> str:
    """Get button text for key in target language."""
    labels = BUTTON_LABELS.get(key)
    if labels and lang in labels:
        return labels[lang]
    if labels and "en" in labels:
        return labels["en"]
    return fallback or key


# ---------------------------------------------------------------------------
# Message Formatter Helpers
# ---------------------------------------------------------------------------

def t_store_header(lang: str) -> str:
    if lang == "ar":
        return (
            "🛍️ <b>متجر سب زون الرقمي</b>\n\n"
            "اشتراكات رقمية وخدمات بريميوم أصلية مع تسليم فوري.\n\n"
            "اختر ما يناسبك أدناه:"
        )
    return (
        "🛍️ SubZone Store\n\n"
        "Premium digital subscriptions and services.\n\n"
        "Choose what you need below:"
    )


def t_market_miniapp_text(lang: str) -> str:
    if lang == "ar":
        return (
            "🛍️ <b>متجر سب زون الرقمي</b>\n\n"
            "تصفح جميع الاشتراكات والخدمات الرقمية، واستفد من العروض الحصرية والدفع الفوري عبر المحافظ الإلكترونية:\n\n"
            "👇 اضغط على الزر أدناه لفتح المتجر مباشرة داخل تليجرام:"
        )
    return (
        "🛍️ <b>SubZone Market</b>\n\n"
        "Browse all digital subscriptions and services, enjoy exclusive offers, and pay instantly via electronic wallets:\n\n"
        "👇 Click the button below to open the store directly in Telegram:"
    )


def t_product_deep_link(
    lang: str,
    product_name: str,
    price: str,
    currency: str,
) -> str:
    p_safe = html.escape(product_name)
    curr_safe = html.escape(currency or "EGP")
    if lang == "ar":
        return (
            f"📦 <b>{p_safe}</b>\n\n"
            f"💰 السعر: <b>{price} {curr_safe}</b>\n"
            f"⚡ التسليم: <b>فوري</b>\n\n"
            f"👇 اضغط على الزر أدناه لفتح المنتج وإتمام الطلب في المتجر مباشرة:"
        )
    return (
        f"📦 <b>{p_safe}</b>\n\n"
        f"💰 Price: <b>{price} {curr_safe}</b>\n"
        f"⚡ Delivery: <b>Instant</b>\n\n"
        f"👇 Click the button below to open the product and complete your order:"
    )


def t_referral_welcome_active_gw(
    lang: str,
    referrer_display: str,
    gw_name: str,
    prize_details: str,
    reward_credited: bool,
) -> str:
    ref_safe = html.escape(referrer_display)
    gw_safe = html.escape(gw_name)
    prize_safe = html.escape(prize_details)

    if lang == "ar":
        if reward_credited:
            return (
                "🎉 <b>مرحباً بك في سب زون ماركت!</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "👋 انضممت عبر دعوة من:\n"
                f"<b>{ref_safe}</b>\n\n"
                "🎁 <b>حصلت أنت وصديقك على تذكرة سحب مجانية!</b>\n\n"
                "🎟 <b>الفعالية النشطة:</b>\n"
                f"<b>{gw_safe}</b>\n\n"
                "🎁 <b>الجائزة:</b>\n"
                f"<b>{prize_safe}</b>\n\n"
                "✅ <b>تم شحن التذكرة وهي جاهزة لاختيار رقمك الآن!</b>"
            )
        return (
            "🎉 <b>مرحباً بك في سب زون ماركت!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "👋 انضممت عبر دعوة من:\n"
            f"<b>{ref_safe}</b>\n\n"
            "🎟 <b>الفعالية النشطة:</b>\n"
            f"<b>{gw_safe}</b>\n\n"
            "🎁 <b>الجائزة:</b>\n"
            f"<b>{prize_safe}</b>\n\n"
            "✨ تصفح فعالياتنا ومتجرنا للحصول على تذاكر وجوائز قيمة!"
        )

    # English
    if reward_credited:
        return (
            "🎉 <b>Welcome to SubZone Market!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "👋 You joined via an invitation from:\n"
            f"<b>{ref_safe}</b>\n\n"
            "🎁 <b>You and your friend each received 1 Free Giveaway Ticket!</b>\n\n"
            "🎟 <b>Active Campaign:</b>\n"
            f"<b>{gw_safe}</b>\n\n"
            "🎁 <b>Prize:</b>\n"
            f"<b>{prize_safe}</b>\n\n"
            "✅ <b>Ticket credited and ready to pick!</b>"
        )
    return (
        "🎉 <b>Welcome to SubZone Market!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "👋 You joined via an invitation from:\n"
        f"<b>{ref_safe}</b>\n\n"
        "🎟 <b>Active Campaign:</b>\n"
        f"<b>{gw_safe}</b>\n\n"
        "🎁 <b>Prize:</b>\n"
        f"<b>{prize_safe}</b>\n\n"
        "✨ Browse our store and events to participate and win valuable prizes!"
    )


def t_referral_welcome_global_gw(
    lang: str,
    referrer_display: str,
    reward_credited: bool,
) -> str:
    ref_safe = html.escape(referrer_display)
    if lang == "ar":
        if reward_credited:
            return (
                "🎉 <b>مرحباً بك في سب زون ماركت!</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "👋 انضممت عبر دعوة من:\n"
                f"<b>{ref_safe}</b>\n\n"
                "🎁 <b>حصلت أنت وصديقك على تذكرة سحب عامة مجانية!</b>\n\n"
                "✅ <b>تم شحن التذكرة في حسابك!</b>\n"
                "تذكرتك محفوظة ويمكنك استخدامها فور بدء السحب القادم 🚀"
            )
        return (
            "🎉 <b>مرحباً بك في سب زون ماركت!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "👋 انضممت عبر دعوة من:\n"
            f"<b>{ref_safe}</b>\n\n"
            "أهلاً بك في متجر سب زون! تصفح المتجر والفعاليات للبدء:"
        )

    # English
    if reward_credited:
        return (
            "🎉 <b>Welcome to SubZone Market!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "👋 You joined via an invitation from:\n"
            f"<b>{ref_safe}</b>\n\n"
            "🎁 <b>You and your friend each received 1 Global Free Giveaway Ticket!</b>\n\n"
            "✅ <b>Ticket credited to your account!</b>\n"
            "Your ticket is saved and can be used on any upcoming giveaway 🚀"
        )
    return (
        "🎉 <b>Welcome to SubZone Market!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "👋 You joined via an invitation from:\n"
        f"<b>{ref_safe}</b>\n\n"
        "Welcome to SubZone! Browse our store and events to get started:"
    )


def t_referral_welcome_lucky_box(
    lang: str,
    referrer_display: str,
) -> str:
    ref_safe = html.escape(referrer_display)
    if lang == "ar":
        return (
            "🎉 <b>مرحباً بك في سب زون ماركت!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "👋 انضممت عبر دعوة من:\n"
            f"<b>{ref_safe}</b>\n\n"
            "أكمل طلبك الأول لفتح صناديق الحظ الذهبية الحصرية لك ولصديقك!\n\n"
            "تصفح منتجاتنا أدناه للبدء."
        )
    return (
        "🎉 <b>Welcome to SubZone Market!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "👋 You joined via an invitation from:\n"
        f"<b>{ref_safe}</b>\n\n"
        "Complete your first purchase to unlock exclusive Gold Lucky Boxes for both you and your friend!\n\n"
        "Browse our catalog below to get started."
    )


def t_referrer_notification_gw(
    lang: str,
    friend_display: str,
    gw_name: str | None,
    reward_credited: bool,
) -> str:
    friend_safe = html.escape(friend_display)
    if lang == "ar":
        if reward_credited and gw_name:
            gw_safe = html.escape(gw_name)
            earned_note = (
                f"🎁 <b>حصلتما معاً على تذكرة سحب مجانية في:</b>\n"
                f"🎁 <b>{gw_safe}</b>!\n\n"
            )
        elif reward_credited:
            earned_note = "🎁 <b>حصلتما معاً على تذكرة سحب عامة مجانية!</b>\n\n"
        else:
            earned_note = ""

        return (
            "🎉 <b>صديق جديد انضم لدعوتك!</b>\n\n"
            f"انضم صديقك {friend_safe} عبر رابط دعوتك الخاص!\n\n"
            f"{earned_note}"
            "افتح الفعالية لاختيار رقمك وتأكيد مشاركتك 🚀"
        )

    # English
    if reward_credited and gw_name:
        gw_safe = html.escape(gw_name)
        earned_note = (
            f"🎁 <b>You both earned 1 free ticket chance in:</b>\n"
            f"🎁 <b>{gw_safe}</b>!\n\n"
        )
    elif reward_credited:
        earned_note = "🎁 <b>You both earned 1 Global Free Ticket Chance in our Giveaway System!</b>\n\n"
    else:
        earned_note = ""

    return (
        "🎉 <b>New Referral!</b>\n\n"
        f"Your friend {friend_safe} just joined SubZone via your invite link!\n\n"
        f"{earned_note}"
        "Open the event to pick your number and confirm your entry 🚀"
    )


def t_referrer_notification_lucky_box(
    lang: str,
    friend_display: str,
    earned_box: bool,
) -> str:
    friend_safe = html.escape(friend_display)
    if lang == "ar":
        earned_msg = "لقد حصلت على <b>صندوق حظ فضي 🥈</b>!\n\n" if earned_box else ""
        return (
            "🎉 <b>صديق جديد انضم لدعوتك!</b>\n\n"
            f"انضم صديقك {friend_safe} عبر رابط دعوتك الخاص!\n\n"
            f"{earned_msg}"
            "افتح برنامج الإحالة لتفقد مكافآتك!"
        )

    earned_msg = "You earned <b>1 Silver Lucky Box 🥈</b>!\n\n" if earned_box else ""
    return (
        "🎉 <b>New Referral!</b>\n\n"
        f"Your friend {friend_safe} just joined SubZone via your invite link!\n\n"
        f"{earned_msg}"
        "Open /referral to check your rewards!"
    )


def t_referral_welcome_wallet(
    lang: str,
    referrer_display: str,
    reward_credited: bool,
    amount: Decimal | str | float = "0.00",
) -> str:
    ref_safe = html.escape(referrer_display)
    amt_str = f"{Decimal(str(amount)):.2f}"
    if lang == "ar":
        bonus_msg = (
            f"💰 <b>تمت إضافة مكافأة ترحيبية بقيمة {amt_str} ج.م إلى رصيد محفظتك!</b>\n\n"
            if reward_credited
            else ""
        )
        return (
            "🎉 <b>مرحباً بك في سب زون ماركت!</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "👋 انضممت عبر دعوة من:\n"
            f"<b>{ref_safe}</b>\n\n"
            f"{bonus_msg}"
            "تصفح منتجاتنا ومحفظتك أدناه للبدء 🚀"
        )

    bonus_msg = (
        f"💰 <b>{amt_str} EGP welcome bonus has been credited to your wallet balance.</b>\n\n"
        if reward_credited
        else ""
    )
    return (
        "🎉 <b>Welcome to SubZone Market!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "👋 You joined via an invitation from:\n"
        f"<b>{ref_safe}</b>\n\n"
        f"{bonus_msg}"
        "Browse our store or check your wallet below to get started 🚀"
    )


def t_referrer_notification_wallet(
    lang: str,
    friend_display: str,
    reward_credited: bool,
    amount: Decimal | str | float = "0.00",
) -> str:
    friend_safe = html.escape(friend_display)
    amt_str = f"{Decimal(str(amount)):.2f}"
    if lang == "ar":
        deposit_note = (
            f"💰 <b>تم إيداع {amt_str} ج.م مباشرة في رصيد محفظتك!</b>\n\n"
            if reward_credited
            else ""
        )
        return (
            "🎉 <b>صديق جديد انضم لدعوتك!</b>\n\n"
            f"انضم صديقك {friend_safe} عبر رابط دعوتك الخاص!\n\n"
            f"{deposit_note}"
            "افتح المحفظة للاطلاع على رصيدك أو تصفح المتجر 🚀"
        )

    deposit_note = (
        f"💰 <b>{amt_str} EGP has been deposited directly into your wallet balance.</b>\n\n"
        if reward_credited
        else ""
    )
    return (
        "🎉 <b>New Referral!</b>\n\n"
        f"Your friend {friend_safe} just joined SubZone via your invite link!\n\n"
        f"{deposit_note}"
        "Open your wallet to view your balance or browse the store 🚀"
    )


def t_wallet_dashboard(lang: str, balance_str: str, locked_str: str) -> str:
    if lang == "ar":
        return (
            "💼 <b>محفظة سب زون الرقمية</b>\n\n"
            f"💰 <b>الرصيد المتاح:</b> <code>{balance_str} EGP</code>\n"
            f"🔒 <b>الرصيد المعلق:</b> <code>{locked_str} EGP</code>\n\n"
            "• استخدم رصيدك للشراء والدفع الفوري بضغطة زر.\n"
            "• يمكنك سحب أرباحك عبر المحافظ الإلكترونية (فودافون كاش، أورنج كاش، اتصالات كاش، وي باي).\n\n"
            "👇 اختر العملية المطلوبة أدناه:"
        )
    return (
        "💼 <b>SubZone Digital Wallet</b>\n\n"
        f"💰 <b>Available Balance:</b> <code>{balance_str} EGP</code>\n"
        f"🔒 <b>Locked Balance:</b> <code>{locked_str} EGP</code>\n\n"
        "• Use your wallet balance to purchase and pay instantly.\n"
        "• You can withdraw funds via Mobile Wallets (Vodafone Cash, Orange Cash, Etisalat Cash, WE Pay).\n\n"
        "👇 Choose an action below:"
    )


def t_deposit_init(lang: str) -> str:
    if lang == "ar":
        return (
            "➕ <b>إيداع رصيد بالمحفظة</b>\n\n"
            "اختر المبلغ المراد إيداعه في محفظتك الإلكترونية:\n\n"
            "• الحد الأدنى للإيداع: 5.00 EGP\n"
            "• الحد الأقصى للإيداع: 10,000.00 EGP\n"
            "• يتم الدفع عبر فودافون كاش أو أورنج كاش أو اتصالات كاش.\n\n"
            "👇 اختر مبلغاً سريعاً أو حدد مبلغاً مخصصاً:"
        )
    return (
        "➕ <b>Deposit Funds to Wallet</b>\n\n"
        "Select the amount to deposit into your digital wallet:\n\n"
        "• Minimum deposit: 5.00 EGP\n"
        "• Maximum deposit: 10,000.00 EGP\n"
        "• Payment accepted via Vodafone Cash, Orange Cash, or Etisalat Cash.\n\n"
        "👇 Choose a quick amount or enter a custom amount:"
    )


def t_deposit_amount_prompt(lang: str) -> str:
    if lang == "ar":
        return (
            "💰 <b>أدخل المبلغ المراد إيداعه:</b>\n\n"
            "أرسل المبلغ بالجنيه المصري (مثال: <code>150</code> أو <code>300.50</code>):\n\n"
            "<i>الحد الأدنى 5 ج.م — الحد الأقصى 10,000 ج.م</i>"
        )
    return (
        "💰 <b>Enter deposit amount:</b>\n\n"
        "Send the amount in EGP (example: <code>150</code> or <code>300.50</code>):\n\n"
        "<i>Min: 5 EGP — Max: 10,000 EGP</i>"
    )


def t_deposit_method_prompt(lang: str, amount: float) -> str:
    if lang == "ar":
        return (
            "💳 <b>اختر شبكة الدفع للإيداع:</b>\n\n"
            f"المبلغ المطلوب إيداعه: <b>{amount:.2f} EGP</b>\n\n"
            "اختر محفظتك الإلكترونية التي ستدفع منها:"
        )
    return (
        "💳 <b>Select payment provider for deposit:</b>\n\n"
        f"Deposit amount: <b>{amount:.2f} EGP</b>\n\n"
        "Choose your electronic wallet provider to pay from:"
    )


def t_deposit_phone_prompt(lang: str, wallet_name: str, amount: float) -> str:
    if lang == "ar":
        return (
            f"📱 <b>إدخال رقم محفظة {wallet_name}</b>\n\n"
            f"المبلغ: <b>{amount:.2f} EGP</b>\n\n"
            "أرسل الآن رقم الهاتف المصري المكون من 11 رقماً (مثال: <code>01012345678</code>) الذي ستقوم بالتحويل منه:"
        )
    return (
        f"📱 <b>Enter your {wallet_name} number</b>\n\n"
        f"Amount: <b>{amount:.2f} EGP</b>\n\n"
        "Send the 11-digit Egyptian phone number (example: <code>01012345678</code>) you will pay from:"
    )


def t_deposit_invalid_amount(lang: str) -> str:
    if lang == "ar":
        return "⚠️ مبلغ غير صحيح.\n\nيرجى إرسال رقم بين 5 و 10,000 جنيه مصري (مثال: 150):"
    return "⚠️ Invalid amount.\n\nPlease send a valid number between 5 and 10,000 EGP (example: 150):"


def t_deposit_invalid_phone(lang: str) -> str:
    if lang == "ar":
        return "⚠️ رقم محفظة غير صحيح.\n\nيرجى إرسال رقم هاتف مصري مكون من 11 رقماً يبدأ بـ 01 (مثال: 01012345678):"
    return "⚠️ Invalid wallet phone number.\n\nPlease send an 11-digit Egyptian phone number starting with 01 (example: 01012345678):"


def t_deposit_confirmed(lang: str, amount: float, balance_after: float | None = None) -> str:
    if lang == "ar":
        bal_line = f"💳 <b>الرصيد المتاح:</b> <code>{balance_after:.2f} EGP</code>\n\n" if balance_after is not None else "\n"
        return (
            "✅ <b>تم تأكيد الإيداع بنجاح!</b>\n\n"
            f"💰 تم إضافة <b>{amount:.2f} EGP</b> إلى رصيدك.\n"
            f"{bal_line}"
            "⚡ يمكنك الآن الشراء مباشرة من المتجر!"
        )
    bal_line = f"💳 <b>Available Balance:</b> <code>{balance_after:.2f} EGP</code>\n\n" if balance_after is not None else "\n"
    return (
        "✅ <b>Deposit Confirmed Successfully!</b>\n\n"
        f"💰 <b>{amount:.2f} EGP</b> has been added to your balance.\n"
        f"{bal_line}"
        "⚡ You can now shop directly in the store!"
    )


def t_deposit_failed_notice(lang: str, amount: float) -> str:
    if lang == "ar":
        return (
            "⚠️ <b>لم يتم تأكيد الإيداع</b>\n\n"
            f"💸 <b>المبلغ:</b> <code>{amount:.2f} EGP</code>\n\n"
            "لم يتم خصم أي مبلغ من محفظتك.\n"
            "يرجى المحاولة مرة أخرى."
        )
    return (
        "⚠️ <b>Deposit Not Confirmed</b>\n\n"
        f"💸 <b>Amount:</b> <code>{amount:.2f} EGP</code>\n\n"
        "No funds were deducted from your wallet.\n"
        "Please try again."
    )


def t_deposit_cancelled(lang: str, internal_id: str) -> str:
    safe_id = html.escape(internal_id)
    if lang == "ar":
        return f"✅ تم إلغاء طلب الإيداع <code>{safe_id}</code> بنجاح."
    return f"✅ Deposit request <code>{safe_id}</code> has been cancelled successfully."


def t_tickets_screen(lang: str, available_tickets: int) -> str:
    if lang == "ar":
        return (
            "🎟️ <b>تذاكر الحظ والجوائز</b>\n\n"
            f"🎫 <b>رصيدك الحالي:</b> <code>{available_tickets} تذكرة</code>\n\n"
            "✨ تكسب التذاكر عند كل عملية شراء مكتملة أو دعوة أصدقاء.\n"
            "🎁 استخدم تذاكرك للمشاركة في سحوبات الحظ اليومية والفوز بجوائز نقدية فورية!\n\n"
            "👇 اضغط أدناه لإدارة التذاكر أو الدخول لساحة الحظ:"
        )
    return (
        "🎟️ <b>Lucky Tickets</b>\n\n"
        f"🎫 <b>Current Balance:</b> <code>{available_tickets} Ticket(s)</code>\n\n"
        "✨ Earn tickets with every completed purchase or referral.\n"
        "🎁 Use your tickets to enter lucky draws and win instant cash prizes!\n\n"
        "👇 Click below to manage tickets or enter the Luck Arena:"
    )


def t_luck_arena_screen(lang: str) -> str:
    if lang == "ar":
        return (
            "🎡 <b>ساحة سحوبات الحظ</b>\n\n"
            "مرحباً بك في ساحة سحوبات سب زون!\n\n"
            "• شارك في السحوبات النشطة باستخدام تذاكرك.\n"
            "• جوائز نقدية فورية تُودع مباشرة في محفظتك الإلكترونية.\n"
            "• شفافية كاملة وسحوبات فورية وموثوقة.\n\n"
            "👇 اضغط أدناه لفتح ساحة الحظ مباشرة داخل تليجرام:"
        )
    return (
        "🎡 <b>SubZone Luck Arena</b>\n\n"
        "Welcome to SubZone Luck Arena!\n\n"
        "• Enter active draws using your tickets.\n"
        "• Win instant cash prizes deposited directly to your wallet.\n"
        "• Full transparency and verified instant draws.\n\n"
        "👇 Click below to open Luck Arena in Telegram:"
    )


def t_luck_notification_won(lang: str, prize_amount: str, currency: str) -> str:
    p_safe = html.escape(prize_amount)
    curr_safe = html.escape(currency)
    if lang == "ar":
        return (
            "🎉 <b>تهانينا! لقد فزت في سحب الحظ!</b>\n\n"
            f"🎁 <b>قيمة الجائزة:</b> {p_safe} {curr_safe}\n"
            "💰 تمت إضافة المبلغ مباشرة إلى محفظتك في متجر سب زون.\n\n"
            "استمتع بالتسوق معنا! ✨"
        )
    return (
        "🎉 <b>Congratulations! You won in the Lucky Draw!</b>\n\n"
        f"🎁 <b>Prize Amount:</b> {p_safe} {curr_safe}\n"
        "💰 The amount has been added directly to your SubZone wallet.\n\n"
        "Enjoy shopping with us! ✨"
    )


def t_luck_notification_lost(lang: str, tickets_burned: int) -> str:
    if lang == "ar":
        return (
            "🎲 <b>حظ أوفر في المرة القادمة!</b>\n\n"
            f"🎟️ <b>التذاكر المستخدمة:</b> {tickets_burned}\n\n"
            "استمر في التسوق لكسب المزيد من التذاكر وحاول مرة أخرى!"
        )
    return (
        "🎲 <b>Better luck next time!</b>\n\n"
        f"🎟️ <b>Tickets used:</b> {tickets_burned}\n\n"
        "Keep shopping to earn more tickets and try again!"
    )


def t_withdrawal_notification(
    lang: str,
    status: str,
    internal_id: str,
    amount: str,
    currency: str,
    dest_type: str,
    dest_masked: str,
) -> str:
    safe_id = html.escape(internal_id)
    safe_amt = html.escape(amount)
    safe_curr = html.escape(currency)
    safe_dest_type = html.escape(dest_type)
    safe_dest = html.escape(dest_masked)

    if lang == "ar":
        if status == "REQUESTED":
            return (
                "📥 <b>تم استلام طلب السحب بنجاح</b>\n\n"
                f"🆔 <b>المعرف:</b> <code>{safe_id}</code>\n"
                f"💰 <b>المبلغ:</b> {safe_amt} {safe_curr}\n"
                f"🏦 <b>الوجهة:</b> {safe_dest_type} ({safe_dest})\n"
                "📊 <b>الحالة:</b> قيد المراجعة\n\n"
                "سيتم مراجعة طلبك وتحويل المبلغ في أقرب وقت. ✨"
            )
        if status == "APPROVED":
            return (
                "✅ <b>تمت الموافقة على طلب السحب</b>\n\n"
                f"🆔 <b>المعرف:</b> <code>{safe_id}</code>\n"
                f"💰 <b>المبلغ:</b> {safe_amt} {safe_curr}\n"
                f"🏦 <b>الوجهة:</b> {safe_dest_type} ({safe_dest})\n"
                "📊 <b>الحالة:</b> جاري التحويل\n\n"
                "يتم الآن تجهيز عملية التحويل إلى حسابك. ⏳"
            )
        if status == "PAID":
            return (
                "🎉 <b>تم تحويل المبلغ بنجاح!</b>\n\n"
                f"🆔 <b>المعرف:</b> <code>{safe_id}</code>\n"
                f"💰 <b>المبلغ:</b> {safe_amt} {safe_curr}\n"
                f"🏦 <b>الوجهة:</b> {safe_dest_type} ({safe_dest})\n"
                "📊 <b>الحالة:</b> مكتمل\n\n"
                "تم إرسال المبلغ إلى وجهتك المحددة. نشكرك على ثقتك بنا! 🚀"
            )
        if status == "REJECTED":
            return (
                "❌ <b>تم رفض طلب السحب</b>\n\n"
                f"🆔 <b>المعرف:</b> <code>{safe_id}</code>\n"
                f"💰 <b>المبلغ:</b> {safe_amt} {safe_curr}\n"
                f"🏦 <b>الوجهة:</b> {safe_dest_type} ({safe_dest})\n"
                "📊 <b>الحالة:</b> مرفوض\n\n"
                "ℹ️ تمت إعادة كامل الرصيد المحجوز إلى محفظتك في متجر سب زون."
            )
        if status == "CANCELLED":
            return (
                "🚫 <b>تم إلغاء طلب السحب</b>\n\n"
                f"🆔 <b>المعرف:</b> <code>{safe_id}</code>\n"
                f"💰 <b>المبلغ:</b> {safe_amt} {safe_curr}\n"
                "📊 <b>الحالة:</b> ملغي\n\n"
                "ℹ️ تم إلغاء الطلب بناءً على رغبتك وإعادة الرصيد إلى محفظتك."
            )
        if status == "FAILED":
            return (
                "⚠️ <b>تعذر إتمام عملية السحب</b>\n\n"
                f"🆔 <b>المعرف:</b> <code>{safe_id}</code>\n"
                f"💰 <b>المبلغ:</b> {safe_amt} {safe_curr}\n"
                "📊 <b>الحالة:</b> غير مكتمل\n\n"
                "ℹ️ تمت إعادة الرصيد إلى محفظتك. يرجى مراجعة الدعم الفني للمساعدة."
            )
        return (
            "ℹ️ <b>تحديث بخصوص طلب السحب</b>\n\n"
            f"🆔 <b>المعرف:</b> <code>{safe_id}</code>\n"
            f"💰 <b>المبلغ:</b> {safe_amt} {safe_curr}\n"
            f"📊 <b>الحالة:</b> {status}"
        )

    # English
    if status == "REQUESTED":
        return (
            "📥 <b>Withdrawal Request Received</b>\n\n"
            f"🆔 <b>ID:</b> <code>{safe_id}</code>\n"
            f"💰 <b>Amount:</b> {safe_amt} {safe_curr}\n"
            f"🏦 <b>Destination:</b> {safe_dest_type} ({safe_dest})\n"
            "📊 <b>Status:</b> Under Review\n\n"
            "Your withdrawal is under review and will be processed shortly. ✨"
        )
    if status == "APPROVED":
        return (
            "✅ <b>Withdrawal Approved</b>\n\n"
            f"🆔 <b>ID:</b> <code>{safe_id}</code>\n"
            f"💰 <b>Amount:</b> {safe_amt} {safe_curr}\n"
            f"🏦 <b>Destination:</b> {safe_dest_type} ({safe_dest})\n"
            "📊 <b>Status:</b> Processing\n\n"
            "Your payout transfer is currently being prepared. ⏳"
        )
    if status == "PAID":
        return (
            "🎉 <b>Payout Sent Successfully!</b>\n\n"
            f"🆔 <b>ID:</b> <code>{safe_id}</code>\n"
            f"💰 <b>Amount:</b> {safe_amt} {safe_curr}\n"
            f"🏦 <b>Destination:</b> {safe_dest_type} ({safe_dest})\n"
            "📊 <b>Status:</b> Completed\n\n"
            "Funds have been transferred to your destination. Thank you for choosing SubZone! 🚀"
        )
    if status == "REJECTED":
        return (
            "❌ <b>Withdrawal Rejected</b>\n\n"
            f"🆔 <b>ID:</b> <code>{safe_id}</code>\n"
            f"💰 <b>Amount:</b> {safe_amt} {safe_curr}\n"
            f"🏦 <b>Destination:</b> {safe_dest_type} ({safe_dest})\n"
            "📊 <b>Status:</b> Rejected\n\n"
            "ℹ️ The reserved funds have been returned to your SubZone wallet."
        )
    if status == "CANCELLED":
        return (
            "🚫 <b>Withdrawal Cancelled</b>\n\n"
            f"🆔 <b>ID:</b> <code>{safe_id}</code>\n"
            f"💰 <b>Amount:</b> {safe_amt} {safe_curr}\n"
            "📊 <b>Status:</b> Cancelled\n\n"
            "ℹ️ The request was cancelled per your request and funds returned to your wallet."
        )
    if status == "FAILED":
        return (
            "⚠️ <b>Withdrawal Failed</b>\n\n"
            f"🆔 <b>ID:</b> <code>{safe_id}</code>\n"
            f"💰 <b>Amount:</b> {safe_amt} {safe_curr}\n"
            "📊 <b>Status:</b> Failed\n\n"
            "ℹ️ Funds returned to your wallet. Please contact Support for assistance."
        )
    return (
        "ℹ️ <b>Withdrawal Status Update</b>\n\n"
        f"🆔 <b>ID:</b> <code>{safe_id}</code>\n"
        f"💰 <b>Amount:</b> {safe_amt} {safe_curr}\n"
        f"📊 <b>Status:</b> {status}"
    )


def t_giveaway_completed_broadcast(
    lang: str,
    gw_name: str,
    prizes_delivered: int,
    total_prizes: int,
    participants: int,
    entries: int,
) -> str:
    gw_safe = html.escape(gw_name)
    if lang == "ar":
        return (
            "🏁 <b>انتهت فعالية السحب!</b>\n\n"
            f"🎁 <b>الفعالية:</b> {gw_safe}\n"
            f"📦 <b>الجوائز المسلمة:</b> {prizes_delivered}/{total_prizes}\n"
            f"👥 <b>المشاركون:</b> {participants} مشارك ({entries} تذكرة)\n\n"
            "✨ <b>شكراً لمشاركتكم الرائعة! ترقبوا فعالياتنا وجوائزنا القادمة قريباً جداً 🚀</b>"
        )
    return (
        "🏁 <b>Giveaway Completed!</b>\n\n"
        f"🎁 <b>Event:</b> {gw_safe}\n"
        f"📦 <b>Prizes Delivered:</b> {prizes_delivered}/{total_prizes}\n"
        f"👥 <b>Participants:</b> {participants} ({entries} entries)\n\n"
        "✨ <b>Thank you for participating! Stay tuned for upcoming giveaways and prizes 🚀</b>"
    )


def t_campaign_winner_notification(
    lang: str,
    campaign_title: str,
    prize_title: str,
    claim_ref: str,
) -> str:
    c_safe = html.escape(campaign_title)
    p_safe = html.escape(prize_title)
    r_safe = html.escape(claim_ref)

    if lang == "ar":
        return (
            "🎉 <b>تهانينا للفائز!</b>\n\n"
            f"لقد فزت في سحب حملة \"<b>{c_safe}</b>\"! 🏆\n\n"
            f"🎁 <b>الجائزة:</b>\n<b>{p_safe}</b>\n\n"
            f"🔖 <b>مرجع الاستلام:</b>\n<code>{r_safe}</code>\n\n"
            "يرجى التواصل مع فريق الدعم لاستلام جائزتك وتقديم كود الاستلام."
        )
    return (
        "🎉 <b>Congratulations!</b>\n\n"
        f"You won the draw for campaign \"<b>{c_safe}</b>\"! 🏆\n\n"
        f"🎁 <b>Prize:</b>\n<b>{p_safe}</b>\n\n"
        f"🔖 <b>Claim Reference:</b>\n<code>{r_safe}</code>\n\n"
        "Please contact customer support with your claim reference to collect your prize."
    )


def format_winner_display_name(first_name: str | None, username: str | None, lang: str = "en") -> str:
    """Format winner display name with privacy protection.

    Never exposes phone number, email, or internal database ID.
    If username exists: @username or Firstname (@username)
    If only first name exists: Firstname
    Otherwise: fallback to localized neutral placeholder.
    """
    full = (first_name or "").strip()
    u = (username or "").strip().lstrip("@")
    if u:
        return html.escape(f"{full} (@{u})" if full else f"@{u}")
    if full:
        return html.escape(full)
    return "مشارك محظوظ" if lang == "ar" else "Lucky Participant"


def t_campaign_winner_broadcast(
    lang: str,
    campaign_title: str,
    winners: list[dict[str, Any]],
) -> str:
    """Dedicated public announcement template for campaign winners.

    Supports both single winner and multiple winners.
    Omits private claim reference and sensitive customer details.
    """
    c_safe = html.escape(campaign_title)
    if not winners:
        if lang == "ar":
            return (
                "🎉 <b>اكتملت الحملة!</b> 🏆\n\n"
                f"تم اختتام سحب حملة \"<b>{c_safe}</b>\"!\n\n"
                "✨ شكراً لمشاركتكم وترقبوا الحملات القادمة 🚀"
            )
        return (
            "🎉 <b>Campaign Completed!</b> 🏆\n\n"
            f"The draw for campaign \"<b>{c_safe}</b>\" has concluded!\n\n"
            "✨ Thank you for participating and stay tuned for upcoming campaigns! 🚀"
        )

    if len(winners) == 1:
        w = winners[0]
        w_name = format_winner_display_name(w.get("first_name"), w.get("username"), lang=lang)
        p_safe = html.escape(str(w.get("prize_title") or "Prize"))
        t_num = w.get("winning_ticket_number")
        ticket_str = f"#{t_num}" if t_num is not None else "—"

        if lang == "ar":
            return (
                "🎉 <b>اكتملت الحملة!</b> 🏆\n\n"
                f"تم إجراء السحب الرسمي لحملة \"<b>{c_safe}</b>\"!\n\n"
                f"🏆 <b>الفائز:</b> {w_name}\n"
                f"🎟 <b>التذكرة الفائزة:</b> {ticket_str}\n"
                f"🎁 <b>الجائزة:</b> <b>{p_safe}</b>\n\n"
                "👏 <b>تهانينا للفائز! ترقبوا فعالياتنا وجوائزنا القادمة قريباً 🚀</b>"
            )
        return (
            "🎉 <b>Campaign Completed!</b> 🏆\n\n"
            f"The official draw for campaign \"<b>{c_safe}</b>\" has finished!\n\n"
            f"🏆 <b>Winner:</b> {w_name}\n"
            f"🎟 <b>Winning Ticket:</b> {ticket_str}\n"
            f"🎁 <b>Prize:</b> <b>{p_safe}</b>\n\n"
            "👏 <b>Congratulations to the winner! Stay tuned for upcoming campaigns and prizes! 🚀</b>"
        )

    # Multiple winners
    lines: list[str] = []
    for idx, w in enumerate(winners, start=1):
        w_name = format_winner_display_name(w.get("first_name"), w.get("username"), lang=lang)
        p_safe = html.escape(str(w.get("prize_title") or "Prize"))
        t_num = w.get("winning_ticket_number")
        t_str = f"(Ticket #{t_num})" if lang != "ar" else f"(تذكرة #{t_num})"
        lines.append(f"{idx}. {w_name} — 🎁 <b>{p_safe}</b> {t_str}")

    winners_block = "\n".join(lines)
    if lang == "ar":
        return (
            "🎉 <b>اكتملت الحملة!</b> 🏆\n\n"
            f"تم إجراء السحب الرسمي لحملة \"<b>{c_safe}</b>\"!\n\n"
            "🏆 <b>الفائزون:</b>\n"
            f"{winners_block}\n\n"
            "👏 <b>تهانينا لجميع الفائزين! ترقبوا فعالياتنا وجوائزنا القادمة قريباً 🚀</b>"
        )
    return (
        "🎉 <b>Campaign Completed!</b> 🏆\n\n"
        f"The official draw for campaign \"<b>{c_safe}</b>\" has finished!\n\n"
        "🏆 <b>Winners:</b>\n"
        f"{winners_block}\n\n"
        "👏 <b>Congratulations to all winners! Stay tuned for upcoming campaigns and prizes! 🚀</b>"
    )
