"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Ticket,
  ArrowUpRight,
  ArrowDownLeft,
  X,
  History,
  Loader2,
  ChevronLeft,
  ChevronRight,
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

interface TicketLedgerDrawerProps {
  isOpen: boolean;
  onClose: () => void;
}

export function TicketLedgerDrawer({ isOpen, onClose }: TicketLedgerDrawerProps) {
  const { isRTL, haptic, isReady } = useTelegram();
  const [offset, setOffset] = useState(0);
  const limit = 15;

  const {
    data: balanceData,
    isLoading: balanceLoading,
  } = useQuery<CustomerTicketBalanceResponse>({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
    enabled: isOpen && isReady,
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
    enabled: isOpen && isReady,
  });

  if (!isOpen) return null;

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

  const PrevChevron = isRTL ? ChevronRight : ChevronLeft;
  const NextChevron = isRTL ? ChevronLeft : ChevronRight;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/80 backdrop-blur-md animate-fadeIn"
      dir={isRTL ? "rtl" : "ltr"}
    >
      <div className="relative w-full max-w-lg rounded-t-3xl sm:rounded-3xl bg-slate-900 border border-white/10 p-5 sm:p-6 shadow-2xl text-white max-h-[90vh] flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between pb-4 border-b border-white/5">
          <div className="flex items-center gap-2.5">
            <div className="w-10 h-10 rounded-2xl bg-purple-500/20 border border-purple-500/30 flex items-center justify-center text-purple-400">
              <Ticket className="w-5 h-5" />
            </div>
            <div>
              <h3 className="font-bold text-base text-white">
                {isRTL ? "تذاكر الحظ والجوائز" : "Lucky Tickets Ledger"}
              </h3>
              <p className="text-xs text-slate-400">
                {isRTL ? "سجل التذاكر المكتسبة والمستخدمة" : "Earned & spent ticket history"}
              </p>
            </div>
          </div>
          <button
            onClick={() => {
              haptic.selection();
              onClose();
            }}
            className="p-2 rounded-full text-slate-400 hover:text-white bg-slate-800/60 hover:bg-slate-800 transition min-w-[36px] min-h-[36px] flex items-center justify-center"
            aria-label="Close"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Balance Overview Cards */}
        <div className="grid grid-cols-3 gap-2 py-4">
          <div className="p-3 rounded-2xl bg-amber-500/10 border border-amber-500/20 text-center">
            <span className="block text-[10px] text-amber-300 font-semibold mb-1">
              {isRTL ? "المتاح حالياً" : "Available"}
            </span>
            <span className="text-xl font-black text-amber-400 font-mono">
              {balanceLoading ? "..." : balanceData?.available_tickets ?? 0}
            </span>
          </div>

          <div className="p-3 rounded-2xl bg-emerald-500/10 border border-emerald-500/20 text-center">
            <span className="block text-[10px] text-emerald-300 font-semibold mb-1">
              {isRTL ? "إجمالي المكتسب" : "Total Earned"}
            </span>
            <span className="text-xl font-bold text-emerald-400 font-mono">
              +{balanceLoading ? "..." : balanceData?.total_earned ?? 0}
            </span>
          </div>

          <div className="p-3 rounded-2xl bg-slate-800/50 border border-white/5 text-center">
            <span className="block text-[10px] text-slate-400 font-semibold mb-1">
              {isRTL ? "المستخدم" : "Spent"}
            </span>
            <span className="text-xl font-bold text-slate-300 font-mono">
              -{balanceLoading ? "..." : balanceData?.total_spent ?? 0}
            </span>
          </div>
        </div>

        {/* Ledger Transactions List Container */}
        <div className="flex-1 overflow-y-auto space-y-2 pr-1 min-h-[160px]">
          <div className="flex items-center justify-between pb-1">
            <span className="text-xs font-bold text-slate-400 flex items-center gap-1">
              <History className="w-3.5 h-3.5 text-purple-400" />
              <span>{isRTL ? "حركات التذاكر" : "Ledger Activity"}</span>
              {total > 0 && (
                <span className="text-[10px] font-mono px-1.5 py-0.2 rounded bg-slate-800 text-slate-400">
                  {total}
                </span>
              )}
            </span>
            {historyFetching && <Loader2 className="w-3.5 h-3.5 animate-spin text-purple-400" />}
          </div>

          {/* Error State */}
          {historyError ? (
            <div className="p-4 rounded-2xl bg-red-950/40 border border-red-500/30 space-y-2 text-red-200 text-xs my-2">
              <div className="flex items-center gap-2">
                <AlertCircle className="w-4 h-4 text-red-400 shrink-0" />
                <span className="font-bold">
                  {isRTL ? "تعذر تحميل حركات التذاكر" : "Failed to load ticket entries"}
                </span>
              </div>
              <p className="text-[11px] text-red-300/80">
                {(historyErrObj as Error)?.message || (isRTL ? "يرجى المحاولة مجدداً." : "Please retry.")}
              </p>
              <button
                onClick={() => refetchHistory()}
                className="px-3 py-1.5 rounded-xl bg-red-500/20 hover:bg-red-500/30 border border-red-500/40 text-red-200 font-bold text-xs flex items-center gap-1.5 transition"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                <span>{isRTL ? "إعادة المحاولة" : "Retry"}</span>
              </button>
            </div>
          ) : historyLoading ? (
            /* Loading Skeleton */
            <div className="space-y-2 py-1">
              {[1, 2, 3, 4].map((i) => (
                <div key={i} className="h-14 bg-slate-800/40 rounded-2xl animate-pulse" />
              ))}
            </div>
          ) : !historyData || (historyData.items?.length ?? 0) === 0 ? (
            /* Empty State */
            <div className="py-10 text-center space-y-2">
              <div className="w-10 h-10 rounded-xl bg-purple-500/10 text-purple-400 flex items-center justify-center mx-auto">
                <Ticket className="w-5 h-5" />
              </div>
              <p className="text-xs font-semibold text-white">
                {isRTL ? "لا توجد حركات تذاكر سابقة" : "No ticket activity yet."}
              </p>
              <p className="text-[11px] text-slate-400">
                {isRTL
                  ? "أكمل طلبات في المتجر أو ادعُ أصدقاءك لكسب تذاكر الحظ!"
                  : "Complete orders or invite friends to start earning tickets!"}
              </p>
            </div>
          ) : (
            /* Items */
            (historyData.items ?? []).map((entry: CustomerTicketLedgerEntry) => {
              const isEarn = entry.delta > 0;
              const displayDesc = resolveTicketDescription(entry, isRTL);
              const formattedDate = formatTicketDate(entry.created_at, isRTL);

              return (
                <div
                  key={entry.sequence}
                  className="p-3 rounded-2xl bg-slate-800/50 border border-white/5 flex items-center justify-between gap-2.5 hover:bg-slate-800/70 transition"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <div
                      className={`w-7 h-7 rounded-lg flex items-center justify-center shrink-0 border ${
                        isEarn
                          ? "bg-emerald-500/20 border-emerald-500/30 text-emerald-400"
                          : "bg-purple-500/20 border-purple-500/30 text-purple-400"
                      }`}
                    >
                      {isEarn ? (
                        <ArrowDownLeft className="w-3.5 h-3.5" />
                      ) : (
                        <ArrowUpRight className="w-3.5 h-3.5" />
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
                        <span className="text-[9px] font-mono text-slate-500 px-1 py-0.2 rounded bg-slate-900 border border-slate-700/40">
                          #{entry.sequence}
                        </span>
                      </div>
                    </div>
                  </div>

                  <div className="text-right rtl:text-left shrink-0">
                    <span
                      className={`text-sm font-bold font-mono block ${
                        isEarn ? "text-emerald-400" : "text-purple-400"
                      }`}
                    >
                      {isEarn ? `+${entry.delta}` : entry.delta}
                    </span>
                    <span className="block text-[10px] text-slate-400 font-mono mt-0.5">
                      {isRTL ? "الرصيد بعد:" : "Bal:"} {entry.balance_after}
                    </span>
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Pagination in Drawer */}
        {!historyLoading && !historyError && total > limit && (
          <div className="pt-3 border-t border-white/5 flex items-center justify-between text-xs text-slate-400">
            <span className="text-[11px] font-mono">
              {isRTL
                ? `صفحة ${currentPage} من ${totalPages}`
                : `Page ${currentPage} of ${totalPages}`}
            </span>

            <div className="flex items-center gap-1.5">
              <button
                onClick={handlePrevPage}
                disabled={!hasPrev || historyFetching}
                className="px-2.5 py-1 rounded-lg bg-slate-800 border border-white/10 hover:border-white/20 text-white disabled:opacity-40 disabled:pointer-events-none flex items-center gap-1 transition text-xs"
                aria-label="Previous Page"
              >
                <PrevChevron className="w-3 h-3" />
                <span>{isRTL ? "السابق" : "Prev"}</span>
              </button>

              <button
                onClick={handleNextPage}
                disabled={!hasNext || historyFetching}
                className="px-2.5 py-1 rounded-lg bg-slate-800 border border-white/10 hover:border-white/20 text-white disabled:opacity-40 disabled:pointer-events-none flex items-center gap-1 transition text-xs"
                aria-label="Next Page"
              >
                <span>{isRTL ? "التالي" : "Next"}</span>
                <NextChevron className="w-3 h-3" />
              </button>
            </div>
          </div>
        )}

        {/* Footer */}
        <div className="pt-3 border-t border-white/5 mt-2">
          <button
            onClick={() => {
              haptic.selection();
              onClose();
            }}
            className="w-full py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white transition min-h-[44px]"
          >
            {isRTL ? "إغلاق" : "Close"}
          </button>
        </div>
      </div>
    </div>
  );
}
