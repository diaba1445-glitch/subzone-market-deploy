"use client";

import React, { useState, useEffect, useCallback } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { getCustomerOrderDetail, cancelCustomerOrder, getMarketConfig } from "@/lib/api/market";
import { MarketOrderDetail, MarketConfig } from "@/types/market";
import { useTelegram } from "@/context/TelegramContext";
import { safeCopyToClipboard } from "@/lib/clipboard";
import {
  Package,
  CheckCircle2,
  Clock,
  AlertCircle,
  XCircle,
  Copy,
  Check,
  Smartphone,
  ShieldCheck,
  Sparkles,
  ArrowLeft,
  ArrowRight,
  Headphones,
  Loader2,
  RotateCcw,
  ExternalLink,
} from "lucide-react";
import clsx from "clsx";

export default function OrderDetailPage() {
  const params = useParams();
  const router = useRouter();
  const orderId = Number(params?.id);
  const { t, isRTL, haptic, openTelegramLink, isReady } = useTelegram();

  const [order, setOrder] = useState<MarketOrderDetail | null>(null);
  const [config, setConfig] = useState<MarketConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [cancelling, setCancelling] = useState(false);
  const [confirmingCancel, setConfirmingCancel] = useState(false); // Fix CRASH-4: inline confirm
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const fetchOrder = useCallback(async () => {
    if (!orderId) return;
    try {
      const data = await getCustomerOrderDetail(orderId);
      setOrder(data);
    } catch (err) {
      console.error("Failed to load order detail:", err);
    } finally {
      setLoading(false);
    }
  }, [orderId]);

  useEffect(() => {
    if (!isReady) return; // Fix CRASH-5: wait for auth before fetching
    fetchOrder();
    getMarketConfig().then(setConfig).catch(() => {});
  }, [fetchOrder, isReady]);

  // Real-time auto polling while order is pending or fulfilling
  useEffect(() => {
    if (!order) return;
    const isPending = [
      "PENDING_PAYMENT",
      "PAYMENT_CREATED",
      "PAYMENT_PENDING",
      "PAYMENT_CONFIRMED",
      "FULFILLMENT_PENDING",
      "FULFILLMENT_PROCESSING",
    ].includes(order.status);

    if (isPending) {
      const interval = setInterval(() => {
        fetchOrder();
      }, 4000);
      return () => clearInterval(interval);
    }
  }, [order?.status, fetchOrder]);

  const copyToClipboard = (text: string, key: string) => {
    haptic.notification("success");
    // Fix CRASH-2: safe clipboard — never throws in Telegram WebView
    safeCopyToClipboard(text);
    setCopiedKey(key);
    setTimeout(() => setCopiedKey(null), 2500);
  };

  // Fix CRASH-4: first click arms the inline confirm card; confirm click cancels
  const handleCancelClick = () => {
    if (cancelling) return;
    setCancelError(null);
    setConfirmingCancel(true);
    haptic.impact("medium");
  };

  const handleConfirmCancel = async () => {
    if (!order || cancelling) return;
    setCancelling(true);
    setCancelError(null);
    try {
      await cancelCustomerOrder(order.id);
      setConfirmingCancel(false);
      await fetchOrder();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "Could not cancel order";
      setCancelError(message);
    } finally {
      setCancelling(false);
    }
  };

  const handleAbortCancel = () => {
    setConfirmingCancel(false);
    setCancelError(null);
  };

  const BackArrow = isRTL ? ArrowRight : ArrowLeft;

  if (loading) {
    return (
      <div className="py-24 flex flex-col items-center justify-center text-center space-y-3">
        <Loader2 className="w-8 h-8 text-indigo-400 animate-spin" />
        <p className="text-xs text-slate-400">Loading order details...</p>
      </div>
    );
  }

  if (!order) {
    return (
      <div className="py-16 text-center space-y-3">
        <AlertCircle className="w-10 h-10 text-rose-400 mx-auto" />
        <h2 className="text-base font-bold text-white">Order not found</h2>
        <Link href="/market/orders" className="text-xs text-indigo-400 underline block">
          Back to Orders
        </Link>
      </div>
    );
  }

  const isFulfilled = order.status === "FULFILLED";
  const isCancelled = order.status === "CANCELLED";
  const isFailed = order.status === "FAILED";
  const isPendingPay = ["PENDING_PAYMENT", "PAYMENT_CREATED", "PAYMENT_PENDING"].includes(order.status);
  const isProcessing = ["PAYMENT_CONFIRMED", "FULFILLMENT_PENDING", "FULFILLMENT_PROCESSING"].includes(order.status);

  // Stepper progress indicator: 1: placed, 2: paid, 3: processing, 4: fulfilled
  const currentStep = isFulfilled ? 4 : isProcessing ? 3 : isPendingPay ? 1 : 0;

  return (
    <div className="space-y-4">
      {/* Top Navigation */}
      <div className="flex items-center justify-between">
        <button
          onClick={() => {
            haptic.impact("light");
            router.push("/market/orders");
          }}
          className="flex items-center gap-1.5 text-xs text-slate-400 hover:text-white transition-colors"
        >
          <BackArrow className="w-4 h-4" />
          <span>{t("nav_orders")}</span>
        </button>

        <button
          onClick={() => {
            haptic.impact("light");
            fetchOrder();
          }}
          className="p-1.5 rounded-lg bg-slate-900 border border-slate-800 text-slate-400 hover:text-white transition-colors"
          title="Refresh status"
        >
          <RotateCcw className="w-3.5 h-3.5" />
        </button>
      </div>

      {/* Main Status Card */}
      <div
        className={clsx(
          "p-4 rounded-2xl border shadow-xl transition-all relative overflow-hidden",
          isFulfilled
            ? "bg-gradient-to-br from-emerald-950/40 via-[#0c131c] to-[#070b12] border-emerald-500/40"
            : isCancelled
            ? "bg-slate-900/60 border-slate-800"
            : "bg-gradient-to-br from-[#121829] via-[#0d1322] to-[#080d18] border-indigo-500/30"
        )}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="space-y-1">
            <span className="text-[10px] uppercase tracking-wider text-slate-400 font-mono">
              {order.internal_order_id}
            </span>
            <h1 className="font-extrabold text-base text-white">{order.product_name}</h1>
            <p className="text-xs text-slate-400">
              {new Date(order.created_at).toLocaleString(isRTL ? "ar-EG" : "en-US")}
            </p>
          </div>
          <div className="text-right">
            <span className="text-xs text-slate-400 block">{t("total_amount")}</span>
            <span className="font-extrabold text-lg text-indigo-400">
              {parseFloat(order.customer_amount).toFixed(2)} {t("currency_egp")}
            </span>
          </div>
        </div>

        {/* Progress Stepper */}
        {!isCancelled && !isFailed && (
          <div className="mt-5 pt-4 border-t border-slate-800/80">
            <div className="flex items-center justify-between relative">
              <div className="absolute top-1/2 left-4 right-4 -translate-y-1/2 h-0.5 bg-slate-800 -z-0" />
              <div
                className="absolute top-1/2 left-4 -translate-y-1/2 h-0.5 bg-indigo-500 transition-all duration-500 -z-0"
                style={{
                  width: `${((currentStep - 1) / 3) * 100}%`,
                }}
              />

              {[
                { step: 1, label: t("order_id") },
                { step: 2, label: t("status_paid") },
                { step: 3, label: t("status_processing") },
                { step: 4, label: t("status_fulfilled") },
              ].map((s) => {
                const isPassed = currentStep >= s.step;
                const isCurrent = currentStep === s.step;
                return (
                  <div key={s.step} className="flex flex-col items-center gap-1 relative z-10">
                    <div
                      className={clsx(
                        "w-7 h-7 rounded-full flex items-center justify-center text-[11px] font-bold transition-all shadow-md",
                        isPassed
                          ? "bg-indigo-600 text-white shadow-indigo-600/30"
                          : "bg-slate-900 border border-slate-800 text-slate-500"
                      )}
                    >
                      {isPassed && s.step < 4 ? (
                        <Check className="w-3.5 h-3.5" />
                      ) : isPassed && s.step === 4 ? (
                        <CheckCircle2 className="w-4 h-4 text-emerald-300" />
                      ) : (
                        s.step
                      )}
                    </div>
                    <span
                      className={clsx(
                        "text-[10px] tracking-tight text-center whitespace-nowrap",
                        isCurrent ? "font-bold text-white" : "text-slate-500"
                      )}
                    >
                      {s.label}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* PENDING PAYMENT INSTRUCTIONS */}
      {isPendingPay && (
        <div className="p-4 rounded-2xl bg-[#0f1422] border border-amber-500/30 shadow-lg space-y-3">
          <div className="flex items-center gap-2 text-amber-400 font-bold text-sm">
            <Smartphone className="w-4 h-4" />
            <span>{t("payment_instruction_title")}</span>
          </div>

          <p className="text-xs text-slate-300 leading-relaxed">
            {order.payment_instructions ||
              (isRTL
                ? "يرجى تأكيد طلب الدفع الذي وصل إلى محفظتك لإتمام العملية فوراً."
                : "Please approve the payment request prompt sent to your mobile wallet.")}
          </p>

          <div className="p-3 bg-slate-950/80 rounded-xl border border-slate-800 space-y-2">
            {order.wallet_method === "cryptobot" && order.crypto_amount ? (
              <>
                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-400">{isRTL ? "المبلغ المطلوب (USDT):" : "Payable Crypto:"}</span>
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono font-bold text-cyan-400">
                      {order.crypto_amount} {order.crypto_currency || "USDT"}
                    </span>
                    <button
                      onClick={() => copyToClipboard(order.crypto_amount!, "crypto_amount")}
                      className="p-1 rounded bg-slate-800 text-slate-300 hover:text-white"
                    >
                      {copiedKey === "crypto_amount" ? (
                        <Check className="w-3 h-3 text-emerald-400" />
                      ) : (
                        <Copy className="w-3 h-3" />
                      )}
                    </button>
                  </div>
                </div>

                <div className="flex items-center justify-between text-xs text-slate-400">
                  <span>{t("total_amount")}:</span>
                  <span className="font-mono text-slate-300">
                    {parseFloat(order.customer_amount).toFixed(2)} {t("currency_egp")}
                  </span>
                </div>

                {order.exchange_rate_snapshot && (
                  <div className="text-[11px] text-slate-500 font-mono text-end">
                    1 USDT ≈ {order.exchange_rate_snapshot} EGP
                  </div>
                )}
              </>
            ) : (
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-400">{t("total_amount")}:</span>
                <div className="flex items-center gap-1.5">
                  <span className="font-mono font-bold text-white">
                    {parseFloat(order.customer_amount).toFixed(2)} {t("currency_egp")}
                  </span>
                  <button
                    onClick={() =>
                      copyToClipboard(
                        parseFloat(order.customer_amount).toFixed(2),
                        "amount"
                      )
                    }
                    className="p-1 rounded bg-slate-800 text-slate-300 hover:text-white"
                  >
                    {copiedKey === "amount" ? (
                      <Check className="w-3 h-3 text-emerald-400" />
                    ) : (
                      <Copy className="w-3 h-3" />
                    )}
                  </button>
                </div>
              </div>
            )}

            {order.gateway_reference && (
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-400">Reference:</span>
                <div className="flex items-center gap-1.5">
                  <span className="font-mono text-slate-300">
                    {order.gateway_reference}
                  </span>
                  <button
                    onClick={() =>
                      copyToClipboard(order.gateway_reference!, "ref")
                    }
                    className="p-1 rounded bg-slate-800 text-slate-300 hover:text-white"
                  >
                    {copiedKey === "ref" ? (
                      <Check className="w-3 h-3 text-emerald-400" />
                    ) : (
                      <Copy className="w-3 h-3" />
                    )}
                  </button>
                </div>
              </div>
            )}
          </div>

          {order.wallet_method === "cryptobot" && order.pay_url && (
            <button
              onClick={() => {
                haptic.impact("medium");
                openTelegramLink(order.pay_url!);
              }}
              className="w-full py-3 rounded-xl bg-gradient-to-r from-cyan-600 to-blue-600 hover:from-cyan-500 hover:to-blue-500 text-white font-bold text-xs flex items-center justify-center gap-2 shadow-lg shadow-cyan-600/20 active:scale-[0.99] transition-all"
            >
              <ExternalLink className="w-4 h-4" />
              <span>{isRTL ? "فتح فاتورة CryptoBot والدفع" : "Open CryptoBot Invoice & Pay"}</span>
            </button>
          )}

          {/* Fix CRASH-4: Inline cancel confirmation — no window.confirm() */}
          {confirmingCancel ? (
            <div className="pt-2 rounded-2xl bg-rose-950/30 border border-rose-700/40 p-4 space-y-3">
              <p className="text-sm font-bold text-rose-300 text-center">
                {isRTL ? "هل أنت متأكد من إلغاء الطلب؟" : "Cancel this order?"}
              </p>
              {cancelError && (
                <p className="text-xs text-rose-400 text-center">{cancelError}</p>
              )}
              <div className="grid grid-cols-2 gap-2">
                <button
                  onClick={handleAbortCancel}
                  disabled={cancelling}
                  className="py-2.5 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 text-xs font-bold transition disabled:opacity-50 min-h-[40px]"
                >
                  {isRTL ? "لا، تراجع" : "Keep Order"}
                </button>
                <button
                  onClick={handleConfirmCancel}
                  disabled={cancelling}
                  className="py-2.5 rounded-xl bg-rose-700 hover:bg-rose-600 border border-rose-600 text-white text-xs font-bold transition flex items-center justify-center gap-1.5 disabled:opacity-60 min-h-[40px]"
                >
                  {cancelling ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <XCircle className="w-3.5 h-3.5" />
                  )}
                  {isRTL ? "نعم، إلغاء" : "Confirm Cancel"}
                </button>
              </div>
            </div>
          ) : (
            <div className="pt-2 flex gap-2">
              <button
                onClick={handleCancelClick}
                disabled={cancelling}
                className="w-full py-2.5 rounded-xl bg-slate-900 hover:bg-slate-800 border border-slate-800 text-rose-400 text-xs font-semibold active:scale-[0.99] transition-all flex items-center justify-center gap-1.5 disabled:opacity-50"
              >
                <XCircle className="w-3.5 h-3.5" />
                <span>{t("cancel_order")}</span>
              </button>
            </div>
          )}
        </div>
      )}

      {/* FULFILLED DELIVERY RESULTS (CREDENTIALS & CODES) */}
      {isFulfilled && (
        <div className="p-4 rounded-2xl bg-[#0c1619] border border-emerald-500/40 shadow-xl space-y-3.5">
          <div className="flex items-center gap-2 text-emerald-400 font-bold text-sm">
            <Sparkles className="w-4 h-4" />
            <span>{t("activation_codes")}</span>
          </div>

          {order.delivery_codes && order.delivery_codes.length > 0 ? (
            <div className="space-y-2">
              {order.delivery_codes.map((code, idx) => (
                <div
                  key={idx}
                  className="flex items-center justify-between p-3 bg-slate-950/90 rounded-xl border border-emerald-500/30 text-xs font-mono text-emerald-300"
                >
                  <span className="select-all break-all">{code}</span>
                  <button
                    onClick={() => copyToClipboard(code, `code_${idx}`)}
                    className="ml-2 px-2.5 py-1.5 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-300 text-xs font-sans font-semibold flex items-center gap-1 shrink-0 transition-colors"
                  >
                    {copiedKey === `code_${idx}` ? (
                      <>
                        <Check className="w-3.5 h-3.5" />
                        <span>{t("copied")}</span>
                      </>
                    ) : (
                      <>
                        <Copy className="w-3.5 h-3.5" />
                        <span>{t("copy_code")}</span>
                      </>
                    )}
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="p-3 bg-slate-950/80 rounded-xl border border-emerald-500/20 text-xs text-emerald-300">
              ✅ Your subscription has been activated successfully.
            </div>
          )}

          {order.delivery_instructions && (
            <div className="space-y-1.5 pt-2 border-t border-slate-800">
              <span className="text-xs font-semibold text-slate-300">
                {t("delivery_instructions")}:
              </span>
              <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800 text-xs text-slate-400 whitespace-pre-wrap leading-relaxed">
                {order.delivery_instructions}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Support Action */}
      <div className="p-4 rounded-2xl bg-slate-900/60 border border-slate-800 flex items-center justify-between">
        <div className="flex items-center gap-2 text-slate-300 text-xs font-medium">
          <Headphones className="w-4 h-4 text-indigo-400" />
          <span>{t("need_help")}</span>
        </div>
        <button
          onClick={() => {
            haptic.impact("light");
            const supportUsername = config?.support_username || "subzone_support";
            openTelegramLink(`https://t.me/${supportUsername}`);
          }}
          className="px-3.5 py-1.5 rounded-xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-300 hover:bg-indigo-600/30 text-xs font-semibold transition-colors"
        >
          {t("support_btn")}
        </button>
      </div>
    </div>
  );
}
