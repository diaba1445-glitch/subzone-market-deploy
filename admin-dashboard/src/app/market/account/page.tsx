"use client";

import React, { useState, useEffect, useCallback } from "react";
import { getCustomerAccount, getMarketConfig, getLuckyBoxes, openLuckyBox } from "@/lib/api/market";
import { MarketAccountInfo, MarketConfig, LuckyBoxesInfo, OpenLuckyBoxResult } from "@/types/market";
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
} from "lucide-react";
import clsx from "clsx";
import { PromoRedeemModal } from "@/components/market/PromoRedeemModal";
import { PaymentGuideModal } from "@/components/market/PaymentGuideModal";

export default function MarketAccountPage() {
  const { t, user, lang, setLang, isRTL, haptic, openTelegramLink } = useTelegram();

  const [account, setAccount] = useState<MarketAccountInfo | null>(null);
  const [config, setConfig] = useState<MarketConfig | null>(null);
  const [luckyBoxes, setLuckyBoxes] = useState<LuckyBoxesInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [copied, setCopied] = useState(false);

  // Modals state
  const [isPromoModalOpen, setIsPromoModalOpen] = useState(false);
  const [isPaymentGuideOpen, setIsPaymentGuideOpen] = useState(false);

  // Mystery Box Picker state
  const [selectedBoxTier, setSelectedBoxTier] = useState<"SILVER" | "GOLD" | null>(null);
  const [openingBoxNumber, setOpeningBoxNumber] = useState<number | null>(null);
  const [boxResult, setBoxResult] = useState<OpenLuckyBoxResult | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [acc, cfg, boxes] = await Promise.all([
        getCustomerAccount(),
        getMarketConfig(),
        getLuckyBoxes().catch(() => null),
      ]);
      setAccount(acc);
      setConfig(cfg);
      if (boxes) setLuckyBoxes(boxes);
    } catch (err) {
      console.error("Failed to load account info:", err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const referralLink =
    account?.referral_link ||
    (config?.bot_username && user?.id
      ? `https://t.me/${config.bot_username}?start=ref_${user.id}`
      : "");

  const handleCopyLink = () => {
    if (!referralLink) return;
    haptic.notification("success");
    navigator.clipboard.writeText(referralLink);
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

  const silverCount = luckyBoxes?.available_silver ?? account?.available_silver_boxes ?? 0;
  const goldCount = luckyBoxes?.available_gold ?? account?.available_gold_boxes ?? 0;

  return (
    <div className="space-y-4 pb-20" dir={isRTL ? "rtl" : "ltr"}>
      {/* Profile Header */}
      <div className="p-4 rounded-3xl bg-gradient-to-br from-slate-900 via-slate-900/90 to-slate-950 border border-white/10 shadow-xl">
        <div className="flex items-center gap-3">
          <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-primary via-indigo-600 to-purple-600 flex items-center justify-center text-white font-extrabold text-lg shadow-lg shadow-primary/20">
            {displayName.slice(0, 1).toUpperCase()}
          </div>
          <div className="space-y-0.5">
            <div className="flex items-center gap-1.5">
              <h1 className="font-extrabold text-base text-white">{displayName}</h1>
              {user?.is_premium && (
                <span className="text-[10px] bg-amber-500/20 text-amber-300 px-1.5 py-0.2 rounded border border-amber-500/30 font-semibold">
                  ★ Premium
                </span>
              )}
            </div>
            <p className="text-xs text-slate-400 font-mono">
              {account?.username ? `@${account.username}` : `ID: ${user?.id || account?.telegram_user_id}`}
            </p>
          </div>
        </div>

        {/* Stats Grid */}
        <div className="grid grid-cols-2 gap-2 mt-4 pt-4 border-t border-white/5">
          <div className="p-3 bg-slate-950/60 rounded-2xl border border-white/5 text-center">
            <span className="text-[11px] text-slate-400 block mb-0.5">{t("total_orders")}</span>
            <span className="font-extrabold text-base text-white">
              {account?.orders_count ?? 0}
            </span>
          </div>
          <div className="p-3 bg-slate-950/60 rounded-2xl border border-white/5 text-center">
            <span className="text-[11px] text-emerald-400 block mb-0.5">
              {isRTL ? "الطلبات المكتملة" : "Completed"}
            </span>
            <span className="font-extrabold text-base text-emerald-400">
              {account?.completed_orders_count ?? 0}
            </span>
          </div>
        </div>
      </div>

      {/* Quick Actions Bar (Redeem Voucher & Payment Guide) */}
      <div className="grid grid-cols-2 gap-2.5">
        <button
          onClick={() => {
            haptic.impact("light");
            setIsPromoModalOpen(true);
          }}
          className="p-3.5 rounded-2xl bg-gradient-to-r from-amber-500/10 to-orange-500/10 hover:from-amber-500/20 hover:to-orange-500/20 border border-amber-500/20 text-start flex items-center gap-2.5 transition active:scale-[0.98]"
        >
          <div className="w-9 h-9 rounded-xl bg-amber-500/20 flex items-center justify-center text-amber-400 shrink-0">
            <Tag className="w-5 h-5" />
          </div>
          <div>
            <span className="font-bold text-xs text-white block">
              {isRTL ? "استرداد كود" : "Redeem Code"}
            </span>
            <span className="text-[10px] text-slate-400 block">
              {isRTL ? "هدايا ورصيد مجاني" : "Gifts & Vouchers"}
            </span>
          </div>
        </button>

        <button
          onClick={() => {
            haptic.impact("light");
            setIsPaymentGuideOpen(true);
          }}
          className="p-3.5 rounded-2xl bg-gradient-to-r from-primary/10 to-indigo-500/10 hover:from-primary/20 hover:to-indigo-500/20 border border-primary/20 text-start flex items-center gap-2.5 transition active:scale-[0.98]"
        >
          <div className="w-9 h-9 rounded-xl bg-primary/20 flex items-center justify-center text-primary shrink-0">
            <Wallet className="w-5 h-5" />
          </div>
          <div>
            <span className="font-bold text-xs text-white block">
              {isRTL ? "دليل المحافظ" : "Payment Guide"}
            </span>
            <span className="text-[10px] text-slate-400 block">
              {isRTL ? "فودافون كاش والمزيد" : "Vodafone Cash & Info"}
            </span>
          </div>
        </button>
      </div>

      {/* Lucky Mystery Boxes Section */}
      <div className="p-4 rounded-3xl bg-slate-900/80 border border-white/10 shadow-xl space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-white font-bold text-sm">
            <Gift className="w-4 h-4 text-amber-400" />
            <span>{t("lucky_box_title")}</span>
          </div>
          <span className="text-[11px] text-slate-400">
            {silverCount + goldCount} {isRTL ? "صندوق متاح" : "boxes available"}
          </span>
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
            className={`p-3 rounded-2xl border text-center transition ${
              silverCount > 0
                ? "bg-slate-800/80 border-slate-600 hover:border-slate-400 cursor-pointer active:scale-95 shadow-md shadow-slate-500/10"
                : "bg-slate-950/40 border-white/5 opacity-60"
            }`}
          >
            <div className="w-10 h-10 mx-auto rounded-xl bg-slate-700/50 flex items-center justify-center text-slate-200 mb-2">
              <Package className="w-6 h-6" />
            </div>
            <span className="font-bold text-xs text-slate-200 block">{t("silver_box")}</span>
            <span className="text-xs font-mono font-bold text-slate-400 block mt-0.5">
              {silverCount} {isRTL ? "متاح" : "left"}
            </span>
            {silverCount > 0 && (
              <span className="inline-block mt-2 px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-slate-200 text-slate-900">
                {t("open_box")}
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
            className={`p-3 rounded-2xl border text-center transition ${
              goldCount > 0
                ? "bg-gradient-to-b from-amber-500/15 to-orange-500/15 border-amber-500/40 hover:border-amber-400 cursor-pointer active:scale-95 shadow-lg shadow-amber-500/10"
                : "bg-slate-950/40 border-white/5 opacity-60"
            }`}
          >
            <div className="w-10 h-10 mx-auto rounded-xl bg-amber-500/20 flex items-center justify-center text-amber-400 mb-2">
              <Trophy className="w-6 h-6" />
            </div>
            <span className="font-bold text-xs text-amber-200 block">{t("gold_box")}</span>
            <span className="text-xs font-mono font-bold text-amber-400 block mt-0.5">
              {goldCount} {isRTL ? "متاح" : "left"}
            </span>
            {goldCount > 0 && (
              <span className="inline-block mt-2 px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-400 text-slate-950">
                {t("open_box")}
              </span>
            )}
          </div>
        </div>

        {/* Interactive 3-Box Picker Modal / Drawer when a tier is selected */}
        {selectedBoxTier && (
          <div className="mt-3 p-4 rounded-2xl bg-slate-950/90 border border-white/10 space-y-3 animate-scaleIn">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-amber-300 flex items-center gap-1.5">
                <Sparkles className="w-4 h-4" />
                {t("choose_box_prompt")} ({selectedBoxTier === "GOLD" ? t("gold_box") : t("silver_box")})
              </span>
              <button
                onClick={() => setSelectedBoxTier(null)}
                className="text-[11px] text-slate-400 hover:text-white"
              >
                {isRTL ? "إلغاء" : "Cancel"}
              </button>
            </div>

            {/* 3 Mystery Boxes Grid */}
            <div className="grid grid-cols-3 gap-2.5 pt-1">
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

      {/* Referral Hub Card */}
      <div className="p-4 rounded-3xl bg-gradient-to-br from-slate-900 via-slate-900/90 to-slate-950 border border-indigo-500/30 shadow-xl space-y-3.5">
        <div className="flex items-center gap-2 text-indigo-400 font-bold text-sm">
          <Award className="w-4 h-4" />
          <span>{t("referral_title")}</span>
        </div>

        <p className="text-xs text-slate-300 leading-relaxed">
          {t("referral_desc")}
        </p>

        {/* Referral Stats */}
        <div className="grid grid-cols-2 gap-2">
          <div className="p-2.5 rounded-2xl bg-slate-950/60 border border-white/5 text-center">
            <span className="text-[10px] text-slate-400 block">{t("friends_joined")}</span>
            <span className="font-extrabold text-indigo-300 text-sm">
              {luckyBoxes?.friends_joined ?? account?.referrals_count ?? 0}
            </span>
          </div>
          <div className="p-2.5 rounded-2xl bg-slate-950/60 border border-white/5 text-center">
            <span className="text-[10px] text-slate-400 block">{t("friends_purchased")}</span>
            <span className="font-extrabold text-emerald-400 text-sm">
              {luckyBoxes?.friends_purchased ?? account?.referral_reward_balance ?? 0}
            </span>
          </div>
        </div>

        {/* Link Box */}
        {referralLink && (
          <div className="space-y-2 pt-1">
            <span className="text-[11px] font-medium text-slate-400 block">
              {t("your_link")}:
            </span>
            <div className="flex items-center gap-2 p-2.5 bg-slate-950/90 rounded-2xl border border-white/10 font-mono text-xs text-slate-300 select-all overflow-hidden">
              <span className="truncate flex-1">{referralLink}</span>
              <button
                onClick={handleCopyLink}
                className="px-2.5 py-1 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-sans font-semibold flex items-center gap-1 shrink-0 transition-colors"
              >
                {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                <span>{copied ? t("copied") : t("copy_link")}</span>
              </button>
            </div>

            <button
              onClick={handleShareTelegram}
              className="w-full py-2.5 px-4 rounded-xl bg-gradient-to-r from-blue-600 to-indigo-600 hover:from-blue-500 hover:to-indigo-500 text-white font-bold text-xs shadow-md shadow-blue-600/20 active:scale-[0.99] transition-all flex items-center justify-center gap-1.5"
            >
              <Share2 className="w-3.5 h-3.5" />
              <span>{t("share_telegram")}</span>
            </button>
          </div>
        )}
      </div>

      {/* Settings & Support Card */}
      <div className="p-4 rounded-3xl bg-slate-900/50 border border-white/10 space-y-3">
        {/* Language selector */}
        <div className="flex items-center justify-between py-1">
          <div className="flex items-center gap-2 text-xs text-slate-300">
            <Globe className="w-4 h-4 text-indigo-400" />
            <span>Language / اللغة</span>
          </div>
          <div className="flex items-center gap-1 p-1 bg-slate-950 rounded-xl border border-white/10 text-xs">
            <button
              onClick={() => {
                haptic.selection();
                setLang("ar");
              }}
              className={clsx(
                "px-2.5 py-1 rounded-lg transition-colors font-medium",
                lang === "ar" ? "bg-primary text-primary-foreground" : "text-slate-400 hover:text-white"
              )}
            >
              عربي
            </button>
            <button
              onClick={() => {
                haptic.selection();
                setLang("en");
              }}
              className={clsx(
                "px-2.5 py-1 rounded-lg transition-colors font-medium",
                lang === "en" ? "bg-primary text-primary-foreground" : "text-slate-400 hover:text-white"
              )}
            >
              English
            </button>
          </div>
        </div>

        {/* Support Link */}
        <div className="pt-2 border-t border-white/5 flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs text-slate-300">
            <Headphones className="w-4 h-4 text-primary" />
            <span>{t("need_help")}</span>
          </div>
          <button
            onClick={() => {
              haptic.impact("light");
              const supportUrl = config?.support_url || `https://t.me/${config?.support_username || "SubZone_Support"}`;
              openTelegramLink(supportUrl);
            }}
            className="px-3 py-1.5 rounded-xl bg-primary/20 border border-primary/30 text-primary text-xs font-semibold hover:bg-primary/30 transition-colors"
          >
            {t("support_btn")}
          </button>
        </div>
      </div>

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
        supportUrl={config?.support_url || "https://t.me/SubZone_Support"}
      />
    </div>
  );
}
