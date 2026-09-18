"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Ticket,
  Sparkles,
  ArrowUpRight,
  ArrowDownLeft,
  X,
  History,
  Loader2,
  Trophy,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { getCustomerTicketBalance, getCustomerTicketHistory } from "@/lib/api/market";
import {
  CustomerTicketBalanceResponse,
  CustomerTicketHistoryResponse,
  CustomerTicketLedgerEntry,
} from "@/types/market";

interface TicketLedgerDrawerProps {
  isOpen: boolean;
  onClose: () => void;
}

export function TicketLedgerDrawer({ isOpen, onClose }: TicketLedgerDrawerProps) {
  const { isRTL, haptic } = useTelegram();
  const [offset, setOffset] = useState(0);
  const limit = 20;

  const { data: balanceData, isLoading: balanceLoading } = useQuery<CustomerTicketBalanceResponse>({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
    enabled: isOpen,
  });

  const { data: historyData, isLoading: historyLoading, isFetching } = useQuery<CustomerTicketHistoryResponse>({
    queryKey: ["market", "tickets", "history", { limit, offset }],
    queryFn: () => getCustomerTicketHistory(limit, offset),
    enabled: isOpen,
  });

  if (!isOpen) return null;

  const formatDate = (dateStr: string) => {
    try {
      const d = new Date(dateStr);
      return d.toLocaleDateString(isRTL ? "ar-EG" : "en-US", {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return dateStr;
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-black/75 backdrop-blur-md animate-fadeIn"
      dir={isRTL ? "rtl" : "ltr"}
    >
      <div className="relative w-full max-w-md rounded-t-3xl sm:rounded-3xl bg-slate-900 border border-white/10 p-6 shadow-2xl text-white max-h-[85vh] flex flex-col">
        {/* Header */}
        <div className="flex items-center justify-between pb-4 border-b border-white/5">
          <div className="flex items-center gap-2.5">
            <div className="w-10 h-10 rounded-2xl bg-amber-500/20 border border-amber-500/30 flex items-center justify-center text-amber-400">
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
            onClick={onClose}
            className="p-2 rounded-full text-slate-400 hover:text-white bg-slate-800/60 hover:bg-slate-800 transition"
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
            <span className="text-xl font-black text-amber-400">
              {balanceLoading ? "..." : balanceData?.available_tickets ?? 0}
            </span>
          </div>

          <div className="p-3 rounded-2xl bg-emerald-500/10 border border-emerald-500/20 text-center">
            <span className="block text-[10px] text-emerald-300 font-semibold mb-1">
              {isRTL ? "إجمالي المكتسب" : "Total Earned"}
            </span>
            <span className="text-xl font-bold text-emerald-400">
              {balanceLoading ? "..." : balanceData?.total_earned ?? 0}
            </span>
          </div>

          <div className="p-3 rounded-2xl bg-slate-800/50 border border-white/5 text-center">
            <span className="block text-[10px] text-slate-400 font-semibold mb-1">
              {isRTL ? "المستخدم" : "Spent"}
            </span>
            <span className="text-xl font-bold text-slate-300">
              {balanceLoading ? "..." : balanceData?.total_spent ?? 0}
            </span>
          </div>
        </div>

        {/* Ledger Transactions List */}
        <div className="flex-1 overflow-y-auto space-y-2 pr-1">
          <div className="flex items-center justify-between pb-1">
            <span className="text-xs font-bold text-slate-400 flex items-center gap-1">
              <History className="w-3.5 h-3.5" />
              {isRTL ? "حركات التذاكر الأخيرة" : "Recent Ledger Activity"}
            </span>
            {isFetching && <Loader2 className="w-3.5 h-3.5 animate-spin text-slate-400" />}
          </div>

          {historyLoading ? (
            <div className="space-y-2 py-2">
              {[1, 2, 3, 4].map((i) => (
                <div key={i} className="h-12 bg-slate-800/40 rounded-xl animate-pulse" />
              ))}
            </div>
          ) : !historyData || (historyData.items?.length ?? 0) === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400">
              {isRTL ? "لا توجد حركات تذاكر سابقة." : "No ticket activity yet."}
            </div>
          ) : (
            (historyData.items ?? []).map((entry: CustomerTicketLedgerEntry) => {
              const isEarn = entry.delta > 0;
              return (
                <div
                  key={entry.id}
                  className="p-3 rounded-xl bg-slate-800/40 border border-white/5 flex items-center justify-between"
                >
                  <div className="flex items-center gap-2.5">
                    <div
                      className={`w-7 h-7 rounded-lg flex items-center justify-center ${
                        isEarn
                          ? "bg-emerald-500/20 text-emerald-400"
                          : "bg-purple-500/20 text-purple-400"
                      }`}
                    >
                      {isEarn ? (
                        <ArrowDownLeft className="w-3.5 h-3.5" />
                      ) : (
                        <ArrowUpRight className="w-3.5 h-3.5" />
                      )}
                    </div>
                    <div>
                      <span className="block text-xs font-semibold text-white">
                        {entry.reason || (isEarn ? "اكتساب تذاكر" : "سحب حظ")}
                      </span>
                      <span className="block text-[10px] text-slate-400 font-mono">
                        {formatDate(entry.created_at)}
                      </span>
                    </div>
                  </div>

                  <div className="text-right rtl:text-left">
                    <span
                      className={`text-sm font-bold ${
                        isEarn ? "text-emerald-400" : "text-purple-400"
                      }`}
                    >
                      {isEarn ? `+${entry.delta}` : entry.delta}
                    </span>
                    <span className="block text-[10px] text-slate-400">
                      {isRTL ? "الرصيد بعد:" : "After:"} {entry.balance_after}
                    </span>
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Footer */}
        <div className="pt-4 border-t border-white/5 mt-2">
          <button
            onClick={onClose}
            className="w-full py-3 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white transition min-h-[44px]"
          >
            {isRTL ? "إغلاق" : "Close"}
          </button>
        </div>
      </div>
    </div>
  );
}
