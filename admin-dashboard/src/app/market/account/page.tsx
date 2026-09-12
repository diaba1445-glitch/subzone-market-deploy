"use client";

import React, { useState, useEffect } from "react";
import { getCustomerAccount, getMarketConfig } from "@/lib/api/market";
import { MarketAccountInfo, MarketConfig } from "@/types/market";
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
} from "lucide-react";
import clsx from "clsx";

export default function MarketAccountPage() {
  const { t, user, lang, setLang, isRTL, haptic, openTelegramLink } = useTelegram();

  const [account, setAccount] = useState<MarketAccountInfo | null>(null);
  const [config, setConfig] = useState<MarketConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    Promise.all([getCustomerAccount(), getMarketConfig()])
      .then(([acc, cfg]) => {
        setAccount(acc);
        setConfig(cfg);
      })
      .catch((err) => console.error("Failed to load account info:", err))
      .finally(() => setLoading(false));
  }, []);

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

  if (loading) {
    return (
      <div className="py-24 flex flex-col items-center justify-center text-center space-y-3">
        <Loader2 className="w-8 h-8 text-indigo-400 animate-spin" />
        <p className="text-xs text-slate-400">Loading profile...</p>
      </div>
    );
  }

  const displayName =
    account?.first_name || user?.first_name || user?.username || "SubZone Customer";

  return (
    <div className="space-y-4">
      {/* Profile Header */}
      <div className="p-4 rounded-2xl bg-gradient-to-br from-[#121829] via-[#0d1322] to-[#080d18] border border-slate-800/80 shadow-xl">
        <div className="flex items-center gap-3">
          <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-indigo-600 via-purple-600 to-pink-500 flex items-center justify-center text-white font-extrabold text-lg shadow-lg shadow-indigo-500/30">
            {displayName.slice(0, 1).toUpperCase()}
          </div>
          <div className="space-y-0.5">
            <div className="flex items-center gap-1.5">
              <h1 className="font-extrabold text-base text-white">{displayName}</h1>
              {user?.is_premium && (
                <span className="text-[10px] bg-purple-500/20 text-purple-300 px-1.5 py-0.2 rounded border border-purple-500/30 font-semibold">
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
        <div className="grid grid-cols-2 gap-2 mt-4 pt-4 border-t border-slate-800/80">
          <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80 text-center">
            <span className="text-[11px] text-slate-400 block mb-0.5">{t("total_orders")}</span>
            <span className="font-extrabold text-base text-white">
              {account?.orders_count ?? 0}
            </span>
          </div>
          <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80 text-center">
            <span className="text-[11px] text-emerald-400 block mb-0.5">
              {isRTL ? "الطلبات المكتملة" : "Completed"}
            </span>
            <span className="font-extrabold text-base text-emerald-400">
              {account?.completed_orders_count ?? 0}
            </span>
          </div>
        </div>
      </div>

      {/* Referral Hub Card */}
      <div className="p-4 rounded-2xl bg-gradient-to-br from-[#0c1424] via-[#09101f] to-[#070b16] border border-indigo-500/30 shadow-xl space-y-3.5">
        <div className="flex items-center gap-2 text-indigo-400 font-bold text-sm">
          <Gift className="w-4 h-4" />
          <span>{t("referral_title")}</span>
        </div>

        <p className="text-xs text-slate-300 leading-relaxed">
          {t("referral_desc")}
        </p>

        {/* Referral Stats */}
        <div className="grid grid-cols-2 gap-2">
          <div className="p-2.5 rounded-xl bg-slate-900/80 border border-slate-800 text-center">
            <span className="text-[10px] text-slate-400 block">{t("friends_joined")}</span>
            <span className="font-extrabold text-indigo-300 text-sm">
              {account?.referrals_count ?? 0}
            </span>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-900/80 border border-slate-800 text-center">
            <span className="text-[10px] text-slate-400 block">{t("friends_purchased")}</span>
            <span className="font-extrabold text-emerald-400 text-sm">
              {account?.referral_reward_balance ?? 0}
            </span>
          </div>
        </div>

        {/* Link Box */}
        {referralLink && (
          <div className="space-y-2 pt-1">
            <span className="text-[11px] font-medium text-slate-400 block">
              {t("your_link")}:
            </span>
            <div className="flex items-center gap-2 p-2.5 bg-slate-950/90 rounded-xl border border-slate-800 font-mono text-xs text-slate-300 select-all overflow-hidden">
              <span className="truncate flex-1">{referralLink}</span>
              <button
                onClick={handleCopyLink}
                className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-sans font-semibold flex items-center gap-1 shrink-0 transition-colors"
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
      <div className="p-4 rounded-2xl bg-slate-900/50 border border-slate-800 space-y-3">
        {/* Language selector */}
        <div className="flex items-center justify-between py-1">
          <div className="flex items-center gap-2 text-xs text-slate-300">
            <Globe className="w-4 h-4 text-indigo-400" />
            <span>Language / اللغة</span>
          </div>
          <div className="flex items-center gap-1 p-1 bg-slate-950 rounded-xl border border-slate-800 text-xs">
            <button
              onClick={() => {
                haptic.selection();
                setLang("ar");
              }}
              className={clsx(
                "px-2.5 py-1 rounded-lg transition-colors font-medium",
                lang === "ar" ? "bg-indigo-600 text-white" : "text-slate-400 hover:text-white"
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
                lang === "en" ? "bg-indigo-600 text-white" : "text-slate-400 hover:text-white"
              )}
            >
              English
            </button>
          </div>
        </div>

        {/* Support Link */}
        <div className="pt-2 border-t border-slate-800/80 flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs text-slate-300">
            <Headphones className="w-4 h-4 text-indigo-400" />
            <span>{t("need_help")}</span>
          </div>
          <button
            onClick={() => {
              haptic.impact("light");
              const supportUser = config?.support_username || "subzone_support";
              openTelegramLink(`https://t.me/${supportUser}`);
            }}
            className="px-3 py-1.5 rounded-xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-300 text-xs font-semibold hover:bg-indigo-600/30 transition-colors"
          >
            {t("support_btn")}
          </button>
        </div>
      </div>
    </div>
  );
}
