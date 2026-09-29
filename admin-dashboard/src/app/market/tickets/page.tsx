"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Ticket,
  Sparkles,
  History,
  ArrowDownLeft,
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  Loader2,
  RefreshCw,
  AlertCircle,
  RotateCcw,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { getCustomerTicketBalance, getCustomerTicketHistory } from "@/lib/api/market";
import {
  CustomerTicketBalanceResponse,
  CustomerTicketHistoryResponse,
  CustomerTicketLedgerEntry,
} from "@/types/market";
import {
  formatTicketDate,
  resolveTicketDescription,
} from "@/lib/ticketUtils";

export default function MarketTicketsPage() {
  const { isRTL, haptic, isReady } = useTelegram();
  const [offset, setOffset] = useState(0);
  const limit = 20;

  const {
    data: balance,
    isLoading: balanceLoading,
    isError: balanceError,
    refetch: refetchBalance,
  } = useQuery<CustomerTicketBalanceResponse>({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
    enabled: isReady,
  });

  const {
    data: historyData,
    isLoading: historyLoading,
    isFetching: historyFetching,
    isError: historyError,
    error: historyErrObj,
    refetch: refetchHistory,
  } = useQuery<CustomerTicketHistoryResponse>({
    queryKey: ["market", "tickets", "history", { limit, offset }],
    queryFn: () => getCustomerTicketHistory(limit, offset),
    enabled: isReady,
  });

  const availableTickets = balance?.available_tickets ?? 0;
  const totalEarned = balance?.total_earned ?? 0;
  const totalSpent = balance?.total_spent ?? 0;

  const total = historyData?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  const currentPage = Math.floor(offset / limit) + 1;
  const hasPrev = offset > 0;
  const hasNext = offset + limit < total;

  const handlePrevPage = () => {
    if (!hasPrev || historyFetching) return;
    haptic.selection();
    setOffset((prev) => Math.max(0, prev - limit));
  };

  const handleNextPage = () => {
    if (!hasNext || historyFetching) return;
    haptic.selection();
    setOffset((prev) => prev + limit);
  };

  const handleManualRefresh = async () => {
    haptic.selection();
    await Promise.all([refetchBalance(), refetchHistory()]);
  };

  const PrevChevron = isRTL ? ChevronRight : ChevronLeft;
  const NextChevron = isRTL ? ChevronLeft : ChevronRight;

  return (
    <div className="space-y-4 pb-16 max-w-2xl mx-auto" dir={isRTL ? "rtl" : "ltr"}>
      {/* 1. Hero Card */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-tr from-purple-950/90 via-slate-900 to-indigo-950/90 border border-purple-500/30 p-5 sm:p-6 shadow-2xl">
        {/* Glow ambient background */}
        <div className="absolute top-0 right-0 w-32 h-32 bg-purple-500/10 rounded-full blur-3xl pointer-events-none" />

        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2.5 text-purple-300 text-xs font-semibold">
            <div className="w-8 h-8 rounded-xl bg-purple-500/20 text-purple-400 border border-purple-500/30 flex items-center justify-center shadow-inner">
              <Ticket className="w-4 h-4" />
            </div>
            <div>
              <span className="font-bold text-white text-sm block">
                {isRTL ? "محفظة تذاكر الحظ" : "Lucky Tickets Balance"}
              </span>
              <span className="text-[10px] text-slate-400 block -mt-0.5">
                {isRTL ? "سجل التذاكر وسحوبات المتجر" : "Store Raffles & Ticket Ledger"}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              onClick={handleManualRefresh}
              disabled={historyFetching || balanceLoading}
              className="p-2 rounded-xl bg-white/5 hover:bg-white/10 text-slate-400 hover:text-white transition disabled:opacity-50"
              title={isRTL ? "تحديث الرصيد والسجل" : "Refresh balance & history"}
              aria-label="Refresh"
            >
              <RefreshCw
                className={`w-3.5 h-3.5 ${
                  historyFetching || balanceLoading ? "animate-spin text-purple-400" : ""
                }`}
              />
            </button>
            <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-purple-500/20 text-purple-300 border border-purple-500/30">
              {isRTL ? "تذاكر سارية" : "Active"}
            </span>
          </div>
        </div>

        {/* Available Tickets Display */}
        <div className="space-y-1 mb-5">
          <span className="text-xs text-slate-400 block font-medium">
            {isRTL ? "رصيدك المتاح حالياً للاستخدام" : "Available Tickets"}
          </span>
          <div className="flex items-baseline gap-2">
            <span className="text-4xl sm:text-5xl font-black text-white tracking-tight font-mono">
              {balanceLoading ? (
                <span className="inline-block w-20 h-10 bg-slate-800 animate-pulse rounded-lg align-middle" />
              ) : (
                availableTickets
              )}
            </span>
            <span className="text-xs sm:text-sm font-bold text-amber-400">
              {isRTL ? "تذكرة متاحة" : "Tickets"}
            </span>
          </div>
        </div>

        {/* Stats Grid: Earned vs Spent */}
        <div className="grid grid-cols-2 gap-2 pt-4 border-t border-white/5 text-xs">
          <div className="flex items-center gap-2.5 p-2 rounded-2xl bg-slate-950/40 border border-white/5">
            <div className="w-7 h-7 rounded-lg bg-emerald-500/20 text-emerald-400 border border-emerald-500/30 flex items-center justify-center shrink-0">
              <ArrowDownLeft className="w-3.5 h-3.5" />
            </div>
            <div className="min-w-0">
              <span className="text-[10px] text-slate-400 block truncate">
                {isRTL ? "إجمالي المكتسب" : "Total Earned"}
              </span>
              <span className="font-bold font-mono text-emerald-400 text-sm">
                +{totalEarned}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2.5 p-2 rounded-2xl bg-slate-950/40 border border-white/5">
            <div className="w-7 h-7 rounded-lg bg-purple-500/20 text-purple-400 border border-purple-500/30 flex items-center justify-center shrink-0">
              <ArrowUpRight className="w-3.5 h-3.5" />
            </div>
            <div className="min-w-0">
              <span className="text-[10px] text-slate-400 block truncate">
                {isRTL ? "إجمالي المستهلك" : "Total Spent"}
              </span>
              <span className="font-bold font-mono text-purple-300 text-sm">
                -{totalSpent}
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* 2. Educational Tip Card */}
      <div className="bg-slate-900/60 border border-white/5 rounded-3xl p-4 text-xs space-y-2 text-slate-300 shadow-sm">
        <div className="flex items-center gap-2 font-bold text-white">
          <Sparkles className="w-4 h-4 text-amber-400 shrink-0" />
          <span>{isRTL ? "كيف تكسب المزيد من التذاكر؟" : "How to Earn More Tickets?"}</span>
        </div>
        <ul className="list-disc list-inside space-y-1.5 text-slate-400 text-[11px] leading-relaxed">
          <li>
            {isRTL
              ? "تحصل على تذاكر عند كل عملية شراء مكتملة في المتجر."
              : "Earn tickets on every completed digital store order."}
          </li>
          <li>
            {isRTL
              ? "دعوة أصدقائك عبر رابط الإحالة يمنحك تذاكر وصناديق حظ فورية."
              : "Invite friends via referral to earn tickets & instant mystery boxes."}
          </li>
          <li>
            {isRTL
              ? "استرداد أكواد العروض الترويجية والمسابقات والمناسبات الخاصة."
              : "Redeem promotional event codes & community campaigns."}
          </li>
        </ul>
      </div>

      {/* 3. Ticket Ledger History Section */}
      <div className="space-y-3">
        {/* Section Header */}
        <div className="flex items-center justify-between px-1">
          <div className="flex items-center gap-2">
            <h2 className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
              <History className="w-4 h-4 text-purple-400" />
              <span>{isRTL ? "سجل حركات التذاكر" : "Ticket Ledger History"}</span>
            </h2>
            {total > 0 && (
              <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-800 text-slate-300 border border-slate-700/60">
                {total}
              </span>
            )}
          </div>
          {historyFetching && (
            <div className="flex items-center gap-1 text-[11px] text-slate-400">
              <Loader2 className="w-3.5 h-3.5 animate-spin text-purple-400" />
              <span className="hidden sm:inline">{isRTL ? "جاري التحديث..." : "Updating..."}</span>
            </div>
          )}
        </div>

        {/* Error State */}
        {historyError && (
          <div className="p-4 rounded-2xl bg-red-950/40 border border-red-500/30 space-y-3 text-red-200 text-xs">
            <div className="flex items-start gap-2.5">
              <AlertCircle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
              <div>
                <span className="font-bold block">
                  {isRTL ? "تعذر تحميل سجل التذاكر" : "Failed to load ticket history"}
                </span>
                <span className="text-[11px] text-red-300/80 mt-0.5 block">
                  {(historyErrObj as Error)?.message ||
                    (isRTL ? "حدث خطأ أثناء الاتصال بالخادم. يرجى إعادة المحاولة." : "Network or server error. Please retry.")}
                </span>
              </div>
            </div>
            <button
              onClick={() => refetchHistory()}
              className="px-3.5 py-1.5 rounded-xl bg-red-500/20 hover:bg-red-500/30 border border-red-500/40 text-red-200 font-bold text-xs flex items-center gap-1.5 transition"
            >
              <RotateCcw className="w-3.5 h-3.5" />
              <span>{isRTL ? "إعادة المحاولة" : "Retry"}</span>
            </button>
          </div>
        )}

        {/* Loading State */}
        {historyLoading ? (
          <div className="space-y-2">
            {[1, 2, 3, 4].map((i) => (
              <div
                key={i}
                className="h-16 bg-slate-900/70 border border-white/5 rounded-2xl animate-pulse flex items-center justify-between p-3.5"
              >
                <div className="flex items-center gap-2.5">
                  <div className="w-8 h-8 rounded-xl bg-slate-800" />
                  <div className="space-y-1.5">
                    <div className="w-28 h-3 bg-slate-800 rounded" />
                    <div className="w-16 h-2.5 bg-slate-800/60 rounded" />
                  </div>
                </div>
                <div className="space-y-1.5 text-right">
                  <div className="w-10 h-3 bg-slate-800 rounded ml-auto" />
                  <div className="w-14 h-2.5 bg-slate-800/60 rounded ml-auto" />
                </div>
              </div>
            ))}
          </div>
        ) : !historyError && (!historyData || historyData.items.length === 0) ? (
          /* Empty State */
          <div className="p-8 rounded-3xl bg-slate-900/40 border border-white/5 text-center space-y-3">
            <div className="w-12 h-12 rounded-2xl bg-purple-500/10 border border-purple-500/20 text-purple-400 flex items-center justify-center mx-auto">
              <Ticket className="w-6 h-6" />
            </div>
            <div className="space-y-1">
              <h3 className="text-xs sm:text-sm font-bold text-white">
                {isRTL ? "لا توجد حركات تذاكر سابقة" : "No Ticket Activity Yet"}
              </h3>
              <p className="text-[11px] text-slate-400 max-w-xs mx-auto leading-relaxed">
                {isRTL
                  ? "لم تقم باكتساب أو استهلاك أي تذاكر حتى الآن. شارك في العروض وأكمل طلباتك لجمع التذاكر!"
                  : "You haven't earned or used any tickets yet. Complete orders or invite friends to start earning!"}
              </p>
            </div>
          </div>
        ) : (
          /* Ledger Entries List */
          <div className="space-y-2">
            {historyData?.items.map((entry: CustomerTicketLedgerEntry) => {
              const isEarn = entry.delta > 0;
              const displayDesc = resolveTicketDescription(entry, isRTL);
              const formattedDate = formatTicketDate(entry.created_at, isRTL);

              return (
                <div
                  key={entry.sequence}
                  className="p-3.5 rounded-2xl bg-slate-900/70 border border-white/5 hover:border-white/10 flex items-center justify-between gap-3 transition-colors shadow-sm"
                >
                  {/* Left: Icon & Description */}
                  <div className="flex items-center gap-2.5 min-w-0">
                    <div
                      className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 border ${
                        isEarn
                          ? "bg-emerald-500/15 border-emerald-500/30 text-emerald-400"
                          : "bg-purple-500/15 border-purple-500/30 text-purple-400"
                      }`}
                    >
                      {isEarn ? (
                        <ArrowDownLeft className="w-4 h-4" />
                      ) : (
                        <ArrowUpRight className="w-4 h-4" />
                      )}
                    </div>
                    <div className="min-w-0">
                      <span className="block text-xs font-semibold text-white truncate">
                        {displayDesc}
                      </span>
                      <div className="flex items-center gap-1.5 mt-0.5">
                        <span className="text-[10px] text-slate-400 font-mono">
                          {formattedDate}
                        </span>
                        <span className="text-[9px] font-mono text-slate-500 px-1 py-0.2 rounded bg-slate-800/80 border border-slate-700/50">
                          #{entry.sequence}
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Right: Delta & Balance After */}
                  <div className="text-right rtl:text-left shrink-0">
                    <span
                      className={`text-sm font-bold font-mono block ${
                        isEarn ? "text-emerald-400" : "text-purple-300"
                      }`}
                    >
                      {isEarn ? `+${entry.delta}` : entry.delta}
                    </span>
                    <span className="text-[10px] text-slate-400 font-mono block mt-0.5">
                      {isRTL ? "الرصيد بعد:" : "Bal:"} {entry.balance_after}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* 4. Pagination Bar */}
        {!historyLoading && !historyError && total > limit && (
          <div className="pt-2 flex items-center justify-between text-xs text-slate-400">
            <span className="text-[11px] font-mono">
              {isRTL
                ? `صفحة ${currentPage} من ${totalPages}`
                : `Page ${currentPage} of ${totalPages}`}
            </span>

            <div className="flex items-center gap-1.5">
              <button
                onClick={handlePrevPage}
                disabled={!hasPrev || historyFetching}
                className="px-3 py-1.5 rounded-xl bg-slate-900 border border-white/10 hover:border-white/20 text-white disabled:opacity-40 disabled:pointer-events-none flex items-center gap-1 transition"
                aria-label="Previous Page"
              >
                <PrevChevron className="w-3.5 h-3.5" />
                <span>{isRTL ? "السابق" : "Prev"}</span>
              </button>

              <button
                onClick={handleNextPage}
                disabled={!hasNext || historyFetching}
                className="px-3 py-1.5 rounded-xl bg-slate-900 border border-white/10 hover:border-white/20 text-white disabled:opacity-40 disabled:pointer-events-none flex items-center gap-1 transition"
                aria-label="Next Page"
              >
                <span>{isRTL ? "التالي" : "Next"}</span>
                <NextChevron className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
