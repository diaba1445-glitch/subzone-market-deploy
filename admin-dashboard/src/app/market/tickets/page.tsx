"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Ticket,
  Sparkles,
  Trophy,
  History,
  ArrowDownLeft,
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Info,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { getCustomerTicketBalance, getCustomerTicketHistory } from "@/lib/api/market";
import {
  CustomerTicketBalanceResponse,
  CustomerTicketHistoryResponse,
  CustomerTicketLedgerEntry,
} from "@/types/market";

export default function MarketTicketsPage() {
  const { isRTL, haptic } = useTelegram();
  const [offset, setOffset] = useState(0);
  const limit = 20;

  const { data: balance, isLoading: balanceLoading } = useQuery<CustomerTicketBalanceResponse>({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
  });

  const { data: historyData, isLoading: historyLoading, isFetching } = useQuery<CustomerTicketHistoryResponse>({
    queryKey: ["market", "tickets", "history", { limit, offset }],
    queryFn: () => getCustomerTicketHistory(limit, offset),
  });

  const availableTickets = balance?.available_tickets ?? 0;
  const totalEarned = balance?.total_earned ?? 0;
  const totalSpent = balance?.total_spent ?? 0;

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
    <div className="space-y-4 pb-12" dir={isRTL ? "rtl" : "ltr"}>
      {/* Hero Card */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-tr from-purple-950 via-slate-900 to-indigo-950 border border-purple-500/30 p-6 shadow-2xl">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2 text-purple-300 text-xs font-semibold">
            <div className="w-7 h-7 rounded-lg bg-purple-500/20 text-purple-400 flex items-center justify-center">
              <Ticket className="w-4 h-4" />
            </div>
            <span>{isRTL ? "محفظة تذاكر الحظ" : "Lucky Tickets Balance"}</span>
          </div>
          <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-purple-500/20 text-purple-300 border border-purple-500/30">
            {isRTL ? "تذاكر سارية" : "Active Tickets"}
          </span>
        </div>

        <div className="space-y-1 mb-5">
          <span className="text-xs text-slate-400 block">{isRTL ? "رصيدك الحالي من التذاكر" : "Available Tickets"}</span>
          <div className="flex items-baseline gap-2">
            <span className="text-4xl font-black text-white tracking-tight">
              {balanceLoading ? "..." : availableTickets}
            </span>
            <span className="text-sm font-bold text-amber-400">
              {isRTL ? "تذكرة متاحة" : "Tickets"}
            </span>
          </div>
        </div>

        {/* Stats Grid */}
        <div className="grid grid-cols-2 gap-2 pt-4 border-t border-white/5 text-xs text-slate-300">
          <div className="flex items-center gap-2">
            <div className="w-6 h-6 rounded-md bg-emerald-500/20 text-emerald-400 flex items-center justify-center">
              <ArrowDownLeft className="w-3.5 h-3.5" />
            </div>
            <div>
              <span className="text-[10px] text-slate-400 block">{isRTL ? "إجمالي المكتسب" : "Total Earned"}</span>
              <span className="font-bold text-emerald-400">+{totalEarned}</span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="w-6 h-6 rounded-md bg-slate-800 text-slate-400 flex items-center justify-center">
              <ArrowUpRight className="w-3.5 h-3.5" />
            </div>
            <div>
              <span className="text-[10px] text-slate-400 block">{isRTL ? "إجمالي المستهلك" : "Total Spent"}</span>
              <span className="font-bold text-slate-300">-{totalSpent}</span>
            </div>
          </div>
        </div>
      </div>

      {/* Info on How to Earn Tickets */}
      <div className="bg-slate-900/60 border border-white/5 rounded-3xl p-4 text-xs space-y-2 text-slate-300">
        <div className="flex items-center gap-2 font-bold text-white">
          <Sparkles className="w-4 h-4 text-amber-400" />
          <span>{isRTL ? "كيف تكسب المزيد من التذاكر؟" : "How to Earn More Tickets?"}</span>
        </div>
        <ul className="list-disc list-inside space-y-1 text-slate-400 text-[11px] leading-relaxed">
          <li>{isRTL ? "تحصل على تذاكر عند كل عملية شراء مكتملة في المتجر." : "Earn tickets on every completed store order."}</li>
          <li>{isRTL ? "دعوة أصدقائك عبر رابط الإحالة الخاص بك يمنحك تذاكر وهدايا." : "Invite friends via referral to earn tickets & mystery boxes."}</li>
          <li>{isRTL ? "استرداد أكواد العروض الترويجية والمسابقات الرسمية." : "Redeem promotional event codes & community campaigns."}</li>
        </ul>
      </div>

      {/* Ledger History */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <h4 className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
            <History className="w-4 h-4 text-purple-400" />
            <span>{isRTL ? "سجل حركات التذاكر" : "Ticket Ledger History"}</span>
          </h4>
          {isFetching && <Loader2 className="w-3.5 h-3.5 animate-spin text-slate-400" />}
        </div>

        {historyLoading ? (
          <div className="space-y-2">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-14 bg-slate-900/60 rounded-2xl animate-pulse" />
            ))}
          </div>
        ) : !historyData || historyData.items.length === 0 ? (
          <div className="p-6 rounded-2xl bg-slate-900/40 border border-white/5 text-center text-xs text-slate-400">
            {isRTL ? "لا توجد حركات تذاكر سابقة." : "No ticket activity recorded yet."}
          </div>
        ) : (
          <div className="space-y-2">
            {historyData.items.map((entry: CustomerTicketLedgerEntry) => {
              const isEarn = entry.delta > 0;
              return (
                <div
                  key={entry.id}
                  className="p-3.5 rounded-2xl bg-slate-900/70 border border-white/5 flex items-center justify-between"
                >
                  <div className="flex items-center gap-2.5">
                    <div
                      className={`w-8 h-8 rounded-xl flex items-center justify-center ${
                        isEarn
                          ? "bg-emerald-500/20 text-emerald-400"
                          : "bg-purple-500/20 text-purple-400"
                      }`}
                    >
                      {isEarn ? (
                        <ArrowDownLeft className="w-4 h-4" />
                      ) : (
                        <ArrowUpRight className="w-4 h-4" />
                      )}
                    </div>
                    <div>
                      <span className="block text-xs font-semibold text-white">
                        {entry.reason || (isEarn ? "اكتساب تذاكر" : "استخدام تذاكر")}
                      </span>
                      <span className="block text-[10px] text-slate-400 font-mono mt-0.5">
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
                      {isRTL ? "الرصيد بعد:" : "Bal:"} {entry.balance_after}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
