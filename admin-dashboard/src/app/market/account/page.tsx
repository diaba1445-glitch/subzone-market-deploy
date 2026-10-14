"use client";

import React, { useState, useEffect, useCallback } from "react";
import Link from "next/link";
import {
  getCustomerAccount,
  getMarketConfig,
  getLuckyBoxes,
  openLuckyBox,
  getCustomerWallet,
  getCustomerWalletHistory,
  getMarketActiveCampaign,
} from "@/lib/api/market";
import { safeCopyToClipboard } from "@/lib/clipboard";
import {
  MarketAccountInfo,
  MarketConfig,
  LuckyBoxesInfo,
  OpenLuckyBoxResult,
  CustomerWalletInfo,
  CustomerWalletHistoryResponse,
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
  ShieldCheck,
  Sparkles,
  Trophy,
  Wallet,
  Tag,
  HelpCircle,
  Award,
  ChevronRight,
  ChevronLeft,
  ExternalLink,
  Coins,
  Users,
  ArrowDownLeft,
  ArrowUpRight,
  History,
  ArrowDownToLine,
  Ticket,
} from "lucide-react";
import clsx from "clsx";
import { PromoRedeemModal } from "@/components/market/PromoRedeemModal";
import { PaymentGuideModal } from "@/components/market/PaymentGuideModal";
import { WithdrawalModal } from "@/components/market/WithdrawalModal";
import { TicketLedgerDrawer } from "@/components/market/TicketLedgerDrawer";
import { RewardsGuideModal } from "@/components/market/RewardsGuideModal";

