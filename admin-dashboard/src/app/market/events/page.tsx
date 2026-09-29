"use client";

import React, { useState } from "react";
import Link from "next/link";
import {
  Gift,
  Trophy,
  Sparkles,
  HelpCircle,
  ChevronRight,
  ChevronLeft,
  Ticket,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTelegram } from "@/context/TelegramContext";
import {
  getMarketGiveaways,
  getCustomerTicketBalance,
  getLuckyBoxes,
  getMarketActiveCampaign,
} from "@/lib/api/market";
import { RewardsGuideModal } from "@/components/market/RewardsGuideModal";

export default function MarketEventsPage() {
  const { isRTL, haptic, isReady } = useTelegram();
  const [isGuideOpen, setIsGuideOpen] = useState(false);
  const guideTopic: "giveaways" | "luck" = "giveaways";

  // Fetch Giveaways list
  const { data: giveaways = [], isLoading: giveawaysLoading } = useQuery({
    queryKey: ["market", "giveaways"],
    queryFn: getMarketGiveaways,
    enabled: isReady,
  });

  // Fetch spendable tickets in Luck Arena
  const { data: ticketBalance, isLoading: ticketsLoading } = useQuery({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
    enabled: isReady,
  });

  // Fetch referral giveaway boxes/tickets info
  const { data: boxesInfo } = useQuery({
    queryKey: ["market", "referrals", "boxes"],
    queryFn: getLuckyBoxes,
    enabled: isReady,
  });

  // Fetch active campaign data
  const { data: activeCampaignData, isLoading: campaignLoading } = useQuery({
    queryKey: ["market", "campaigns", "active"],
    queryFn: getMarketActiveCampaign,
    enabled: isReady,
  });

  const activeCampaign = activeCampaignData?.campaign;
  const campaignTickets = activeCampaign?.user_tickets ?? 0;

  const activeGiveaways = giveaways.filter((g) => g.status === "ACTIVE");
  const activeCount = activeGiveaways.length;
  const luckTickets = ticketBalance?.available_tickets ?? 0;
  const giveawayTickets =
    boxesInfo?.available_giveaway_tickets ??
    (activeGiveaways[0]?.available_chances ?? 0);

  const ArrowIcon = isRTL ? ChevronLeft : ChevronRight;

  return (
    <div className="space-y-4 pb-12" dir={isRTL ? "rtl" : "ltr"}>
      {/* Header Banner */}
      <div className="flex items-center justify-between pt-1 pb-2">
        <div>
          <h1 className="text-xl sm:text-2xl font-black text-white tracking-tight flex items-center gap-2">
            <Sparkles className="w-5 h-5 text-amber-400" />
            <span>{isRTL ? "مركز الفعاليات" : "Events Hub"}</span>
          </h1>
          <p className="text-xs text-slate-400 mt-0.5">
            {isRTL
              ? "اختر الفعالية وشارك لربح اشتراكات وجوائز نقدية فورية"
              : "Choose an event and enter to win subscriptions and instant cash prizes"}
          </p>
        </div>

        <button
          type="button"
          onClick={() => {
            haptic.impact("light");
            setIsGuideOpen(true);
          }}
          className="p-2.5 rounded-2xl bg-slate-900/80 border border-white/10 text-slate-400 hover:text-amber-300 hover:bg-white/5 transition flex items-center gap-1.5 text-xs font-semibold shrink-0"
          title={isRTL ? "كيف تعمل الفعاليات؟" : "How it works"}
          aria-label={isRTL ? "كيف تعمل الفعاليات؟" : "How it works"}
        >
          <HelpCircle className="w-4 h-4 text-amber-400" />
          <span className="hidden sm:inline">{isRTL ? "دليل الفعاليات" : "Guide"}</span>
        </button>
      </div>

      {/* Card 1: Giveaways (Amber / Gold) */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-amber-950/40 via-slate-900/90 to-amber-900/20 border border-amber-500/30 p-5 sm:p-6 shadow-xl group transition-all duration-300 hover:border-amber-500/50">
        <div className="pointer-events-none absolute -top-12 -right-12 w-40 h-40 bg-amber-500/15 rounded-full blur-3xl" />
        <div className="pointer-events-none absolute -bottom-10 -left-10 w-36 h-36 bg-orange-600/10 rounded-full blur-3xl" />

        {/* Top Badges */}
        <div className="flex items-center justify-between gap-2 mb-4 relative z-10">
          <div className="flex items-center gap-2">
            <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-amber-500/20 to-orange-500/20 text-amber-400 border border-amber-500/30 flex items-center justify-center shadow-inner">
              <Gift className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="text-[11px] font-bold text-amber-400 tracking-wide uppercase">
                  {isRTL ? "سحوبات مجانية" : "Free Draws"}
                </span>
                <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
              </div>
              <h2 className="text-lg sm:text-xl font-black text-white leading-tight">
                {isRTL ? "السحوبات المجانية" : "Giveaways"}
              </h2>
            </div>
          </div>

          <div className="flex flex-col items-end gap-1">
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-black bg-amber-500/20 text-amber-300 border border-amber-500/40">
              {giveawaysLoading
                ? "..."
                : activeCount > 0
                ? isRTL
                  ? `${activeCount} فعالية نشطة`
                  : `${activeCount} Active`
                : isRTL
                ? "ترقبوا قريباً"
                : "Coming Soon"}
            </span>
            {giveawayTickets > 0 && (
              <span className="text-[10px] font-bold text-amber-200/80 flex items-center gap-1">
                <Ticket className="w-3 h-3 text-amber-400" />
                <span>
                  {isRTL
                    ? `${giveawayTickets} تذكرة متاحة`
                    : `${giveawayTickets} ticket${giveawayTickets > 1 ? "s" : ""}`}
                </span>
              </span>
            )}
          </div>
        </div>

        {/* Description */}
        <p className="text-xs sm:text-sm text-slate-300 mb-5 relative z-10 leading-relaxed">
          {isRTL
            ? "شارك في السحوبات المجانية، اختر رقمك المحظوظ، واربح اشتراكات وجوائز حصرية!"
            : "Enter free draws, pick your lucky number, and win subscriptions & exclusive prizes!"}
        </p>

        {/* CTA Button */}
        <Link
          href="/market/giveaways"
          onClick={() => haptic.selection()}
          className="relative z-10 w-full py-3.5 px-4 rounded-2xl bg-gradient-to-r from-amber-500 via-amber-400 to-amber-500 hover:from-amber-400 hover:to-amber-300 text-slate-950 font-black text-xs sm:text-sm shadow-lg shadow-amber-500/25 flex items-center justify-between transition-all duration-200 active:scale-[0.99]"
        >
          <span className="flex items-center gap-2">
            <Gift className="w-4 h-4" />
            <span>{isRTL ? "دخول السحوبات" : "Enter Giveaways"}</span>
          </span>
          <ArrowIcon className="w-4 h-4" />
        </Link>
      </div>

      {/* Card 2: Campaigns (Emerald / Teal) */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-emerald-950/40 via-slate-900/90 to-teal-900/20 border border-emerald-500/30 p-5 sm:p-6 shadow-xl group transition-all duration-300 hover:border-emerald-500/50">
        <div className="pointer-events-none absolute -top-12 -right-12 w-40 h-40 bg-emerald-500/15 rounded-full blur-3xl" />
        <div className="pointer-events-none absolute -bottom-10 -left-10 w-36 h-36 bg-teal-600/10 rounded-full blur-3xl" />

        {/* Top Badges */}
        <div className="flex items-center justify-between gap-2 mb-4 relative z-10">
          <div className="flex items-center gap-2">
            <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-emerald-500/20 to-teal-500/20 text-emerald-400 border border-emerald-500/30 flex items-center justify-center shadow-inner">
              <Sparkles className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="text-[11px] font-bold text-emerald-400 tracking-wide uppercase">
                  {isRTL ? "سحوبات كبرى وجوائز" : "Grand Raffles"}
                </span>
                {activeCampaign && (
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                )}
              </div>
              <h2 className="text-lg sm:text-xl font-black text-white leading-tight">
                {isRTL ? "حملات السحوبات" : "Campaign Raffles"}
              </h2>
            </div>
          </div>

          <div className="flex flex-col items-end gap-1">
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-black bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">
              {campaignLoading
                ? "..."
                : activeCampaign
                ? isRTL
                  ? "حملة نشطة"
                  : "Active"
                : isRTL
                ? "ترقبوا قريباً"
                : "Upcoming"}
            </span>
            {campaignTickets > 0 && (
              <span className="text-[10px] font-bold text-emerald-200/80 flex items-center gap-1">
                <Ticket className="w-3 h-3 text-emerald-400" />
                <span>
                  {isRTL
                    ? `${campaignTickets} تذكرة متاحة`
                    : `${campaignTickets} ticket${campaignTickets > 1 ? "s" : ""}`}
                </span>
              </span>
            )}
          </div>
        </div>

        {/* Description */}
        <p className="text-xs sm:text-sm text-slate-300 mb-5 relative z-10 leading-relaxed">
          {activeCampaign?.title
            ? isRTL
              ? `شارك في حملة "${activeCampaign.title}" واجمع تذاكرك لربح جوائز كبرى واشتراكات حصرية!`
              : `Enter the "${activeCampaign.title}" grand raffle. Earn tickets to win top prizes!`
            : isRTL
            ? "اجمع التذاكر عبر مشترياتك ودعواتك، وتنافس للفوز بجوائز قيمة واشتراكات مميزة!"
            : "Earn tickets through purchases & referrals. Compete for exclusive prizes and premium subscriptions!"}
        </p>

        {/* CTA Button */}
        <Link
          href="/market/campaigns"
          onClick={() => haptic.selection()}
          className="relative z-10 w-full py-3.5 px-4 rounded-2xl bg-gradient-to-r from-emerald-500 via-teal-500 to-emerald-500 hover:from-emerald-400 hover:to-teal-400 text-slate-950 font-black text-xs sm:text-sm shadow-lg shadow-emerald-500/25 flex items-center justify-between transition-all duration-200 active:scale-[0.99]"
        >
          <span className="flex items-center gap-2">
            <Sparkles className="w-4 h-4" />
            <span>{isRTL ? "دخول الحملات" : "Enter Campaigns"}</span>
          </span>
          <ArrowIcon className="w-4 h-4" />
        </Link>
      </div>

      {/* Card 3: Luck Arena (Purple / Indigo) */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-purple-950/40 via-slate-900/90 to-indigo-900/20 border border-purple-500/30 p-5 sm:p-6 shadow-xl group transition-all duration-300 hover:border-purple-500/50">
        <div className="pointer-events-none absolute -top-12 -right-12 w-40 h-40 bg-purple-500/15 rounded-full blur-3xl" />
        <div className="pointer-events-none absolute -bottom-10 -left-10 w-36 h-36 bg-indigo-600/10 rounded-full blur-3xl" />

        {/* Top Badges */}
        <div className="flex items-center justify-between gap-2 mb-4 relative z-10">
          <div className="flex items-center gap-2">
            <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-purple-500/20 to-indigo-500/20 text-purple-400 border border-purple-500/30 flex items-center justify-center shadow-inner">
              <Trophy className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="text-[11px] font-bold text-purple-400 tracking-wide uppercase">
                  {isRTL ? "جوائز كاش فورية" : "Instant Cash"}
                </span>
                <span className="w-1.5 h-1.5 rounded-full bg-purple-400 animate-pulse" />
              </div>
              <h2 className="text-lg sm:text-xl font-black text-white leading-tight">
                {isRTL ? "ساحة الحظ" : "Luck Arena"}
              </h2>
            </div>
          </div>

          <div className="flex flex-col items-end gap-1">
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-black bg-purple-500/20 text-purple-300 border border-purple-500/40 flex items-center gap-1">
              <Ticket className="w-3 h-3 text-purple-300" />
              <span>
                {ticketsLoading
                  ? "..."
                  : isRTL
                  ? `${luckTickets} تذكرة`
                  : `${luckTickets} Ticket${luckTickets !== 1 ? "s" : ""}`}
              </span>
            </span>
            <span className="text-[10px] font-bold text-purple-300/80">
              {isRTL ? "رصيد قابل للعب" : "Spendable"}
            </span>
          </div>
        </div>

        {/* Description */}
        <p className="text-xs sm:text-sm text-slate-300 mb-5 relative z-10 leading-relaxed">
          {isRTL
            ? "استخدم تذاكرك لربح جوائز كاش فورية تُضاف مباشرة إلى محفظتك الرقمية!"
            : "Use your tickets to win instant cash prizes deposited directly into your digital wallet!"}
        </p>

        {/* CTA Button */}
        <Link
          href="/market/luck"
          onClick={() => haptic.selection()}
          className="relative z-10 w-full py-3.5 px-4 rounded-2xl bg-gradient-to-r from-purple-600 via-indigo-600 to-purple-600 hover:from-purple-500 hover:to-indigo-500 text-white font-black text-xs sm:text-sm shadow-lg shadow-purple-600/25 flex items-center justify-between transition-all duration-200 active:scale-[0.99]"
        >
          <span className="flex items-center gap-2">
            <Trophy className="w-4 h-4" />
            <span>{isRTL ? "دخول ساحة الحظ" : "Enter Luck Arena"}</span>
          </span>
          <ArrowIcon className="w-4 h-4" />
        </Link>
      </div>

      {/* Rewards & Games Guide Modal */}
      <RewardsGuideModal
        isOpen={isGuideOpen}
        onClose={() => setIsGuideOpen(false)}
        defaultTopic={guideTopic}
      />
    </div>
  );
}
