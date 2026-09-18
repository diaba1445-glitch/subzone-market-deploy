"use client";

import React, { useState, useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { MarketProduct, MarketCheckoutResult, CustomerWalletInfo } from "@/types/market";
import { checkoutMarket, getCustomerWallet } from "@/lib/api/market";
import { useTelegram } from "@/context/TelegramContext";
import {
  X,
  Smartphone,
  ShieldCheck,
  AlertCircle,
  Loader2,
  CheckCircle2,
  Lock,
  Wallet,
} from "lucide-react";
import clsx from "clsx";

interface CheckoutModalProps {
  isOpen: boolean;
  onClose: () => void;
  plan: {
    product: MarketProduct;
    quantity: number;
    promocode?: string;
    discountAmount: number;
    finalAmount: number;
    collectedInputs: Record<string, string>;
  } | null;
}

export function CheckoutModal({ isOpen, onClose, plan }: CheckoutModalProps) {
  const router = useRouter();
  const { t, haptic, isRTL } = useTelegram();

  const [walletMethod, setWalletMethod] = useState<"vf_cash" | "or_cash" | "et_cash" | "subzone_wallet">("subzone_wallet");
  const [walletNumber, setWalletNumber] = useState("");
  const [customerWallet, setCustomerWallet] = useState<CustomerWalletInfo | null>(null);
  const [isWalletLoading, setIsWalletLoading] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // GAP-12: session-expired recovery state
  const [sessionExpired, setSessionExpired] = useState(false);
  // GAP-12: double-submit race guard
  const submittingRef = useRef(false);

  useEffect(() => {
    if (isOpen) {
      setIsWalletLoading(true);
      getCustomerWallet()
        .then((w) => setCustomerWallet(w))
        .catch(() => setCustomerWallet(null))
        .finally(() => setIsWalletLoading(false));
    }
  }, [isOpen]);

  if (!isOpen || !plan) return null;

  const isSubzoneWallet = walletMethod === "subzone_wallet";
  const walletBalance = Number(customerWallet?.balance ?? 0);
  const hasSufficientBalance = isSubzoneWallet ? walletBalance >= plan.finalAmount : true;

  const wallets = [
    {
      id: "subzone_wallet" as const,
      name: "Subzone Wallet",
      name_ar: "محفظة ساب زون",
      color: "from-indigo-600 to-purple-700",
      border: "border-indigo-500/40",
      bgActive: "bg-indigo-950/40",
      prefix: "WLLT",
    },
    {
      id: "vf_cash" as const,
      name: "Vodafone Cash",
      name_ar: "فودافون كاش",
      color: "from-red-600 to-rose-700",
      border: "border-red-500/40",
      bgActive: "bg-red-950/40",
      prefix: "010",
    },
    {
      id: "or_cash" as const,
      name: "Orange Cash",
      name_ar: "أورانج كاش",
      color: "from-orange-500 to-amber-600",
      border: "border-orange-500/40",
      bgActive: "bg-orange-950/40",
      prefix: "012",
    },
    {
      id: "et_cash" as const,
      name: "Etisalat Cash",
      name_ar: "اتصالات كاش",
      color: "from-emerald-600 to-teal-700",
      border: "border-emerald-500/40",
      bgActive: "bg-emerald-950/40",
      prefix: "011",
    },
  ];

  const handleConfirmCheckout = async (e: React.FormEvent) => {
    e.preventDefault();

    // GAP-12: prevent race-condition double submissions
    if (submittingRef.current) return;

    if (!isSubzoneWallet) {
      const cleanNumber = walletNumber.replace(/\D/g, "");
      if (cleanNumber.length !== 11) {
        setError("Please enter a valid 11-digit Egyptian wallet number (01XXXXXXXXX)");
        haptic.notification("error");
        return;
      }
    } else {
      if (!hasSufficientBalance) {
        setError(
          isRTL
            ? `رصيد محفظتك غير كافٍ (${walletBalance.toFixed(2)} ج.م). المطلوب: ${plan.finalAmount.toFixed(2)} ج.م`
            : `Insufficient wallet balance (${walletBalance.toFixed(2)} EGP). Required: ${plan.finalAmount.toFixed(2)} EGP`
        );
        haptic.notification("error");
        return;
      }
    }

    submittingRef.current = true;
    setLoading(true);
    setError(null);
    haptic.impact("medium");

    try {
      const result: MarketCheckoutResult = await checkoutMarket({
        product_id: plan.product.id,
        quantity: plan.quantity,
        wallet_method: walletMethod,
        wallet_number: isSubzoneWallet ? "WLLT" : walletNumber.replace(/\D/g, ""),
        promocode: plan.promocode,
        collected_inputs: plan.collectedInputs,
      });

      haptic.notification("success");
      onClose();
      // Redirect to the live order tracking view
      router.push(`/market/orders/${result.order_id}`);
    } catch (err: unknown) {
      haptic.notification("error");
      const errMsg =
        err instanceof Error ? err.message : "Failed to process payment request. Please try again.";

      // GAP-12: detect session-expired / resource-gone responses
      const isSessionExpired =
        (err instanceof Error &&
          (errMsg.toLowerCase().includes("session") ||
            errMsg.toLowerCase().includes("expired") ||
            errMsg.toLowerCase().includes("not found") ||
            errMsg.toLowerCase().includes("no longer"))) ||
        // MarketApiError status check
        (err instanceof Error && "status" in err && ([404, 410] as number[]).includes((err as unknown as { status: number }).status));

      if (isSessionExpired) {
        setSessionExpired(true);
      } else {
        setError(errMsg);
      }
    } finally {
      setLoading(false);
      submittingRef.current = false;
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm animate-in fade-in duration-200">
      <div className="w-full max-w-md bg-[#0d121f] border border-slate-800 rounded-2xl shadow-2xl overflow-hidden animate-in zoom-in-95 duration-200">
        {/* Modal Header */}
        <div className="flex items-center justify-between p-4 border-b border-slate-800/80 bg-[#101727]/80">
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 rounded-lg bg-indigo-500/10 border border-indigo-500/30 flex items-center justify-center text-indigo-400">
              <Smartphone className="w-4 h-4" />
            </div>
            <div>
              <h3 className="font-bold text-sm text-white">
                {t("choose_wallet")}
              </h3>
              <p className="text-[11px] text-slate-400">
                {plan.product.display_name} (x{plan.quantity})
              </p>
            </div>
          </div>
          <button
            onClick={() => {
              haptic.impact("light");
              onClose();
            }}
            disabled={loading}
            className="p-1.5 rounded-full hover:bg-slate-800 text-slate-400 hover:text-white transition-colors"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Modal Form */}
        {/* GAP-12: Session-expired recovery view */}
        {sessionExpired ? (
          <div className="p-6 text-center space-y-4">
            <div className="w-14 h-14 mx-auto rounded-full bg-amber-500/20 flex items-center justify-center text-amber-400">
              <AlertCircle className="w-7 h-7" />
            </div>
            <div className="space-y-1">
              <h4 className="font-bold text-sm text-white">
                {isRTL ? "انتهت صلاحية جلسة الدفع" : "Checkout Session Expired"}
              </h4>
              <p className="text-xs text-slate-400">
                {isRTL
                  ? "انتهت صلاحية هذه الجلسة. يرجى إغلاق هذه النافذة والبدء من جديد."
                  : "This checkout session is no longer valid. Please close and start your order again."}
              </p>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="w-full py-3 rounded-2xl bg-slate-700 hover:bg-slate-600 font-bold text-sm text-white transition"
            >
              {isRTL ? "إغلاق والبدء من جديد" : "Close & Start Over"}
            </button>
          </div>
        ) : (
        <form onSubmit={handleConfirmCheckout} className="p-4 space-y-4">
          {/* Wallet Method Options */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            {wallets.map((w) => {
              const selected = walletMethod === w.id;
              return (
                <button
                  key={w.id}
                  type="button"
                  onClick={() => {
                    haptic.selection();
                    setWalletMethod(w.id);
                  }}
                  className={clsx(
                    "flex flex-col items-center justify-center p-2.5 rounded-xl border text-center transition-all",
                    selected
                      ? `${w.border} ${w.bgActive} shadow-md`
                      : "border-slate-800 bg-slate-900/50 hover:bg-slate-900 text-slate-400"
                  )}
                >
                  <div
                    className={clsx(
                      "w-7 h-7 rounded-lg bg-gradient-to-br flex items-center justify-center text-[10px] font-bold text-white mb-1.5 shadow-sm",
                      w.color
                    )}
                  >
                    {w.id === "subzone_wallet" ? "SZ" : w.id === "vf_cash" ? "VF" : w.id === "or_cash" ? "OR" : "ET"}
                  </div>
                  <span className="text-[10px] font-semibold text-slate-200 truncate w-full">
                    {isRTL ? w.name_ar : w.name}
                  </span>
                </button>
              );
            })}
          </div>

          {/* Subzone Wallet Balance Card OR Phone Number Field */}
          {isSubzoneWallet ? (
            <div className="p-3.5 rounded-xl bg-indigo-950/40 border border-indigo-500/30 space-y-2">
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-300 font-medium flex items-center gap-1.5">
                  <Wallet className="w-4 h-4 text-indigo-400" />
                  {isRTL ? "الرصيد المتاح بالمحفظة" : "Available Wallet Balance"}
                </span>
                <span className={clsx("font-bold font-mono text-sm", hasSufficientBalance ? "text-emerald-400" : "text-rose-400")}>
                  {isWalletLoading ? "..." : `${walletBalance.toFixed(2)} ${t("currency_egp")}`}
                </span>
              </div>
              <div className="flex items-center justify-between text-[11px] pt-1 border-t border-indigo-500/20 text-slate-400">
                <span>{isRTL ? "المبلغ بعد الخصم" : "Balance after purchase"}</span>
                <span className="font-mono">
                  {Math.max(0, walletBalance - plan.finalAmount).toFixed(2)} {t("currency_egp")}
                </span>
              </div>
              {!hasSufficientBalance && (
                <p className="text-[11px] text-rose-400 font-medium">
                  {isRTL
                    ? "رصيدك الحالي غير كافٍ لإتمام هذا الطلب. يرجى اختيار محفظة إلكترونية أخرى."
                    : "Insufficient balance to complete this purchase. Please select another payment method."}
                </p>
              )}
            </div>
          ) : (
            <div className="space-y-1.5">
              <label className="block text-xs font-medium text-slate-300">
                {t("wallet_phone_label")} *
              </label>
              <div className="relative">
                <Smartphone className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-500" />
                <input
                  type="tel"
                  inputMode="numeric"
                  pattern="[0-9]*"
                  maxLength={11}
                  placeholder={t("wallet_phone_placeholder")}
                  value={walletNumber}
                  onChange={(e) => {
                    setWalletNumber(e.target.value.replace(/\D/g, ""));
                    setError(null);
                  }}
                  required
                  className="w-full pl-9 pr-3.5 py-2.5 bg-slate-900 border border-slate-700 rounded-xl text-white font-mono text-sm tracking-wider placeholder-slate-600 focus:outline-none focus:border-indigo-500 transition-colors"
                />
              </div>
              <p className="text-[11px] text-slate-500">
                {isRTL
                  ? "سيتم إرسال طلب الدفع المباشر إلى هذا الرقم لتأكيده عبر المحفظة."
                  : "Payment authorization prompt will be delivered directly to this number."}
              </p>
            </div>
          )}

          {/* Error Notice */}
          {error && (
            <div className="p-2.5 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-start gap-2">
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          {/* Summary Box */}
          <div className="p-3 bg-slate-900/90 rounded-xl border border-slate-800 text-xs space-y-1.5">
            <div className="flex justify-between text-slate-400">
              <span>{t("total_amount")}</span>
              <span className="font-bold text-indigo-400 text-sm">
                {plan.finalAmount.toFixed(2)} {t("currency_egp")}
              </span>
            </div>
            {plan.discountAmount > 0 && (
              <div className="flex justify-between text-emerald-400 text-[11px]">
                <span>{t("discount")}</span>
                <span>-{plan.discountAmount.toFixed(2)} {t("currency_egp")}</span>
              </div>
            )}
          </div>

          {/* Submit Button */}
          <button
            type="submit"
            disabled={loading || (isSubzoneWallet && !hasSufficientBalance)}
            className="w-full py-3 px-4 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 active:scale-[0.99] text-white font-bold text-sm shadow-lg shadow-emerald-600/20 disabled:opacity-50 transition-all flex items-center justify-center gap-2"
          >
            {loading ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                <span>{t("paying_securely")}</span>
              </>
            ) : isSubzoneWallet ? (
              <>
                <Lock className="w-4 h-4" />
                <span>{isRTL ? "تأكيد الدفع من محفظة ساب زون" : "Confirm Subzone Wallet Payment"}</span>
              </>
            ) : (
              <>
                <Lock className="w-4 h-4" />
                <span>{t("confirm_payment_btn")}</span>
              </>
            )}
          </button>
        </form>
        )}
      </div>
    </div>
  );
}

