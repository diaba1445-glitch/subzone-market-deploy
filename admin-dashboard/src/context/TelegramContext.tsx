"use client";

import React, { createContext, useContext, useEffect, useState, useCallback, useMemo } from "react";
import { authenticateTelegramCustomer, getMarketConfig } from "@/lib/api/market";
import { MarketConfig, MarketCustomerProfile } from "@/types/market";

export type Language = "ar" | "en";
export type Currency = "EGP" | "USD";

interface TelegramUser {
  id: number;
  first_name?: string;
  last_name?: string;
  username?: string;
  language_code?: string;
  is_premium?: boolean;
  photo_url?: string;
}

interface TelegramContextValue {
  isReady: boolean;
  isInTelegram: boolean;
  /** True only after the backend token has been successfully obtained */
  isAuthenticated: boolean;
  user: TelegramUser | null;
  profile: MarketCustomerProfile | null;
  lang: Language;
  setLang: (lang: Language) => void;
  currency: Currency;
  setCurrency: (currency: Currency) => void;
  formatPrice: (egpAmount: number | string | null | undefined, usdtAmount?: number | string | null) => string;
  marketConfig: MarketConfig | null;
  isRTL: boolean;
  t: (key: string, defaultText?: string) => string;
  haptic: {
    impact: (style?: "light" | "medium" | "heavy" | "rigid" | "soft") => void;
    notification: (type: "error" | "success" | "warning") => void;
    selection: () => void;
  };
  openTelegramLink: (url: string) => void;
  closeMiniApp: () => void;
}

const TelegramContext = createContext<TelegramContextValue | undefined>(undefined);

