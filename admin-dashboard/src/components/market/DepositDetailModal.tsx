"use client";

import React, { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  X,
  ArrowDownLeft,
  CheckCircle2,
  Clock,
  AlertCircle,
  XCircle,
  RefreshCw,
  Loader2,
  Smartphone,
  Hash,
  CalendarClock,
  BadgeCheck,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { CustomerDepositItem } from "@/types/market";
import {
  refreshCustomerDeposit,
  cancelCustomerDeposit,
  MarketApiError,
} from "@/lib/api/market";

interface DepositDetailModalProps {
  deposit: CustomerDepositItem | null;
  onClose: () => void;
}

const WALLET_LABELS: Record<string, { en: string; ar: string }> = {
  vf_cash: { en: "Vodafone Cash", ar: "فودافون كاش" },
  or_cash: { en: "Orange Cash", ar: "أورنج كاش" },
  et_cash: { en: "Etisalat Cash", ar: "اتصالات كاش" },
};

export function DepositDetailModal({ deposit, onClose }: DepositDetailModalProps) {
  const { isRTL, haptic } = useTelegram();
  const queryClient = useQueryClient();
  const [refreshing, setRefreshing] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [localDeposit, setLocalDeposit] = useState<CustomerDepositItem | null>(deposit);
  const [error, setError] = useState<string | null>(null);

  // Sync when outer deposit prop changes (e.g. user opens a different deposit)
  React.useEffect(() => {
    setLocalDeposit(deposit);
    setError(null);
  }, [deposit]);

  if (!localDeposit) return null;

  const isOpen = !!deposit;
  const status = localDeposit.status;
  const isPending = status === "PENDING";
  const isCompleted = status === "COMPLETED";
  const isFailed = status === "FAILED" || status === "CANCELLED";
  const walletLabel = WALLET_LABELS[localDeposit.wallet_method] ?? {
    en: localDeposit.wallet_method,
    ar: localDeposit.wallet_method,
  };

  const fmtDate = (iso: string | null | undefined) => {
    if (!iso) return "—";
    return new Date(iso).toLocaleString(isRTL ? "ar-EG" : "en-US", {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  };

  const invalidateQueries = () => {
    queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
    queryClient.invalidateQueries({ queryKey: ["market", "deposits"] });
  };

  const handleRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    setError(null);
    haptic.impact("light");
    try {
      const updated = await refreshCustomerDeposit(localDeposit.id);
      setLocalDeposit(updated);
      invalidateQueries();
      haptic.notification("success");
    } catch (e) {
      const msg =
        e instanceof MarketApiError
          ? e.message
          : (e as Error).message ?? "Failed to refresh";
      setError(typeof msg === "string" ? msg : JSON.stringify(msg));
      haptic.notification("error");
    } finally {
      setRefreshing(false);
    }
  };

  const handleCancel = async () => {
    if (cancelling) return;
    setCancelling(true);
    setError(null);
    haptic.impact("medium");
    try {
      const updated = await cancelCustomerDeposit(localDeposit.id);
      setLocalDeposit(updated);
      invalidateQueries();
      haptic.notification("success");
    } catch (e) {
      const msg =
        e instanceof MarketApiError
          ? e.message
          : (e as Error).message ?? "Failed to cancel";
      setError(typeof msg === "string" ? msg : JSON.stringify(msg));
      haptic.notification("error");
    } finally {
      setCancelling(false);
    }
  };

  if (!isOpen) return null;

  return (
    /* Backdrop */
    <div
      className="fixed inset-0 z-50 flex items-end justify-center"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      {/* Dim overlay */}
      <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />

      {/* Sheet */}
      <div
        className="relative w-full max-w-sm rounded-t-3xl bg-slate-900 border border-white/10 shadow-2xl pb-8 pt-2 px-5 z-10"
        dir={isRTL ? "rtl" : "ltr"}
      >
        {/* Drag handle */}
        <div className="w-10 h-1 bg-white/20 rounded-full mx-auto mb-4" />

        {/* Header */}
        <div className="flex items-center justify-between mb-5">
          <div className="flex items-center gap-2">
            {isCompleted ? (
              <div className="w-9 h-9 rounded-2xl bg-emerald-500/20 flex items-center justify-center">
                <CheckCircle2 className="w-5 h-5 text-emerald-400" />
              </div>
            ) : isPending ? (
              <div className="w-9 h-9 rounded-2xl bg-amber-500/20 flex items-center justify-center">
                <Clock className="w-5 h-5 text-amber-400 animate-pulse" />
              </div>
            ) : (
              <div className="w-9 h-9 rounded-2xl bg-rose-500/20 flex items-center justify-center">
                <AlertCircle className="w-5 h-5 text-rose-400" />
              </div>
            )}
            <div>
              <p className="text-sm font-bold text-white">
                {isRTL ? "تفاصيل الإيداع" : "Deposit Details"}
              </p>
              <p className="text-[10px] text-slate-400 font-mono">{localDeposit.internal_deposit_id}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="w-8 h-8 rounded-full bg-slate-800 flex items-center justify-center text-slate-400 hover:text-white transition"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Status Badge */}
        <div className="flex justify-center mb-5">
          <span
            className={`px-4 py-1.5 rounded-full text-xs font-bold border ${
              isCompleted
                ? "bg-emerald-500/20 text-emerald-400 border-emerald-500/30"
                : isPending
                ? "bg-amber-500/20 text-amber-400 border-amber-500/30"
                : "bg-rose-500/20 text-rose-400 border-rose-500/30"
            }`}
          >
            {isCompleted
              ? isRTL ? "مكتمل ✓" : "Completed ✓"
              : isPending
              ? isRTL ? "قيد المراجعة..." : "Pending..."
              : isRTL ? (status === "CANCELLED" ? "ملغى" : "فشل") : (status === "CANCELLED" ? "Cancelled" : "Failed")}
          </span>
        </div>

        {/* Amount */}
        <div className="flex flex-col items-center justify-center mb-6">
          <span className="text-4xl font-black text-white">
            +{Number(localDeposit.amount).toFixed(2)}
          </span>
          <span className="text-base font-bold text-slate-400 mt-0.5">{localDeposit.currency}</span>
        </div>

        {/* Details Grid */}
        <div className="space-y-2.5 mb-5">
          {/* Wallet Method */}
          <div className="flex items-center gap-3 p-3 rounded-2xl bg-slate-800/60 border border-white/5">
            <Smartphone className="w-4 h-4 text-slate-400 shrink-0" />
            <div className="flex-1 min-w-0">
              <span className="text-[10px] text-slate-500 block">{isRTL ? "طريقة الدفع" : "Payment Method"}</span>
              <span className="text-xs font-semibold text-white truncate">
                {isRTL ? walletLabel.ar : walletLabel.en}
                {localDeposit.wallet_number_last4 && (
                  <span className="text-slate-400 font-mono ml-1.5">(••• {localDeposit.wallet_number_last4})</span>
                )}
              </span>
            </div>
          </div>

          {/* Created at */}
          <div className="flex items-center gap-3 p-3 rounded-2xl bg-slate-800/60 border border-white/5">
            <CalendarClock className="w-4 h-4 text-slate-400 shrink-0" />
            <div className="flex-1 min-w-0">
              <span className="text-[10px] text-slate-500 block">{isRTL ? "وقت الطلب" : "Requested At"}</span>
              <span className="text-xs font-semibold text-white">{fmtDate(localDeposit.created_at)}</span>
            </div>
          </div>

          {/* Completed at (if applicable) */}
          {localDeposit.completed_at && (
            <div className="flex items-center gap-3 p-3 rounded-2xl bg-emerald-500/10 border border-emerald-500/20">
              <BadgeCheck className="w-4 h-4 text-emerald-400 shrink-0" />
              <div className="flex-1 min-w-0">
                <span className="text-[10px] text-emerald-500/70 block">{isRTL ? "وقت الإتمام" : "Completed At"}</span>
                <span className="text-xs font-semibold text-emerald-300">{fmtDate(localDeposit.completed_at)}</span>
              </div>
            </div>
          )}

          {/* Failure reason (if applicable) */}
          {isFailed && localDeposit.failure_reason && (
            <div className="flex items-start gap-3 p-3 rounded-2xl bg-rose-500/10 border border-rose-500/20">
              <XCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
              <div className="flex-1 min-w-0">
                <span className="text-[10px] text-rose-400/70 block">{isRTL ? "سبب الرفض" : "Failure Reason"}</span>
                <span className="text-xs text-rose-300">{localDeposit.failure_reason}</span>
              </div>
            </div>
          )}

          {/* Pending instruction */}
          {isPending && localDeposit.instruction && (
            <div className="flex items-start gap-3 p-3 rounded-2xl bg-amber-500/10 border border-amber-500/20">
              <Smartphone className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
              <p className="text-xs text-amber-300 leading-relaxed">{localDeposit.instruction}</p>
            </div>
          )}
        </div>

        {/* Error */}
        {error && (
          <div className="mb-4 p-3 rounded-2xl bg-rose-500/10 border border-rose-500/20 flex items-center gap-2">
            <AlertCircle className="w-4 h-4 text-rose-400 shrink-0" />
            <p className="text-xs text-rose-300">{error}</p>
          </div>
        )}

        {/* Actions for PENDING */}
        {isPending && (
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={handleRefresh}
              disabled={refreshing || cancelling}
              className="py-3 rounded-2xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs flex items-center justify-center gap-1.5 transition disabled:opacity-50"
            >
              {refreshing ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <RefreshCw className="w-4 h-4" />
              )}
              {isRTL ? "تحديث الحالة" : "Refresh Status"}
            </button>
            <button
              type="button"
              onClick={handleCancel}
              disabled={cancelling || refreshing}
              className="py-3 rounded-2xl bg-slate-800 hover:bg-slate-700 text-slate-300 font-bold text-xs flex items-center justify-center gap-1.5 border border-white/10 transition disabled:opacity-50"
            >
              {cancelling ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <XCircle className="w-4 h-4" />
              )}
              {isRTL ? "إلغاء الطلب" : "Cancel"}
            </button>
          </div>
        )}

        {/* Close button for terminal states */}
        {!isPending && (
          <button
            type="button"
            onClick={onClose}
            className="w-full py-3 rounded-2xl bg-slate-800 hover:bg-slate-700 text-slate-300 font-bold text-xs border border-white/10 transition"
          >
            {isRTL ? "إغلاق" : "Close"}
          </button>
        )}
      </div>
    </div>
  );
}
