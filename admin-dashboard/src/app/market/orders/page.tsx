"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { getCustomerOrders } from "@/lib/api/market";
import { MarketOrderSummary } from "@/types/market";
import { useTelegram } from "@/context/TelegramContext";
import {
  Package,
  Clock,
  CheckCircle2,
  AlertCircle,
  XCircle,
  ChevronRight,
  ChevronLeft,
  Loader2,
  ShoppingBag,
} from "lucide-react";
import clsx from "clsx";

export default function MarketOrdersPage() {
  const { t, isRTL, haptic, isReady, formatPrice } = useTelegram();
  const [orders, setOrders] = useState<MarketOrderSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<"all" | "pending" | "completed">("all");

  useEffect(() => {
    if (!isReady) return; // Fix CRASH-5: wait for auth before fetching
    getCustomerOrders()
      .then((data) => setOrders(data))
      .catch((err) => console.error("Failed to load customer orders:", err))
      .finally(() => setLoading(false));
  }, [isReady]);

  const filteredOrders = orders.filter((o) => {
    if (filter === "pending") {
      return ["PENDING_PAYMENT", "PAYMENT_CREATED", "PAYMENT_PENDING"].includes(o.status);
    }
    if (filter === "completed") {
      return o.status === "FULFILLED";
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
          className: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20",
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
      default:
        return {
          label: t("status_pending"),
          icon: Clock,
          className: "bg-amber-500/10 text-amber-400 border-amber-500/20",
        };
    }
  };

  const Chevron = isRTL ? ChevronLeft : ChevronRight;

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="p-4 rounded-2xl bg-gradient-to-br from-[#121829] to-[#0a0e1a] border border-slate-800/80 shadow-lg">
        <div className="flex items-center gap-2.5">
          <div className="w-9 h-9 rounded-xl bg-indigo-500/10 border border-indigo-500/30 flex items-center justify-center text-indigo-400">
            <Package className="w-5 h-5" />
          </div>
          <div>
            <h1 className="font-bold text-base text-white">{t("orders_title")}</h1>
            <p className="text-xs text-slate-400">
              {orders.length} {t("total_orders").toLowerCase()}
            </p>
          </div>
        </div>

        {/* Filter Pills */}
        <div className="flex items-center gap-2 mt-4 text-xs">
          {(
            [
              { id: "all", label: t("filter_all") },
              { id: "pending", label: t("filter_pending") },
              { id: "completed", label: t("filter_completed") },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              onClick={() => {
                haptic.selection();
                setFilter(item.id);
              }}
              className={clsx(
                "px-3 py-1.5 rounded-xl font-medium transition-all",
                filter === item.id
                  ? "bg-indigo-600 text-white shadow-sm"
                  : "bg-slate-900 text-slate-400 border border-slate-800 hover:text-slate-200"
              )}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {/* Orders List */}
      {loading ? (
        <div className="py-20 flex flex-col items-center justify-center text-center space-y-3">
          <Loader2 className="w-8 h-8 text-indigo-400 animate-spin" />
          <p className="text-xs text-slate-400">Loading orders...</p>
        </div>
      ) : filteredOrders.length === 0 ? (
        <div className="py-16 bg-slate-900/40 rounded-2xl border border-slate-800/80 flex flex-col items-center justify-center text-center p-6 space-y-3">
          <div className="w-12 h-12 rounded-full bg-slate-800/60 flex items-center justify-center text-slate-500">
            <ShoppingBag className="w-6 h-6" />
          </div>
          <h3 className="text-sm font-semibold text-white">{t("no_orders")}</h3>
          <Link
            href="/market"
            className="px-4 py-2 rounded-xl bg-indigo-600 text-white text-xs font-semibold shadow-md shadow-indigo-600/25"
          >
            {t("start_shopping")}
          </Link>
        </div>
      ) : (
        <div className="space-y-2.5">
          {filteredOrders.map((order) => {
            const badge = getStatusBadge(order.status);
            const BadgeIcon = badge.icon;
            const dateStr = new Date(order.created_at).toLocaleDateString(
              isRTL ? "ar-EG" : "en-US",
              { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }
            );

            return (
              <Link
                key={order.id}
                href={`/market/orders/${order.id}`}
                onClick={() => haptic.selection()}
                className="block p-4 rounded-2xl bg-[#0c101d] border border-slate-800/90 hover:border-indigo-500/40 transition-all hover:shadow-lg active:scale-[0.99]"
              >
                <div className="flex items-start justify-between gap-2 mb-2">
                  <div>
                    <h3 className="font-bold text-sm text-white line-clamp-1">
                      {order.product_name}
                    </h3>
                    <p className="text-[11px] font-mono text-slate-500">
                      {order.internal_order_id}
                    </p>
                  </div>
                  <span
                    className={clsx(
                      "inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-semibold border",
                      badge.className
                    )}
                  >
                    <BadgeIcon className="w-3.5 h-3.5" />
                    <span>{badge.label}</span>
                  </span>
                </div>

                <div className="pt-2 border-t border-slate-800/70 flex items-center justify-between text-xs text-slate-400">
                  <div className="flex items-center gap-2">
                    <span className="text-slate-500">{dateStr}</span>
                    <span>•</span>
                    <span className="font-semibold text-white">
                      {formatPrice(order.customer_amount, order.crypto_amount)}
                    </span>
                  </div>
                  <div className="flex items-center gap-1 text-indigo-400 font-medium text-[11px]">
                    <span>{t("order_tracker")}</span>
                    <Chevron className="w-3.5 h-3.5" />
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
