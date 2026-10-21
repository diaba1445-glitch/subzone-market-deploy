"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { getCustomerOrders } from "@/lib/api/market";
import { MarketOrderSummary } from "@/types/market";
import { useTelegram } from "@/context/TelegramContext";
import { formatCount } from "@/lib/plural";
import { getIntlLocale } from "@/lib/intl";
import {
  Package,
  Clock,
  CheckCircle2,
  AlertCircle,
  XCircle,
  ChevronRight,
  ChevronLeft,
  RotateCcw,
  ShoppingBag,
} from "lucide-react";
import clsx from "clsx";

export default function MarketOrdersPage() {
  const { t, isRTL, haptic, isReady, formatPrice, lang } = useTelegram();
  const [orders, setOrders] = useState<MarketOrderSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [filter, setFilter] = useState<"all" | "pending" | "completed">("all");

  useEffect(() => {
    if (!isReady) return;

    let cancelled = false;
    setLoading(true);
    setLoadError(false);

    getCustomerOrders()
      .then((data) => {
        if (!cancelled) setOrders(data);
      })
      .catch((err) => {
        console.error("Failed to load customer orders:", err);
        if (!cancelled) setLoadError(true);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isReady, reloadToken]);

  const filteredOrders = orders.filter((order) => {
    if (filter === "pending") {
      return ["PENDING_PAYMENT", "PAYMENT_CREATED", "PAYMENT_PENDING"].includes(order.status);
    }
    if (filter === "completed") {
      return order.status === "FULFILLED";
    }
    return true;
  });

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "FULFILLED":
        return {
          label: t("status_fulfilled"),
          icon: CheckCircle2,
          className: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20",
        };
      case "PAYMENT_CONFIRMED":
      case "FULFILLMENT_PENDING":
      case "FULFILLMENT_PROCESSING":
        return {
          label: t("status_processing"),
          icon: Clock,
          className: "bg-primary/10 text-primary border-primary/20",
        };
      case "CANCELLED":
        return {
          label: t("status_cancelled"),
          icon: XCircle,
          className: "bg-slate-800 text-slate-400 border-slate-700",
        };
      case "FAILED":
        return {
          label: t("status_failed"),
          icon: AlertCircle,
          className: "bg-rose-500/10 text-rose-400 border-rose-500/20",
        };
      case "PENDING_PAYMENT":
      case "PAYMENT_CREATED":
      case "PAYMENT_PENDING":
        return {
          label: t("status_pending"),
          icon: Clock,
          className: "bg-amber-500/10 text-amber-400 border-amber-500/20",
        };
      default:
        return {
          label: t("status_unknown"),
          icon: Clock,
          className: "bg-slate-800 text-slate-400 border-slate-700",
        };
    }
  };

  const Chevron = isRTL ? ChevronLeft : ChevronRight;
  const orderCount = formatCount(
    getIntlLocale(lang),
    orders.length,
    isRTL
      ? { zero: "طلب", one: "طلب", two: "طلبان", few: "طلبات", many: "طلباً", other: "طلب" }
      : { one: "order", other: "orders" }
  );

  return (
    <div className="space-y-4">
      <div className="rounded-2xl border border-slate-800/80 bg-surface-raised p-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-primary/30 bg-primary/10 text-primary">
            <Package className="h-5 w-5" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-base font-bold text-white">{t("orders_title")}</h1>
            <p className="text-xs text-slate-400">{orderCount}</p>
          </div>
        </div>

        <div
          role="group"
          aria-label={isRTL ? "تصفية الطلبات" : "Filter orders"}
          className="mt-4 flex flex-wrap items-center gap-2 text-xs"
        >
          {(
            [
              { id: "all", label: t("filter_all") },
              { id: "pending", label: t("filter_pending") },
              { id: "completed", label: t("filter_completed") },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                haptic.selection();
                setFilter(item.id);
              }}
              aria-pressed={filter === item.id}
              className={clsx(
                "min-h-11 rounded-xl px-3.5 font-medium transition-colors",
                filter === item.id
                  ? "bg-primary text-primary-foreground"
                  : "border border-slate-800 bg-slate-900 text-slate-400 hover:text-slate-200"
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {loading ? (
        <div role="status" aria-live="polite" className="space-y-2.5">
          <span className="sr-only">{t("loading_orders")}</span>
          {Array.from({ length: 3 }).map((_, index) => (
            <div
              key={index}
              aria-hidden="true"
              className="animate-pulse space-y-3 rounded-2xl border border-slate-800/80 bg-[#0c101d] p-4"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex-1 space-y-2">
                  <div className="h-3.5 w-2/3 rounded bg-slate-800" />
                  <div className="h-2.5 w-1/3 rounded bg-slate-800" />
                </div>
                <div className="h-6 w-20 rounded-full bg-slate-800" />
              </div>
              <div className="h-px bg-slate-800" />
              <div className="flex justify-between">
                <div className="h-2.5 w-1/3 rounded bg-slate-800" />
                <div className="h-2.5 w-1/4 rounded bg-slate-800" />
              </div>
            </div>
          ))}
        </div>
      ) : loadError ? (
        <div className="flex flex-col items-center justify-center space-y-3 rounded-2xl border border-rose-500/20 bg-slate-900/40 p-6 text-center">
          <AlertCircle className="h-9 w-9 text-rose-400" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-white">{t("orders_load_failed")}</h3>
          <p className="max-w-xs text-xs leading-relaxed text-slate-400">
            {t("products_load_failed_hint")}
          </p>
          <button
            type="button"
            onClick={() => {
              haptic.selection();
              setReloadToken((value) => value + 1);
            }}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground hover:bg-primary-hover"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            {t("retry")}
          </button>
        </div>
      ) : filteredOrders.length === 0 ? (
        <div className="flex flex-col items-center justify-center space-y-3 rounded-2xl border border-slate-800/80 bg-slate-900/40 p-6 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-slate-800/60 text-slate-500">
            <ShoppingBag className="h-6 w-6" aria-hidden="true" />
          </div>
          <h3 className="text-sm font-semibold text-white">{t("no_orders")}</h3>
          <Link
            href="/market"
            className="inline-flex min-h-11 items-center rounded-xl bg-primary px-4 text-xs font-semibold text-primary-foreground hover:bg-primary-hover"
          >
            {t("start_shopping")}
          </Link>
        </div>
      ) : (
        <div className="space-y-2.5">
          {filteredOrders.map((order) => {
            const badge = getStatusBadge(order.status);
            const BadgeIcon = badge.icon;
            const dateStr = new Date(order.created_at).toLocaleString(
              getIntlLocale(lang),
              { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }
            );

            return (
              <Link
                key={order.id}
                href={`/market/orders/${order.id}`}
                onClick={() => haptic.selection()}
                className="block rounded-2xl border border-slate-800/90 bg-[#0c101d] p-4 transition-colors hover:border-primary/40 active:scale-[0.99]"
              >
                <div className="mb-2 flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="line-clamp-1 text-sm font-bold text-white">
                      {order.product_name}
                    </h3>
                    <p dir="ltr" className="truncate text-start font-mono text-2xs text-slate-500">
                      {order.internal_order_id}
                    </p>
                  </div>
                  <span
                    className={clsx(
                      "inline-flex shrink-0 items-center gap-1 rounded-full border px-2.5 py-1 text-2xs font-semibold",
                      badge.className
                    )}
                  >
                    <BadgeIcon className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{badge.label}</span>
                  </span>
                </div>

                <div className="flex items-center justify-between gap-2 border-t border-slate-800/70 pt-2 text-xs text-slate-400">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-slate-500">{dateStr}</span>
                    <span aria-hidden="true">·</span>
                    <span className="font-semibold tabular-nums text-white">
                      {formatPrice(order.customer_amount, order.crypto_amount)}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1 text-2xs font-medium text-primary">
                    <span>{t("order_tracker")}</span>
                    <Chevron className="h-3.5 w-3.5" aria-hidden="true" />
                  </div>
                </div>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
