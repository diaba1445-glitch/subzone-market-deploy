"use client";

import React, { useState, useEffect, useMemo, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Wallet,
  Smartphone,
  CheckCircle2,
  AlertCircle,
  X,
  Loader2,
  ArrowUpToLine,
  RefreshCw,
  ShieldCheck,
  Check,
  Clock,
  ExternalLink,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import {
  createCustomerDeposit,
  refreshCustomerDeposit,
  cancelCustomerDeposit,
  MarketApiError,
} from "@/lib/api/market";
import {
  CustomerDepositItem,
  DepositWalletMethod,
} from "@/types/market";

interface DepositModalProps {
  isOpen: boolean;
  onClose: () => void;
  currentBalance?: number;
  onSuccess?: (item: CustomerDepositItem) => void;
  initialCooldownRemainingSeconds?: number;
  onCooldownSync?: (seconds: number) => void;
}

const PRESET_AMOUNTS = [50, 100, 200, 500, 1000];

const WALLET_PROVIDERS: Array<{
  id: DepositWalletMethod;
  nameAr: string;
  nameEn: string;
  prefixBadge: string;
  colorClass: string;
  borderActive: string;
  bgActive: string;
}> = [
  {
    id: "vf_cash",
    nameAr: "فودافون كاش",
    nameEn: "Vodafone Cash",
    prefixBadge: "010",
    colorClass: "text-red-500",
    borderActive: "border-red-500/60",
    bgActive: "bg-red-500/10",
  },
  {
    id: "or_cash",
    nameAr: "أورنج كاش",
    nameEn: "Orange Cash",
    prefixBadge: "012",
    colorClass: "text-orange-500",
    borderActive: "border-orange-500/60",
    bgActive: "bg-orange-500/10",
  },
  {
    id: "et_cash",
    nameAr: "اتصالات كاش",
    nameEn: "Etisalat Cash",
    prefixBadge: "011",
    colorClass: "text-emerald-500",
    borderActive: "border-emerald-500/60",
    bgActive: "bg-emerald-500/10",
  },
  {
    id: "cryptobot",
    nameAr: "كريبتو بوت (USDT)",
    nameEn: "CryptoBot (USDT)",
    prefixBadge: "USDT",
    colorClass: "text-cyan-400",
    borderActive: "border-cyan-500/60",
    bgActive: "bg-cyan-500/10",
  },
];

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

export function DepositModal({
  isOpen,
  onClose,
  currentBalance = 0,
  onSuccess,
  initialCooldownRemainingSeconds = 0,
  onCooldownSync,
}: DepositModalProps) {
  const { isRTL, haptic, currency, openTelegramLink, marketConfig } = useTelegram();
  const queryClient = useQueryClient();

  const [walletMethod, setWalletMethod] = useState<DepositWalletMethod>(() => {
    if (currency === "USD" && marketConfig?.cryptobot_enabled !== false) {
      return "cryptobot";
    }
    return "vf_cash";
  });
  const [amountStr, setAmountStr] = useState<string>("100");
  const [phoneNumber, setPhoneNumber] = useState<string>("");
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() => generateIdempotencyKey());

  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [cooldownRemaining, setCooldownRemaining] = useState<number>(initialCooldownRemainingSeconds ?? 0);
  const isSubmittingRef = useRef<boolean>(false);
  // In-flight active deposit
  const [activeDeposit, setActiveDeposit] = useState<CustomerDepositItem | null>(null);
  const [isCompleted, setIsCompleted] = useState(false);

  useEffect(() => {
    if (initialCooldownRemainingSeconds !== undefined && initialCooldownRemainingSeconds > 0) {
      setCooldownRemaining(initialCooldownRemainingSeconds);
    }
  }, [initialCooldownRemainingSeconds]);

  // Live 1-second countdown timer for cooldown
  useEffect(() => {
    if (cooldownRemaining <= 0) return;
    const interval = setInterval(() => {
      setCooldownRemaining((prev) => {
        const next = prev <= 1 ? 0 : prev - 1;
        if (onCooldownSync) onCooldownSync(next);
        return next;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [cooldownRemaining, onCooldownSync]);

  const formatCountdown = (seconds: number) => {
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}`;
  };

  // Bounded polling tracker
  const pollCountRef = useRef(0);
  const pollTimerRef = useRef<NodeJS.Timeout | null>(null);

  const numericAmount = parseFloat(amountStr) || 0;

  // Cleanup polling on unmount or close
  useEffect(() => {
    return () => {
      if (pollTimerRef.current) {
        clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (isOpen && !activeDeposit) {
      setIdempotencyKey(generateIdempotencyKey());
      if (currency === "USD" && marketConfig?.cryptobot_enabled !== false) {
        setWalletMethod("cryptobot");
      }
    }
  }, [isOpen, activeDeposit, currency, marketConfig?.cryptobot_enabled]);

  // Bounded polling effect when active deposit is pending
  useEffect(() => {
    if (!activeDeposit || activeDeposit.status !== "PENDING" || isCompleted) {
      if (pollTimerRef.current) {
        clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      return;
    }

    pollCountRef.current = 0;
    const interval = setInterval(async () => {
      pollCountRef.current += 1;
      if (pollCountRef.current > 20) {
        // Stop polling after 80s (20 * 4s)
        clearInterval(interval);
        return;
      }

      try {
        const updated = await refreshCustomerDeposit(activeDeposit.id);
        setActiveDeposit(updated);
        if (updated.status === "COMPLETED") {
          clearInterval(interval);
          setIsCompleted(true);
          haptic.notification("success");
          queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
          queryClient.invalidateQueries({ queryKey: ["market", "wallet", "history"] });
          if (onSuccess) onSuccess(updated);
        } else if (updated.status === "FAILED" || updated.status === "CANCELLED") {
          clearInterval(interval);
          setError(isRTL ? "فشلت عملية الإيداع أو تم إلغاؤها" : "Deposit failed or was cancelled");
          haptic.notification("error");
        }
      } catch {
        // Safe degrade during polling
      }
    }, 4000);

    pollTimerRef.current = interval;

    return () => {
      clearInterval(interval);
    };
  }, [activeDeposit, isCompleted, haptic, isRTL, onSuccess, queryClient]);

  const isCrypto = walletMethod === "cryptobot";
  const fxRate = marketConfig?.effective_usd_to_egp_rate ? Number(marketConfig.effective_usd_to_egp_rate) : 50;
  const payableUsdt = (numericAmount / (fxRate > 0 ? fxRate : 50)).toFixed(2);

  // Client validation
  const validationError = useMemo((): string | null => {
    if (!amountStr) return isRTL ? "يرجى تحديد المبلغ" : "Please specify an amount";
    if (numericAmount < 5) {
      return isRTL ? "الحد الأدنى للإيداع هو 5.00 ج.م" : "Minimum deposit is 5.00 EGP";
    }
    if (numericAmount > 10000) {
      return isRTL ? "الحد الأقصى للإيداع هو 10,000.00 ج.م" : "Maximum deposit is 10,000.00 EGP";
    }
    if (!isCrypto && phoneNumber) {
      const clean = phoneNumber.trim().replace(/\D/g, "");
      if (!/^01[0125][0-9]{8}$/.test(clean)) {
        return isRTL
          ? "رقم المحفظة يجب أن يتكون من 11 رقم ويبدأ بـ 01"
          : "Wallet phone must be 11 digits starting with 01";
      }
    }
    return null;
  }, [amountStr, numericAmount, phoneNumber, isCrypto, isRTL]);

  const handleClose = () => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    setAmountStr("100");
    setPhoneNumber("");
    setError(null);
    setActiveDeposit(null);
    setIsCompleted(false);
    setIdempotencyKey(generateIdempotencyKey());
    onClose();
  };

  const handlePresetClick = (val: number) => {
    setAmountStr(String(val));
    haptic.selection();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (cooldownRemaining > 0 || isSubmittingRef.current) return;
    if (validationError || numericAmount < 5 || (!isCrypto && !phoneNumber.trim())) return;

    isSubmittingRef.current = true;
    setLoading(true);
    setError(null);
    haptic.impact("medium");

    try {
      const cleanPhone = isCrypto ? "CRYPTOBOT" : phoneNumber.trim().replace(/\D/g, "");
      const res = await createCustomerDeposit({
        amount: numericAmount,
        wallet_method: walletMethod,
        wallet_number: cleanPhone,
        idempotency_key: idempotencyKey,
      });

      const nextCooldown = res.cooldown_remaining_seconds ?? 120;
      setCooldownRemaining(nextCooldown);
      if (onCooldownSync) onCooldownSync(nextCooldown);

      setActiveDeposit(res);
      queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
      queryClient.invalidateQueries({ queryKey: ["market", "wallet", "history"] });

      if (res.pay_url) {
        openTelegramLink(res.pay_url);
      }

      if (res.status === "COMPLETED") {
        setIsCompleted(true);
        haptic.notification("success");
        if (onSuccess) onSuccess(res);
      } else {
        haptic.impact("light");
      }
    } catch (err: unknown) {
      haptic.notification("error");
      if (err instanceof MarketApiError) {
        if (err.status === 429) {
          const retrySecs = err.retryAfterSeconds || 120;
          setCooldownRemaining(retrySecs);
          if (onCooldownSync) onCooldownSync(retrySecs);
          queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
          setError(
            isRTL
              ? `لا يمكن تكرار العملية إلا بعد مرور ${formatCountdown(retrySecs)}`
              : `Please wait ${formatCountdown(retrySecs)} before creating another deposit request.`
          );
        } else if (err.status === 409) {
          // GAP-05: Existing PENDING deposit
          setError(
            isRTL
              ? "لديك طلب إيداع قيد الانتظار بالفعل. يرجى الانتظار حتى تتم معالجته قبل إنشاء طلب جديد."
              : "You already have a pending deposit. Please wait for it to be processed before creating another."
          );
        } else if (
          err.status === 422 &&
          (err.message.toLowerCase().includes("cap") ||
            err.message.toLowerCase().includes("limit") ||
            err.message.toLowerCase().includes("daily") ||
            err.message.toLowerCase().includes("24"))
        ) {
          // GAP-15: Rolling 24h deposit cap
          setError(
            isRTL
              ? "تم الوصول إلى الحد الأقصى للإيداع. لقد وصلت إلى الحد اليومي للإيداع خلال الـ 24 ساعة الماضية."
              : "Daily deposit limit reached. You have reached the maximum deposit limit for the last 24 hours."
          );
        } else {
          setError(err.message || (isRTL ? "فشل بدء عملية الإيداع" : "Failed to initiate deposit"));
        }
      } else {
        setError(isRTL ? "فشل بدء عملية الإيداع" : "Failed to initiate deposit");
      }
    } finally {
      setLoading(false);
      isSubmittingRef.current = false;
    }
  };

  const handleManualRefresh = async () => {
    if (!activeDeposit || refreshing) return;
    setRefreshing(true);
    haptic.impact("light");
    try {
      const updated = await refreshCustomerDeposit(activeDeposit.id);
      setActiveDeposit(updated);
      if (updated.status === "COMPLETED") {
        setIsCompleted(true);
        haptic.notification("success");
        queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
        queryClient.invalidateQueries({ queryKey: ["market", "wallet", "history"] });
        if (onSuccess) onSuccess(updated);
      } else if (updated.status === "FAILED" || updated.status === "CANCELLED") {
        const reason = updated.failure_reason;
        setError(
          reason
            ? isRTL
              ? `فشلت عملية الإيداع: ${reason}`
              : `Deposit failed: ${reason}`
            : isRTL
            ? "فشلت عملية الإيداع أو تم إلغاؤها"
            : "Deposit failed or cancelled"
        );
      }
    } catch (err: any) {
      setError(err?.message || "Failed to check status");
    } finally {
      setRefreshing(false);
    }
  };

  const handleCancelDeposit = async () => {
    if (!activeDeposit || cancelling) return;
    setCancelling(true);
    haptic.impact("medium");
    try {
      await cancelCustomerDeposit(activeDeposit.id);
      setActiveDeposit(null);
      setError(null);
      handleClose();
    } catch (err: any) {
      setError(err?.message || "Failed to cancel deposit");
    } finally {
      setCancelling(false);
    }
  };

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-md animate-in fade-in duration-200">
      <div
        dir={isRTL ? "rtl" : "ltr"}
        className="relative w-full max-w-md overflow-hidden rounded-3xl bg-slate-900 border border-white/10 shadow-2xl p-6 text-white max-h-[90vh] flex flex-col justify-between"
      >
        {/* Header */}
        <div className="flex items-center justify-between pb-3 border-b border-white/10">
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 rounded-xl bg-emerald-500/20 text-emerald-400 flex items-center justify-center">
              <ArrowUpToLine className="w-4 h-4" />
            </div>
            <div>
              <h2 className="text-base font-bold">
                {isRTL ? "إيداع رصيد بالمحفظة" : "Deposit Funds"}
              </h2>
              <span className="text-[10px] text-slate-400">
                {isRTL ? "فودافون كاش • أورنج • اتصالات" : "Vodafone • Orange • Etisalat"}
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={handleClose}
            className="w-8 h-8 rounded-full bg-slate-800 hover:bg-slate-700 flex items-center justify-center text-slate-400 hover:text-white transition"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Content Body */}
        <div className="py-4 space-y-4 overflow-y-auto pr-1">
          {/* Success Screen */}
          {isCompleted ? (
            <div className="py-8 text-center space-y-4">
              <div className="w-16 h-16 rounded-full bg-emerald-500/20 text-emerald-400 flex items-center justify-center mx-auto ring-8 ring-emerald-500/10 animate-bounce">
                <CheckCircle2 className="w-8 h-8" />
              </div>
              <div className="space-y-1">
                <h3 className="text-lg font-bold text-white">
                  {isRTL ? "تم الإيداع بنجاح!" : "Deposit Confirmed!"}
                </h3>
                <p className="text-xs text-slate-300">
                  {isRTL
                    ? `تم إضافة ${Number(activeDeposit?.amount ?? numericAmount).toFixed(2)} ج.م إلى رصيدك المتاح.`
                    : `${Number(activeDeposit?.amount ?? numericAmount).toFixed(2)} EGP has been added to your wallet.`}
                </p>
              </div>

              <div className="p-4 rounded-2xl bg-slate-800/60 border border-white/5 text-xs text-slate-300 space-y-2 text-left rtl:text-right font-mono">
                <div className="flex justify-between">
                  <span className="text-slate-400">{isRTL ? "رقم العملية" : "Deposit ID"}:</span>
                  <span className="font-bold text-white">{activeDeposit?.internal_deposit_id}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">{isRTL ? "المبلغ" : "Amount"}:</span>
                  <span className="font-bold text-emerald-400">+{Number(activeDeposit?.amount ?? numericAmount).toFixed(2)} EGP</span>
                </div>
              </div>

              <button
                type="button"
                onClick={handleClose}
                className="w-full py-3 rounded-2xl bg-emerald-600 hover:bg-emerald-500 font-bold text-sm text-white transition shadow-lg shadow-emerald-600/30"
              >
                {isRTL ? "إغلاق ومتابعة التسوق" : "Done & Back to Store"}
              </button>
            </div>
          ) : activeDeposit && activeDeposit.status === "PENDING" ? (
            /* Pending Authorization State */
            <div className="py-4 space-y-4">
              <div className="p-4 rounded-2xl bg-blue-500/10 border border-blue-500/20 space-y-3">
                <div className="flex items-center gap-2 text-blue-400 text-xs font-bold">
                  <Loader2 className="w-4 h-4 animate-spin" />
                  <span>{isRTL ? "بانتظار تأكيد الدفع على هاتفك..." : "Awaiting USSD Authorization..."}</span>
                </div>
                <p className="text-xs text-slate-300 leading-relaxed">
                  {activeDeposit.instruction ||
                    (isRTL
                      ? `تم إرسال طلب الدفع بقيمة ${activeDeposit.amount} ج.م إلى محفظتك. يرجى كتابة الرقم السري على هاتفك لتأكيد التحويل.`
                      : `A payment request of ${activeDeposit.amount} EGP has been dispatched to your mobile. Please enter your PIN on your phone to authorize.`)}
                </p>
              </div>

              <div className="p-4 rounded-2xl bg-slate-800/60 border border-white/5 text-xs text-slate-300 space-y-2 font-mono">
                <div className="flex justify-between">
                  <span className="text-slate-400">{isRTL ? "المبلغ" : "Amount"}:</span>
                  <span className="font-bold text-white">{Number(activeDeposit.amount).toFixed(2)} EGP</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-400">{isRTL ? "الشبكة" : "Network"}:</span>
                  <span className="font-bold text-white">{activeDeposit.wallet_method.toUpperCase()}</span>
                </div>
                {activeDeposit.wallet_method === "cryptobot" ? (
                  <>
                    {activeDeposit.deposit_amount_crypto && (
                      <div className="flex justify-between">
                        <span className="text-slate-400">{isRTL ? "المبلغ بالـ USDT" : "USDT Amount"}:</span>
                        <span className="font-bold text-cyan-400 font-mono">
                          {activeDeposit.deposit_amount_crypto} {activeDeposit.crypto_asset || "USDT"}
                        </span>
                      </div>
                    )}
                    {activeDeposit.exchange_rate_snapshot && (
                      <div className="flex justify-between">
                        <span className="text-slate-400">{isRTL ? "سعر الصرف" : "Exchange Rate"}:</span>
                        <span className="font-bold text-white font-mono">
                          {activeDeposit.exchange_rate_snapshot} EGP
                        </span>
                      </div>
                    )}
                  </>
                ) : (
                  <div className="flex justify-between">
                    <span className="text-slate-400">{isRTL ? "رقم المحفظة" : "Wallet Phone"}:</span>
                    <span className="font-bold text-white">***{activeDeposit.wallet_number_last4}</span>
                  </div>
                )}
              </div>

              {activeDeposit.pay_url && (
                <button
                  type="button"
                  onClick={() => {
                    haptic.impact("medium");
                    openTelegramLink(activeDeposit.pay_url!);
                  }}
                  className="w-full py-3 px-4 rounded-2xl bg-cyan-600 hover:bg-cyan-500 font-bold text-xs text-white transition flex items-center justify-center gap-1.5 shadow-lg shadow-cyan-600/30"
                >
                  <ExternalLink className="w-4 h-4" />
                  <span>{isRTL ? "فتح رابط الدفع في كريبتو بوت (CryptoBot)" : "Open CryptoBot Invoice"}</span>
                </button>
              )}

              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={handleManualRefresh}
                  disabled={refreshing}
                  className="flex-1 py-3 px-4 rounded-2xl bg-blue-600 hover:bg-blue-500 font-bold text-xs text-white transition flex items-center justify-center gap-1.5 disabled:opacity-50"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${refreshing ? "animate-spin" : ""}`} />
                  <span>{isRTL ? "التحقق من الدفع الآن" : "Check Status Now"}</span>
                </button>
                <button
                  type="button"
                  onClick={handleCancelDeposit}
                  disabled={cancelling}
                  className="py-3 px-4 rounded-2xl bg-slate-800 hover:bg-slate-700 font-bold text-xs text-rose-400 transition disabled:opacity-50"
                >
                  {isRTL ? "إلغاء الطلب" : "Cancel"}
                </button>
              </div>
            </div>
          ) : (
            /* Input / Creation Form */
            <form onSubmit={handleSubmit} className="space-y-4">
              {error && (
                <div className="p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 flex items-center gap-2 text-rose-400 text-xs">
                  <AlertCircle className="w-4 h-4 shrink-0" />
                  <span>{error}</span>
                </div>
              )}

              {/* Active Cooldown Banner */}
              {cooldownRemaining > 0 && (
                <div className="p-3.5 rounded-2xl bg-amber-500/10 border border-amber-500/20 flex items-center gap-2.5 text-amber-300 text-xs">
                  <Clock className="w-4 h-4 shrink-0 text-amber-400 animate-pulse" />
                  <div className="flex-1">
                    <span className="font-bold block">
                      {isRTL ? "فترة انتظار نشطة" : "Cooldown Active"}
                    </span>
                    <span className="text-[11px] text-amber-300/80">
                      {isRTL
                        ? `حاول مجدداً خلال ${formatCountdown(cooldownRemaining)} قبل إنشاء طلب إيداع جديد.`
                        : `Please wait ${formatCountdown(cooldownRemaining)} before creating another deposit request.`}
                    </span>
                  </div>
                </div>
              )}

              {/* Amount Selection */}
              <div className="space-y-2">
                <label className="text-xs font-semibold text-slate-300 block">
                  {isRTL ? "المبلغ المراد إيداعه (ج.م)" : "Deposit Amount (EGP)"}
                </label>
                {/* Preset Pills */}
                <div className="grid grid-cols-5 gap-1.5">
                  {PRESET_AMOUNTS.map((amt) => {
                    const active = numericAmount === amt;
                    return (
                      <button
                        key={amt}
                        type="button"
                        onClick={() => handlePresetClick(amt)}
                        className={`py-2 px-1 rounded-xl text-xs font-bold transition ${
                          active
                            ? "bg-emerald-500 text-slate-950 shadow-md shadow-emerald-500/20"
                            : "bg-slate-800/80 text-slate-300 hover:bg-slate-800 hover:text-white"
                        }`}
                      >
                        {amt}
                      </button>
                    );
                  })}
                </div>

                {/* Custom numeric input */}
                <div className="relative">
                  <input
                    type="number"
                    min="5"
                    max="10000"
                    step="1"
                    value={amountStr}
                    onChange={(e) => setAmountStr(e.target.value)}
                    placeholder={isRTL ? "أو أدخل مبلغ آخر..." : "Or enter custom amount..."}
                    className="w-full px-4 py-3 rounded-2xl bg-slate-800/90 border border-white/10 text-white placeholder-slate-500 text-sm font-bold focus:outline-none focus:border-emerald-500/50 transition font-mono"
                  />
                  <span className="absolute top-1/2 -translate-y-1/2 ltr:right-4 rtl:left-4 text-xs font-bold text-slate-400">
                    EGP
                  </span>
                </div>
              </div>

              {/* Provider / Network Selection */}
              <div className="space-y-2">
                <label className="text-xs font-semibold text-slate-300 block">
                  {isRTL ? "شبكة المحفظة الإلكترونية" : "Mobile Wallet Network"}
                </label>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {WALLET_PROVIDERS.filter((prov) => {
                    if (prov.id === "cryptobot") return marketConfig?.cryptobot_enabled !== false;
                    return marketConfig?.sha7nawy_active ?? (marketConfig?.sha7nawy_enabled !== false);
                  }).map((prov) => {
                    const isSelected = walletMethod === prov.id;
                    return (
                      <button
                        key={prov.id}
                        type="button"
                        onClick={() => {
                          setWalletMethod(prov.id);
                          haptic.selection();
                        }}
                        className={`p-3 rounded-2xl border text-center transition flex flex-col items-center gap-1 min-h-[64px] ${
                          isSelected
                            ? `${prov.borderActive} ${prov.bgActive} shadow-lg shadow-black/40`
                            : "border-white/5 bg-slate-800/50 hover:bg-slate-800 text-slate-400 hover:text-white"
                        }`}
                      >
                        {prov.id === "cryptobot" ? (
                          <ShieldCheck className={`w-4 h-4 ${isSelected ? prov.colorClass : "text-cyan-400"}`} />
                        ) : (
                          <Smartphone className={`w-4 h-4 ${isSelected ? prov.colorClass : ""}`} />
                        )}
                        <span className="text-[11px] font-bold block truncate w-full">
                          {isRTL ? prov.nameAr : prov.nameEn}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* CryptoBot Info OR Phone Number Input */}
              {isCrypto ? (
                <div className="p-3.5 rounded-2xl bg-cyan-950/40 border border-cyan-500/30 space-y-2">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-slate-200 font-medium flex items-center gap-1.5">
                      <ShieldCheck className="w-4 h-4 text-cyan-400" />
                      <span>{isRTL ? "إيداع فوري عبر CryptoBot" : "Instant Deposit via CryptoBot"}</span>
                    </span>
                    <span className="font-bold font-mono text-cyan-300 text-xs px-2.5 py-0.5 rounded-full bg-cyan-500/20 border border-cyan-500/30">
                      {payableUsdt ? `${payableUsdt} USDT` : "USDT"}
                    </span>
                  </div>
                  <p className="text-[11px] text-slate-300 leading-relaxed">
                    {isRTL
                      ? `سيتم تحويلك إلى بوت CryptoBot لإيداع ما يعادل ${numericAmount} ج.م بعملة USDT.`
                      : `You will be redirected to CryptoBot on Telegram to deposit the USDT equivalent of ${numericAmount} EGP.`}
                  </p>
                </div>
              ) : (
                <div className="space-y-2">
                  <label className="text-xs font-semibold text-slate-300 block">
                    {isRTL ? "رقم محفظة الهاتف (11 رقم)" : "11-Digit Mobile Number"}
                  </label>
                  <div className="relative">
                    <input
                      type="tel"
                      inputMode="numeric"
                      maxLength={11}
                      value={phoneNumber}
                      onChange={(e) => setPhoneNumber(e.target.value)}
                      placeholder="01xxxxxxxxx"
                      className="w-full px-4 py-3 rounded-2xl bg-slate-800/90 border border-white/10 text-white placeholder-slate-500 text-sm font-bold focus:outline-none focus:border-emerald-500/50 transition font-mono tracking-wider"
                    />
                    <div className="absolute top-1/2 -translate-y-1/2 ltr:right-4 rtl:left-4 text-[10px] font-bold text-slate-500">
                      EG
                    </div>
                  </div>
                  <span className="text-[10px] text-slate-400 block">
                    {isRTL
                      ? "يُستخدم الرقم حصرياً لإرسال طلب الموافقة وتأكيد السحب من محفظتك."
                      : "Used solely to send the payment approval prompt to your mobile."}
                  </span>
                </div>
              )}

              {/* Validation Warning */}
              {validationError && (
                <div className="text-[11px] text-amber-400/90 flex items-center gap-1.5">
                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  <span>{validationError}</span>
                </div>
              )}

              {/* Submit Button */}
              <button
                type="submit"
                disabled={loading || cooldownRemaining > 0 || !!validationError || (!isCrypto && !phoneNumber.trim())}
                className="w-full py-3.5 px-4 rounded-2xl bg-gradient-to-r from-emerald-600 to-teal-500 hover:from-emerald-500 hover:to-teal-400 font-bold text-white text-sm transition shadow-lg shadow-emerald-600/30 flex items-center justify-center gap-2 min-h-[44px] disabled:opacity-40 disabled:cursor-not-allowed mt-4"
              >
                {loading ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>{isRTL ? "جاري الإرسال..." : "Processing..."}</span>
                  </>
                ) : cooldownRemaining > 0 ? (
                  <>
                    <Clock className="w-4 h-4 animate-pulse text-amber-300" />
                    <span className="font-mono">
                      {isRTL
                        ? `حاول مجدداً خلال ${formatCountdown(cooldownRemaining)}`
                        : `Try again in ${formatCountdown(cooldownRemaining)}`}
                    </span>
                  </>
                ) : (
                  <>
                    <ArrowUpToLine className="w-4 h-4" />
                    <span>
                      {isRTL
                        ? `إيداع ${numericAmount > 0 ? numericAmount.toFixed(2) : "0.00"} ج.م`
                        : `Deposit ${numericAmount > 0 ? numericAmount.toFixed(2) : "0.00"} EGP`}
                    </span>
                  </>
                )}
              </button>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
