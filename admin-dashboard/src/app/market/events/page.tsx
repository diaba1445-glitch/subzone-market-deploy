"use client";

import React, { useState } from "react";
import Link from "next/link";
import { Gift, Trophy, Sparkles, HelpCircle, ChevronRight, ChevronLeft, Ticket } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTelegram } from "@/context/TelegramContext";
import {
  getMarketGiveaways,
  getCustomerTicketBalance,
  getLuckyBoxes,
  getMarketActiveCampaign,
} from "@/lib/api/market";
import { RewardsGuideModal } from "@/components/market/RewardsGuideModal";
import { formatCount } from "@/lib/plural";
import { getIntlLocale } from "@/lib/intl";

export default function MarketEventsPage() {
  const { isRTL, haptic, isReady, lang, t } = useTelegram();
  const [isGuideOpen, setIsGuideOpen] = useState(false);
  const guideTopic: "giveaways" | "luck" = "giveaways";

  const { data: giveaways = [], isLoading: giveawaysLoading } = useQuery({
    queryKey: ["market", "giveaways"],
    queryFn: getMarketGiveaways,
    enabled: isReady,
  });

  const { data: ticketBalance, isLoading: ticketsLoading } = useQuery({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
    enabled: isReady,
  });

  const { data: boxesInfo } = useQuery({
    queryKey: ["market", "referrals", "boxes"],
    queryFn: getLuckyBoxes,
    enabled: isReady,
  });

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
    boxesInfo?.available_giveaway_tickets ?? activeGiveaways[0]?.available_chances ?? 0;

  const ArrowIcon = isRTL ? ChevronLeft : ChevronRight;
  const locale = getIntlLocale(lang);
  const ticketForms = isRTL
    ? { zero: "تذكرة", one: "تذكرة", two: "تذكرتان", few: "تذاكر", many: "تذكرة", other: "تذكرة" }
    : { one: "ticket", other: "tickets" };

  return (
    <div className="space-y-4 pb-12">
      <div className="flex items-center justify-between gap-3 pb-2 pt-1">
        <div className="min-w-0">
          <h1 className="flex items-center gap-2 text-xl font-bold tracking-tight text-white sm:text-2xl">
            <Sparkles className="h-5 w-5 text-amber-400" aria-hidden="true" />
            <span>{isRTL ? "مركز الفعاليات" : "Events Hub"}</span>
          </h1>
          <p className="mt-0.5 text-xs leading-relaxed text-slate-400">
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
          className="flex min-h-11 shrink-0 items-center gap-1.5 rounded-xl border border-slate-800 bg-slate-900 px-3 text-xs font-semibold text-slate-300 transition-colors hover:text-white"
          title={isRTL ? "كيف تعمل الفعاليات؟" : "How it works"}
          aria-label={isRTL ? "كيف تعمل الفعاليات؟" : "How it works"}
        >
          <HelpCircle className="h-4 w-4 text-amber-400" aria-hidden="true" />
          <span className="hidden sm:inline">{isRTL ? "دليل الفعاليات" : "Guide"}</span>
        </button>
      </div>

      {/* Giveaways */}
      <section className="space-y-4 rounded-2xl border border-amber-500/25 bg-amber-500/[0.04] p-5 sm:p-6">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-amber-500/25 bg-amber-500/10 text-amber-300">
              <Gift className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="text-2xs font-bold uppercase tracking-wide text-amber-400">
                  {isRTL ? "سحوبات مجانية" : "Free draws"}
                </span>
                <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden="true" />
              </div>
              <h2 className="text-lg font-bold leading-tight text-white sm:text-xl">
                {isRTL ? "السحوبات المجانية" : "Giveaways"}
              </h2>
            </div>
          </div>

          <div className="flex shrink-0 flex-col items-end gap-1">
            <span
              aria-live="polite"
              className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-2xs font-bold text-amber-300"
            >
              {giveawaysLoading
                ? "…"
                : activeCount > 0
                  ? formatCount(locale, activeCount, isRTL
                      ? { zero: "فعالية نشطة", one: "فعالية نشطة", two: "فعاليتان نشطتان", few: "فعاليات نشطة", many: "فعالية نشطة", other: "فعالية نشطة" }
                      : { one: "active draw", other: "active draws" })
                  : isRTL
                    ? "ترقبوا قريباً"
                    : "Coming soon"}
            </span>
            {giveawayTickets > 0 && (
              <span className="flex items-center gap-1 text-2xs font-medium text-amber-200/80">
                <Ticket className="h-3 w-3 text-amber-400" aria-hidden="true" />
                <span>{formatCount(locale, giveawayTickets, ticketForms)}</span>
              </span>
            )}
          </div>
        </div>

        <p className="text-xs leading-relaxed text-slate-300 sm:text-sm">
          {isRTL
            ? "شارك في السحوبات المجانية، اختر رقمك المحظوظ، واربح اشتراكات وجوائز حصرية!"
            : "Enter free draws, pick your lucky number, and win subscriptions & exclusive prizes!"}
        </p>

        <Link
          href="/market/giveaways"
          onClick={() => haptic.selection()}
          className="flex min-h-12 w-full items-center justify-between rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground transition-colors hover:bg-primary-hover sm:text-sm"
        >
          <span className="flex items-center gap-2">
            <Gift className="h-4 w-4" aria-hidden="true" />
            <span>{isRTL ? "دخول السحوبات" : "Enter giveaways"}</span>
          </span>
          <ArrowIcon className="h-4 w-4" aria-hidden="true" />
        </Link>
      </section>

      {/* Campaign raffles */}
      <section className="space-y-4 rounded-2xl border border-slate-800 bg-surface-raised p-5 sm:p-6">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
              <Sparkles className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="text-2xs font-bold uppercase tracking-wide text-primary">
                  {isRTL ? "سحوبات كبرى وجوائز" : "Grand raffles"}
                </span>
                {activeCampaign && (
                  <span className="h-1.5 w-1.5 rounded-full bg-primary" aria-hidden="true" />
                )}
              </div>
              <h2 className="text-lg font-bold leading-tight text-white sm:text-xl">
                {isRTL ? "حملات السحوبات" : "Campaign raffles"}
              </h2>
            </div>
          </div>

          <div className="flex shrink-0 flex-col items-end gap-1">
            <span
              aria-live="polite"
              className="rounded-full border border-primary/25 bg-primary/10 px-2.5 py-1 text-2xs font-bold text-primary"
            >
              {campaignLoading
                ? "…"
                : activeCampaign
                  ? isRTL
                    ? "حملة نشطة"
                    : "Active"
                  : isRTL
                    ? "ترقبوا قريباً"
                    : "Upcoming"}
            </span>
            {campaignTickets > 0 && (
              <span className="flex items-center gap-1 text-2xs font-medium text-slate-400">
                <Ticket className="h-3 w-3 text-primary" aria-hidden="true" />
                <span>{formatCount(locale, campaignTickets, ticketForms)}</span>
              </span>
            )}
          </div>
        </div>

        <p className="text-xs leading-relaxed text-slate-300 sm:text-sm">
          {activeCampaign?.title
            ? isRTL
              ? `شارك في حملة "${activeCampaign.title}" واجمع تذاكرك لربح جوائز كبرى واشتراكات حصرية!`
              : `Enter the "${activeCampaign.title}" grand raffle. Earn tickets to win top prizes!`
            : isRTL
              ? "اجمع التذاكر عبر مشترياتك ودعواتك، وتنافس للفوز بجوائز قيمة واشتراكات مميزة!"
              : "Earn tickets through purchases & referrals. Compete for exclusive prizes and premium subscriptions!"}
        </p>

        <Link
          href="/market/campaigns"
          onClick={() => haptic.selection()}
          className="flex min-h-12 w-full items-center justify-between rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground transition-colors hover:bg-primary-hover sm:text-sm"
        >
          <span className="flex items-center gap-2">
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            <span>{isRTL ? "دخول الحملات" : "Enter campaigns"}</span>
          </span>
          <ArrowIcon className="h-4 w-4" aria-hidden="true" />
        </Link>
      </section>

      {/* Luck arena */}
      <section className="space-y-4 rounded-2xl border border-slate-800 bg-surface-raised p-5 sm:p-6">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-amber-500/25 bg-amber-500/10 text-amber-300">
              <Trophy className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <div className="flex items-center gap-1.5">
                <span className="text-2xs font-bold uppercase tracking-wide text-amber-400">
                  {isRTL ? "جوائز كاش فورية" : "Instant cash"}
                </span>
                <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden="true" />
              </div>
              <h2 className="text-lg font-bold leading-tight text-white sm:text-xl">
                {isRTL ? "ساحة الحظ" : "Luck arena"}
              </h2>
            </div>
          </div>

          <div className="flex shrink-0 flex-col items-end gap-1">
            <span
              aria-live="polite"
              className="flex items-center gap-1 rounded-full border border-amber-500/25 bg-amber-500/10 px-2.5 py-1 text-2xs font-bold text-amber-300"
            >
              <Ticket className="h-3 w-3" aria-hidden="true" />
              <span>{ticketsLoading ? "…" : formatCount(locale, luckTickets, ticketForms)}</span>
            </span>
            <span className="text-2xs font-medium text-slate-500">
              {isRTL ? "رصيد قابل للعب" : "Spendable"}
            </span>
          </div>
        </div>

        <p className="text-xs leading-relaxed text-slate-300 sm:text-sm">
          {isRTL
            ? "استخدم تذاكرك لربح جوائز كاش فورية تُضاف مباشرة إلى محفظتك الرقمية!"
            : "Use your tickets to win instant cash prizes deposited directly into your digital wallet!"}
        </p>

        <Link
          href="/market/luck"
          onClick={() => haptic.selection()}
          className="flex min-h-12 w-full items-center justify-between rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground transition-colors hover:bg-primary-hover sm:text-sm"
        >
          <span className="flex items-center gap-2">
            <Trophy className="h-4 w-4" aria-hidden="true" />
            <span>{isRTL ? "دخول ساحة الحظ" : "Enter luck arena"}</span>
          </span>
          <ArrowIcon className="h-4 w-4" aria-hidden="true" />
        </Link>
      </section>

      <RewardsGuideModal
        isOpen={isGuideOpen}
        onClose={() => setIsGuideOpen(false)}
        defaultTopic={guideTopic}
      />
    </div>
  );
}
