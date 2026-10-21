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
      <div className="relative overflow-hidden rounded-2xl border border-primary/25 bg-primary/[0.04] p-5 sm:p-6">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2.5 text-xs font-semibold text-primary">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-primary/25 bg-primary/10 text-primary">
              <Ticket className="w-4 h-4" />
            </div>
            <div>
              <span className="font-bold text-white text-sm block">
                {isRTL ? "محفظة تذاكر الحظ" : "Lucky Tickets Balance"}
              </span>
              <span className="text-2xs text-slate-400 block -mt-0.5">
                {isRTL ? "سجل التذاكر وسحوبات المتجر" : "Store Raffles & Ticket Ledger"}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              onClick={handleManualRefresh}
              disabled={historyFetching || balanceLoading}
              className="flex h-11 w-11 items-center justify-center rounded-xl border border-white/5 bg-white/5 text-slate-400 transition-colors hover:bg-white/10 hover:text-white disabled:opacity-50"
              title={isRTL ? "تحديث الرصيد والسجل" : "Refresh balance and history"}
              aria-label={isRTL ? "تحديث الرصيد والسجل" : "Refresh balance and history"}
            >
              <RefreshCw
                className={`w-3.5 h-3.5 ${
                  historyFetching || balanceLoading ? "animate-spin text-primary" : ""
                }`}
              />
            </button>
            <span className="rounded-full border border-primary/25 bg-primary/10 px-2 py-0.5 text-2xs font-bold text-primary">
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
            <span className="font-mono text-4xl font-bold tracking-tight text-white tabular-nums sm:text-5xl">
              {balanceLoading ? (
                <span
                  aria-hidden="true"
                  className="inline-block h-10 w-20 animate-pulse rounded-lg bg-slate-800 align-middle"
                />
              ) : balanceError ? (
                "—"
              ) : (
                availableTickets
              )}
            </span>
            <span className="text-xs font-bold text-amber-400 sm:text-sm">
              {balanceError
                ? isRTL
                  ? "تعذر التحميل"
                  : "unavailable"
                : isRTL
                  ? "متاحة للاستخدام"
                  : "available to use"}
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
              <span className="text-2xs text-slate-400 block truncate">
                {isRTL ? "إجمالي المكتسب" : "Total Earned"}
              </span>
              <span className="font-bold font-mono text-emerald-400 text-sm">
                +{totalEarned}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2.5 p-2 rounded-2xl bg-slate-950/40 border border-white/5">
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-white/10 bg-slate-800/60 text-slate-300">
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <span className="text-2xs text-slate-400 block truncate">
                {isRTL ? "إجمالي المستهلك" : "Total Spent"}
              </span>
              <span className="font-bold font-mono text-slate-300 text-sm">
                -{totalSpent}
              </span>
            </div>
          </div>
        </div>
      </div>

      {balanceError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-2xl border border-rose-500/25 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-300"
        >
          <span className="flex items-center gap-1.5">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            {isRTL ? "تعذر تحميل رصيد التذاكر." : "Could not load your ticket balance."}
          </span>
          <button
            type="button"
            onClick={() => refetchBalance()}
            className="inline-flex min-h-9 shrink-0 items-center gap-1 rounded-lg bg-rose-500/20 px-2.5 font-semibold text-rose-200 hover:bg-rose-500/30"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            {isRTL ? "إعادة المحاولة" : "Retry"}
          </button>
        </div>
      )}

      {/* 2. Educational Tip Card */}
      <div className="space-y-2 rounded-2xl border border-white/5 bg-slate-900/60 p-4 text-xs text-slate-300">
        <div className="flex items-center gap-2 font-bold text-white">
          <Sparkles className="w-4 h-4 text-amber-400 shrink-0" />
          <span>{isRTL ? "كيف تكسب المزيد من التذاكر؟" : "How to Earn More Tickets?"}</span>
        </div>
        <ul className="list-disc list-inside space-y-1.5 text-slate-400 text-2xs leading-relaxed">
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
              <History className="h-4 w-4 text-primary" aria-hidden="true" />
              <span>{isRTL ? "سجل حركات التذاكر" : "Ticket Ledger History"}</span>
            </h2>
            {total > 0 && (
              <span className="px-2 py-0.5 rounded-full rounded-full border border-slate-700/60 bg-slate-800 px-2 py-0.5 text-2xs font-bold text-slate-300">
                {total}
              </span>
            )}
          </div>
          {historyFetching && (
            <div className="flex items-center gap-1 text-2xs text-slate-400">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" aria-hidden="true" />
              <span className="hidden sm:inline">{isRTL ? "جاري التحديث..." : "Updating..."}</span>
            </div>
          )}
        </div>

        {/* Error State */}
        {historyError && (
          <div className="space-y-3 rounded-2xl border border-rose-500/25 bg-rose-500/10 p-4 text-xs text-rose-200">
            <div className="flex items-start gap-2.5">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
              <div>
                <span className="font-bold block">
                  {isRTL ? "تعذر تحميل سجل التذاكر" : "Failed to load ticket history"}
                </span>
                <span className="mt-0.5 block text-2xs text-rose-200/80">
                  {isRTL
                    ? "حدث خطأ أثناء الاتصال بالخادم. يرجى إعادة المحاولة."
                    : "Could not reach the server. Please try again."}
                </span>
              </div>
            </div>
            <button
              onClick={() => refetchHistory()}
              className="flex min-h-11 items-center gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/15 px-3.5 text-xs font-bold text-rose-200 transition-colors hover:bg-rose-500/25"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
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
                className="flex h-16 animate-pulse items-center justify-between rounded-2xl border border-white/5 bg-slate-900/70 p-3.5"
              >
                <div className="flex items-center gap-2.5">
                  <div className="w-8 h-8 rounded-xl bg-slate-800" />
                  <div className="space-y-1.5">
                    <div className="w-28 h-3 bg-slate-800 rounded" />
                    <div className="w-16 h-2.5 bg-slate-800/60 rounded" />
                  </div>
                </div>
                <div className="space-y-1.5 text-end">
                  <div className="w-10 h-3 bg-slate-800 ms-auto rounded" />
                  <div className="w-14 h-2.5 bg-slate-800/60 ms-auto rounded" />
                </div>
              </div>
            ))}
          </div>
        ) : !historyError && (!historyData || historyData.items.length === 0) ? (
          /* Empty State */
          <div className="space-y-3 rounded-2xl border border-white/5 bg-slate-900/40 p-8 text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl border border-primary/20 bg-primary/10 text-primary">
              <Ticket className="h-6 w-6" aria-hidden="true" />
            </div>
            <div className="space-y-1">
              <h3 className="text-xs sm:text-sm font-bold text-white">
                {isRTL ? "لا توجد حركات تذاكر سابقة" : "No Ticket Activity Yet"}
              </h3>
              <p className="text-2xs text-slate-400 max-w-xs mx-auto leading-relaxed">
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
                  className="flex items-center justify-between gap-3 rounded-2xl border border-white/5 bg-slate-900/70 p-3.5 transition-colors hover:border-white/10"
                >
                  {/* Left: Icon & Description */}
                  <div className="flex items-center gap-2.5 min-w-0">
                    <div
                      className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 border ${
                        isEarn
                          ? "bg-emerald-500/15 border-emerald-500/30 text-emerald-400"
                          : "bg-slate-800/80 border-white/10 text-slate-300"
                      }`}
                    >
                      {isEarn ? (
                        <ArrowDownLeft className="h-4 w-4" aria-hidden="true" />
                      ) : (
                        <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                      )}
                    </div>
                    <div className="min-w-0">
                      <span className="block text-xs font-semibold text-white truncate">
                        {displayDesc}
                      </span>
                      <div className="flex items-center gap-1.5 mt-0.5">
                        <span className="text-2xs text-slate-400 font-mono">
                          {formattedDate}
                        </span>
                        <span className="text-2xs font-mono text-slate-500 px-1 py-0.2 rounded bg-slate-800/80 border border-slate-700/50">
                          #{entry.sequence}
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Right: Delta & Balance After */}
                  <div className="shrink-0 text-end">
                    <span
                      className={`text-sm font-bold font-mono block ${
                        isEarn ? "text-emerald-400" : "text-slate-300"
                      }`}
                    >
                      {isEarn ? `+${entry.delta}` : entry.delta}
                    </span>
                    <span className="text-2xs text-slate-400 font-mono block mt-0.5">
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
            <span className="text-2xs font-mono">
              {isRTL
                ? `صفحة ${currentPage} من ${totalPages}`
                : `Page ${currentPage} of ${totalPages}`}
            </span>

            <div className="flex items-center gap-1.5">
              <button
                onClick={handlePrevPage}
                disabled={!hasPrev || historyFetching}
                className="flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-slate-900 px-3 text-white transition-colors hover:border-white/20 disabled:pointer-events-none disabled:opacity-40"
                aria-label={isRTL ? "الصفحة السابقة" : "Previous page"}
              >
                <PrevChevron className="w-3.5 h-3.5" />
                <span>{isRTL ? "السابق" : "Prev"}</span>
              </button>

              <button
                onClick={handleNextPage}
                disabled={!hasNext || historyFetching}
                className="flex min-h-11 items-center gap-1 rounded-xl border border-white/10 bg-slate-900 px-3 text-white transition-colors hover:border-white/20 disabled:pointer-events-none disabled:opacity-40"
                aria-label={isRTL ? "الصفحة التالية" : "Next page"}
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
