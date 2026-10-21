"use client";

import React, { useState, useMemo } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Smartphone,
  CheckCircle2,
  AlertCircle,
  X,
  Loader2,
  ArrowDownToLine,
  Info,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { createCustomerWithdrawal } from "@/lib/api/market";
import { CustomerWithdrawalItem, WithdrawalDestinationType } from "@/types/market";
import { useModalAccessibility } from "@/lib/useModalAccessibility";
import { getIntlLocale } from "@/lib/intl";

interface WithdrawalModalProps {
  isOpen: boolean;
  onClose: () => void;
  availableBalance: number;
  onSuccess?: (item: CustomerWithdrawalItem) => void;
}

function generateIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

export function WithdrawalModal({
  isOpen,
  onClose,
  availableBalance,
  onSuccess,
}: WithdrawalModalProps) {
  const { isRTL, haptic, lang } = useTelegram();
  const queryClient = useQueryClient();
  const locale = getIntlLocale(lang);
  const formatMoney = (value: number) =>
    new Intl.NumberFormat(locale, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(Number.isFinite(value) ? value : 0);

  const [destinationType] = useState<WithdrawalDestinationType>("vodafone_cash");
  const [amountStr, setAmountStr] = useState<string>("");
  const [accountNumber, setAccountNumber] = useState<string>("");

  // Retain the same idempotency key across retries of the current submission
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() => generateIdempotencyKey());

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successItem, setSuccessItem] = useState<CustomerWithdrawalItem | null>(null);

  const handleClose = () => {
    setAmountStr("");
    setAccountNumber("");
    setError(null);
    setSuccessItem(null);
    setIdempotencyKey(generateIdempotencyKey());
    onClose();
  };

  const modalRef = useModalAccessibility<HTMLDivElement>({
    isOpen,
    onRequestClose: handleClose,
    closeOnEscape: !loading,
  });

  const numericAmount = parseFloat(amountStr) || 0;

  // Client-side UX validation helper
  const validationError = useMemo((): string | null => {
    if (!amountStr) return null;
    if (numericAmount < 50) {
      return isRTL ? "الحد الأدنى للسحب هو 50.00 ج.م" : "Minimum withdrawal amount is 50.00 EGP";
    }
    if (numericAmount > 5000) {
      return isRTL ? "الحد الأقصى للسحب لكل طلب هو 5,000.00 ج.م" : "Maximum withdrawal amount is 5,000.00 EGP";
    }
    if (numericAmount > availableBalance) {
      return isRTL ? "المبلغ المطلوب يتجاوز رصيد محفظتك المتاح" : "Amount exceeds your available balance";
    }

    if (accountNumber) {
      const trimmed = accountNumber.trim();
      if (!/^01[0125][0-9]{8}$/.test(trimmed)) {
        return isRTL
          ? "رقم المحفظة غير صالح (يجب أن يتكون من 11 رقم يبدأ بـ 010 أو 011 أو 012 أو 015)"
          : "Invalid mobile wallet number (must be 11 digits starting with 010, 011, 012, or 015)";
      }
    }

    return null;
  }, [amountStr, numericAmount, availableBalance, accountNumber, isRTL]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (validationError) return;
    if (numericAmount <= 0 || !accountNumber.trim()) return;

    setLoading(true);
    setError(null);
    haptic.impact("medium");

    try {
      const res = await createCustomerWithdrawal({
        amount: numericAmount,
        destination_type: destinationType,
        destination_account: accountNumber.trim(),
        idempotency_key: idempotencyKey,
      });
      setSuccessItem(res);
      haptic.notification("success");

      // Invalidate queries so that wallet balance and history refresh
      queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
      queryClient.invalidateQueries({ queryKey: ["market", "withdrawals"] });

      if (onSuccess) {
        onSuccess(res);
      }
    } catch (err: unknown) {
      console.error("Withdrawal error:", err);
      const msg =
        err && typeof err === "object" && "message" in err && typeof (err as { message: unknown }).message === "string"
          ? (err as { message: string }).message
          : isRTL
            ? "فشل إرسال طلب السحب"
            : "Failed to submit withdrawal request";
      setError(msg);
      haptic.notification("error");
    } finally {
      setLoading(false);
    }
  };

  const handleQuickAmount = (val: number) => {
    const clamped = Math.min(val, Math.min(availableBalance, 5000));
    setAmountStr(clamped.toString());
    haptic.selection();
  };

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-md animate-fadeIn"
      dir={isRTL ? "rtl" : "ltr"}
    >
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="withdrawal-modal-title"
        tabIndex={-1}
        className="relative w-full max-w-md rounded-3xl bg-slate-900 border border-white/10 p-6 shadow-2xl text-white outline-none overflow-hidden max-h-[90vh] overflow-y-auto"
      >
        {/* Glow */}
        <div className="absolute -top-12 left-1/2 -translate-x-1/2 w-64 h-24 bg-blue-500/20 blur-3xl pointer-events-none rounded-full" />

        {/* Close Button */}
        <button
          type="button"
          onClick={handleClose}
          className="absolute top-4 end-4 flex h-11 w-11 items-center justify-center rounded-xl border border-white/5 bg-slate-800/60 text-slate-400 hover:bg-slate-800 hover:text-white transition"
          aria-label={isRTL ? "إغلاق - Close" : "Close"}
        >
          <X className="w-4 h-4" aria-hidden="true" />
        </button>

        {successItem ? (
          <div className="text-center py-4 space-y-4">
            <div className="w-16 h-16 mx-auto rounded-full bg-emerald-500/20 border border-emerald-500/30 flex items-center justify-center text-emerald-400">
              <CheckCircle2 className="w-8 h-8" aria-hidden="true" />
            </div>
            <div>
              <h3 id="withdrawal-modal-title" className="text-xl font-bold text-white">
                {isRTL ? "تم إرسال طلب السحب بنجاح" : "Withdrawal Request Submitted"}
              </h3>
              <p className="text-xs text-slate-400 mt-1">
                {isRTL
                  ? "طلبك قيد المراجعة حالياً من قبل الإدارة وسيتم إشعارك فور إتمام التحويل لمحفظتك."
                  : "Your request is currently under review and will be transferred to your wallet shortly."}
              </p>
            </div>

            <div className="bg-slate-800/50 border border-white/5 rounded-2xl p-4 text-xs space-y-2 text-left rtl:text-right">
              <div className="flex justify-between text-slate-300">
                <span className="text-slate-400">{isRTL ? "المعرف الداخلي" : "Request ID"}</span>
                <span className="font-mono font-bold text-white">{successItem.internal_withdrawal_id}</span>
              </div>
              <div className="flex justify-between text-slate-300">
                <span className="text-slate-400">{isRTL ? "طريقة السحب" : "Method"}</span>
                <span className="text-white font-medium">
                  {isRTL ? "المحفظة الإلكترونية (كاش)" : "Mobile Wallet (Cash)"}
                </span>
              </div>
              <div className="flex justify-between text-slate-300">
                <span className="text-slate-400">{isRTL ? "المبلغ المطلوب" : "Amount"}</span>
                <span className="font-bold text-emerald-400">
                  {formatMoney(Number(successItem.amount))} {successItem.currency === "EGP" ? (isRTL ? "ج.م" : "EGP") : successItem.currency}
                </span>
              </div>
              <div className="flex justify-between text-slate-300">
                <span className="text-slate-400">{isRTL ? "رقم المحفظة" : "Wallet Number"}</span>
                <span className="font-mono text-slate-200">{successItem.destination_account}</span>
              </div>
              <div className="flex justify-between text-slate-300">
                <span className="text-slate-400">{isRTL ? "الحالة" : "Status"}</span>
                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-500/20 text-amber-400 border border-amber-500/30">
                  {successItem.status}
                </span>
              </div>
            </div>

            <button
              type="button"
              onClick={handleClose}
              className="w-full py-3.5 px-4 rounded-2xl bg-primary hover:bg-primary-hover font-bold text-white transition text-sm shadow-lg shadow-primary/25 min-h-[44px]"
            >
              {isRTL ? "حسناً، تم" : "Done"}
            </button>
          </div>
        ) : (
          <div>
            <div className="flex items-center gap-3 mb-5">
              <div className="w-12 h-12 rounded-2xl bg-blue-500/20 border border-blue-500/30 flex items-center justify-center text-blue-400">
                <ArrowDownToLine className="w-6 h-6" aria-hidden="true" />
              </div>
              <div>
                <h3 id="withdrawal-modal-title" className="font-bold text-lg text-white">
                  {isRTL ? "سحب رصيد المحفظة" : "Withdraw Wallet Balance"}
                </h3>
                <p className="text-xs text-slate-400">
                  {isRTL
                    ? `الرصيد المتاح للسحب: ${formatMoney(availableBalance)} ج.م`
                    : `Available to withdraw: ${formatMoney(availableBalance)} EGP`}
                </p>
              </div>
            </div>

            {/* Payment Method Badge/Card (Broad Mobile Wallet) */}
            <div className="p-3.5 rounded-2xl bg-slate-800/60 border border-white/5 mb-4 flex items-center justify-between">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-blue-500/20 border border-blue-500/30 flex items-center justify-center text-blue-400 shrink-0">
                  <Smartphone className="w-5 h-5" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-bold text-white">
                      {isRTL ? "المحفظة الإلكترونية (كاش)" : "Mobile Wallet (Cash)"}
                    </span>
                    <span className="px-1.5 py-0.5 rounded-md text-[10px] font-semibold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">
                      {isRTL ? "متاح" : "Active"}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    {isRTL
                      ? "فودافون كاش • أورنج كاش • اتصالات كاش • وي باي"
                      : "Vodafone Cash • Orange Cash • Etisalat Cash • WE Pay"}
                  </p>
                </div>
              </div>
            </div>

            <form onSubmit={handleSubmit} className="space-y-4">
              {/* Amount Input */}
              <div>
                <div className="flex justify-between items-center mb-1.5">
                  <label className="text-xs font-semibold text-slate-300">
                    {isRTL ? "مبلغ السحب (ج.م)" : "Amount (EGP)"}
                  </label>
                  <span className="text-[11px] text-slate-400">
                    {isRTL ? "الحدود: 50 إلى 5,000 ج.م" : "Limits: 50 – 5,000 EGP"}
                  </span>
                </div>
                <input
                  type="number"
                  inputMode="decimal"
                  min="50"
                  max="5000"
                  step="0.01"
                  value={amountStr}
                  onChange={(e) => setAmountStr(e.target.value)}
                  placeholder="0.00"
                  className="w-full bg-slate-800/80 border border-white/10 rounded-2xl px-4 py-3 text-white text-base font-bold placeholder-slate-500 focus:outline-none focus:border-primary transition min-h-[44px]"
                  required
                />

                {/* Quick Amount Chips */}
                <div className="flex gap-2 mt-2">
                  {[50, 100, 500, 1000].map((val) => (
                    <button
                      key={val}
                      type="button"
                      onClick={() => handleQuickAmount(val)}
                      disabled={val > availableBalance}
                      className="flex-1 py-1 px-2 rounded-xl bg-slate-800/60 hover:bg-slate-800 border border-white/5 text-[11px] font-semibold text-slate-300 hover:text-white disabled:opacity-40 transition min-h-[36px]"
                    >
                      +{val}
                    </button>
                  ))}
                  <button
                    type="button"
                    onClick={() => handleQuickAmount(availableBalance)}
                    disabled={availableBalance < 50}
                    className="flex-1 py-1 px-2 rounded-xl bg-blue-600/20 hover:bg-blue-600/30 border border-blue-500/30 text-[11px] font-bold text-blue-400 hover:text-blue-300 disabled:opacity-40 transition min-h-[36px]"
                  >
                    {isRTL ? "الكل" : "Max"}
                  </button>
                </div>
              </div>

              {/* Destination Input: Broad Mobile Wallet Number */}
              <div>
                <div className="flex justify-between items-center mb-1.5">
                  <label className="text-xs font-semibold text-slate-300">
                    {isRTL ? "رقم المحفظة الإلكترونية (11 رقم)" : "Mobile Wallet Number (11 digits)"}
                  </label>
                  <span className="text-[11px] text-slate-400 font-mono">
                    010 / 011 / 012 / 015
                  </span>
                </div>
                <input
                  type="tel"
                  inputMode="numeric"
                  maxLength={11}
                  value={accountNumber}
                  onChange={(e) => setAccountNumber(e.target.value.replace(/\D/g, ""))}
                  placeholder="010 / 011 / 012 / 015 (01xxxxxxxxx)"
                  className="w-full bg-slate-800/80 border border-white/10 rounded-2xl px-4 py-3 text-white text-sm placeholder-slate-500 focus:outline-none focus:border-primary transition min-h-[44px]"
                  required
                />
                <p className="text-[11px] text-slate-400 mt-1">
                  {isRTL
                    ? "يقبل جميع محافظ كاش في مصر: فودافون، أورنج، اتصالات، وي كاش والمحافظ البنكية الذكية."
                    : "Supports all Egyptian cash wallets: Vodafone, Orange, Etisalat, WE, and Smart Bank Wallets."}
                </p>
              </div>

              {/* Informational Policy Note */}
              <div className="flex items-start gap-2 bg-slate-800/40 p-3 rounded-2xl border border-white/5 text-[11px] text-slate-400">
                <Info className="w-4 h-4 text-blue-400 shrink-0 mt-0.5" />
                <p className="leading-relaxed">
                  {isRTL
                    ? "يتم التحويل لمحفظتك خلال 24 ساعة كحد أقصى. الحد اليومي للسحب 10,000 ج.م، مع فترة انتظار 15 دقيقة بين الطلبات."
                    : "Transfers to your wallet are processed within 24 hours. Daily rolling limit is 10,000 EGP, with a 15-minute cooldown between terminal requests."}
                </p>
              </div>

              {/* Validation Warning */}
              {validationError && (
                <div className="flex items-center gap-2 p-3 rounded-2xl bg-amber-500/10 border border-amber-500/20 text-amber-400 text-xs">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{validationError}</span>
                </div>
              )}

              {/* API Error */}
              {error && (
                <div className="flex items-center gap-2 p-3 rounded-2xl bg-rose-500/10 border border-rose-500/20 text-rose-400 text-xs">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{error}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={loading || !!validationError || numericAmount <= 0 || !accountNumber.trim()}
                className="w-full py-3.5 px-4 rounded-2xl bg-primary hover:bg-primary-hover font-bold text-white transition text-sm disabled:opacity-50 disabled:cursor-not-allowed shadow-lg shadow-primary/25 flex items-center justify-center gap-2 min-h-[44px]"
              >
                {loading ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>{isRTL ? "جاري الإرسال..." : "Submitting..."}</span>
                  </>
                ) : (
                  <span>{isRTL ? "تأكيد طلب السحب" : "Confirm Withdrawal"}</span>
                )}
              </button>
            </form>
          </div>
        )}
      </div>
    </div>
  );
}