// Comprehensive dictionary for bilingual Arabic/English experience
const translations: Record<Language, Record<string, string>> = {
  ar: {
    // Nav
    nav_market: "المتجر",
    nav_orders: "طلباتي",
    nav_rewards: "المكافآت",
    nav_profile: "حسابي",
    nav_account: "حسابي",

    // Market Header
    market_title: "ساب زون ماركت",
    market_subtitle: "اشتراكات رقمية أصلية وتفعيل فوري",
    search_placeholder: "ابحث عن اشتراك (ChatGPT, CapCut, Gemini...)",
    all_categories: "الكل",

    // Product Card
    buy_now: "طلب الآن",
    instant_delivery: "تسليم فوري",
    team_invite: "دعوة فريق",
    in_stock: "متوفر فوراً",
    out_of_stock: "نفد مؤقتاً",
    currency_egp: "ج.م",
    duration_label: "المدة",

    // Drawer / Checkout
    product_details: "تفاصيل الاشتراك",
    delivery_type_label: "طريقة التسليم",
    quantity_label: "الكمية",
    buyer_email_label: "بريد الحساب لتلقي الدعوة",
    buyer_email_desc: "يرجى كتابة البريد الإلكتروني الذي تريد تفعيل الاشتراك عليه.",
    promocode_label: "كود الخصم (اختياري)",
    promocode_placeholder: "أدخل الكود هنا",
    apply_code: "تطبيق",
    subtotal: "المجموع الفرعي",
    discount: "الخصم",
    total_amount: "الإجمالي للدفع",
    proceed_to_payment: "المتابعة للدفع",
    choose_wallet: "اختر المحفظة الإلكترونية",
    wallet_phone_label: "رقم المحفظة (11 رقم)",
    wallet_phone_placeholder: "010XXXXXXXX",
    confirm_payment_btn: "تأكيد وإنشاء طلب الدفع",
    paying_securely: "جاري إنشاء المعاملة الآمنة...",

    // Order Status Tracker
    order_tracker: "متابعة الطلب",
    order_id: "رقم الطلب",
    order_date: "تاريخ الطلب",
    order_status: "حالة الطلب",
    status_pending: "بانتظار الدفع",
    status_paid: "تم تأكيد الدفع",
    status_processing: "جاري التجهيز",
    status_fulfilled: "تم التسليم بنجاح",
    status_cancelled: "ملغي",
    status_failed: "فشل",
    payment_instruction_title: "تعليمات الدفع",
    copy_amount: "نسخ المبلغ",
    copy_number: "نسخ الرقم",
    cancel_order: "إلغاء الطلب",
    activation_codes: "بيانات التفعيل / الحساب",
    delivery_instructions: "تعليمات الاستخدام",
    copy_code: "نسخ الكود",
    need_help: "تواصل مع الدعم الفني",

    // Orders List
    orders_title: "طلباتي السابقة",
    no_orders: "لا توجد طلبات حتى الآن",
    start_shopping: "تصفح المنتجات الآن",
    filter_all: "الكل",
    filter_pending: "قيد الانتظار",
    filter_completed: "المكتملة",

    // Giveaways & Lucky Boxes
    nav_giveaways: "السحوبات",
    giveaways_title: "السحوبات والهدايا المجانية",
    giveaways_subtitle: "اختر رقمك المحظوظ واربح اشتراكات مجانية!",
    pick_number: "اختر رقم الحظ",
    win_chance: "نسبة الفوز",
    winners_count: "الفائزون",
    lucky_box_title: "صناديق الحظ والمكافآت",
    silver_box: "صندوق فضي",
    gold_box: "صندوق ذهبي",
    open_box: "افتح الصندوق",
    choose_box_prompt: "اختر واحداً من الصناديق الثلاثة لتكشف جائزتك:",
    box_num: "صندوق",
    redeem_promo_title: "استرداد كود الهدية / الخصم",
    redeem_promo_desc: "أدخل كود الهدية للحصول على تذاكر سحب، رصيد، أو منتجات مجانية فوراً:",
    redeem_btn: "استرداد الآن",
    payment_guide_title: "طرق الدفع والمحافظ الإلكترونية",
    cooldown_wait: "فترة التهدئة نشطة. يمكنك المحاولة مجدداً بعد:",
    no_tickets_left: "اكتملت جميع أرقام السحب لهذا اليوم",
    congrats_win: "ألف مبروك! لقد فزت بالجائزة 🎉",
    try_again_luck: "حظ أوفر في المرة القادمة! حاول مجدداً بعد انتهاء التهدئة ⏳",
    redeem_success: "تم استرداد الكود بنجاح! تفقد هداياك ورصيدك 🎁",
    choose_lucky_box: "اختر صندوقاً لفتحه",
    box_empty_chances: "لا توجد صناديق متاحة حالياً. ادعُ أصدقاءك للحصول على صناديق مجانية!",

    // Profile & Rewards
    profile_title: "الملف الشخصي",
    tab_rewards: "المكافآت والجوائز",
    tab_account: "الحساب والمساعدة",
    stat_boxes: "صناديق الحظ",
    stat_referrals: "الدعوات",
    stat_orders: "الطلبات",
    completed_orders: "طلبات مكتملة",
    view_all_orders: "عرض كل الطلبات",
    earn_boxes_tip: "ادعُ أصدقاءك أو أكمل طلبات للحصول على صناديق حظ مجانية!",
    payment_guide_desc: "طريقة الدفع بمحافظ فودافون كاش والمحافظ الإلكترونية",
    support_channel_desc: "تواصل مع فريق الدعم الفني مباشرة عبر تليجرام",
    account_id: "معرف الحساب",
    account_details: "بيانات الحساب",
    referral_title: "برنامج مكافآت الأصدقاء",
    referral_desc: "شارك رابطك الشخصي مع أصدقائك واحصل على صناديق حظ وجوائز واشتراكات مجانية!",
    your_link: "رابط الدعوة الخاص بك",
    copy_link: "نسخ الرابط",
    share_telegram: "مشاركة عبر تليجرام",
    friends_joined: "أصدقاء انضموا",
    friends_purchased: "أصدقاء اشتروا",
    total_orders: "إجمالي الطلبات",
    support_btn: "الدعم والمساعدة",
    copied: "تم النسخ!",

    // Campaigns
    nav_campaigns: "الحملات",
    campaigns_title: "حملات السحوبات الكبرى",
    campaigns_subtitle: "اجمع التذاكر عبر مشترياتك ودعواتك وشارك في السحوبات الرسمية الكبرى!",
    active_campaign: "الحملة النشطة الحالية",
    no_active_campaign: "لا توجد حملة نشطة حالياً. ترقبوا إطلاق سحبنا القادم قريباً!",
    campaign_history_title: "سجل الحملات السابقة",
    no_campaign_history: "لا يوجد سجل حملات سابقة حتى الآن.",
    your_campaign_tickets: "تذاكرك في هذه الحملة",
    ticket_share: "نسبة مساهمتك في السحب",
    rules_qualification: "كيف تجمع التذاكر؟",
    prizes_raffle: "جوائز السحب",
    view_campaign_details: "عرض تفاصيل الحملة",
    result_won: "لقد فزت! 🎉",
    result_not_winner: "لم يحالفك الحظ",
    result_not_drawn: "بانتظار إجراء السحب",
    claim_reference_label: "رمز المطالبة بالجائزة",
    ticket_number_label: "رقم التذكرة الفائزة",
    status_pending_claim: "بانتظار تأكيد الاستلام",
    status_claimed: "تم تأكيد الاستلام",
    status_delivered: "تم تسليم الجائزة بنجاح",
    prize_tier: "المستوى",
    load_more_history: "تحميل المزيد",
  },
  en: {
    // Nav
    nav_market: "Market",
    nav_giveaways: "Giveaways",
    nav_orders: "Orders",
    nav_rewards: "Rewards",
    nav_profile: "Account",
    nav_account: "Account",

    // Market Header
    market_title: "SubZone Market",
    market_subtitle: "Premium digital subscriptions & instant delivery",
    search_placeholder: "Search subscriptions (ChatGPT, CapCut, Gemini...)",
    all_categories: "All",

    // Product Card
    buy_now: "Order Now",
    instant_delivery: "Instant Delivery",
    team_invite: "Team Invite",
    in_stock: "In Stock",
    out_of_stock: "Out of Stock",
    currency_egp: "EGP",
    duration_label: "Duration",

    // Drawer / Checkout
    product_details: "Product Details",
    delivery_type_label: "Delivery Method",
    quantity_label: "Quantity",
    buyer_email_label: "Account Email (for team invite)",
    buyer_email_desc: "Enter the email associated with your account to receive the invitation link.",
    promocode_label: "Promo Code (Optional)",
    promocode_placeholder: "Enter promo code",
    apply_code: "Apply",
    subtotal: "Subtotal",
    discount: "Discount",
    total_amount: "Total to Pay",
    proceed_to_payment: "Proceed to Payment",
    choose_wallet: "Select Mobile Wallet",
    wallet_phone_label: "Wallet Phone Number (11 digits)",
    wallet_phone_placeholder: "010XXXXXXXX",
    confirm_payment_btn: "Confirm & Request Payment",
    paying_securely: "Securing transaction...",

    // Order Status Tracker
    order_tracker: "Order Tracker",
    order_id: "Order ID",
    order_date: "Order Date",
    order_status: "Status",
    status_pending: "Awaiting Payment",
    status_paid: "Payment Confirmed",
    status_processing: "Preparing Delivery",
    status_fulfilled: "Delivered Successfully",
    status_cancelled: "Cancelled",
    status_failed: "Failed",
    payment_instruction_title: "Payment Instructions",
    copy_amount: "Copy Amount",
    copy_number: "Copy Number",
    cancel_order: "Cancel Order",
    activation_codes: "Activation / Credentials",
    delivery_instructions: "Delivery Instructions",
    copy_code: "Copy",
    need_help: "Contact Support",

    // Orders List
    orders_title: "My Orders",
    no_orders: "No orders yet",
    start_shopping: "Browse Subscriptions",
    filter_all: "All",
    filter_pending: "Pending",
    filter_completed: "Completed",
    // Giveaways & Lucky Boxes
    giveaways_title: "Giveaways & Free Gifts",
    giveaways_subtitle: "Pick your lucky number and win free subscriptions!",
    pick_number: "Pick Lucky Number",
    win_chance: "Win Probability",
    winners_count: "Winners",
    lucky_box_title: "Lucky Mystery Boxes",
    silver_box: "Silver Mystery Box",
    gold_box: "Gold Mystery Box",
    open_box: "Open Box",
    choose_box_prompt: "Select one of the 3 mystery boxes to reveal your prize:",
    box_num: "Box",
    redeem_promo_title: "Redeem Gift / Voucher Code",
    redeem_promo_desc: "Enter your gift code to claim free giveaway tickets, wallet balance, or subscriptions:",
    redeem_btn: "Redeem Now",
    payment_guide_title: "Egyptian Wallets & Payment Guide",
    cooldown_wait: "Cooldown active. You can try again in:",
    no_tickets_left: "All tickets have been claimed for today",
    congrats_win: "Congratulations! You won the prize! 🎉",
    try_again_luck: "Better luck next time! Try again after cooldown expires ⏳",
    redeem_success: "Code redeemed successfully! Check your gifts and rewards 🎁",
    choose_lucky_box: "Select a box to open",
    box_empty_chances: "No boxes available right now. Invite friends to unlock free boxes!",

    // Profile & Rewards
    profile_title: "My Account",
    tab_rewards: "Rewards & Perks",
    tab_account: "Account & Help",
    stat_boxes: "Lucky Boxes",
    stat_referrals: "Referrals",
    stat_orders: "Orders",
    completed_orders: "Completed Orders",
    view_all_orders: "View All Orders",
    earn_boxes_tip: "Invite friends or place orders to earn free lucky boxes!",
    payment_guide_desc: "Learn how to pay with Vodafone Cash & Mobile Wallets",
    support_channel_desc: "Chat directly with our support team on Telegram",
    account_id: "Account ID",
    account_details: "Account Information",
    referral_title: "Invite Friends & Earn Rewards",
    referral_desc: "Share your invite link with friends. Unlock Instant Lucky Boxes and win free subscriptions!",
    your_link: "Your Personal Invite Link",
    copy_link: "Copy Link",
    share_telegram: "Share on Telegram",
    friends_joined: "Friends Joined",
    friends_purchased: "Purchases",
    total_orders: "Total Orders",
    support_btn: "Support & Help",
    copied: "Copied!",

    // Campaigns
    nav_campaigns: "Campaigns",
    campaigns_title: "Grand Campaign Raffles",
    campaigns_subtitle: "Earn tickets through purchases and referrals to win exclusive prizes in official draws!",
    active_campaign: "Current Active Campaign",
    no_active_campaign: "No active campaign right now. Check back soon for our next grand raffle!",
    campaign_history_title: "Campaign History",
    no_campaign_history: "No campaign history yet.",
    your_campaign_tickets: "Your Campaign Tickets",
    ticket_share: "Your Pool Share",
    rules_qualification: "How to Earn Tickets",
    prizes_raffle: "Raffle Prizes",
    view_campaign_details: "View Details",
    result_won: "You won! 🎉",
    result_not_winner: "Not a winner",
    result_not_drawn: "Pending Draw",
    claim_reference_label: "Claim Reference",
    ticket_number_label: "Winning Ticket #",
    status_pending_claim: "Pending Claim",
    status_claimed: "Claim Confirmed",
    status_delivered: "Prize Delivered",
    prize_tier: "Tier",
    load_more_history: "Load More",
  },
};

