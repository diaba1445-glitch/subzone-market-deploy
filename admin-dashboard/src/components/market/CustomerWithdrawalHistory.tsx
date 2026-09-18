"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  History,
  CheckCircle2,
  XCircle,
  Clock,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Building2,
  Smartphone,
  Wallet,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { getCustomerWithdrawals } from "@/lib/api/market";
import { CustomerWithdrawalsResponse, CustomerWithdrawalItem } from "@/types/market";

export function CustomerWithdrawalHistory() {
  const { isRTL, haptic, isReady } = useTelegram();
  const [page, setPage] = useState(1);
  const pageSize = 10;

  const { data, isLoading, isError, refetch, isFetching } = useQuery<CustomerWithdrawalsResponse>({
    queryKey: ["market", "withdrawals", { page, pageSize }],
    queryFn: () => getCustomerWithdrawals(page, pageSize),
    enabled: isReady,
  });

  const getDestinationIcon = (type: string) => {
    switch (type) {
      case "vodafone_cash":
        return <Smartphone className="w-3.5 h-3.5 text-rose-400" />;
      case "instapay":
        return <Wallet className="w-3.5 h-3.5 text-purple-400" />;
      case "bank_account":
        return <Building2 className="w-3.5 h-3.5 text-blue-400" />;
      default:
        return <Wallet className="w-3.5 h-3.5 text-slate-400" />;
    }
  };

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "PAID":
        return (
          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">
            {isRTL ? "مكتمل" : "Paid"}
          </span>
        );
      case "REQUESTED":
      case "APPROVED":
      case "PROCESSING":
        return (
          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/20 text-amber-400 border border-amber-500/30">
            {isRTL ? "قيد التنفيذ" : "Pending"}
          </span>
        );
      case "CANCELLED":
        return (
          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-700/60 text-slate-300 border border-white/10">
            {isRTL ? "ملغي" : "Cancelled"}
          </span>
        );
      case "REJECTED":
      case "FAILED":
        return (
          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500/20 text-rose-400 border border-rose-500/30">
            {isRTL ? "مرفوض" : "Rejected"}
          </span>
        );
      default:
        return (
          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-800 text-slate-400">
            {status}
          </span>
        );
    }
  };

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
    <div className="space-y-3" dir={isRTL ? "rtl" : "ltr"}>
      <div className="flex items-center justify-between">
        <h4 className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
          <History className="w-4 h-4 text-blue-400" />
          <span>{isRTL ? "سجل السحوبات" : "Withdrawal History"}</span>
        </h4>
        {isFetching && <Loader2 className="w-3.5 h-3.5 animate-spin text-slate-400" />}
      </div>

      {isLoading ? (
        <div className="space-y-2">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-16 bg-slate-900/60 rounded-2xl animate-pulse" />
          ))}
        </div>
      ) : isError ? (
        <div className="p-4 rounded-2xl bg-slate-900/60 border border-white/5 text-center text-xs text-rose-400">
          {isRTL ? "تعذر تحميل سجل السحوبات" : "Failed to load withdrawal history"}
          <button
            onClick={() => refetch()}
            className="block mx-auto mt-2 text-primary underline"
          >
            {isRTL ? "إعادة المحاولة" : "Retry"}
          </button>
        </div>
      ) : !data || (data.items?.length ?? 0) === 0 ? (
        <div className="p-6 rounded-2xl bg-slate-900/40 border border-white/5 text-center text-xs text-slate-400">
          {isRTL ? "لا توجد عمليات سحب سابقة." : "No withdrawal history yet."}
        </div>
      ) : (
        <div className="space-y-2">
          {(data.items ?? []).map((item: CustomerWithdrawalItem) => (
            <div
              key={item.id}
              className="p-3.5 rounded-2xl bg-slate-900/70 border border-white/5 flex items-center justify-between hover:border-white/10 transition"
            >
              <div className="flex items-center gap-2.5">
                <div className="w-8 h-8 rounded-xl bg-slate-800 flex items-center justify-center">
                  {getDestinationIcon(item.destination_type)}
                </div>
                <div>
                  <div className="flex items-center gap-1.5">
                    <span className="text-xs font-bold text-white">
                      {item.amount} {item.currency}
                    </span>
                    {getStatusBadge(item.status)}
                  </div>
                  <div className="text-[11px] text-slate-400 font-mono mt-0.5">
                    {item.destination_account}
                  </div>
                </div>
              </div>

              <div className="text-right rtl:text-left text-[11px] text-slate-400">
                <div>{formatDate(item.created_at)}</div>
                <div className="font-mono text-[10px] text-slate-400 mt-0.5">
                  {item.internal_withdrawal_id}
                </div>
              </div>
            </div>
          ))}

          {/* Pagination Controls */}
          {data.total_pages > 1 && (
            <div className="flex items-center justify-between pt-2 px-1">
              <button
                type="button"
                onClick={() => {
                  setPage((p) => Math.max(1, p - 1));
                  haptic.selection();
                }}
                disabled={page <= 1}
                className="p-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 disabled:opacity-30 transition min-h-[40px] min-w-[40px] flex items-center justify-center"
              >
                {isRTL ? <ChevronRight className="w-4 h-4" /> : <ChevronLeft className="w-4 h-4" />}
              </button>
              <span className="text-xs text-slate-400">
                {page} / {data.total_pages}
              </span>
              <button
                type="button"
                onClick={() => {
                  setPage((p) => Math.min(data.total_pages, p + 1));
                  haptic.selection();
                }}
                disabled={page >= data.total_pages}
                className="p-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-300 disabled:opacity-30 transition min-h-[40px] min-w-[40px] flex items-center justify-center"
              >
                {isRTL ? <ChevronLeft className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
