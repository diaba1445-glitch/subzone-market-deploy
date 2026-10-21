"use client";

import React, { useState, useMemo } from "react";
import Image from "next/image";
import {
  Sparkles,
  Trophy,
  Ticket,
  Calendar,
  Gift,
  Clock,
  ChevronRight,
  ChevronLeft,
} from "lucide-react";
import { useQuery, useInfiniteQuery } from "@tanstack/react-query";
import { useTelegram } from "@/context/TelegramContext";
import {
  getMarketActiveCampaign,
  getMarketCampaignHistory,
} from "@/lib/api/market";
import {
  CustomerActiveCampaignResponse,
  CustomerCampaignHistoryResponse,
} from "@/types/market";
import { EventsSubNav } from "@/components/market/EventsSubNav";
import { CampaignDetailModal } from "@/components/market/CampaignDetailModal";
import clsx from "clsx";
import { formatCount } from "@/lib/plural";
import { getIntlLocale } from "@/lib/intl";

export default function MarketCampaignsPage() {
  const { isRTL, haptic, isReady, lang } = useTelegram();
  const locale = getIntlLocale(lang);
  const ticketForms = isRTL
    ? { zero: "تذكرة", one: "تذكرة", two: "تذكرتان", few: "تذاكر", many: "تذكرة", other: "تذكرة" }
    : { one: "ticket", other: "tickets" };
  const [selectedCampaignId, setSelectedCampaignId] = useState<number | null>(null);
  const [isDetailOpen, setIsDetailOpen] = useState(false);

  // 1. Fetch Active Campaign
  const {
    data: activeData,
    isLoading: activeLoading,
  } = useQuery<CustomerActiveCampaignResponse>({
    queryKey: ["market", "campaigns", "active"],
    queryFn: getMarketActiveCampaign,
    enabled: isReady,
  });

  // 2. Fetch Historical Campaigns via useInfiniteQuery
  const {
    data: historyInfiniteData,
    isLoading: historyLoading,
    isFetchingNextPage,
    hasNextPage,
    fetchNextPage,
  } = useInfiniteQuery<CustomerCampaignHistoryResponse>({
    queryKey: ["market", "campaigns", "history"],
    queryFn: ({ pageParam }) => getMarketCampaignHistory(pageParam as number, 10),
    initialPageParam: 1,
    getNextPageParam: (lastPage) => (lastPage.has_more ? lastPage.page + 1 : undefined),
    enabled: isReady,
  });

  const historyItems = useMemo(
    () => historyInfiniteData?.pages.flatMap((p) => p.items) ?? [],
    [historyInfiniteData]
  );
  const totalCount = historyInfiniteData?.pages[0]?.total;

  const activeCampaign = activeData?.campaign;
  const userActiveTickets = activeCampaign?.user_tickets ?? 0;
  const ArrowIcon = isRTL ? ChevronLeft : ChevronRight;

  const handleOpenDetail = (id: number) => {
    haptic.selection();
    setSelectedCampaignId(id);
    setIsDetailOpen(true);
  };

  const formatCountdown = (totalSeconds: number) => {
    if (totalSeconds <= 0) return isRTL ? "انتهى الوقت" : "Ended";
    const days = Math.floor(totalSeconds / 86400);
    const hours = Math.floor((totalSeconds % 86400) / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);

    if (days > 0) {
      return isRTL ? `${days} يوم و ${hours} ساعة` : `${days}d ${hours}h remaining`;
    }
    return isRTL ? `${hours} ساعة و ${minutes} دقيقة` : `${hours}h ${minutes}m remaining`;
  };

  const formatDate = (dateStr?: string) => {
    if (!dateStr) return "";
    try {
      const d = new Date(dateStr);
      return d.toLocaleDateString(isRTL ? "ar-EG" : "en-US", {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
    } catch {
      return dateStr;
    }
  };

  return (
    <div className="space-y-4 pb-14" dir={isRTL ? "rtl" : "ltr"}>
      {/* 3-Segment Sub Navigation */}
      <EventsSubNav />

      {/* --------------------------------------------------------------------- */}
      {/* SECTION 1: Active Campaign (Prominently at the top)                   */}
      {/* --------------------------------------------------------------------- */}
      <div className="space-y-2">
        <div className="flex items-center justify-between px-1">
          <div className="flex items-center gap-2">
            <Sparkles className="w-4 h-4 text-emerald-400" />
            <h2 className="text-xs font-black text-slate-300 uppercase tracking-wider">
              {isRTL ? "الحملة النشطة الحالية" : "Active Campaign"}
            </h2>
          </div>
          {activeCampaign && (
            <span className="flex items-center gap-1.5 text-2xs font-bold text-emerald-400 bg-emerald-500/10 px-2 py-0.5 rounded-full border border-emerald-500/25">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
              <span>{isRTL ? "جارية الآن" : "Live"}</span>
            </span>
          )}
        </div>

        {activeLoading ? (
          /* Active Campaign Loading Skeleton */
          <div className="rounded-3xl bg-slate-900/80 border border-white/10 p-5 space-y-4 animate-pulse">
            <div className="h-6 w-3/4 bg-slate-800 rounded-xl" />
            <div className="h-4 w-1/2 bg-slate-800 rounded-xl" />
            <div className="h-14 bg-slate-800 rounded-2xl" />
          </div>
        ) : activeCampaign ? (
          /* Active Campaign Hero Card */
          <div className="relative space-y-4 overflow-hidden rounded-2xl border border-emerald-500/25 bg-emerald-500/[0.04] p-5 sm:p-6">
            {/* Banner image if present */}
            {activeCampaign.banner_image_url && (
              <div className="relative w-full h-36 rounded-2xl overflow-hidden border border-white/10 bg-slate-950">
                <Image
                  src={activeCampaign.banner_image_url}
                  alt={activeCampaign.title}
                  fill
                  className="object-cover"
                  unoptimized
                />
              </div>
            )}

            {/* Campaign Header & Countdown */}
            <div className="flex items-start justify-between gap-3 relative z-10">
              <div className="space-y-1">
                <h3 className="text-lg sm:text-xl font-black text-white leading-tight">
                  {activeCampaign.title}
                </h3>
                {activeCampaign.description && (
                  <p className="text-xs text-slate-300 line-clamp-2 leading-relaxed">
                    {activeCampaign.description}
                  </p>
                )}
              </div>

              {activeCampaign.remaining_seconds > 0 && (
                <div className="bg-slate-950/80 px-2.5 py-1.5 shrink-0 rounded-2xl border border-white/10 text-end">
                  <span className="text-2xs text-slate-400 block font-medium">
                    {isRTL ? "متبقي" : "Ends in"}
                  </span>
                  <span className="text-2xs font-black text-emerald-300 flex items-center gap-1 justify-end">
                    <Clock className="w-3 h-3 text-emerald-400" />
                    <span>{formatCountdown(activeCampaign.remaining_seconds)}</span>
                  </span>
                </div>
              )}
            </div>

            {/* User Ticket Stats Box */}
            <div className="p-3.5 rounded-2xl bg-slate-950/70 border border-emerald-500/25 relative z-10 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
                  <Ticket className="w-4 h-4 text-emerald-400" />
                  <span>{isRTL ? "تذاكرك في هذه الحملة" : "Your Campaign Tickets"}</span>
                </span>
                <span className="px-2.5 py-0.5 rounded-full text-xs font-black bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">
                  {formatCount(locale, userActiveTickets, ticketForms)}
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2 pt-1 border-t border-white/5 text-2xs">
                <div className="bg-slate-900/80 p-2 rounded-xl">
                  <span className="text-slate-400 block text-2xs">
                    {isRTL ? "نسبة الفوز الحالية" : "Current Pool Share"}
                  </span>
                  <span className="font-black text-emerald-300 text-xs">
                    {activeCampaign.ticket_share_percent}%
                  </span>
                </div>
                <div className="bg-slate-900/80 p-2 rounded-xl">
                  <span className="text-slate-400 block text-2xs">
                    {isRTL ? "إجمالي تذاكر المشاركين" : "Total Pool Tickets"}
                  </span>
                  <span className="font-black text-white text-xs">
                    {activeCampaign.total_campaign_tickets}
                  </span>
                </div>
              </div>
            </div>

            {/* Prizes Quick Carousel / Preview */}
            {activeCampaign.prizes && activeCampaign.prizes.length > 0 && (
              <div className="space-y-1.5 relative z-10">
                <span className="text-2xs font-bold text-slate-300 flex items-center gap-1">
                  <Trophy className="w-3.5 h-3.5 text-amber-400" />
                  <span>{isRTL ? "أبرز جوائز السحب" : "Raffle Prizes"}</span>
                </span>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {activeCampaign.prizes.slice(0, 2).map((p) => (
                    <div
                      key={p.rank}
                      className="p-2.5 rounded-xl bg-slate-900/80 border border-white/5 flex items-center justify-between text-xs"
                    >
                      <div className="flex items-center gap-2 truncate">
                        <span className="w-5 h-5 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-500/30 flex items-center justify-center text-2xs font-black shrink-0">
                          #{p.rank}
                        </span>
                        <span className="font-bold text-white truncate">{p.prize_title}</span>
                      </div>
                      <span className="text-2xs text-slate-400 shrink-0">
                        {formatCount(
                          locale,
                          p.winner_count,
                          isRTL
                            ? { zero: "فائز", one: "فائز", two: "فائزان", few: "فائزين", many: "فائزاً", other: "فائز" }
                            : { one: "winner", other: "winners" }
                        )}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* CTA Button */}
            <button
              type="button"
              onClick={() => handleOpenDetail(activeCampaign.id)}
              className="relative z-10 w-full py-3 px-4 rounded-2xl flex min-h-12 items-center justify-between rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground transition-colors hover:bg-primary-hover"
            >
              <span className="flex items-center gap-1.5">
                <Gift className="w-4 h-4" />
                <span>{isRTL ? "عرض كل التفاصيل والشروط" : "View Details & Rules"}</span>
              </span>
              <ArrowIcon className="w-4 h-4" />
            </button>
          </div>
        ) : (
          /* Empty Active Campaign State */
          <div className="rounded-3xl bg-slate-900/60 border border-white/10 p-6 text-center space-y-3">
            <div className="w-12 h-12 rounded-2xl bg-slate-800 text-slate-400 flex items-center justify-center mx-auto border border-white/5">
              <Calendar className="w-6 h-6" />
            </div>
            <div className="space-y-1">
              <h3 className="text-sm font-bold text-white">
                {isRTL ? "لا توجد حملة سحب نشطة حالياً" : "No Active Campaign"}
              </h3>
              <p className="text-xs text-slate-400 max-w-xs mx-auto">
                {isRTL
                  ? "ترقبوا إطلاق سحبنا الكبير القادم قريباً! تابع المتجر واجمع نقاطك لتكون أول المشاركين."
                  : "Check back soon for our next grand raffle! Stay tuned and keep earning rewards."}
              </p>
            </div>
          </div>
        )}
      </div>

      {/* --------------------------------------------------------------------- */}
      {/* SECTION 2: Campaign History (Inside Campaigns view, below active)      */}
      {/* --------------------------------------------------------------------- */}
      <div className="space-y-3 pt-2">
        <div className="flex items-center justify-between px-1">
          <div className="flex items-center gap-2">
            <Trophy className="w-4 h-4 text-amber-400" />
            <div>
              <h2 className="text-xs sm:text-sm font-black text-white tracking-tight">
                {isRTL ? "سجل الحملات السابقة" : "Campaign History"}
              </h2>
              <p className="text-2xs text-slate-400">
                {isRTL
                  ? "نتائج السحوبات ومشاركاتك السابقة"
                  : "Past raffle results and your tickets"}
              </p>
            </div>
          </div>

          {totalCount !== undefined && totalCount > 0 && (
            <span className="text-2xs font-bold text-slate-400 bg-slate-800/80 px-2 py-0.5 rounded-full border border-white/5">
              {isRTL
                ? formatCount(locale, totalCount, {
                    zero: "حملة سابقة",
                    one: "حملة سابقة",
                    two: "حملتان سابقتان",
                    few: "حملات سابقة",
                    many: "حملة سابقة",
                    other: "حملة سابقة",
                  })
                : formatCount(locale, totalCount, {
                    one: "past campaign",
                    other: "past campaigns",
                  })}
            </span>
          )}
        </div>

        {/* History Cards List */}
        {historyLoading ? (
          <div className="space-y-2.5">
            {[1, 2, 3].map((n) => (
              <div
                key={n}
                className="h-20 bg-slate-900/60 rounded-2xl border border-white/5 animate-pulse"
              />
            ))}
          </div>
        ) : historyItems.length > 0 ? (
          <div className="space-y-2.5">
            {historyItems.map((item) => {
              const isWon = item.result === "WON";
              const isNotWinner = item.result === "NOT_WINNER";
              const isUndrawn = item.result === "NOT_DRAWN_NO_RESULT";

              return (
                <button
                  type="button"
                  key={item.campaign_id}
                  onClick={() => handleOpenDetail(item.campaign_id)}
                  className={clsx(
                    "relative w-full space-y-2 overflow-hidden rounded-2xl border p-4 text-start transition-colors active:scale-[0.99]",
                    isWon
                      ? "border-amber-500/40 bg-amber-500/[0.04] hover:border-amber-500/60"
                      : "bg-slate-900/70 border-white/10 hover:border-white/20"
                  )}
                >
                  {/* Top Row: Title + Result Badge */}
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h4 className="font-bold text-white text-xs sm:text-sm truncate">
                        {item.title}
                      </h4>
                      <span className="text-2xs text-slate-400 block mt-0.5">
                        {isRTL ? "انتهت في" : "Ended"} {formatDate(item.ends_at)}
                      </span>
                    </div>

                    {/* Authoritative Result Badge */}
                    <div className="shrink-0">
                      {isWon && (
                        <span className="px-2.5 py-0.5 rounded-full text-2xs font-black bg-amber-500/20 text-amber-300 border border-amber-500/40 flex items-center gap-1 shadow-sm">
                          <Trophy className="w-3 h-3 text-amber-400" />
                          <span>{isRTL ? "لقد فزت! 🎉" : "You won! 🏆"}</span>
                        </span>
                      )}
                      {isNotWinner && (
                        <span className="px-2 py-0.5 rounded-full text-2xs font-bold bg-slate-800 text-slate-400 border border-white/5">
                          {isRTL ? "لم يحالفك الحظ" : "Not a winner"}
                        </span>
                      )}
                      {isUndrawn && (
                        <span className="px-2 py-0.5 rounded-full text-2xs font-bold bg-amber-500/10 text-amber-300 border border-amber-500/20 flex items-center gap-1">
                          <Clock className="w-3 h-3 text-amber-400" />
                          <span>{isRTL ? "بانتظار السحب" : "Pending Draw"}</span>
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Middle Row: User Tickets + Won Prize / Top Prize Preview */}
                  <div className="flex items-center justify-between text-xs pt-1 border-t border-white/5">
                    <div className="flex items-center gap-1.5 text-slate-300">
                      <Ticket className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                      <span className="font-bold">
                        {formatCount(locale, item.user_tickets, ticketForms)}
                      </span>
                    </div>

                    {isWon && item.won_prize ? (
                      <span className="text-2xs font-black text-amber-300 truncate max-w-[180px]">
                        {item.won_prize.prize_title}
                      </span>
                    ) : item.prizes && item.prizes.length > 0 ? (
                      <span className="text-2xs text-slate-400 truncate max-w-[180px]">
                        {item.prizes[0].prize_title}
                      </span>
                    ) : null}

                    <ArrowIcon className="w-3.5 h-3.5 text-slate-500 group-hover:text-white transition shrink-0" />
                  </div>
                </button>
              );
            })}

            {/* Load More Button */}
            {hasNextPage && (
              <button
                type="button"
                onClick={() => {
                  haptic.impact("light");
                  void fetchNextPage();
                }}
                disabled={isFetchingNextPage}
                className="w-full py-2.5 rounded-2xl bg-slate-900 border border-white/10 hover:bg-slate-800 text-slate-300 hover:text-white text-xs font-bold transition flex items-center justify-center gap-2 active:scale-[0.99] disabled:opacity-50"
              >
                {isFetchingNextPage ? (
                  <span>{isRTL ? "جاري التحميل..." : "Loading..."}</span>
                ) : (
                  <span>{isRTL ? "تحميل المزيد من الحملات السابقة" : "Load More History"}</span>
                )}
              </button>
            )}
          </div>
        ) : (
          /* Empty History State */
          <div className="p-6 rounded-3xl bg-slate-900/40 border border-white/5 text-center space-y-2">
            <Trophy className="w-8 h-8 text-slate-600 mx-auto" />
            <p className="text-xs text-slate-400 font-medium">
              {isRTL ? "لا يوجد سجل حملات سابقة حتى الآن." : "No campaign history yet."}
            </p>
          </div>
        )}
      </div>

      {/* Campaign Details Modal */}
      <CampaignDetailModal
        isOpen={isDetailOpen}
        onClose={() => setIsDetailOpen(false)}
        campaignId={selectedCampaignId}
      />
    </div>
  );
}