export function TelegramProvider({ children }: { children: React.ReactNode }) {
  const [isReady, setIsReady] = useState(false);
  const [isInTelegram, setIsInTelegram] = useState(false);
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [user, setUser] = useState<TelegramUser | null>(null);
  const [profile, setProfile] = useState<MarketCustomerProfile | null>(null);
  const [lang, setLangState] = useState<Language>("ar");
  const [currency, setCurrencyState] = useState<Currency>(() => {
    if (typeof window !== "undefined") {
      try {
        const savedCurr = localStorage.getItem("subzone_currency") as Currency;
        if (savedCurr === "USD" || savedCurr === "EGP") {
          return savedCurr;
        }
      } catch {}
    }
    return "EGP";
  });
  const [marketConfig, setMarketConfig] = useState<MarketConfig | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;

    // Load saved preferences first (both in Telegram and browser preview)
    try {
      const savedCurr = localStorage.getItem("subzone_currency") as Currency;
      if (savedCurr === "USD" || savedCurr === "EGP") {
        setCurrencyState(savedCurr);
      }
      const savedLang = localStorage.getItem("subzone_lang") as Language;
      if (savedLang === "ar" || savedLang === "en") {
        setLangState(savedLang);
      }
    } catch {}

    getMarketConfig()
      .then((cfg) => setMarketConfig(cfg))
      .catch((err) => console.warn("Market config load failed:", err));

    const tg = (window as unknown as { Telegram?: { WebApp?: any } }).Telegram?.WebApp;

    if (tg && tg.initData) {
      setIsInTelegram(true);
      try {
        tg.ready();
        tg.expand();
      } catch {
        // ignore
      }

      const tgUser = tg.initDataUnsafe?.user;
      if (tgUser) {
        setUser(tgUser);
        // Requirement 2: use user's telegram client language if no saved preference
        const hasSavedLang = localStorage.getItem("subzone_lang");
        if (!hasSavedLang) {
          const detectedLang = tgUser.language_code?.toLowerCase().startsWith("ar") ? "ar" : "en";
          setLangState(detectedLang);
        }
      }

      // Authenticate with backend
      authenticateTelegramCustomer(tg.initData)
        .then((prof) => {
          setProfile(prof);
          setIsAuthenticated(true);
          const hasSavedLang = localStorage.getItem("subzone_lang");
          if (!hasSavedLang && prof.language_code) {
            setLangState(prof.language_code.toLowerCase().startsWith("ar") ? "ar" : "en");
          }
          if (prof.photo_url) {
            setUser((prev) => (prev ? { ...prev, photo_url: prev.photo_url || prof.photo_url || undefined } : prev));
          }
        })
        .catch((err) => {
          console.warn("Telegram Mini App customer auth error:", err);
          setIsAuthenticated(false);
        })
        .finally(() => {
          setIsReady(true);
        });
    } else {
      // Running standalone outside Telegram (dev/browser preview)
      setIsInTelegram(false);

      // Dev mock user — treated as authenticated for local development
      setUser({
        id: 100001,
        first_name: "Customer",
        username: "subzone_customer",
        language_code: "ar",
      });
      setIsAuthenticated(true);
      setIsReady(true);
    }
  }, []);

  const setLang = useCallback((newLang: Language) => {
    setLangState(newLang);
    if (typeof window !== "undefined") {
      localStorage.setItem("subzone_lang", newLang);
    }
  }, []);

  const setCurrency = useCallback((newCurr: Currency) => {
    setCurrencyState(newCurr);
    if (typeof window !== "undefined") {
      localStorage.setItem("subzone_currency", newCurr);
    }
  }, []);

  const formatPrice = useCallback(
    (egpAmount: number | string | null | undefined, usdtAmount?: number | string | null): string => {
      if (currency === "USD") {
        if (usdtAmount !== undefined && usdtAmount !== null) {
          const num = typeof usdtAmount === "number" ? usdtAmount : parseFloat(String(usdtAmount));
          if (!isNaN(num) && num > 0) {
            return `$${num % 1 === 0 ? num.toFixed(0) : num.toFixed(2)}`;
          }
        }
        if (egpAmount !== undefined && egpAmount !== null) {
          const egpNum = typeof egpAmount === "number" ? egpAmount : parseFloat(String(egpAmount));
          const fx = marketConfig?.effective_usd_to_egp_rate ? Number(marketConfig.effective_usd_to_egp_rate) : 50;
          if (!isNaN(egpNum)) {
            const converted = egpNum / (fx > 0 ? fx : 50);
            return `$${converted.toFixed(2)}`;
          }
        }
        return "$0.00";
      }

      if (egpAmount === null || egpAmount === undefined) {
        return `0 ${lang === "ar" ? "ج.م" : "EGP"}`;
      }
      const num = typeof egpAmount === "number" ? egpAmount : parseFloat(String(egpAmount));
      if (isNaN(num)) return `0 ${lang === "ar" ? "ج.م" : "EGP"}`;
      return `${num % 1 === 0 ? num.toFixed(0) : num.toFixed(2)} ${lang === "ar" ? "ج.م" : "EGP"}`;
    },
    [currency, lang, marketConfig]
  );

  const isRTL = useMemo(() => lang === "ar", [lang]);

  const t = useCallback(
    (key: string, defaultText?: string) => {
      return translations[lang]?.[key] || defaultText || key;
    },
    [lang]
  );

  const haptic = useMemo(() => {
    return {
      // Fix CRASH-3: resolve tg at CALL TIME, not at memo creation time.
      // This ensures haptic works even if Telegram SDK loads after React mount.
      impact: (style: "light" | "medium" | "heavy" | "rigid" | "soft" = "medium") => {
        try {
          const tg = typeof window !== "undefined" ? (window as unknown as { Telegram?: { WebApp?: { HapticFeedback?: { impactOccurred: (s: string) => void } } } }).Telegram?.WebApp : null;
          tg?.HapticFeedback?.impactOccurred(style);
        } catch {}
      },
      notification: (type: "error" | "success" | "warning") => {
        try {
          const tg = typeof window !== "undefined" ? (window as unknown as { Telegram?: { WebApp?: { HapticFeedback?: { notificationOccurred: (t: string) => void } } } }).Telegram?.WebApp : null;
          tg?.HapticFeedback?.notificationOccurred(type);
        } catch {}
      },
      selection: () => {
        try {
          const tg = typeof window !== "undefined" ? (window as unknown as { Telegram?: { WebApp?: { HapticFeedback?: { selectionChanged: () => void } } } }).Telegram?.WebApp : null;
          tg?.HapticFeedback?.selectionChanged();
        } catch {}
      },
    };
  }, []); // stable across renders — tg is resolved at call time

  const openTelegramLink = useCallback((url: string) => {
    const tg = typeof window !== "undefined" ? (window as any).Telegram?.WebApp : null;
    if (tg?.openTelegramLink) {
      tg.openTelegramLink(url);
    } else if (typeof window !== "undefined") {
      window.open(url, "_blank");
    }
  }, []);

  const closeMiniApp = useCallback(() => {
    const tg = typeof window !== "undefined" ? (window as any).Telegram?.WebApp : null;
    if (tg?.close) {
      tg.close();
    }
  }, []);

  return (
    <TelegramContext.Provider
      value={{
        isReady,
        isInTelegram,
        isAuthenticated,
        user,
        profile,
        lang,
        setLang,
        currency,
        setCurrency,
        formatPrice,
        marketConfig,
        isRTL,
        t,
        haptic,
        openTelegramLink,
        closeMiniApp,
      }}
    >
      <div dir={isRTL ? "rtl" : "ltr"} className="min-h-screen bg-[#07090e] text-slate-100 antialiased selection:bg-indigo-500/30">
        {children}
      </div>
    </TelegramContext.Provider>
  );
}

export function useTelegram() {
  const context = useContext(TelegramContext);
  if (!context) {
    throw new Error("useTelegram must be used within a TelegramProvider");
  }
  return context;
}
