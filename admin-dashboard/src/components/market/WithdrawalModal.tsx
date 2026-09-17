"use client";

import React, { useState, useEffect, useMemo } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Wallet,
  Building2,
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

interface WithdrawalModalProps {
  isOpen: boolean;
  onClose: () => void;
  availableBalance: number;
  onSuccess?: (item: CustomerWithdrawalItem) => void;
}

function validateEgyptianIban(iban: string): boolean {
  const clean = iban.replace(/\s+/g, "").toUpperCase();
  if (clean.length !== 29) return false;
  if (!clean.startsWith("EG")) return false;
  if (!/^[A-Z0-9]+$/.test(clean)) return false;

  const reordered = clean.slice(4) + clean.slice(0, 4);
  let numericStr = "";
  for (let i = 0; i < reordered.length; i++) {
    const code = reordered.charCodeAt(i);
    if (code >= 65 && code <= 90) {
      numericStr += (code - 55).toString();
    } else {
      numericStr += reordered[i];
    }
  }

  let remainder = 0;
  for (let i = 0; i < numericStr.length; i += 7) {
    const chunk = remainder.toString() + numericStr.slice(i, i + 7);
    remainder = parseInt(chunk, 10) % 97;
  }
  return remainder === 1;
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
  const { isRTL, haptic } = useTelegram();
  const queryClient = useQueryClient();

  const [destinationType, setDestinationType] = useState<WithdrawalDestinationType>("vodafone_cash");
  const [amountStr, setAmountStr] = useState<string>("");
  const [accountNumber, setAccountNumber] = useState<string>("");
  const [beneficiaryName, setBeneficiaryName] = useState<string>("");

  // Retain the same idempotency key across retries of the current submission
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() => generateIdempotencyKey());

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successItem, setSuccessItem] = useState<CustomerWithdrawalItem | null>(null);

  useEffect(() => {
    if (isOpen && !successItem) {
      // Refresh key when freshly opening modal
      setIdempotencyKey(generateIdempotencyKey());
    }
  }, [isOpen, successItem]);

  if (!isOpen) return null;

  const handleClose = () => {
    setAmountStr("");
    setAccountNumber("");
    setBeneficiaryName("");
    setError(null);
    setSuccessItem(null);
    setIdempotencyKey(generateIdempotencyKey());
    onClose();
  };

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
      if (destinationType === "vodafone_cash") {
        if (!/^01[0125][0-9]{8}$/.test(trimmed)) {
          return isRTL
            ? "رقم المحفظة غير صالح (يجب أن يتكون من 11 رقم يبدأ بـ 010 أو 011 أو 012 أو 015)"
            : "Invalid mobile wallet number (must be 11 digits starting with 010, 011, 012, or 015)";
        }
      } else if (destinationType === "instapay") {
        const isIpa = /^[a-z0-9._-]+@instapay$/i.test(trimmed);
        const isMobile = /^01[0125][0-9]{8}$/.test(trimmed);
        if (!isIpa && !isMobile) {
          return isRTL
            ? "عنوان إنستاباي غير صالح (يجب أن يكون عنوان @instapay أو رقم هاتف مكون من 11 رقم)"
            : "Invalid InstaPay address (must be @instapay handle or 11-digit mobile number)";
        }
      } else if (destinationType === "bank_account") {
        if (!validateEgyptianIban(trimmed)) {
          return isRTL
            ? "رقم الآيبان المصري غير صالح (يجب أن يتكون من 29 خانة تبدأ بـ EG ويجتاز فحص Mod-97)"
            : "Invalid Egyptian IBAN (must be 29 characters starting with EG passing Mod-97)";
        }
        if (beneficiaryName.trim().length < 3) {
          return isRTL
            ? "اسم المستفيد مطلوب للتحويل البنكي (3 أحرف على الأقل)"
            : "Beneficiary name is required for bank transfer (min 3 characters)";
        }
      }
    }

    return null;
  }, [amountStr, numericAmount, availableBalance, accountNumber, beneficiaryName, destinationType, isRTL]);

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
        beneficiary_name: destinationType === "bank_account" ? beneficiaryName.trim() : undefined,
        idempotency_key: idempotencyKey, // Preserved across retries!
      });

      haptic.notification("success");
      setSuccessItem(res);

      // Invalidate relevant React Query caches
      queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
      queryClient.invalidateQueries({ queryKey: ["market", "withdrawals"] });
      queryClient.invalidateQueries({ queryKey: ["market", "withdrawals", "active"] });

      if (onSuccess) {
        onSuccess(res);
      }
    } catch (err: any) {
      haptic.notification("error");
      setError(err?.message || (isRTL ? "فشل إرسال طلب السحب" : "Failed to submit withdrawal request"));
    } finally {
      setLoading(false);
    }
  };

  const handleQuickAmount = (val: number) => {
    const clamped = Math.min(val, Math.min(availableBalance, 5000));
    setAmountStr(clamped.toString());
    haptic.selection();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-md animate-fadeIn"
      dir={isRTL ? "rtl" : "ltr"}
    >
      <div className="relative w-full max-w-md rounded-3xl bg-slate-900 border border-white/10 p-6 shadow-2xl text-white overflow-hidden max-h-[90vh] overflow-y-auto">
        {/* Glow */}
        <div className="absolute -top-12 left-1/2 -translate-x-1/2 w-64 h-24 bg-blue-500/20 blur-3xl pointer-events-none rounded-full" />

        {/* Close Button */}
        <button
          onClick={handleClose}
          className="absolute top-4 right-4 p-2 rounded-full text-slate-400 hover:text-white bg-slate-800/60 hover:bg-slate-800 transition"
          aria-label="Close"
        >
          <X className="w-4 h-4" />
        </button>

        {successItem ? (
          <div className="text-center py-4 space-y-4">
            <div className="w-16 h-16 mx-auto rounded-full bg-emerald-500/20 border border-emerald-500/30 flex items-center justify-center text-emerald-400">
              <CheckCircle2 className="w-8 h-8" />
            </div>
            <div>
              <h3 className="text-xl font-bold text-white">
                {isRTL ? "تم إرسال طلب السحب بنجاح" : "Withdrawal Request Submitted"}
              </h3>
              <p className="text-xs text-slate-400 mt-1">
                {isRTL
                  ? "طلبك قيد المراجعة حالياً من قبل الإدارة وسيتم إشعارك فور إتمام التحويل."
                  : "Your request is currently under review and will be processed shortly."}
              </p>
            </div>

            <div className="bg-slate-800/50 border border-white/5 rounded-2xl p-4 text-xs space-y-2 text-left rtl:text-right">
              <div className="flex justify-between text-slate-300">
                <span className="text-slate-400">{isRTL ? "المعرف الداخلي" : "Request ID"}</span>
                <span className="font-mono font-bold text-white">{successItem.internal_withdrawal_id}</span>
              </div>
              <div className="flex justify-between text-slate-300">
                <span className="text-slate-400">{isRTL ? "المبلغ المطلوب" : "Amount"}</span>
                <span className="font-bold text-emerald-400">
                  {successItem.amount} {successItem.currency}
                </span>
              </div>
              <div className="flex justify-between text-slate-300">
                <span className="text-slate-400">{isRTL ? "الوجهة" : "Destination"}</span>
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
                <ArrowDownToLine className="w-6 h-6" />
              </div>
              <div>
                <h3 className="font-bold text-lg text-white">
                  {isRTL ? "سحب رصيد المحفظة" : "Withdraw Wallet Balance"}
                </h3>
                <p className="text-xs text-slate-400">
                  {isRTL
                    ? `الرصيد المتاح للسحب: ${availableBalance.toFixed(2)} ج.م`
                    : `Available to withdraw: ${availableBalance.toFixed(2)} EGP`}
                </p>
              </div>
            </div>

            {/* Destination Tabs */}
            <div className="grid grid-cols-3 gap-1.5 p-1 rounded-2xl bg-slate-800/60 border border-white/5 mb-4">
              <button
                type="button"
                onClick={() => {
                  setDestinationType("vodafone_cash");
                  haptic.selection();
                }}
                className={`flex flex-col items-center justify-center py-2 px-1 rounded-xl text-xs font-medium transition min-h-[44px] ${
                  destinationType === "vodafone_cash"
                    ? "bg-primary text-white shadow-md shadow-primary/30"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                <Smartphone className="w-4 h-4 mb-1" />
                <span>{isRTL ? "فودافون كاش" : "Vodafone Cash"}</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setDestinationType("instapay");
                  haptic.selection();
                }}
                className={`flex flex-col items-center justify-center py-2 px-1 rounded-xl text-xs font-medium transition min-h-[44px] ${
                  destinationType === "instapay"
                    ? "bg-primary text-white shadow-md shadow-primary/30"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                <Wallet className="w-4 h-4 mb-1" />
                <span>{isRTL ? "إنستاباي" : "InstaPay"}</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setDestinationType("bank_account");
                  haptic.selection();
                }}
                className={`flex flex-col items-center justify-center py-2 px-1 rounded-xl text-xs font-medium transition min-h-[44px] ${
                  destinationType === "bank_account"
                    ? "bg-primary text-white shadow-md shadow-primary/30"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                <Building2 className="w-4 h-4 mb-1" />
                <span>{isRTL ? "تحويل بنكي" : "Bank Transfer"}</span>
              </button>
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

              {/* Destination Specific Inputs */}
              <div>
                <label className="block text-xs font-semibold text-slate-300 mb-1.5">
                  {destinationType === "vodafone_cash"
                    ? isRTL
                      ? "رقم محفظة فودافون كاش (11 رقم)"
                      : "Mobile Wallet Number (11 digits)"
                    : destinationType === "instapay"
                    ? isRTL
                      ? "عنوان الدفع إنستاباي (IPA أو رقم هاتف)"
                      : "InstaPay Address (username@instapay or mobile)"
                    : isRTL
                    ? "رقم الآيبان المصري (IBAN)"
                    : "Egyptian IBAN (29 characters)"}
                </label>
                <input
                  type="text"
                  value={accountNumber}
                  onChange={(e) => setAccountNumber(e.target.value)}
                  placeholder={
                    destinationType === "vodafone_cash"
                      ? "010xxxxxxxx"
                      : destinationType === "instapay"
                      ? "username@instapay"
                      : "EGxxxxxxxxxxxxxxxxxxxxxxxxx"
                  }
                  className="w-full bg-slate-800/80 border border-white/10 rounded-2xl px-4 py-3 text-white text-sm placeholder-slate-500 focus:outline-none focus:border-primary transition min-h-[44px]"
                  required
                />
              </div>

              {destinationType === "bank_account" && (
                <div>
                  <label className="block text-xs font-semibold text-slate-300 mb-1.5">
                    {isRTL ? "اسم المستفيد ثلاثي كما في البنك" : "Beneficiary Full Name"}
                  </label>
                  <input
                    type="text"
                    value={beneficiaryName}
                    onChange={(e) => setBeneficiaryName(e.target.value)}
                    placeholder={isRTL ? "الاسم الثلاثي باللغة العربية أو الإنجليزية" : "Full legal beneficiary name"}
                    className="w-full bg-slate-800/80 border border-white/10 rounded-2xl px-4 py-3 text-white text-sm placeholder-slate-500 focus:outline-none focus:border-primary transition min-h-[44px]"
                    required
                  />
                </div>
              )}

              {/* Informational Policy Note */}
              <div className="flex items-start gap-2 bg-slate-800/40 p-3 rounded-2xl border border-white/5 text-[11px] text-slate-400">
                <Info className="w-4 h-4 text-blue-400 shrink-0 mt-0.5" />
                <p className="leading-relaxed">
                  {isRTL
                    ? "يتم التحويل خلال دقائق حتى 24 ساعة. الحد الأقصى اليومي للسحب هو 10,000 ج.م، مع فترة انتظار 15 دقيقة بين الطلبات المكتملة."
                    : "Transfers are processed within 24 hours. Daily rolling limit is 10,000 EGP, with a 15-minute cooldown between terminal requests."}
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
