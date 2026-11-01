"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { getCustomerOrderDetail, cancelCustomerOrder, getMarketConfig } from "@/lib/api/market";
import { MarketOrderDetail, MarketConfig } from "@/types/market";
import { useTelegram } from "@/context/TelegramContext";
import { safeCopyToClipboard } from "@/lib/clipboard";
import { LinkifiedText } from "@/components/market/LinkifiedText";
import { getIntlLocale } from "@/lib/intl";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  ExternalLink,
  Headphones,
  Loader2,
  RotateCcw,
  Smartphone,
  Sparkles,
  XCircle,
} from "lucide-react";
import clsx from "clsx";

export default function OrderDetailPage() {
  const params = useParams();
  const router = useRouter();
  const orderId = Number(params?.id);
  const {
    t,
    isRTL,
    haptic,
    openTelegramLink,
    isReady,
    formatPrice,
    lang,
  } = useTelegram();

  const [order, setOrder] = useState<MarketOrderDetail | null>(null);
  const [config, setConfig] = useState<MarketConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [confirmingCancel, setConfirmingCancel] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  const requestIdRef = useRef(0);
  const copyTimerRef = useRef<number | null>(null);

  const locale = getIntlLocale(lang);
  const supportTarget =
    config?.support_url ||
    (config?.support_username
      ? `https://t.me/${config.support_username.replace(/^@/, "")}`
      : null);

  const loadOrder = useCallback(
    async (mode: "initial" | "refresh") => {
      if (!Number.isFinite(orderId) || orderId <= 0) {
        if (mode === "initial") {
          setLoading(false);
          setLoadError(false);
        }
        return;
      }

      const requestId = ++requestIdRef.current;
      if (mode === "initial") {
        setLoading(true);
        setLoadError(false);
      }

      try {
        const data = await getCustomerOrderDetail(orderId);
        if (requestId !== requestIdRef.current) return;
        setOrder(data);
        setLastUpdated(new Date());
        setLoadError(false);
        setRefreshError(false);
      } catch (err) {
        console.error("Failed to load order detail:", err);
        if (requestId !== requestIdRef.current) return;
        if (mode === "initial") {
          setLoadError(true);
        } else {
          setRefreshError(true);
        }
      } finally {
        if (requestId === requestIdRef.current && mode === "initial") {
          setLoading(false);
        }
      }
    },
    [orderId]
  );

  useEffect(() => {
    if (!isReady) return;

    setOrder(null);
    setLastUpdated(null);
    setRefreshError(false);
    setConfirmingCancel(false);
    loadOrder("initial");

    return () => {
      requestIdRef.current += 1;
    };
  }, [isReady, loadOrder, reloadToken]);

  useEffect(() => {
    if (!isReady) return;
    getMarketConfig().then(setConfig).catch(() => setConfig(null));
  }, [isReady]);

  // Preserve the existing 4s polling while the order is still in flight.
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

    if (!isPending) return;
    const interval = window.setInterval(() => {
      loadOrder("refresh");
    }, 4000);
    return () => window.clearInterval(interval);
  }, [order?.status, loadOrder]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const copyToClipboard = async (text: string, key: string) => {
    const success = await safeCopyToClipboard(text);
    haptic.notification(success ? "success" : "error");
    if (!success) return;

    setCopiedKey(key);
    if (copyTimerRef.current) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopiedKey(null), 2500);
  };

  const handleManualRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    haptic.impact("light");
    await loadOrder("refresh");
    setRefreshing(false);
  };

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
      await loadOrder("refresh");
    } catch (err) {
      console.error("Failed to cancel order:", err);
      setCancelError(t("cancel_failed"));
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
      <div role="status" aria-live="polite" className="flex flex-col items-center justify-center space-y-3 py-24 text-center">
        <Loader2 className="h-8 w-8 animate-spin text-primary" aria-hidden="true" />
        <p className="text-xs text-slate-400">{t("loading_orders")}</p>
      </div>
    );
  }

  if (!order) {
    return (
      <div className="space-y-4 py-10 text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-rose-500/10 text-rose-400">
          <AlertCircle className="h-6 w-6" aria-hidden="true" />
        </div>
        <div className="space-y-1">
          <h1 className="text-base font-bold text-white">
            {loadError ? t("order_details_load_failed") : t("order_not_found")}
          </h1>
          <p className="mx-auto max-w-xs text-xs leading-relaxed text-slate-400">
            {loadError ? t("order_details_load_failed_hint") : t("order_not_found_hint")}
          </p>
        </div>
        <div className="flex flex-col items-center gap-2">
          {loadError && (
            <button
              type="button"
              onClick={() => setReloadToken((value) => value + 1)}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground hover:bg-primary-hover"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              {t("retry")}
            </button>
          )}
          <Link
            href="/market/orders"
            className="inline-flex min-h-11 items-center text-xs font-medium text-primary underline underline-offset-2"
          >
            {t("back_to_orders")}
          </Link>
          {supportTarget && (
            <button
              type="button"
              onClick={() => openTelegramLink(supportTarget)}
              className="min-h-11 text-xs font-medium text-slate-400 hover:text-white"
            >
              {t("need_help")}
            </button>
          )}
        </div>
      </div>
    );
  }

  const isFulfilled = order.status === "FULFILLED";
  const isCancelled = order.status === "CANCELLED";
  const isFailed = order.status === "FAILED";
  const isPendingPay = ["PENDING_PAYMENT", "PAYMENT_CREATED", "PAYMENT_PENDING"].includes(
    order.status
  );
  const isProcessing = [
    "PAYMENT_CONFIRMED",
    "FULFILLMENT_PENDING",
    "FULFILLMENT_PROCESSING",
  ].includes(order.status);
  const isUnknown = !isFulfilled && !isCancelled && !isFailed && !isPendingPay && !isProcessing;

  const currentStep = isFulfilled ? 4 : isProcessing ? 3 : isPendingPay ? 1 : 0;
  const progressRatio = currentStep > 0 ? (currentStep - 1) / 3 : 0;

  const statusBadge = isFulfilled
    ? {
        label: t("status_fulfilled"),
        icon: CheckCircle2,
        className: "border-emerald-500/20 bg-emerald-500/10 text-emerald-400",
      }
    : isCancelled
      ? {
          label: t("status_cancelled"),
          icon: XCircle,
          className: "border-slate-700 bg-slate-800 text-slate-400",
        }
      : isFailed
        ? {
            label: t("status_failed"),
            icon: AlertCircle,
            className: "border-rose-500/20 bg-rose-500/10 text-rose-400",
          }
        : isProcessing
          ? {
              label: t("status_processing"),
              icon: Clock,
              className: "border-primary/20 bg-primary/10 text-primary",
            }
          : isPendingPay
            ? {
                label: t("status_pending"),
                icon: Clock,
                className: "border-amber-500/20 bg-amber-500/10 text-amber-400",
              }
            : {
                label: t("status_unknown"),
                icon: Clock,
                className: "border-slate-700 bg-slate-800 text-slate-400",
              };
  const StatusIcon = statusBadge.icon;

  const amountText = Number(order.customer_amount || 0).toFixed(2);
  const updatedTime = lastUpdated
    ? lastUpdated.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })
    : null;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => {
            haptic.impact("light");
            router.push("/market/orders");
          }}
          className="inline-flex min-h-11 items-center gap-1.5 text-xs text-slate-400 transition-colors hover:text-white"
        >
          <BackArrow className="h-4 w-4" aria-hidden="true" />
          <span>{t("back_to_orders")}</span>
        </button>

        <div className="flex min-w-0 items-center gap-1.5">
          {updatedTime && (
            <span className="truncate text-2xs text-slate-500">
              {t("updated_at")} {updatedTime}
            </span>
          )}
          <button
            type="button"
            onClick={handleManualRefresh}
            disabled={refreshing}
            aria-label={t("refresh_status")}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border border-slate-800 bg-slate-900 text-slate-400 transition-colors hover:text-white disabled:opacity-50"
          >
            <RotateCcw
              className={clsx("h-4 w-4", refreshing && "animate-spin")}
              aria-hidden="true"
            />
          </button>
        </div>
      </div>

      {refreshError && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-amber-500/20 bg-amber-500/10 px-3 py-2 text-2xs text-amber-300">
          <span>{t("refresh_failed")}</span>
          <button
            type="button"
            onClick={handleManualRefresh}
            className="min-h-9 px-2 font-semibold underline underline-offset-2"
          >
            {t("retry")}
          </button>
        </div>
      )}

      <div
        className={clsx(
          "rounded-2xl border p-4 shadow-[0_8px_24px_rgba(0,0,0,0.4),inset_0_1px_1px_rgba(255,255,255,0.06)] backdrop-blur-xl",
          isFulfilled
            ? "border-emerald-500/30 bg-emerald-500/[0.06]"
            : isCancelled
              ? "border-white/[0.08] bg-white/[0.02]"
              : isFailed
                ? "border-rose-500/30 bg-rose-500/[0.06]"
                : "border-white/[0.08] bg-gradient-to-b from-[#111728]/85 via-[#0a0e19]/90 to-[#05070e]/95"
        )}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <span
              dir="ltr"
              className="block truncate text-start font-mono text-2xs uppercase tracking-wider text-slate-500"
            >
              {order.internal_order_id}
            </span>
            <h1 className="text-base font-extrabold leading-snug text-white">
              {order.product_name}
            </h1>
            <p className="text-2xs text-slate-400">
              {new Date(order.created_at).toLocaleString(locale, {
                dateStyle: "medium",
                timeStyle: "short",
              })}
            </p>
          </div>
          <div className="shrink-0 text-end">
            <span className="block text-2xs text-slate-400">{t("total_amount")}</span>
            <span className="text-lg font-extrabold tabular-nums text-white">
              {formatPrice(order.customer_amount, order.crypto_amount)}
            </span>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <span
            className={clsx(
              "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-2xs font-semibold",
              statusBadge.className
            )}
          >
            <StatusIcon className="h-3.5 w-3.5" aria-hidden="true" />
            {statusBadge.label}
          </span>
          <span className="text-2xs text-slate-500">
            {t("quantity_label")}: {order.quantity}
          </span>
        </div>

        {!isCancelled && !isFailed && currentStep > 0 && (
          <div className="mt-5 border-t border-slate-800/80 pt-4">
            <div className="relative flex items-start justify-between gap-1">
              <div className="absolute start-4 end-4 top-3.5 h-0.5 bg-slate-800" aria-hidden="true" />
              <div
                className="absolute start-4 top-3.5 h-0.5 bg-primary transition-all duration-500"
                style={{ width: `calc((100% - 2rem) * ${progressRatio})` }}
                aria-hidden="true"
              />

              {[
                { step: 1, label: t("order_placed") },
                { step: 2, label: t("status_paid") },
                { step: 3, label: t("status_processing") },
                { step: 4, label: t("status_fulfilled") },
              ].map((step) => {
                const isPassed = currentStep >= step.step;
                const isCurrent = currentStep === step.step;
                return (
                  <div
                    key={step.step}
                    className="relative z-10 flex w-1/4 flex-col items-center gap-1.5"
                  >
                    <div
                      className={clsx(
                        "flex h-7 w-7 items-center justify-center rounded-full text-2xs font-bold transition-colors",
                        isPassed
                          ? "bg-primary text-primary-foreground"
                          : "border border-slate-800 bg-slate-900 text-slate-500"
                      )}
                    >
                      {isPassed && step.step < 4 ? (
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : isPassed && step.step === 4 ? (
                        <CheckCircle2 className="h-4 w-4 text-emerald-300" aria-hidden="true" />
                      ) : (
                        step.step
                      )}
                    </div>
                    <span
                      className={clsx(
                        "max-w-[4.5rem] text-center text-2xs leading-tight",
                        isCurrent ? "font-bold text-white" : "text-slate-500"
                      )}
                    >
                      {step.label}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {isPendingPay && (
        <section className="space-y-3 rounded-2xl border border-amber-500/30 bg-amber-500/[0.04] p-4">
          <div className="flex items-center gap-2 text-sm font-bold text-amber-400">
            <Smartphone className="h-4 w-4" aria-hidden="true" />
            <span>{t("payment_instruction_title")}</span>
          </div>

          <p className="whitespace-pre-wrap text-xs leading-relaxed text-slate-300">
            <LinkifiedText
              text={order.payment_instructions || t("payment_prompt_fallback")}
            />
          </p>

          <div className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
            {order.wallet_method === "cryptobot" && order.crypto_amount ? (
              <>
                <div className="flex items-center justify-between gap-2 text-xs">
                  <span className="text-slate-400">{t("payable_crypto")}</span>
                  <div className="flex items-center gap-1.5">
                    <span dir="ltr" className="font-mono font-bold tabular-nums text-primary">
                      {order.crypto_amount} {order.crypto_currency || "USDT"}
                    </span>
                    <button
                      type="button"
                      onClick={() => copyToClipboard(order.crypto_amount!, "crypto_amount")}
                      aria-label={t("copy_amount")}
                      className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-800 text-slate-300 transition-colors hover:text-white"
                    >
                      {copiedKey === "crypto_amount" ? (
                        <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                      ) : (
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                    </button>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2 text-xs text-slate-400">
                  <span>{t("total_amount")}</span>
                  <span className="font-mono tabular-nums text-slate-300">
                    {amountText} {t("currency_egp")}
                  </span>
                </div>

                {order.exchange_rate_snapshot && (
                  <div dir="ltr" className="text-end font-mono text-2xs text-slate-500">
                    1 USDT ≈ {order.exchange_rate_snapshot} EGP
                  </div>
                )}
              </>
            ) : (
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="text-slate-400">{t("total_amount")}</span>
                <div className="flex items-center gap-1.5">
                  <span className="font-mono font-bold tabular-nums text-white">
                    {amountText} {t("currency_egp")}
                  </span>
                  <button
                    type="button"
                    onClick={() => copyToClipboard(amountText, "amount")}
                    aria-label={t("copy_amount")}
                    className="flex h-9 w-9 items-center justify-center rounded-lg bg-slate-800 text-slate-300 transition-colors hover:text-white"
                  >
                    {copiedKey === "amount" ? (
                      <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>
            )}

            {order.gateway_reference && (
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="text-slate-400">{t("reference_label")}</span>
                <div className="flex min-w-0 items-center gap-1.5">
                  <span dir="ltr" className="truncate font-mono text-slate-300">
                    {order.gateway_reference}
                  </span>
                  <button
                    type="button"
                    onClick={() => copyToClipboard(order.gateway_reference!, "reference")}
                    aria-label={`${t("copy_code")} ${t("reference_label")}`}
                    className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-slate-800 text-slate-300 transition-colors hover:text-white"
                  >
                    {copiedKey === "reference" ? (
                      <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>
            )}
          </div>

          {order.wallet_method === "cryptobot" && order.pay_url && (
            <button
              type="button"
              onClick={() => {
                haptic.impact("medium");
                openTelegramLink(order.pay_url!);
              }}
              className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground transition-colors hover:bg-primary-hover"
            >
              <ExternalLink className="h-4 w-4" aria-hidden="true" />
              {t("open_cryptobot_invoice")}
            </button>
          )}

          {confirmingCancel ? (
            <div className="space-y-3 rounded-2xl border border-rose-700/40 bg-rose-950/30 p-4">
              <p className="text-center text-sm font-bold text-rose-300">
                {t("cancel_confirm_title")}
              </p>
              <p className="text-center text-xs leading-relaxed text-rose-200/80">
                {t("cancel_transfer_warning")}
              </p>
              {cancelError && (
                <p role="alert" className="text-center text-xs text-rose-400">
                  {cancelError}
                </p>
              )}
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={handleAbortCancel}
                  disabled={cancelling}
                  className="min-h-11 rounded-xl border border-slate-700 bg-slate-800 text-xs font-bold text-slate-300 transition-colors hover:bg-slate-700 disabled:opacity-50"
                >
                  {t("keep_order")}
                </button>
                <button
                  type="button"
                  onClick={handleConfirmCancel}
                  disabled={cancelling}
                  className="flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-rose-600 bg-rose-700 text-xs font-bold text-white transition-colors hover:bg-rose-600 disabled:opacity-60"
                >
                  {cancelling ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {t("confirm_cancel")}
                </button>
              </div>
            </div>
          ) : (
            <button
              type="button"
              onClick={handleCancelClick}
              disabled={cancelling}
              className="flex min-h-11 w-full items-center justify-center gap-1.5 rounded-xl border border-slate-800 bg-slate-900 text-xs font-semibold text-rose-400 transition-colors hover:bg-slate-800 disabled:opacity-50"
            >
              <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
              {t("cancel_order")}
            </button>
          )}
        </section>
      )}

      {isProcessing && (
        <div className="flex items-start gap-2 rounded-2xl border border-primary/25 bg-primary/[0.06] p-4 text-xs text-primary">
          <Clock className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="leading-relaxed">{t("preparing_order")}</p>
        </div>
      )}

      {isUnknown && (
        <div className="flex items-start gap-2 rounded-2xl border border-slate-800 bg-slate-900/50 p-4 text-xs text-slate-400">
          <Clock className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="leading-relaxed">{t("status_unknown")}</p>
        </div>
      )}

      {isFailed && (
        <div className="flex items-start gap-2 rounded-2xl border border-rose-500/25 bg-rose-500/[0.06] p-4 text-xs text-rose-300">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="leading-relaxed">{t("failed_order_hint")}</p>
        </div>
      )}

      {isCancelled && (
        <div className="flex items-start gap-2 rounded-2xl border border-slate-800 bg-slate-900/50 p-4 text-xs text-slate-400">
          <XCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <p className="leading-relaxed">{t("cancelled_order_hint")}</p>
        </div>
      )}

      {isFulfilled && (
        <section className="space-y-3.5 rounded-2xl border border-emerald-500/35 bg-emerald-500/[0.04] p-4">
          <div className="flex items-center gap-2 text-sm font-bold text-emerald-400">
            <Sparkles className="h-4 w-4" aria-hidden="true" />
            <span>{t("activation_codes")}</span>
          </div>

          {order.delivery_codes && order.delivery_codes.length > 0 ? (
            <div className="space-y-2">
              {order.delivery_codes.map((code, index) => (
                <div
                  key={`${code}-${index}`}
                  className="flex items-start gap-2 rounded-xl border border-emerald-500/30 bg-slate-950/80 p-3"
                >
                  <code
                    dir="ltr"
                    className="min-w-0 flex-1 select-all break-all font-mono text-xs leading-relaxed text-emerald-300"
                  >
                    {code}
                  </code>
                  <button
                    type="button"
                    onClick={() => copyToClipboard(code, `code_${index}`)}
                    aria-label={`${t("copy_code")} ${index + 1}`}
                    className="flex min-h-9 shrink-0 items-center gap-1 rounded-lg bg-emerald-500/15 px-2.5 text-2xs font-semibold text-emerald-300 transition-colors hover:bg-emerald-500/25"
                  >
                    {copiedKey === `code_${index}` ? (
                      <>
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        {t("copied")}
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        {t("copy_code")}
                      </>
                    )}
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <p className="rounded-xl border border-emerald-500/20 bg-slate-950/70 p-3 text-xs text-emerald-300">
              {t("activated_success")}
            </p>
          )}

          {order.delivery_instructions && (
            <div className="space-y-2 border-t border-slate-800 pt-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-slate-300">
                  {t("delivery_instructions")}
                </span>
                <button
                  type="button"
                  onClick={() => copyToClipboard(order.delivery_instructions!, "instructions")}
                  aria-label={t("copy_instructions")}
                  className="flex min-h-9 items-center gap-1 rounded-lg border border-slate-800 bg-slate-900 px-2.5 text-2xs font-medium text-slate-400 transition-colors hover:text-white"
                >
                  {copiedKey === "instructions" ? (
                    <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {copiedKey === "instructions" ? t("copied") : t("copy_instructions")}
                </button>
              </div>
              <div className="whitespace-pre-wrap break-words rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-xs leading-relaxed text-slate-300">
                <LinkifiedText text={order.delivery_instructions} />
              </div>
            </div>
          )}
        </section>
      )}

      {supportTarget && (
        <div className="flex items-center justify-between gap-3 rounded-2xl border border-slate-800 bg-slate-900/50 p-4">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-300">
            <Headphones className="h-4 w-4 text-primary" aria-hidden="true" />
            <span>{t("need_help")}</span>
          </div>
          <button
            type="button"
            onClick={() => {
              haptic.impact("light");
              openTelegramLink(supportTarget);
            }}
            className="min-h-11 rounded-xl border border-primary/30 bg-primary/15 px-3.5 text-xs font-semibold text-primary transition-colors hover:bg-primary/25"
          >
            {t("support_btn")}
          </button>
        </div>
      )}

      <span className="sr-only" role="status" aria-live="polite">
        {copiedKey ? t("copied") : ""}
      </span>
    </div>
  );
}
