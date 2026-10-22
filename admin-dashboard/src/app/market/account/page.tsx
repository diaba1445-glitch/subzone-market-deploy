"use client";

import React, { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  getCustomerAccount,
  getMarketConfig,
  getLuckyBoxes,
  openLuckyBox,
  getMarketActiveCampaign,
} from "@/lib/api/market";
import { safeCopyToClipboard } from "@/lib/clipboard";
import {
  MarketAccountInfo,
  MarketConfig,
  LuckyBoxesInfo,
  OpenLuckyBoxResult,
  CustomerCampaignDetail,
  CustomerCampaignWonPrizeSummary,
} from "@/types/market";
import { useTelegram } from "@/context/TelegramContext";
import {
  User,
  Gift,
  Copy,
  Check,
  Share2,
  Package,
  CheckCircle2,
  Headphones,
  Globe,
  Loader2,
  AlertCircle,
  RotateCcw,
  Sparkles,
  Trophy,
  Wallet,
  Tag,
  HelpCircle,
  Award,
  ChevronRight,
  ChevronLeft,
  Users,
  Ticket,
} from "lucide-react";
import clsx from "clsx";
import { PromoRedeemModal } from "@/components/market/PromoRedeemModal";
import { PaymentGuideModal } from "@/components/market/PaymentGuideModal";
import { TicketLedgerDrawer } from "@/components/market/TicketLedgerDrawer";
import { RewardsGuideModal } from "@/components/market/RewardsGuideModal";

