"use client";

import React, { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Clock,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Loader2,
  ArrowUpRight,
  ShieldCheck,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { cancelCustomerWithdrawal } from "@/lib/api/market";
import { CustomerWithdrawalItem } from "@/types/market";

interface ActiveWithdrawalCardProps {
  withdrawal: CustomerWithdrawalItem | null;
  onCancelled?: () => void;
  isLoading?: boolean;
}

export function ActiveWithdrawalCard({
  withdrawal,
  onCancelled,
  isLoading,
}: ActiveWithdrawalCardProps) {
  const { isRTL, haptic } = useTelegram();
  const queryClient = useQueryClient();

  const [confirmOpen, setConfirmOpen] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);

  if (isLoading) {
    return (
      <div className="bg-slate-900/60 border border-white/10 rounded-3xl p-5 animate-pulse">
        <div className="h-4 bg-slate-800 rounded w-1/3 mb-3"></div>
        <div className="h-6 bg-slate-800 rounded w-1/2"></div>
      </div>
    );
  }

  if (!withdrawal) return null;

  const isActive = ["REQUESTED", "APPROVED", "PROCESSING"].includes(withdrawal.status);
  if (!isActive) return null;

  const canCancel = withdrawal.status === "REQUESTED";

  const handleCancelConfirm = async () => {
    setCancelling(true);
    setCancelError(null);
    haptic.impact("medium");

    try {
      await cancelCustomerWithdrawal(withdrawal.id);
      haptic.notification("success");
      setConfirmOpen(false);

      // Invalidate relevant React Query caches
      queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
      queryClient.invalidateQueries({ queryKey: ["market", "withdrawals"] });
      queryClient.invalidateQueries({ queryKey: ["market", "withdrawals", "active"] });

      if (onCancelled) {
        onCancelled();
      }
    } catch (err: any) {
      haptic.notification("error");
      setCancelError(err?.message || (isRTL ? "تعذر إلغاء طلب السحب" : "Failed to cancel withdrawal"));
    } finally {
      setCancelling(false);
    }
  };

  const statusBadge = () => {
    switch (withdrawal.status) {
      case "REQUESTED":
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-500/20 text-amber-400 border border-amber-500/30">
            <Clock className="w-3.5 h-3.5" />
            {isRTL ? "قيد المراجعة" : "Under Review"}
          </span>
        );
      case "APPROVED":
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-blue-500/20 text-blue-400 border border-blue-500/30">
            <ShieldCheck className="w-3.5 h-3.5" />
            {isRTL ? "تم الاعتماد" : "Approved"}
          </span>
        );
      case "PROCESSING":
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-indigo-500/20 text-indigo-400 border border-indigo-500/30">
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
            {isRTL ? "جاري التحويل" : "Processing"}
          </span>
        );
      default:
        return null;
    }
  };

  return (
    <div
      className="relative overflow-hidden rounded-3xl bg-gradient-to-b from-slate-900/90 to-slate-900/50 border border-amber-500/30 p-5 shadow-xl shadow-amber-500/5"
      dir={isRTL ? "rtl" : "ltr"}
    >
      <div className="flex items-center justify-between gap-2 mb-3">
        <div className="flex items-center gap-2">
          <div className="w-8 h-8 rounded-xl bg-amber-500/20 border border-amber-500/30 flex items-center justify-center text-amber-400">
            <ArrowUpRight className="w-4 h-4" />
          </div>
          <div>
            <h4 className="text-xs font-bold text-slate-200">
              {isRTL ? "طلب سحب نشط" : "Active Withdrawal Request"}
            </h4>
            <span className="text-[11px] font-mono text-slate-400">
              {withdrawal.internal_withdrawal_id}
            </span>
          </div>
        </div>
        {statusBadge()}
      </div>

      <div className="flex items-baseline justify-between py-2 border-y border-white/5 my-2">
        <span className="text-xs text-slate-400">{isRTL ? "المبلغ المعلق" : "Pending Amount"}</span>
        <span className="text-lg font-bold text-amber-400">
          {withdrawal.amount} {withdrawal.currency}
        </span>
      </div>

      <div className="flex items-center justify-between text-xs text-slate-400 pt-1">
        <span>{isRTL ? "الوجهة المحجوزة" : "Destination"}</span>
        <span className="font-mono text-slate-300">{withdrawal.destination_account}</span>
      </div>

      {canCancel && (
        <div className="mt-4 pt-3 border-t border-white/5">
          <button
            type="button"
            onClick={() => {
              setConfirmOpen(true);
              haptic.selection();
            }}
            className="w-full py-2.5 px-3 rounded-xl bg-rose-500/10 hover:bg-rose-500/20 border border-rose-500/30 text-rose-400 hover:text-rose-300 font-semibold text-xs transition flex items-center justify-center gap-1.5 min-h-[44px]"
          >
            <XCircle className="w-4 h-4" />
            <span>{isRTL ? "إلغاء طلب السحب واستعادة الرصيد" : "Cancel Withdrawal & Restore Balance"}</span>
          </button>
        </div>
      )}

      {/* Confirmation Modal */}
      {confirmOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm animate-fadeIn">
          <div className="w-full max-w-xs rounded-3xl bg-slate-900 border border-rose-500/30 p-5 shadow-2xl text-white space-y-4">
            <div className="w-12 h-12 mx-auto rounded-2xl bg-rose-500/20 border border-rose-500/30 flex items-center justify-center text-rose-400">
              <AlertTriangle className="w-6 h-6" />
            </div>
            <div className="text-center">
              <h4 className="font-bold text-sm text-white">
                {isRTL ? "تأكيد إلغاء السحب" : "Confirm Cancellation"}
              </h4>
              <p className="text-xs text-slate-400 mt-1">
                {isRTL
                  ? "هل أنت متأكد من رغبتك في إلغاء هذا الطلب؟ سيتم فك حجز الرصيد وإعادته لمحفظتك فوراً."
                  : "Are you sure you want to cancel? The locked funds will be immediately restored to your wallet."}
              </p>
            </div>

            {cancelError && (
              <p className="text-xs text-rose-400 bg-rose-500/10 p-2.5 rounded-xl border border-rose-500/20 text-center">
                {cancelError}
              </p>
            )}

            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setConfirmOpen(false)}
                disabled={cancelling}
                className="flex-1 py-2.5 px-3 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-300 transition min-h-[44px]"
              >
                {isRTL ? "تراجع" : "Go Back"}
              </button>
              <button
                type="button"
                onClick={handleCancelConfirm}
                disabled={cancelling}
                className="flex-1 py-2.5 px-3 rounded-xl bg-rose-600 hover:bg-rose-500 text-xs font-bold text-white transition flex items-center justify-center gap-1.5 min-h-[44px]"
              >
                {cancelling ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <span>{isRTL ? "نعم، إلغاء" : "Yes, Cancel"}</span>
                )}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