export default function MarketAccountPage() {
  const { t, user, lang, setLang, currency, setCurrency, formatPrice, isRTL, haptic, openTelegramLink, isReady } = useTelegram();

  const [account, setAccount] = useState<MarketAccountInfo | null>(null);
  const [config, setConfig] = useState<MarketConfig | null>(null);
  const [luckyBoxes, setLuckyBoxes] = useState<LuckyBoxesInfo | null>(null);
  const [activeCampaign, setActiveCampaign] = useState<CustomerCampaignDetail | null>(null);
  const [wonPrizes, setWonPrizes] = useState<CustomerCampaignWonPrizeSummary[]>([]);
  const [wallet, setWallet] = useState<CustomerWalletInfo | null>(null);
  const [walletHistory, setWalletHistory] = useState<CustomerWalletHistoryResponse | null>(null);
  const [walletHistoryLoading, setWalletHistoryLoading] = useState(false);
  const [loading, setLoading] = useState(true);
  const [copied, setCopied] = useState(false);
  const [avatarFailed, setAvatarFailed] = useState(false);

  // Active Tab: "rewards" | "wallet" | "account"
  const [activeTab, setActiveTab] = useState<"rewards" | "wallet" | "account">("rewards");

  // Modals state
  const [isPromoModalOpen, setIsPromoModalOpen] = useState(false);
  const [isPaymentGuideOpen, setIsPaymentGuideOpen] = useState(false);
  const [isWithdrawalModalOpen, setIsWithdrawalModalOpen] = useState(false);
  const [isTicketDrawerOpen, setIsTicketDrawerOpen] = useState(false);
  const [isRewardsGuideOpen, setIsRewardsGuideOpen] = useState(false);
  const [guideDefaultTopic, setGuideDefaultTopic] = useState<"boxes" | "giveaways" | "luck" | "referral">("boxes");

  // Mystery Box Picker state
  const [selectedBoxTier, setSelectedBoxTier] = useState<"SILVER" | "GOLD" | null>(null);
  const [openingBoxNumber, setOpeningBoxNumber] = useState<number | null>(null);
  const [boxResult, setBoxResult] = useState<OpenLuckyBoxResult | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [acc, cfg, boxes, campRes, wllt] = await Promise.all([
        getCustomerAccount().catch(() => null),
        getMarketConfig().catch(() => null),
        getLuckyBoxes().catch(() => null),
        getMarketActiveCampaign().catch(() => null),
        getCustomerWallet().catch(() => null),
      ]);
      if (acc) setAccount(acc);
      if (cfg) setConfig(cfg);
      if (boxes) setLuckyBoxes(boxes);
      if (campRes) {
        setActiveCampaign(campRes.campaign || null);
        setWonPrizes(campRes.won_prizes || []);
      }
      if (wllt) setWallet(wllt);
    } catch (err) {
      console.error("Failed to load account info:", err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!isReady) return; // Fix CRASH-5: wait for auth before fetching
    loadData();
  }, [loadData, isReady]);

  useEffect(() => {
    if (!isReady) return; // Fix CRASH-5: wait for auth
    if (activeTab === "wallet" && !walletHistory) {
      setWalletHistoryLoading(true);
      getCustomerWalletHistory(1, 30)
        .then((h) => setWalletHistory(h))
        .catch((err) => console.error("Failed to load wallet history:", err))
        .finally(() => setWalletHistoryLoading(false));
    }
  }, [activeTab, walletHistory, isReady]);

  // Deep-link / tab query parameter routing (e.g. ?tab=referral, ?tab=wallet, ?action=redeem)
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
        setActiveTab("wallet");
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
  }, []);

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
    } catch (err: any) {
      haptic.notification("error");
      console.error("Failed to open lucky box:", err);
    } finally {
      setOpeningBoxNumber(null);
    }
  };

  if (loading) {
    return (
      <div className="py-24 flex flex-col items-center justify-center text-center space-y-3">
        <Loader2 className="w-8 h-8 text-primary animate-spin" />
        <p className="text-xs text-slate-400">Loading profile & rewards...</p>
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

  const supportUrl =
    config?.support_url || `https://t.me/${config?.support_username || "SubZone_Support"}`;

  const ChevronIcon = isRTL ? ChevronLeft : ChevronRight;

  return (
    <div className="space-y-4 pb-20" dir={isRTL ? "rtl" : "ltr"}>
      {/* 1. Compact Premium Hero Header */}
      <div className="p-4 rounded-3xl bg-gradient-to-br from-slate-900/95 via-slate-900/80 to-slate-950 border border-white/10 shadow-xl relative overflow-hidden">
        {/* Subtle Ambient Glow */}
        <div className="absolute top-0 right-0 w-36 h-36 bg-primary/15 rounded-full blur-2xl pointer-events-none" />

        {/* Top Profile Bar with Language & Support Shortcuts */}
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-3 min-w-0">
            {/* Avatar with glowing ring */}
            <div className="relative shrink-0">
              {user?.photo_url && !avatarFailed ? (
                <div className="w-12 h-12 rounded-2xl overflow-hidden shadow-lg shadow-primary/25 ring-2 ring-primary/30 bg-slate-800">
                  <img
                    src={user.photo_url}
                    alt={displayName}
                    className="w-full h-full object-cover"
                    onError={() => setAvatarFailed(true)}
                  />
                </div>
              ) : (
                <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-primary via-indigo-600 to-purple-600 flex items-center justify-center text-white font-extrabold text-lg shadow-lg shadow-primary/25 ring-2 ring-primary/30">
                  {displayName.slice(0, 1).toUpperCase()}
                </div>
              )}
              {user?.is_premium && (
                <span className="absolute -top-1 -right-1 w-4 h-4 rounded-full bg-amber-500 text-[9px] text-slate-950 font-bold flex items-center justify-center ring-2 ring-slate-900">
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
                  <span className="text-[9px] bg-amber-500/20 text-amber-300 px-1.5 py-0.5 rounded-md border border-amber-500/30 font-semibold shrink-0">
                    Premium
                  </span>
                )}
              </div>
              <p className="text-[11px] text-slate-400 font-mono truncate">
                {account?.username ? `@${account.username}` : `ID: ${user?.id || account?.telegram_user_id}`}
              </p>
            </div>
          </div>

          {/* Quick Header Utilities (Language switcher + Support button) */}
          <div className="flex items-center gap-1.5 shrink-0">
            {/* Compact Language Toggle */}
            <div className="flex items-center p-0.5 bg-slate-950/80 rounded-xl border border-white/10 text-[11px]">
              <button
                onClick={() => {
                  haptic.selection();
                  setLang(lang === "ar" ? "en" : "ar");
                }}
                className="px-2 py-1 rounded-lg font-bold text-slate-300 hover:text-white flex items-center gap-1 transition-colors"
                title="Change Language"
              >
                <Globe className="w-3 h-3 text-indigo-400" />
                <span>{lang === "ar" ? "EN" : "عربي"}</span>
              </button>
            </div>

            {/* Currency Toggle: [ EGP | USD ] */}
            <div className="flex items-center p-0.5 bg-slate-950/80 rounded-xl border border-white/10 text-[10px] font-mono font-bold">
              <button
                type="button"
                onClick={() => {
                  haptic.selection();
                  setCurrency("EGP");
                }}
                className={`px-2 py-0.5 rounded-lg transition-colors ${
                  currency === "EGP" ? "bg-indigo-600 text-white shadow-sm" : "text-slate-400 hover:text-slate-200"
                }`}
                title="EGP Currency"
              >
                EGP
              </button>
              <button
                type="button"
                onClick={() => {
                  haptic.selection();
                  setCurrency("USD");
                }}
                className={`px-2 py-0.5 rounded-lg transition-colors ${
                  currency === "USD" ? "bg-emerald-600 text-white shadow-sm" : "text-slate-400 hover:text-slate-200"
                }`}
                title="USD Currency"
              >
                USD
              </button>
            </div>

            {/* Support Quick Shortcut */}
            <button
              onClick={() => {
                haptic.impact("light");
                openTelegramLink(supportUrl);
              }}
              className="p-2 rounded-xl bg-slate-950/80 hover:bg-slate-800 border border-white/10 text-slate-300 hover:text-primary transition-colors"
              title={t("support_btn")}
              aria-label={t("support_btn")}
            >
              <Headphones className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {/* Trio Metrics Strip */}
        <div className="grid grid-cols-3 gap-2 mt-3.5 pt-3.5 border-t border-white/5">
          {/* Boxes Metric */}
          <button
            onClick={() => {
              haptic.selection();
              setActiveTab("rewards");
            }}
            className="p-2.5 rounded-2xl bg-slate-950/50 hover:bg-slate-950/80 border border-white/5 text-center transition active:scale-[0.97]"
          >
            <span className="text-[10px] text-slate-400 block mb-0.5 font-medium flex items-center justify-center gap-1">
              <Gift className="w-3 h-3 text-amber-400" />
              <span>{t("stat_boxes")}</span>
            </span>
            <span
              className={clsx(
                "font-extrabold text-sm block",
                totalBoxes > 0 ? "text-amber-400 animate-pulse" : "text-white"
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
            className="p-2.5 rounded-2xl bg-slate-950/50 hover:bg-slate-950/80 border border-white/5 text-center transition active:scale-[0.97]"
          >
            <span className="text-[10px] text-slate-400 block mb-0.5 font-medium flex items-center justify-center gap-1">
              <Users className="w-3 h-3 text-indigo-400" />
              <span>{t("stat_referrals")}</span>
            </span>
            <span className="font-extrabold text-sm text-indigo-300 block">
              {friendsCount}
            </span>
          </button>

          {/* Orders Metric */}
          <button
            onClick={() => {
              haptic.selection();
              setActiveTab("account");
            }}
            className="p-2.5 rounded-2xl bg-slate-950/50 hover:bg-slate-950/80 border border-white/5 text-center transition active:scale-[0.97]"
          >
            <span className="text-[10px] text-slate-400 block mb-0.5 font-medium flex items-center justify-center gap-1">
              <Package className="w-3 h-3 text-emerald-400" />
              <span>{t("stat_orders")}</span>
            </span>
            <span className="font-extrabold text-sm text-emerald-400 block">
              {completedOrders}
              <span className="text-[10px] font-normal text-slate-400 ml-1">/ {totalOrders}</span>
            </span>
          </button>
        </div>
      </div>

      {/* 2. Segmented Navigation Switcher */}
      <div className="p-1 rounded-2xl bg-slate-950/90 border border-white/10 grid grid-cols-3 gap-1 shadow-inner">
        <button
          onClick={() => {
            haptic.selection();
            setActiveTab("rewards");
          }}
          className={clsx(
            "py-2.5 px-2 rounded-xl font-bold text-xs flex items-center justify-center gap-1.5 transition-all duration-200",
            activeTab === "rewards"
              ? "bg-gradient-to-r from-primary to-indigo-600 text-white shadow-md shadow-primary/20 scale-[1.01]"
              : "text-slate-400 hover:text-white"
          )}
        >
          <Gift className="w-4 h-4" />
          <span>{t("tab_rewards")}</span>
          {totalBoxes > 0 && (
            <span className="px-1.5 py-0.2 rounded-full text-[9px] font-extrabold bg-amber-400 text-slate-950 animate-pulse">
              {totalBoxes}
            </span>
          )}
        </button>

        <button
          onClick={() => {
            haptic.selection();
            setActiveTab("wallet");
          }}
          className={clsx(
            "py-2.5 px-2 rounded-xl font-bold text-xs flex items-center justify-center gap-1.5 transition-all duration-200",
            activeTab === "wallet"
              ? "bg-gradient-to-r from-primary to-indigo-600 text-white shadow-md shadow-primary/20 scale-[1.01]"
              : "text-slate-400 hover:text-white"
          )}
        >
          <Wallet className="w-4 h-4" />
          <span>{isRTL ? "المحفظة" : "Wallet"}</span>
          {wallet && Number(wallet.balance) > 0 && (
            <span className="px-1.5 py-0.2 rounded-full text-[9px] font-extrabold bg-emerald-400 text-slate-950">
              {Number(wallet.balance).toFixed(0)}
            </span>
          )}
        </button>

        <button
          onClick={() => {
            haptic.selection();
            setActiveTab("account");
          }}
          className={clsx(
            "py-2.5 px-2 rounded-xl font-bold text-xs flex items-center justify-center gap-1.5 transition-all duration-200",
            activeTab === "account"
              ? "bg-gradient-to-r from-primary to-indigo-600 text-white shadow-md shadow-primary/20 scale-[1.01]"
              : "text-slate-400 hover:text-white"
          )}
        >
          <User className="w-4 h-4" />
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
            <div className="p-4 rounded-3xl bg-gradient-to-r from-amber-500/20 via-purple-500/20 to-indigo-500/20 border border-amber-500/40 shadow-xl space-y-2.5 text-center relative overflow-hidden">
              <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-amber-400 to-yellow-300 text-slate-950 font-black text-xl flex items-center justify-center mx-auto shadow-lg animate-bounce">
                🏆
              </div>
              <h3 className="font-extrabold text-sm text-white">
                {isRTL ? "🎉 تهانينا للفائز!" : "🎉 Congratulations!"}
              </h3>
              {wonPrizes.map((wp: any) => (
                <div key={wp.winner_id} className="p-3 bg-slate-950/60 rounded-2xl border border-amber-500/30 text-xs text-amber-200 space-y-1">
                  <div>{isRTL ? "🎁 الجائزة: " : "🎁 Prize: "}<b>{wp.prize_title}</b></div>
                  {wp.claim_reference && (
                    <div className="flex items-center justify-center gap-1.5 text-xs text-amber-300 font-mono">
                      <span className="text-slate-400">{isRTL ? "كود الاستلام:" : "Claim Reference:"}</span>
                      <span className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 font-bold select-all tracking-wider">
                        {wp.claim_reference}
                      </span>
                    </div>
                  )}
                  <div className="text-[11px] text-slate-300 pt-0.5">
                    {isRTL ? "يرجى التواصل مع فريق الدعم لتقديم كود الاستلام واستلام جائزتك ❤️" : "Please contact our support team with your claim reference to claim your prize ❤️"}
                  </div>
                </div>
              ))}
              <a
                href={supportUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-gradient-to-r from-amber-500 to-amber-400 text-slate-950 font-bold text-xs shadow-md mt-1"
              >
                <Headphones className="w-3.5 h-3.5" />
                <span>{isRTL ? "تواصل مع الدعم للاستلام" : "Contact Support to Claim"}</span>
              </a>
            </div>
          )}

          {/* Active Promotional Campaign & Raffle Card */}
          {activeCampaign && (
            <div className="p-4 rounded-3xl bg-gradient-to-br from-indigo-950/70 via-slate-900 to-slate-950 border border-indigo-500/30 shadow-xl space-y-3 relative overflow-hidden">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-indigo-400 text-xs font-bold uppercase tracking-wider">
                  <Trophy className="w-4 h-4 text-amber-400" />
                  <span>{isRTL ? "سحب الحملة الترويجية" : "Promotional Raffle Draw"}</span>
                </div>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 flex items-center gap-1">
                  <Sparkles className="w-3 h-3" />
                  {isRTL ? "سحب نشط" : "Live Draw"}
                </span>
              </div>

              <div>
                <h4 className="font-extrabold text-sm text-white">{activeCampaign.title}</h4>
                {activeCampaign.description && (
                  <p className="text-[11px] text-slate-400 mt-0.5">{activeCampaign.description}</p>
                )}
              </div>

              {/* Customer Ticket Share and Stats */}
              <div className="grid grid-cols-2 gap-2 bg-slate-950/70 p-2.5 rounded-2xl border border-white/5">
                <div className="text-center border-r border-white/5">
                  <span className="text-[10px] text-slate-400 block">{isRTL ? "تذاكري" : "My Tickets"}</span>
                  <span className="text-base font-extrabold text-indigo-400">🎟️ {activeCampaign.user_tickets}</span>
                </div>
                <div className="text-center">
                  <span className="text-[10px] text-slate-400 block">{isRTL ? "نسبة الفوز" : "Winning Chance"}</span>
                  <span className="text-base font-extrabold text-emerald-400">🔥 {activeCampaign.ticket_share_percent}%</span>
                </div>
              </div>

              {/* Prizes Snapshot Preview */}
              {activeCampaign.prizes && activeCampaign.prizes.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[10px] uppercase font-bold text-slate-400">{isRTL ? "الجوائز المعروضة" : "Featured Prizes"}</div>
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
                          <div className="font-semibold text-white truncate text-[11px]">{pz.prize_title}</div>
                          <div className="text-[10px] text-amber-300">Rank #{pz.rank} • {pz.winner_count} {isRTL ? "فائز" : "winners"}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Ways to earn */}
              {activeCampaign.rules && activeCampaign.rules.length > 0 && (
                <div className="pt-1 text-[11px] text-slate-400 space-y-1">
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
            className="w-full p-3.5 rounded-2xl bg-gradient-to-r from-amber-500/15 via-orange-500/10 to-amber-500/5 hover:from-amber-500/20 hover:to-orange-500/15 border border-amber-500/30 text-start flex items-center justify-between gap-3 transition-all active:scale-[0.99] shadow-lg shadow-amber-500/5 group"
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
                  <Sparkles className="w-3.5 h-3.5 text-amber-400 animate-spin" style={{ animationDuration: "6s" }} />
                </div>
                <span className="text-[11px] text-slate-300 block truncate">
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
          <div className="p-4 rounded-3xl bg-slate-900/80 border border-white/10 shadow-xl space-y-3">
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
                  className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-white/5 hover:bg-white/10 text-slate-300 hover:text-white border border-white/10 flex items-center gap-1 transition"
                >
                  <HelpCircle className="w-3 h-3 text-amber-400" />
                  <span>{isRTL ? "كيف تعمل؟" : "How it works"}</span>
                </button>
                <span
                  className={clsx(
                    "text-[11px] font-semibold px-2 py-0.5 rounded-full border",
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
                    ? "bg-gradient-to-b from-slate-800/90 to-slate-900/90 border-slate-500 hover:border-slate-300 cursor-pointer active:scale-95 shadow-md shadow-slate-500/20"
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
                  <span className="inline-block mt-2 px-3 py-1 rounded-xl text-[11px] font-bold bg-slate-200 hover:bg-white text-slate-950 shadow-sm transition">
                    {t("open_box")}
                  </span>
                ) : (
                  <span className="inline-block mt-2 text-[10px] text-slate-400">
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
                    ? "bg-gradient-to-b from-amber-500/20 via-orange-500/15 to-slate-900/90 border-amber-500/60 hover:border-amber-400 cursor-pointer active:scale-95 shadow-lg shadow-amber-500/20 ring-1 ring-amber-500/30"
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
                  <span className="inline-block mt-2 px-3 py-1 rounded-xl text-[11px] font-bold bg-amber-400 hover:bg-amber-300 text-slate-950 shadow-sm transition animate-pulse">
                    {t("open_box")}
                  </span>
                ) : (
                  <span className="inline-block mt-2 text-[10px] text-slate-400">
                    {isRTL ? "بطلب صديقك" : "On friend purchase"}
                  </span>
                )}
              </div>
            </div>

            {/* Empty State Motivational Hint */}
            {totalBoxes === 0 && (
              <div className="p-2.5 rounded-xl bg-slate-950/50 border border-white/5 flex items-center gap-2 text-[11px] text-slate-400">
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
                    className="text-[11px] text-slate-400 hover:text-white px-2 py-0.5 rounded-lg bg-slate-800"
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
                        className="p-3.5 rounded-xl bg-gradient-to-b from-slate-800 to-slate-900 hover:from-amber-500/20 hover:to-orange-500/20 border border-white/10 hover:border-amber-400/60 active:scale-95 transition flex flex-col items-center gap-2 group disabled:opacity-50"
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
                    <div className="text-slate-300 text-[11px]">
                      {boxResult.reward_details}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Giveaway Tickets Card */}
          {giveawayTickets > 0 ? (
            <div className="p-4 rounded-3xl bg-gradient-to-br from-amber-500/15 via-slate-900/90 to-slate-900/80 border border-amber-500/30 shadow-xl space-y-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 text-white font-bold text-sm">
                  <Ticket className="w-4 h-4 text-amber-400" />
                  <span>{isRTL ? "تذاكر السحوبات المجانية" : "Free Giveaway Tickets"}</span>
                </div>
                <span className="text-[11px] font-black px-2.5 py-0.5 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/40 shadow-sm">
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
                className="w-full py-2.5 px-4 rounded-2xl bg-gradient-to-r from-amber-500 to-orange-500 hover:from-amber-400 hover:to-orange-400 text-slate-950 font-black text-xs flex items-center justify-center gap-2 shadow-lg shadow-amber-500/20 transition-all active:scale-[0.98]"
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
                  <span className="text-[11px] text-slate-400 block truncate">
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
            className="w-full p-3.5 rounded-2xl bg-gradient-to-r from-purple-950/40 via-slate-900 to-slate-900 border border-purple-500/20 hover:border-purple-500/40 text-start flex items-center justify-between gap-3 transition-all active:scale-[0.99] group shadow-sm"
          >
            <div className="flex items-center gap-3 min-w-0">
              <div className="w-10 h-10 rounded-xl bg-purple-500/10 border border-purple-500/20 flex items-center justify-center text-purple-400 shrink-0 group-hover:scale-105 transition-transform">
                <Ticket className="w-5 h-5" />
              </div>
              <div className="min-w-0">
                <span className="font-bold text-xs text-white block">
                  {isRTL ? "سجل تذاكر الحظ والجوائز" : "Lucky Tickets Ledger"}
                </span>
                <span className="text-[11px] text-slate-400 block truncate">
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
            className="p-4 rounded-3xl bg-gradient-to-br from-slate-900 via-slate-900/90 to-slate-950 border border-indigo-500/30 shadow-xl space-y-3.5 transition-all"
          >
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-indigo-400 font-bold text-sm">
                <Award className="w-4 h-4" />
                <span>{t("referral_title")}</span>
              </div>
              <span className="text-[10px] bg-indigo-500/20 text-indigo-300 px-2 py-0.5 rounded-full border border-indigo-500/30 font-semibold">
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
                <div className="min-w-0 text-[11px]">
                  <span className="font-bold text-white block truncate">{t("silver_box")}</span>
                  <span className="text-[10px] text-slate-400 block truncate">
                    {isRTL ? "لكل انضمام صديق" : "Per friend join"}
                  </span>
                </div>
              </div>

              <div className="p-2 rounded-xl bg-slate-950/60 border border-white/5 flex items-center gap-2">
                <div className="w-7 h-7 rounded-lg bg-amber-500/20 flex items-center justify-center text-amber-400 shrink-0 text-xs">
                  🥇
                </div>
                <div className="min-w-0 text-[11px]">
                  <span className="font-bold text-amber-300 block truncate">{t("gold_box")}</span>
                  <span className="text-[10px] text-slate-400 block truncate">
                    {isRTL ? "لكل عملية شراء" : "Per friend purchase"}
                  </span>
                </div>
              </div>
            </div>

            {/* Referral Stats Counters */}
            <div className="grid grid-cols-2 gap-2">
              <div className="p-2.5 rounded-2xl bg-slate-950/80 border border-white/5 text-center">
                <span className="text-[10px] text-slate-400 block mb-0.5">{t("friends_joined")}</span>
                <span className="font-extrabold text-indigo-300 text-sm">
                  {friendsCount}
                </span>
              </div>
              <div className="p-2.5 rounded-2xl bg-slate-950/80 border border-white/5 text-center">
                <span className="text-[10px] text-slate-400 block mb-0.5">{t("friends_purchased")}</span>
                <span className="font-extrabold text-emerald-400 text-sm">
                  {luckyBoxes?.friends_purchased ?? account?.referral_reward_balance ?? 0}
                </span>
              </div>
            </div>

            {/* Link Box & Telegram Share Button */}
            {referralLink && (
              <div className="space-y-2 pt-1">
                <span className="text-[11px] font-medium text-slate-400 block">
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
                  className="w-full py-2.5 px-4 rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white font-bold text-xs shadow-md shadow-blue-600/25 active:scale-[0.99] transition-all flex items-center justify-center gap-2"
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
      {/* TAB: SUBZONE WALLET & TRANSACTIONS                                        */}
      {/* ========================================================================= */}
      {activeTab === "wallet" && (
        <div className="space-y-3.5 animate-fadeIn">
          {/* Main Wallet Balance Card */}
          <div className="p-4 rounded-3xl bg-gradient-to-br from-indigo-950/80 via-slate-900 to-slate-950 border border-indigo-500/30 shadow-xl space-y-3 relative overflow-hidden">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-indigo-400 text-xs font-bold uppercase tracking-wider">
                <Wallet className="w-4 h-4 text-emerald-400" />
                <span>{isRTL ? "محفظة ساب زون" : "Subzone Wallet"}</span>
              </div>
              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">
                {isRTL ? "نشطة" : "Active"}
              </span>
            </div>

            <div>
              <span className="text-xs text-slate-400 block mb-1">
                {isRTL ? "الرصيد المتاح للاستخدام" : "Available Balance"}
              </span>
              <div className="text-2xl font-black text-white font-mono tracking-tight flex items-baseline gap-1.5">
                <span className="text-emerald-400">{formatPrice(wallet?.balance ?? 0)}</span>
                {currency === "USD" && (
                  <span className="text-xs text-slate-400 font-sans font-semibold">
                    (≈ {Number(wallet?.balance ?? 0).toFixed(2)} {t("currency_egp")})
                  </span>
                )}
              </div>
            </div>

            {/* Financial Overview Trio */}
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 pt-2 border-t border-white/5 text-xs">
              <div className="p-2 rounded-xl bg-slate-950/50 border border-white/5">
                <span className="text-[10px] text-slate-400 block">{isRTL ? "إجمالي الأرباح" : "Total Earned"}</span>
                <span className="font-mono font-bold text-emerald-300">
                  +{Number(wallet?.total_earned ?? 0).toFixed(2)} {t("currency_egp")}
                </span>
              </div>
              <div className="p-2 rounded-xl bg-slate-950/50 border border-white/5">
                <span className="text-[10px] text-slate-400 block">{isRTL ? "إجمالي المشتريات" : "Total Spent"}</span>
                <span className="font-mono font-bold text-rose-300">
                  -{Number(wallet?.total_spent ?? 0).toFixed(2)} {t("currency_egp")}
                </span>
              </div>
              {Number(wallet?.locked_balance ?? 0) > 0 && (
                <div className="p-2 rounded-xl bg-slate-950/50 border border-white/5 col-span-2 sm:col-span-1">
                  <span className="text-[10px] text-amber-400 block">{isRTL ? "رصيد معلق" : "Locked Balance"}</span>
                  <span className="font-mono font-bold text-amber-300">
                    {Number(wallet?.locked_balance ?? 0).toFixed(2)} {t("currency_egp")}
                  </span>
                </div>
              )}
            </div>

            <p className="text-[11px] text-slate-400 leading-relaxed pt-1">
              {isRTL
                ? "💡 يمكنك استخدام رصيد محفظتك مباشرة عند الدفع في متجر ساب زون بضغطة زر واحدة ودون أي رسوم إضافية."
                : "💡 You can use your Subzone Wallet balance for instant 1-click checkouts on any store product with zero extra fees."}
            </p>

            {/* Quick Action: Withdrawal Button */}
            <div className="pt-2 flex flex-col gap-2">
              <button
                type="button"
                onClick={() => {
                  setIsWithdrawalModalOpen(true);
                  haptic.impact("medium");
                }}
                disabled={Number(wallet?.balance ?? 0) < 50}
                className="w-full py-3 px-4 rounded-2xl bg-gradient-to-r from-blue-600 to-primary hover:from-blue-500 hover:to-primary-hover font-bold text-white text-xs transition shadow-md shadow-blue-600/20 flex items-center justify-center gap-2 min-h-[44px] disabled:opacity-50"
              >
                <ArrowDownToLine className="w-4 h-4" />
                <span>
                  {Number(wallet?.balance ?? 0) < 50
                    ? isRTL
                      ? "الحد الأدنى للسحب 50 ج.م"
                      : "Min. Withdrawal 50 EGP"
                    : isRTL
                    ? "طلب سحب الأرباح"
                    : "Withdraw Funds"}
                </span>
              </button>

              <Link
                href="/market/wallet"
                className="w-full py-2.5 px-4 rounded-xl bg-slate-800/80 hover:bg-slate-800 border border-white/5 text-slate-300 hover:text-white font-semibold text-xs transition flex items-center justify-center gap-1.5 min-h-[40px]"
              >
                <span>{isRTL ? "عرض تفاصيل المحفظة وإدارة السحوبات ↗" : "View Full Wallet & Manage Withdrawals ↗"}</span>
              </Link>
            </div>
          </div>

          {/* Wallet Transaction History */}
          <div className="p-4 rounded-3xl bg-slate-900/80 border border-white/10 shadow-xl space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="font-bold text-xs text-white flex items-center gap-2">
                <History className="w-4 h-4 text-indigo-400" />
                <span>{isRTL ? "سجل الحركات المالية" : "Transaction History"}</span>
              </h3>
              {walletHistory?.total !== undefined && (
                <span className="text-[10px] text-slate-400 font-mono">
                  {walletHistory.total} {isRTL ? "معاملة" : "total"}
                </span>
              )}
            </div>

            {walletHistoryLoading ? (
              <div className="py-8 flex flex-col items-center justify-center space-y-2">
                <Loader2 className="w-5 h-5 text-primary animate-spin" />
                <p className="text-xs text-slate-400">{isRTL ? "جاري تحميل سجل الحركات..." : "Loading transaction history..."}</p>
              </div>
            ) : !walletHistory || (walletHistory.items?.length ?? 0) === 0 ? (
              <div className="py-8 text-center space-y-1.5">
                <div className="w-10 h-10 rounded-2xl bg-slate-800 border border-white/5 flex items-center justify-center text-slate-400 mx-auto">
                  <Coins className="w-5 h-5" />
                </div>
                <p className="text-xs text-slate-300 font-medium">
                  {isRTL ? "لا توجد حركات مسجلة حتى الآن" : "No wallet transactions yet"}
                </p>
                <p className="text-[11px] text-slate-500">
                  {isRTL ? "ستظهر هنا جميع عمليات الشراء والاسترداد ومكافآت الحظ." : "Purchases, refunds, and luck wins will appear here."}
                </p>
              </div>
            ) : (
              <div className="space-y-2 divide-y divide-white/5">
                {(walletHistory.items ?? []).map((item) => {
                  const amt = Number(item.amount ?? 0);
                  const balAfter = Number(item.balance_after ?? 0);
                  const isCredit = amt > 0;
                  const displayLabel = isRTL
                    ? (item.label_ar || item.type?.replace(/_/g, " ") || "معاملة")
                    : (item.type?.replace(/_/g, " ") || item.label_ar || "Transaction");

                  return (
                    <div key={item.id} className="pt-2 flex items-center justify-between gap-3 text-xs">
                      <div className="flex items-center gap-2.5 min-w-0">
                        <div
                          className={clsx(
                            "w-8 h-8 rounded-xl flex items-center justify-center shrink-0 border",
                            isCredit
                              ? "bg-emerald-950/50 border-emerald-500/30 text-emerald-400"
                              : "bg-rose-950/50 border-rose-500/30 text-rose-400"
                          )}
                        >
                          {isCredit ? (
                            <ArrowDownLeft className="w-4 h-4" />
                          ) : (
                            <ArrowUpRight className="w-4 h-4" />
                          )}
                        </div>
                        <div className="min-w-0">
                          <p className="font-semibold text-slate-200 truncate text-xs">
                            {displayLabel}
                          </p>
                          <p className="text-[10px] text-slate-400 font-mono">
                            {new Date(item.created_at).toLocaleString(isRTL ? "ar-EG" : "en-US", {
                              month: "short",
                              day: "numeric",
                              hour: "2-digit",
                              minute: "2-digit",
                            })}
                          </p>
                        </div>
                      </div>

                      <div className="text-right shrink-0">
                        <span
                          className={clsx(
                            "font-bold font-mono text-xs block",
                            isCredit ? "text-emerald-400" : "text-rose-400"
                          )}
                        >
                          {isCredit ? `+${amt.toFixed(2)}` : amt.toFixed(2)} {t("currency_egp")}
                        </span>
                        <span className="text-[10px] text-slate-500 font-mono block">
                          {isRTL ? "الرصيد: " : "Bal: "}{balAfter.toFixed(2)}
                        </span>
                      </div>
                    </div>
                  );
                })}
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
          <div className="p-4 rounded-3xl bg-slate-900/80 border border-white/10 shadow-xl space-y-3">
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
                <span className="text-[11px] text-slate-400 block mb-0.5">{t("total_orders")}</span>
                <span className="font-extrabold text-base text-white">
                  {totalOrders}
                </span>
              </div>
              <div className="p-3 bg-slate-950/60 rounded-2xl border border-white/5 text-center">
                <span className="text-[11px] text-emerald-400 block mb-0.5">{t("completed_orders")}</span>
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
            className="w-full p-4 rounded-3xl bg-slate-900/80 hover:bg-slate-900 border border-white/10 text-start flex items-center justify-between gap-3 transition-all active:scale-[0.99] shadow-xl group"
          >
            <div className="flex items-center gap-3 min-w-0">
              <div className="w-11 h-11 rounded-2xl bg-primary/20 border border-primary/30 flex items-center justify-center text-primary shrink-0 group-hover:scale-105 transition-transform">
                <Wallet className="w-6 h-6" />
              </div>
              <div className="min-w-0">
                <span className="font-extrabold text-xs text-white block">
                  {t("payment_guide_title")}
                </span>
                <span className="text-[11px] text-slate-400 block truncate mt-0.5">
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
            className="w-full p-4 rounded-3xl bg-gradient-to-r from-amber-500/10 via-purple-500/10 to-indigo-500/10 hover:from-amber-500/15 hover:via-purple-500/15 hover:to-indigo-500/15 border border-amber-500/30 text-start flex items-center justify-between gap-3 transition-all active:scale-[0.99] shadow-xl group"
          >
            <div className="flex items-center gap-3 min-w-0">
              <div className="w-11 h-11 rounded-2xl bg-gradient-to-br from-amber-500 to-purple-600 flex items-center justify-center text-white shrink-0 group-hover:scale-105 transition-transform shadow-md shadow-amber-500/20">
                <Sparkles className="w-6 h-6" />
              </div>
              <div className="min-w-0">
                <span className="font-extrabold text-xs text-white block">
                  {isRTL ? "🎮 دليل المكافآت والفعاليات" : "🎮 Rewards & Games Guide"}
                </span>
                <span className="text-[11px] text-slate-300 block truncate mt-0.5">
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
          <div className="p-4 rounded-3xl bg-slate-900/80 border border-white/10 shadow-xl space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2.5">
                <div className="w-10 h-10 rounded-2xl bg-indigo-500/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400 shrink-0">
                  <Headphones className="w-5 h-5" />
                </div>
                <div>
                  <span className="font-extrabold text-xs text-white block">
                    {t("need_help")}
                  </span>
                  <span className="text-[11px] text-slate-400 block mt-0.5">
                    {t("support_channel_desc")}
                  </span>
                </div>
              </div>

              <button
                onClick={() => {
                  haptic.impact("light");
                  openTelegramLink(supportUrl);
                }}
                className="px-3.5 py-1.5 rounded-xl bg-primary hover:bg-primary/90 text-white text-xs font-bold shadow-md shadow-primary/25 transition shrink-0"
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

      <WithdrawalModal
        isOpen={isWithdrawalModalOpen}
        onClose={() => setIsWithdrawalModalOpen(false)}
        availableBalance={Number(wallet?.balance ?? 0)}
        onSuccess={() => {
          loadData();
        }}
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