export default function MarketAccountPage() {
  const router = useRouter();
  const { t, user, lang, setLang, currency, setCurrency, isRTL, haptic, openTelegramLink, isReady } = useTelegram();

  const [account, setAccount] = useState<MarketAccountInfo | null>(null);
  const [config, setConfig] = useState<MarketConfig | null>(null);
  const [luckyBoxes, setLuckyBoxes] = useState<LuckyBoxesInfo | null>(null);
  const [activeCampaign, setActiveCampaign] = useState<CustomerCampaignDetail | null>(null);
  const [wonPrizes, setWonPrizes] = useState<CustomerCampaignWonPrizeSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [copied, setCopied] = useState(false);
  const [avatarFailed, setAvatarFailed] = useState(false);

  // Wallet is a canonical top-level surface at /market/wallet.
  const [activeTab, setActiveTab] = useState<"rewards" | "account">("rewards");

  // Modals state
  const [isPromoModalOpen, setIsPromoModalOpen] = useState(false);
  const [isPaymentGuideOpen, setIsPaymentGuideOpen] = useState(false);
  const [isTicketDrawerOpen, setIsTicketDrawerOpen] = useState(false);
  const [isRewardsGuideOpen, setIsRewardsGuideOpen] = useState(false);
  const [guideDefaultTopic, setGuideDefaultTopic] = useState<"boxes" | "giveaways" | "luck" | "referral">("boxes");

  // Mystery Box Picker state
  const [selectedBoxTier, setSelectedBoxTier] = useState<"SILVER" | "GOLD" | null>(null);
  const [openingBoxNumber, setOpeningBoxNumber] = useState<number | null>(null);
  const [boxResult, setBoxResult] = useState<OpenLuckyBoxResult | null>(null);

  const loadData = useCallback(async () => {
    setLoadFailed(false);
    try {
      const [acc, cfg, boxes, campRes] = await Promise.all([
        getCustomerAccount().catch(() => null),
        getMarketConfig().catch(() => null),
        getLuckyBoxes().catch(() => null),
        getMarketActiveCampaign().catch(() => null),
      ]);
      if (acc) setAccount(acc);
      if (cfg) setConfig(cfg);
      if (boxes) setLuckyBoxes(boxes);
      if (campRes) {
        setActiveCampaign(campRes.campaign || null);
        setWonPrizes(campRes.won_prizes || []);
      }
      if (!acc && !cfg && !boxes && !campRes) setLoadFailed(true);
    } catch (err) {
      console.error("Failed to load account info:", err);
      setLoadFailed(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!isReady) return; // Fix CRASH-5: wait for auth before fetching
    loadData();
  }, [loadData, isReady]);

  // Deep-link / tab query parameter routing (e.g. ?tab=referral, ?action=redeem)
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const params = new URLSearchParams(window.location.search);
      const tabParam = (params.get("tab") || "").toLowerCase();
      const actionParam = (params.get("action") || "").toLowerCase();
      const scrollParam = (params.get("scroll") || "").toLowerCase();
      const tgParam = (
        params.get("tgWebAppStartParam") ||
        params.get("start_param") ||
        ""
      ).toLowerCase();

      const isReferral =
        tabParam === "referral" ||
        scrollParam === "referral" ||
        tgParam === "referral" ||
        window.location.hash === "#referral";

      if (isReferral) {
        setActiveTab("rewards");
        setTimeout(() => {
          const el = document.getElementById("referral-hub-card");
          if (el) {
            el.scrollIntoView({ behavior: "smooth", block: "center" });
            el.classList.add("ring-2", "ring-indigo-400/80");
            setTimeout(() => {
              el.classList.remove("ring-2", "ring-indigo-400/80");
            }, 2500);
          }
        }, 350);
      } else if (tabParam === "wallet" || tgParam === "wallet") {
        // Preserve old deep links while keeping one canonical wallet surface.
        router.replace("/market/wallet");
      } else if (tabParam === "account" || tabParam === "profile" || tgParam === "account") {
        setActiveTab("account");
      } else if (tabParam === "rewards" || tgParam === "rewards") {
        setActiveTab("rewards");
      }

      if (actionParam === "redeem" || tgParam === "redeem") {
        setIsPromoModalOpen(true);
      }
    } catch {
      // Ignore URL parsing errors
    }
  }, [router]);

  const rawLink = account?.referral_link || "";
  const isInvalidLink = !rawLink || /t\.me\/\d+(\?|$)/.test(rawLink);
  const safeBotUsername =
    config?.bot_username && !/^\d+$/.test(config.bot_username)
      ? config.bot_username
      : "SubZonemarket_bot";

  const referralLink =
    !isInvalidLink
      ? rawLink
      : user?.id
      ? `https://t.me/${safeBotUsername}?start=ref_${user.id}`
      : "";

  const handleCopyLink = () => {
    if (!referralLink) return;
    haptic.notification("success");
    // Fix CRASH-2: safe clipboard — never throws in Telegram WebView
    safeCopyToClipboard(referralLink);
    setCopied(true);
    setTimeout(() => setCopied(false), 2500);
  };

  const handleShareTelegram = () => {
    if (!referralLink) return;
    haptic.impact("medium");
    const shareText = encodeURIComponent(
      isRTL
        ? "🎁 متجر ساب زون للاشتراكات الرقمية - تصفح المنتجات واحصل على عروض حصرية وتفعيل فوري!"
        : "🎁 SubZone Store - Premium digital subscriptions with instant delivery! Check it out:"
    );
    const shareUrl = `https://t.me/share/url?url=${encodeURIComponent(
      referralLink
    )}&text=${shareText}`;
    openTelegramLink(shareUrl);
  };

  const handleOpenBox = async (tier: "SILVER" | "GOLD", boxNum: number) => {
    try {
      setOpeningBoxNumber(boxNum);
      haptic.impact("heavy");
      const res = await openLuckyBox(tier, boxNum);
      setBoxResult(res);

      if (res.result === "WIN") {
        haptic.notification("success");
      } else {
        haptic.notification("warning");
      }

      // Refresh account & boxes count
      await loadData();
    } catch (err: unknown) {
      haptic.notification("error");
      console.error("Failed to open lucky box:", err);
    } finally {
      setOpeningBoxNumber(null);
    }
  };

  if (loading) {
    return (
      <div className="py-24 flex flex-col items-center justify-center text-center space-y-3">
        <Loader2 className="w-8 h-8 text-primary animate-spin" aria-hidden="true" />
        <p role="status" className="text-xs text-slate-400">{t("loading_account")}</p>
      </div>
    );
  }

  const displayName =
    account?.first_name || user?.first_name || user?.username || "SubZone Customer";

  const silverCount = Number(luckyBoxes?.available_silver ?? account?.available_silver_boxes ?? 0);
  const goldCount = Number(luckyBoxes?.available_gold ?? account?.available_gold_boxes ?? 0);
  const totalBoxes = silverCount + goldCount;
  const giveawayTickets = Number(luckyBoxes?.available_giveaway_tickets ?? account?.available_giveaway_tickets ?? 0);
  const friendsCount = Number(luckyBoxes?.friends_joined ?? account?.referrals_count ?? 0);
  const completedOrders = Number(account?.completed_orders_count ?? 0);
  const totalOrders = Number(account?.orders_count ?? 0);

  const supportUsername = config?.support_username?.replace(/^@/, "");
  const supportUrl = config?.support_url || (supportUsername ? `https://t.me/${supportUsername}` : "");

  const ChevronIcon = isRTL ? ChevronLeft : ChevronRight;

  return (
    <div className="space-y-4 pb-20" dir={isRTL ? "rtl" : "ltr"}>
      {/* 1. Compact Premium Hero Header */}
      <div className="p-4 sm:p-5 rounded-3xl border border-white/10 bg-gradient-to-br from-[#121829] via-[#0a0e19] to-[#04060c] relative overflow-hidden shadow-[0_12px_36px_rgba(0,0,0,0.6),inset_0_1px_1px_rgba(255,255,255,0.12)]">
        {/* Subtle Ambient Glow */}
        <div className="absolute -top-12 -end-12 h-40 w-40 rounded-full bg-indigo-500/15 blur-3xl pointer-events-none" />

        {/* Top Profile Bar with Language & Support Shortcuts */}
        <div className="flex items-center justify-between gap-3 relative z-10">
          <div className="flex items-center gap-3 min-w-0">
            {/* Avatar with glowing ring */}
            <div className="relative shrink-0">
              {user?.photo_url && !avatarFailed ? (
                <div className="w-12 h-12 rounded-2xl overflow-hidden ring-2 ring-indigo-400/30 bg-slate-800 shadow-[0_0_12px_rgba(99,102,241,0.3)]">
                  <img
                    src={user.photo_url}
                    alt={displayName}
                    className="w-full h-full object-cover"
                    onError={() => setAvatarFailed(true)}
                  />
                </div>
              ) : (
                <div className="w-12 h-12 rounded-2xl bg-gradient-to-br from-indigo-500 via-purple-600 to-pink-500 flex items-center justify-center text-white font-extrabold text-lg border border-white/20 shadow-[0_0_16px_rgba(99,102,241,0.4)]">
                  {displayName.slice(0, 1).toUpperCase()}
                </div>
              )}
              {user?.is_premium && (
                <span className="absolute -top-1 -end-1 w-4 h-4 rounded-full bg-amber-500 text-2xs text-slate-950 font-bold flex items-center justify-center ring-2 ring-slate-900">
                  ★
                </span>
              )}
            </div>

            <div className="min-w-0">
              <div className="flex items-center gap-1.5 flex-wrap">
                <h1 className="font-extrabold text-sm text-white truncate max-w-[140px] sm:max-w-[200px]">
                  {displayName}
                </h1>
                {user?.is_premium && (
                  <span className="text-2xs bg-amber-500/20 text-amber-300 px-1.5 py-0.5 rounded-md border border-amber-500/30 font-semibold shrink-0">
                    Premium
                  </span>
                )}
              </div>
              <p className="text-2xs text-slate-400 font-mono truncate">
                {account?.username ? `@${account.username}` : `ID: ${user?.id || account?.telegram_user_id}`}
              </p>
            </div>
          </div>

          {/* Quick Header Utilities (Language switcher + Support button) */}
          <div className="flex items-center gap-1.5 shrink-0">
            {/* Compact Language Toggle */}
            <button
              type="button"
              onClick={() => {
                haptic.selection();
                setLang(lang === "ar" ? "en" : "ar");
              }}
              aria-label={lang === "ar" ? "Switch to English" : "التبديل إلى العربية"}
              className="flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-slate-950/80 px-2.5 text-2xs font-bold text-slate-300 transition-colors hover:text-white"
            >
              <Globe className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
              <span>{lang === "ar" ? "EN" : "عربي"}</span>
            </button>

            {/* Currency Switcher Toggle */}
            <button
              type="button"
              onClick={() => {
                haptic.selection();
                setCurrency(currency === "EGP" ? "USD" : "EGP");
              }}
              aria-label={
                currency === "EGP"
                  ? isRTL
                    ? "التبديل إلى الدولار"
                    : "Switch to US dollars"
                  : isRTL
                    ? "التبديل إلى الجنيه المصري"
                    : "Switch to Egyptian pounds"
              }
              className="flex min-h-11 items-center rounded-xl border border-white/10 bg-slate-950/80 px-2.5 font-mono text-2xs font-bold text-slate-300 transition-colors hover:text-white"
            >
              {currency}
            </button>
          </div>
        </div>

        {/* Trio Metrics Strip */}
        <div className="grid grid-cols-3 gap-2 mt-4 pt-4 border-t border-white/[0.08] relative z-10">
          {/* Boxes Metric */}
          <button
            onClick={() => {
              haptic.selection();
              setActiveTab("rewards");
            }}
            className="p-2.5 rounded-2xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] text-center transition active:scale-[0.97]"
          >
            <span className="text-2xs text-slate-400 block mb-0.5 font-medium flex items-center justify-center gap-1">
              <Gift className="w-3 h-3 text-amber-400" />
              <span>{t("stat_boxes")}</span>
            </span>
            <span
              className={clsx(
                "font-extrabold text-sm block",
                totalBoxes > 0 ? "text-amber-400" : "text-white"
              )}
            >
              {totalBoxes}
            </span>
          </button>

          {/* Referrals Metric */}
          <button
            onClick={() => {
              haptic.selection();
              setActiveTab("rewards");
            }}
            className="p-2.5 rounded-2xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] text-center transition active:scale-[0.97]"
          >
            <span className="text-2xs text-slate-400 block mb-0.5 font-medium flex items-center justify-center gap-1">
              <Users className="w-3 h-3 text-indigo-400" />
              <span>{t("stat_referrals")}</span>
            </span>
            <span className="font-extrabold text-sm text-indigo-300 block">
              {friendsCount}
            </span>
          </button>

          {/* Orders Metric */}
          <Link
            href="/market/orders"
            onClick={() => haptic.selection()}
            aria-label={t("view_all_orders")}
            className="p-2.5 rounded-2xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] text-center transition active:scale-[0.97]"
          >
            <span className="text-2xs text-slate-400 block mb-0.5 font-medium flex items-center justify-center gap-1">
              <Package className="w-3 h-3 text-emerald-400" />
              <span>{t("stat_orders")}</span>
            </span>
            <span className="font-extrabold text-sm text-emerald-400 block">
              {completedOrders}
              <span className="text-2xs font-normal text-slate-400 ms-1">/ {totalOrders}</span>
            </span>
          </Link>
        </div>
      </div>

      {loadFailed && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-2xl border border-rose-500/25 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-300"
        >
          <span className="flex items-center gap-1.5">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            {t("account_load_failed")}
          </span>
          <button
            type="button"
            onClick={loadData}
            className="inline-flex min-h-9 shrink-0 items-center gap-1 rounded-lg bg-rose-500/20 px-2.5 font-semibold text-rose-200 hover:bg-rose-500/30"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            {t("retry")}
          </button>
        </div>
      )}

      {/* 2. Segmented Navigation Switcher */}
      <div className="grid grid-cols-2 gap-1 rounded-2xl border border-white/[0.08] bg-white/[0.03] p-1 backdrop-blur-xl">
        <button
          type="button"
          onClick={() => {
            haptic.selection();
            setActiveTab("rewards");
          }}
          aria-pressed={activeTab === "rewards"}
          className={clsx(
            "flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-2 text-xs font-bold transition-colors",
            activeTab === "rewards"
              ? "bg-primary text-primary-foreground"
              : "text-slate-400 hover:text-white"
          )}
        >
          <Gift className="h-4 w-4" aria-hidden="true" />
          <span>{t("tab_rewards")}</span>
          {totalBoxes > 0 && (
            <span className="rounded-full bg-amber-400 px-1.5 py-0.5 text-2xs font-extrabold text-slate-950">
              {totalBoxes}
            </span>
          )}
        </button>

        <button
          type="button"
          onClick={() => {
            haptic.selection();
            setActiveTab("account");
          }}
          aria-pressed={activeTab === "account"}
          className={clsx(
            "flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-2 text-xs font-bold transition-colors",
            activeTab === "account"
              ? "bg-primary text-primary-foreground"
              : "text-slate-400 hover:text-white"
          )}
        >
          <User className="h-4 w-4" aria-hidden="true" />
          <span>{t("tab_account")}</span>
        </button>
      </div>

      {/* ========================================================================= */}
      {/* TAB 1: REWARDS & PERKS                                                    */}
      {/* ========================================================================= */}
      {activeTab === "rewards" && (
        <div className="space-y-3.5 animate-fadeIn">
          {/* Winner Celebration Card (if customer won in any raffle) */}
          {wonPrizes && wonPrizes.length > 0 && (
            <div className="p-4 rounded-3xl border border-amber-500/30 bg-amber-500/[0.06] space-y-2.5 text-center relative overflow-hidden">
              <div className="w-12 h-12 rounded-2xl bg-amber-400 text-slate-950 font-black text-xl flex items-center justify-center mx-auto">
                🏆
              </div>
              <h3 className="font-extrabold text-sm text-white">
                {isRTL ? "تهانينا للفائز!" : "Congratulations!"}
              </h3>
              {wonPrizes.map((wp) => (
                <div key={wp.winner_id} className="p-3 bg-slate-950/60 rounded-2xl border border-amber-500/30 text-xs text-amber-200 space-y-1">
                  <div>{isRTL ? "الجائزة: " : "Prize: "}<b>{wp.prize_title}</b></div>
                  {wp.claim_reference && (
                    <div className="flex items-center justify-center gap-1.5 text-xs text-amber-300 font-mono">
                      <span className="text-slate-400">{isRTL ? "كود الاستلام:" : "Claim Reference:"}</span>
                      <span className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 font-bold select-all tracking-wider">
                        {wp.claim_reference}
                      </span>
                    </div>
                  )}
                  <div className="text-2xs text-slate-300 pt-0.5">
                    {isRTL ? "يرجى التواصل مع فريق الدعم لتقديم كود الاستلام واستلام جائزتك." : "Please contact our support team with your claim reference to claim your prize."}
                  </div>
                </div>
              ))}
              {supportUrl && (
                <a
                  href={supportUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-1 inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-amber-400 px-4 text-xs font-bold text-slate-950"
                >
                  <Headphones className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{isRTL ? "تواصل مع الدعم للاستلام" : "Contact support to claim"}</span>
                </a>
              )}
            </div>
          )}

          {/* Active Promotional Campaign & Raffle Card */}
          {activeCampaign && (
            <div className="p-4 rounded-3xl border border-slate-800 bg-surface-raised space-y-3 relative overflow-hidden">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-indigo-400 text-xs font-bold uppercase tracking-wider">
                  <Trophy className="w-4 h-4 text-amber-400" />
                  <span>{isRTL ? "سحب الحملة الترويجية" : "Promotional Raffle Draw"}</span>
                </div>
                <span className="px-2 py-0.5 rounded-full text-2xs font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 flex items-center gap-1">
                  <Sparkles className="w-3 h-3" />
                  {isRTL ? "سحب نشط" : "Live Draw"}
                </span>
              </div>

              <div>
                <h4 className="font-extrabold text-sm text-white">{activeCampaign.title}</h4>
                {activeCampaign.description && (
                  <p className="text-2xs text-slate-400 mt-0.5">{activeCampaign.description}</p>
                )}
              </div>

              {/* Customer Ticket Share and Stats */}
              <div className="grid grid-cols-2 gap-2 bg-slate-950/70 p-2.5 rounded-2xl border border-white/5">
                <div className="text-center border-e border-white/5">
                  <span className="text-2xs text-slate-400 block">{isRTL ? "تذاكري" : "My Tickets"}</span>
                  <span className="text-base font-extrabold text-primary">{activeCampaign.user_tickets}</span>
                </div>
                <div className="text-center">
                  <span className="text-2xs text-slate-400 block">{isRTL ? "نسبة الفوز" : "Winning Chance"}</span>
                  <span className="text-base font-extrabold text-emerald-400">🔥 {activeCampaign.ticket_share_percent}%</span>
                </div>
              </div>

              {/* Prizes Snapshot Preview */}
              {activeCampaign.prizes && activeCampaign.prizes.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-2xs uppercase font-bold text-slate-400">{isRTL ? "الجوائز المعروضة" : "Featured Prizes"}</div>
                  <div className="grid grid-cols-1 gap-2">
                    {activeCampaign.prizes.map((pz: any, idx: number) => (
                      <div key={idx} className="flex items-center gap-2.5 bg-slate-900/80 p-2 rounded-xl border border-white/5 text-xs">
                        {pz.prize_image_url ? (
                          <img src={pz.prize_image_url} alt={pz.prize_title} className="w-9 h-9 rounded-lg object-cover" />
                        ) : (
                          <div className="w-9 h-9 rounded-lg bg-indigo-950/60 flex items-center justify-center text-indigo-400">
                            <Gift className="w-4 h-4" />
                          </div>
                        )}
                        <div className="min-w-0 flex-1">
                          <div className="font-semibold text-white truncate text-2xs">{pz.prize_title}</div>
                          <div className="text-2xs text-amber-300">Rank #{pz.rank} • {pz.winner_count} {isRTL ? "فائز" : "winners"}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Ways to earn */}
              {activeCampaign.rules && activeCampaign.rules.length > 0 && (
                <div className="pt-1 text-2xs text-slate-400 space-y-1">
                  <div className="font-bold text-slate-300">{isRTL ? "طرق تجميع التذاكر:" : "Ways to Earn Tickets:"}</div>
                  {activeCampaign.rules.map((rl: any, idx: number) => (
                    <div key={idx} className="flex items-center gap-1.5 text-slate-300">
                      <CheckCircle2 className="w-3 h-3 text-indigo-400 shrink-0" />
                      <span>
                        {rl.rule_type === "ANY_PURCHASE" && (isRTL ? `أي عملية شراء مكتملة (+${rl.tickets_awarded} تذاكر)` : `Any completed order (+${rl.tickets_awarded} tickets)`)}
                        {rl.rule_type === "MIN_SPEND" && (isRTL ? `طلب بقيمة ≥ ${rl.min_order_amount} ج.م (+${rl.tickets_awarded} تذاكر)` : `Order ≥ ${rl.min_order_amount} EGP (+${rl.tickets_awarded} tickets)`)}
                        {rl.rule_type === "REFERRAL_JOIN" && (isRTL ? `تسجيل صديق عبر رابطك (+${rl.tickets_awarded} تذاكر)` : `Friend joins via link (+${rl.tickets_awarded} tickets)`)}
                        {rl.rule_type === "REFERRAL_PURCHASE" && (isRTL ? `أول شراء لصديقك (+${rl.tickets_awarded} تذاكر)` : `Friend completes purchase (+${rl.tickets_awarded} tickets)`)}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Redeem Voucher Banner Card */}
          <button
            onClick={() => {
              haptic.impact("light");
              setIsPromoModalOpen(true);
            }}
            className="w-full p-3.5 rounded-2xl border border-amber-500/25 bg-amber-500/[0.05] hover:bg-amber-500/10 text-start flex items-center justify-between gap-3 transition-colors group"
          >
            <div className="flex items-center gap-3 min-w-0">
              <div className="w-10 h-10 rounded-xl bg-amber-500/20 border border-amber-500/30 flex items-center justify-center text-amber-400 shrink-0 group-hover:scale-105 transition-transform">
                <Tag className="w-5 h-5" />
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  <span className="font-extrabold text-xs text-white block">
                    {t("redeem_promo_title")}
                  </span>
                  <Sparkles className="w-3.5 h-3.5 text-amber-400" />
                </div>
                <span className="text-2xs text-slate-300 block truncate">
                  {isRTL
                    ? "أدخل كود الهدية واحصل على رصيد أو اشتراكات مجانية"
                    : "Redeem gift vouchers for balance or free gifts"}
                </span>
              </div>
            </div>

            <div className="px-2.5 py-1 rounded-lg bg-amber-400/20 border border-amber-400/30 text-amber-300 text-xs font-bold flex items-center gap-1 shrink-0 group-hover:bg-amber-400 group-hover:text-slate-950 transition-colors">
              <span>{t("redeem_btn")}</span>
              <ChevronIcon className="w-3.5 h-3.5" />
            </div>
          </button>

          {/* Lucky Mystery Boxes Section */}
          <div className="p-4 rounded-3xl bg-slate-900/80 border border-white/10 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-white font-bold text-sm">
                <Gift className="w-4 h-4 text-amber-400" />
                <span>{t("lucky_box_title")}</span>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    haptic.impact("light");
                    setGuideDefaultTopic("boxes");
                    setIsRewardsGuideOpen(true);
                  }}
                  className="px-2 py-0.5 rounded-full text-2xs font-bold bg-white/5 hover:bg-white/10 text-slate-300 hover:text-white border border-white/10 flex items-center gap-1 transition"
                >
                  <HelpCircle className="w-3 h-3 text-amber-400" />
                  <span>{isRTL ? "كيف تعمل؟" : "How it works"}</span>
                </button>
                <span
                  className={clsx(
                    "text-2xs font-semibold px-2 py-0.5 rounded-full border",
                    totalBoxes > 0
                      ? "bg-amber-500/20 text-amber-300 border-amber-500/40"
                      : "bg-slate-800/80 text-slate-400 border-white/5"
                  )}
                >
                  {totalBoxes} {isRTL ? "صندوق متاح" : "available"}
                </span>
              </div>
            </div>

            <p className="text-xs text-slate-300 leading-relaxed">
              {isRTL
                ? "افتح صناديق الحظ الفضية والذهبية التي تحصل عليها عند دعوة أصدقائك أو إتمام الطلبات!"
                : "Unlock Silver & Gold mystery boxes earned from referring friends or making purchases!"}
            </p>

            {/* Available Boxes Cards */}
            <div className="grid grid-cols-2 gap-2.5 pt-1">
              {/* Silver Box Card */}
              <div
                onClick={() => {
                  if (silverCount > 0) {
                    haptic.selection();
                    setSelectedBoxTier("SILVER");
                    setBoxResult(null);
                  }
                }}
                className={`p-3.5 rounded-2xl border text-center transition relative overflow-hidden ${
                  silverCount > 0
                    ? "bg-slate-800/90 border-slate-500 hover:border-slate-300 cursor-pointer active:scale-95"
                    : "bg-slate-950/40 border-white/5 opacity-70"
                }`}
              >
                <div className="w-10 h-10 mx-auto rounded-xl bg-slate-700/50 border border-slate-500/30 flex items-center justify-center text-slate-200 mb-2">
                  <Package className="w-6 h-6" />
                </div>
                <span className="font-bold text-xs text-slate-200 block">{t("silver_box")}</span>
                <span className="text-xs font-mono font-bold text-slate-400 block mt-0.5">
                  {silverCount} {isRTL ? "متاح" : "left"}
                </span>

                {silverCount > 0 ? (
                  <span className="inline-block mt-2 px-3 py-1 rounded-xl text-2xs font-bold bg-slate-200 hover:bg-white text-slate-950 shadow-sm transition">
                    {t("open_box")}
                  </span>
                ) : (
                  <span className="inline-block mt-2 text-2xs text-slate-400">
                    {isRTL ? "بدعوة صديق" : "On friend invite"}
                  </span>
                )}
              </div>

              {/* Gold Box Card */}
              <div
                onClick={() => {
                  if (goldCount > 0) {
                    haptic.selection();
                    setSelectedBoxTier("GOLD");
                    setBoxResult(null);
                  }
                }}
                className={`p-3.5 rounded-2xl border text-center transition relative overflow-hidden ${
                  goldCount > 0
                    ? "bg-amber-500/10 border-amber-500/60 hover:border-amber-400 cursor-pointer active:scale-95 ring-1 ring-amber-500/30"
                    : "bg-slate-950/40 border-white/5 opacity-70"
                }`}
              >
                <div className="w-10 h-10 mx-auto rounded-xl bg-amber-500/25 border border-amber-500/40 flex items-center justify-center text-amber-400 mb-2">
                  <Trophy className="w-6 h-6" />
                </div>
                <span className="font-bold text-xs text-amber-200 block">{t("gold_box")}</span>
                <span className="text-xs font-mono font-bold text-amber-400 block mt-0.5">
                  {goldCount} {isRTL ? "متاح" : "left"}
                </span>

                {goldCount > 0 ? (
                  <span className="inline-block mt-2 px-3 py-1 rounded-xl text-2xs font-bold bg-amber-400 hover:bg-amber-300 text-slate-950 transition-colors">
                    {t("open_box")}
                  </span>
                ) : (
                  <span className="inline-block mt-2 text-2xs text-slate-400">
                    {isRTL ? "بطلب صديقك" : "On friend purchase"}
                  </span>
                )}
              </div>
            </div>

            {/* Empty State Motivational Hint */}
            {totalBoxes === 0 && (
              <div className="p-2.5 rounded-xl bg-slate-950/50 border border-white/5 flex items-center gap-2 text-2xs text-slate-400">
                <Sparkles className="w-4 h-4 text-amber-400 shrink-0" />
                <span>{t("earn_boxes_tip")}</span>
              </div>
            )}

            {/* Interactive 3-Box Picker Modal / Drawer when a tier is selected */}
            {selectedBoxTier && (
              <div className="mt-3 p-4 rounded-2xl bg-slate-950 border border-amber-500/40 space-y-3 animate-scaleIn shadow-2xl">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-amber-300 flex items-center gap-1.5">
                    <Sparkles className="w-4 h-4" />
                    {t("choose_box_prompt")} (
                    {selectedBoxTier === "GOLD" ? t("gold_box") : t("silver_box")})
                  </span>
                  <button
                    onClick={() => setSelectedBoxTier(null)}
                    className="text-2xs text-slate-400 hover:text-white px-2 py-0.5 rounded-lg bg-slate-800"
                  >
                    {isRTL ? "إلغاء" : "Cancel"}
                  </button>
                </div>

                {/* 3 Mystery Boxes Grid */}
                <div className="grid grid-cols-3 gap-2 pt-1">
                  {[1, 2, 3].map((boxNum) => {
                    const isOpening = openingBoxNumber === boxNum;
                    return (
                      <button
                        key={boxNum}
                        onClick={() => handleOpenBox(selectedBoxTier, boxNum)}
                        disabled={openingBoxNumber !== null}
                        className="p-3.5 rounded-xl bg-slate-800/80 hover:bg-amber-500/10 border border-white/10 hover:border-amber-400/60 active:scale-95 transition-colors flex flex-col items-center gap-2 group disabled:opacity-50"
                      >
                        {isOpening ? (
                          <Loader2 className="w-7 h-7 text-amber-400 animate-spin" />
                        ) : (
                          <Gift className="w-7 h-7 text-amber-400 group-hover:scale-110 transition-transform" />
                        )}
                        <span className="font-bold text-xs text-white">
                          {t("box_num")} {boxNum}
                        </span>
                      </button>
                    );
                  })}
                </div>

                {/* Box Open Result Banner */}
                {boxResult && (
                  <div
                    className={`p-3 rounded-xl border text-xs text-center space-y-1 animate-fadeIn ${
                      boxResult.result === "WIN"
                        ? "bg-emerald-500/15 border-emerald-500/30 text-emerald-300"
                        : "bg-slate-900 border-amber-500/20 text-amber-300"
                    }`}
                  >
                    <div className="font-bold">
                      {boxResult.result === "WIN" ? t("congrats_win") : t("try_again_luck")}
                    </div>
                    <div className="text-slate-300 text-2xs">
                      {boxResult.reward_details}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Giveaway Tickets Card */}
          {giveawayTickets > 0 ? (
            <div className="p-4 rounded-3xl border border-amber-500/30 bg-amber-500/[0.05] space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-white font-bold text-sm">
                  <Ticket className="w-4 h-4 text-amber-400" />
                  <span>{isRTL ? "تذاكر السحوبات المجانية" : "Free Giveaway Tickets"}</span>
                </div>
                <span className="text-2xs font-black px-2.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/40 shadow-sm">
                  {giveawayTickets} {isRTL ? "تذكرة متاحة" : "available"}
                </span>
              </div>

              <p className="text-xs text-slate-300 leading-relaxed">
                {isRTL
                  ? "لديك تذاكر سحب مجانية حصلت عليها من دعوة الأصدقاء! يمكنك استخدامها للمشاركة في سحوبات المتجر واختيار رقمك المحظوظ."
                  : "You have free giveaway tickets earned from inviting friends! Use them to enter store giveaways and pick your lucky number."}
              </p>

              <Link
                href="/market/giveaways"
                onClick={() => haptic.impact("medium")}
                className="w-full py-2.5 px-4 rounded-2xl bg-amber-400 hover:bg-amber-300 text-slate-950 font-black text-xs flex items-center justify-center gap-2 transition-colors active:scale-[0.98]"
              >
                <span>{isRTL ? "المشاركة في السحوبات الآن" : "Enter Giveaways Now"}</span>
                <ChevronIcon className="w-3.5 h-3.5" />
              </Link>
            </div>
          ) : (
            <Link
              href="/market/giveaways"
              onClick={() => haptic.selection()}
              className="w-full p-3.5 rounded-2xl bg-slate-900/60 hover:bg-slate-900/90 border border-white/5 hover:border-amber-500/30 text-start flex items-center justify-between gap-3 transition-all active:scale-[0.99] group"
            >
              <div className="flex items-center gap-3 min-w-0">
                <div className="w-10 h-10 rounded-xl bg-amber-500/10 border border-amber-500/20 flex items-center justify-center text-amber-400 shrink-0 group-hover:scale-105 transition-transform">
                  <Ticket className="w-5 h-5" />
                </div>
                <div className="min-w-0">
                  <span className="font-bold text-xs text-white block">
                    {isRTL ? "السحوبات المجانية" : "Free Giveaways"}
                  </span>
                  <span className="text-2xs text-slate-400 block truncate">
                    {isRTL
                      ? "سحوبات المتجر على اشتراكات وجوائز قيمة"
                      : "Store giveaways on premium subscriptions & prizes"}
                  </span>
                </div>
              </div>

              <div className="px-2.5 py-1 rounded-lg bg-white/5 border border-white/10 text-slate-300 text-xs font-semibold flex items-center gap-1 shrink-0 group-hover:border-amber-500/30 group-hover:text-amber-300 transition-colors">
                <span>{isRTL ? "عرض السحوبات" : "View"}</span>
                <ChevronIcon className="w-3.5 h-3.5" />
              </div>
            </Link>
          )}

          {/* Lucky Tickets Ledger Shortcut */}
          <button
            onClick={() => {
              haptic.selection();
              setIsTicketDrawerOpen(true);
            }}
            className="w-full p-3.5 rounded-2xl border border-primary/20 bg-surface-raised hover:border-primary/40 text-start flex items-center justify-between gap-3 transition-colors group"
          >
            <div className="flex items-center gap-3 min-w-0">
              <div className="w-10 h-10 rounded-xl bg-purple-500/10 border border-purple-500/20 flex items-center justify-center text-purple-400 shrink-0 group-hover:scale-105 transition-transform">
                <Ticket className="w-5 h-5" />
              </div>
              <div className="min-w-0">
                <span className="font-bold text-xs text-white block">
                  {isRTL ? "سجل تذاكر الحظ والجوائز" : "Lucky Tickets Ledger"}
                </span>
                <span className="text-2xs text-slate-400 block truncate">
                  {isRTL
                    ? "عرض رصيد وسجل حركات التذاكر المكتسبة والمستهلكة"
                    : "View earned & spent ticket transaction history"}
                </span>
              </div>
            </div>

            <div className="px-2.5 py-1 rounded-lg bg-purple-500/10 border border-purple-500/20 text-purple-300 text-xs font-semibold flex items-center gap-1 shrink-0 group-hover:bg-purple-500/20 transition-colors">
              <span>{isRTL ? "عرض السجل" : "View"}</span>
              <ChevronIcon className="w-3.5 h-3.5" />
            </div>
          </button>

          {/* Referral Hub Card (Invite Friends & Earn) */}
          <div
            id="referral-hub-card"
            className="p-4 rounded-3xl border border-slate-800 bg-surface-raised space-y-3.5"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-indigo-400 font-bold text-sm">
                <Award className="w-4 h-4" />
                <span>{t("referral_title")}</span>
              </div>
              <span className="text-2xs bg-indigo-500/20 text-indigo-300 px-2 py-0.5 rounded-full border border-indigo-500/30 font-semibold">
                {isRTL ? "مكافآت فورية" : "Instant Rewards"}
              </span>
            </div>

            <p className="text-xs text-slate-300 leading-relaxed">
              {t("referral_desc")}
            </p>

            {/* Tier Rules Explainer */}
            <div className="grid grid-cols-2 gap-2 pt-0.5">
              <div className="p-2 rounded-xl bg-slate-950/60 border border-white/5 flex items-center gap-2">
                <div className="w-7 h-7 rounded-lg bg-slate-800 flex items-center justify-center text-slate-300 shrink-0 text-xs">
                  🥈
                </div>
                <div className="min-w-0 text-2xs">
                  <span className="font-bold text-white block truncate">{t("silver_box")}</span>
                  <span className="text-2xs text-slate-400 block truncate">
                    {isRTL ? "لكل انضمام صديق" : "Per friend join"}
                  </span>
                </div>
              </div>

              <div className="p-2 rounded-xl bg-slate-950/60 border border-white/5 flex items-center gap-2">
                <div className="w-7 h-7 rounded-lg bg-amber-500/20 flex items-center justify-center text-amber-400 shrink-0 text-xs">
                  🥇
                </div>
                <div className="min-w-0 text-2xs">
                  <span className="font-bold text-amber-300 block truncate">{t("gold_box")}</span>
                  <span className="text-2xs text-slate-400 block truncate">
                    {isRTL ? "لكل عملية شراء" : "Per friend purchase"}
                  </span>
                </div>
              </div>
            </div>

            {/* Referral Stats Counters */}
            <div className="grid grid-cols-2 gap-2">
              <div className="p-2.5 rounded-2xl bg-slate-950/80 border border-white/5 text-center">
                <span className="text-2xs text-slate-400 block mb-0.5">{t("friends_joined")}</span>
                <span className="font-extrabold text-indigo-300 text-sm">
                  {friendsCount}
                </span>
              </div>
              <div className="p-2.5 rounded-2xl bg-slate-950/80 border border-white/5 text-center">
                <span className="text-2xs text-slate-400 block mb-0.5">{t("friends_purchased")}</span>
                <span className="font-extrabold text-emerald-400 text-sm">
                  {luckyBoxes?.friends_purchased ?? account?.referral_reward_balance ?? 0}
                </span>
              </div>
            </div>

            {/* Link Box & Telegram Share Button */}
            {referralLink && (
              <div className="space-y-2 pt-1">
                <span className="text-2xs font-medium text-slate-400 block">
                  {t("your_link")}:
                </span>
                <div className="flex items-center gap-2 p-2 bg-slate-950/90 rounded-2xl border border-white/10 font-mono text-xs text-slate-300 select-all overflow-hidden">
                  <span className="truncate flex-1 px-1.5">{referralLink}</span>
                  <button
                    onClick={handleCopyLink}
                    className="px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-sans font-semibold flex items-center gap-1.5 shrink-0 transition-colors active:scale-95"
                  >
                    {copied ? (
                      <>
                        <Check className="w-3.5 h-3.5 text-emerald-400" />
                        <span className="text-emerald-400">{t("copied")}</span>
                      </>
                    ) : (
                      <>
                        <Copy className="w-3.5 h-3.5" />
                        <span>{t("copy_link")}</span>
                      </>
                    )}
                  </button>
                </div>

                <button
                  onClick={handleShareTelegram}
                  className="w-full py-2.5 px-4 rounded-xl bg-primary hover:bg-primary-hover text-primary-foreground font-bold text-xs active:opacity-90 transition-colors flex items-center justify-center gap-2"
                >
                  <Share2 className="w-3.5 h-3.5" />
                  <span>{t("share_telegram")}</span>
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {/* ========================================================================= */}
      {/* TAB 2: ACCOUNT & HELP                                                     */}
      {/* ========================================================================= */}
      {activeTab === "account" && (
        <div className="space-y-3.5 animate-fadeIn">
          {/* Orders Management Snapshot Card */}
          <div className="p-4 rounded-3xl bg-slate-900/80 border border-white/10 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-white font-bold text-sm">
                <Package className="w-4 h-4 text-emerald-400" />
                <span>{t("orders_title")}</span>
              </div>
              <Link
                href="/market/orders"
                onClick={() => haptic.selection()}
                className="text-xs font-semibold text-primary hover:text-primary/80 flex items-center gap-1"
              >
                <span>{t("view_all_orders")}</span>
                <ChevronIcon className="w-3.5 h-3.5" />
              </Link>
            </div>

            <div className="grid grid-cols-2 gap-2.5 pt-1">
              <div className="p-3 bg-slate-950/60 rounded-2xl border border-white/5 text-center">
                <span className="text-2xs text-slate-400 block mb-0.5">{t("total_orders")}</span>
                <span className="font-extrabold text-base text-white">
                  {totalOrders}
                </span>
              </div>
              <div className="p-3 bg-slate-950/60 rounded-2xl border border-white/5 text-center">
                <span className="text-2xs text-emerald-400 block mb-0.5">{t("completed_orders")}</span>
                <span className="font-extrabold text-base text-emerald-400">
                  {completedOrders}
                </span>
              </div>
            </div>
          </div>

          {/* Payment & Mobile Wallets Guide Card */}
          <button
            onClick={() => {
              haptic.impact("light");
              setIsPaymentGuideOpen(true);
            }}
            className="w-full p-4 rounded-3xl bg-slate-900/80 hover:bg-slate-900 border border-white/10 text-start flex items-center justify-between gap-3 transition-all active:scale-[0.99] group"
          >
            <div className="flex items-center gap-3 min-w-0">
              <div className="w-11 h-11 rounded-2xl bg-primary/20 border border-primary/30 flex items-center justify-center text-primary shrink-0 group-hover:scale-105 transition-transform">
                <Wallet className="w-6 h-6" />
              </div>
              <div className="min-w-0">
                <span className="font-extrabold text-xs text-white block">
                  {t("payment_guide_title")}
                </span>
                <span className="text-2xs text-slate-400 block truncate mt-0.5">
                  {t("payment_guide_desc")}
                </span>
              </div>
            </div>

            <div className="w-8 h-8 rounded-xl bg-slate-800 flex items-center justify-center text-slate-300 group-hover:bg-primary group-hover:text-white transition-colors shrink-0">
              <ChevronIcon className="w-4 h-4" />
            </div>
          </button>

          {/* Rewards & Games Guide Card */}
          <button
            onClick={() => {
              haptic.impact("light");
              setGuideDefaultTopic("boxes");
              setIsRewardsGuideOpen(true);
            }}
            className="w-full p-4 rounded-3xl border border-primary/20 bg-surface-raised hover:border-primary/40 text-start flex items-center justify-between gap-3 transition-colors group"
          >
            <div className="flex items-center gap-3 min-w-0">
              <div className="w-11 h-11 rounded-2xl bg-primary/15 border border-primary/30 flex items-center justify-center text-primary shrink-0">
                <Sparkles className="w-6 h-6" />
              </div>
              <div className="min-w-0">
                <span className="font-extrabold text-xs text-white block">
                  {isRTL ? "دليل المكافآت والفعاليات" : "Rewards & Games Guide"}
                </span>
                <span className="text-2xs text-slate-300 block truncate mt-0.5">
                  {isRTL
                    ? "شرح شامل لصناديق الحظ، السحوبات، حلبة الحظ ونظام الإحالة"
                    : "Learn how Mystery Boxes, Giveaways, Luck Events & Referrals work"}
                </span>
              </div>
            </div>

            <div className="w-8 h-8 rounded-xl bg-slate-800 flex items-center justify-center text-slate-300 group-hover:bg-primary group-hover:text-white transition-colors shrink-0">
              <ChevronIcon className="w-4 h-4" />
            </div>
          </button>

          {/* Customer Support Card */}
          <div className="p-4 rounded-3xl bg-slate-900/80 border border-white/10 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <div className="w-10 h-10 rounded-2xl bg-indigo-500/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400 shrink-0">
                  <Headphones className="w-5 h-5" />
                </div>
                <div>
                  <span className="font-extrabold text-xs text-white block">
                    {t("need_help")}
                  </span>
                  <span className="text-2xs text-slate-400 block mt-0.5">
                    {t("support_channel_desc")}
                  </span>
                </div>
              </div>

              <button
                type="button"
                disabled={!supportUrl}
                onClick={() => {
                  haptic.impact("light");
                  if (supportUrl) openTelegramLink(supportUrl);
                }}
                className="min-h-11 shrink-0 rounded-xl bg-primary px-3.5 text-xs font-bold text-primary-foreground transition-colors hover:bg-primary-hover disabled:opacity-40"
              >
                {t("support_btn")}
              </button>
            </div>
          </div>

          {/* Account Details & Metadata Card */}
          <div className="p-4 rounded-3xl bg-slate-950/60 border border-white/5 space-y-2 text-xs">
            <span className="font-bold text-slate-300 block mb-2">{t("account_details")}</span>
            <div className="flex items-center justify-between text-slate-400 py-1 border-b border-white/5">
              <span>{t("account_id")}</span>
              <span className="font-mono text-slate-200">
                {user?.id || account?.telegram_user_id || "N/A"}
              </span>
            </div>
            {account?.username && (
              <div className="flex items-center justify-between text-slate-400 py-1 border-b border-white/5">
                <span>Username</span>
                <span className="font-mono text-slate-200">@{account.username}</span>
              </div>
            )}
            <div className="flex items-center justify-between text-slate-400 py-1">
              <span>Language / اللغة</span>
              <span className="font-semibold text-slate-200">
                {lang === "ar" ? "العربية" : "English"}
              </span>
            </div>
          </div>
        </div>
      )}

      {/* Modals */}
      <PromoRedeemModal
        isOpen={isPromoModalOpen}
        onClose={() => setIsPromoModalOpen(false)}
        onSuccess={() => {
          loadData();
        }}
      />

      <PaymentGuideModal
        isOpen={isPaymentGuideOpen}
        onClose={() => setIsPaymentGuideOpen(false)}
        supportUrl={supportUrl}
      />

      <TicketLedgerDrawer
        isOpen={isTicketDrawerOpen}
        onClose={() => setIsTicketDrawerOpen(false)}
      />

      <RewardsGuideModal
        isOpen={isRewardsGuideOpen}
        onClose={() => setIsRewardsGuideOpen(false)}
        defaultTopic={guideDefaultTopic}
      />
    </div>
  );
}
