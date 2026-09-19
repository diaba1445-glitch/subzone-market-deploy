"use client";

import React from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AdminOrderListItem } from "@/types/models";
import { formatMoney, formatRelativeTime } from "@/lib/utils";
import { getOrderStatusBadgeVariant } from "@/components/orders/OrderTransitionDialog";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card";
import { Badge } from "@/components/ui/Badge";
import { Skeleton } from "@/components/ui/Skeleton";
import { ShoppingCart, ArrowRight, User, AlertTriangle } from "lucide-react";

interface RecentOrdersCardProps {
  orders: AdminOrderListItem[];
  totalOrders: number;
  failedOrdersCount?: number;
  isLoading: boolean;
  isError: boolean;
  onRetry?: () => void;
}

function getPaymentBadgeVariant(
  status: string | null | undefined
): "default" | "success" | "warning" | "danger" | "info" | "neutral" {
  switch (status?.toUpperCase()) {
    case "COMPLETED":
    case "PAID":
    case "CONFIRMED":
    case "SUCCESS":
      return "success";
    case "PENDING":
    case "CREATED":
    case "PROCESSING":
      return "warning";
    case "FAILED":
    case "CANCELLED":
    case "EXPIRED":
      return "danger";
    case "REFUNDED":
      return "neutral";
    default:
      return "neutral";
  }
}

function getFulfillmentBadge(
  supplierStatus: string | null | undefined,
  orderStatus: string
): { label: string; variant: "default" | "success" | "warning" | "danger" | "info" | "neutral" } {
  const effective = supplierStatus || orderStatus;
  return {
    label: effective,
    variant: getOrderStatusBadgeVariant(effective),
  };
}

export function RecentOrdersCard({
  orders,
  totalOrders,
  failedOrdersCount = 0,
  isLoading,
  isError,
  onRetry,
}: RecentOrdersCardProps) {
  const router = useRouter();

  return (
    <Card className="border-slate-800/80 bg-slate-900/80 shadow-xl flex flex-col h-full">
      <CardHeader className="p-3.5 sm:p-4 pb-3 border-b border-slate-800/80 flex flex-row items-center justify-between space-y-0">
        <div className="flex items-center gap-2 flex-wrap">
          <div className="w-6 h-6 rounded-md bg-emerald-950/60 border border-emerald-800/40 flex items-center justify-center text-emerald-400">
            <ShoppingCart className="w-3.5 h-3.5" />
          </div>
          <CardTitle className="text-sm font-bold text-white tracking-tight">
            Recent Orders
          </CardTitle>
          <span className="text-[10px] text-slate-400 font-mono">
            (latest {orders.length})
          </span>
          {failedOrdersCount > 0 && (
            <Link
              href="/orders?status=FAILED"
              className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-rose-500/20 text-rose-300 border border-rose-500/30 hover:bg-rose-500/30 transition-colors flex items-center gap-1"
              title="Inspect failed orders requiring operator retry or inspection"
            >
              <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" />
              <span>{failedOrdersCount} Failed</span>
            </Link>
          )}
        </div>

        <Link
          href="/orders"
          className="text-xs text-emerald-400 hover:text-emerald-300 flex items-center gap-1 font-medium transition-colors"
        >
          <span>View All ({totalOrders})</span>
          <ArrowRight className="w-3 h-3" />
        </Link>
      </CardHeader>

      <CardContent className="p-0 flex-1 flex flex-col justify-between">
        {isLoading ? (
          <div className="p-4 space-y-2.5">
            <Skeleton className="h-8 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-8 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-8 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-8 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-8 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-8 w-full rounded-lg bg-slate-800/50" />
          </div>
        ) : isError ? (
          <div className="p-6 text-center text-xs text-red-300 space-y-2">
            <AlertTriangle className="w-5 h-5 mx-auto text-red-400" />
            <p>Failed to load recent orders.</p>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                className="text-emerald-400 underline hover:text-emerald-300"
              >
                Retry
              </button>
            )}
          </div>
        ) : orders.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            No orders placed yet.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-950/40 text-slate-400 uppercase text-[10px] tracking-wider border-b border-slate-800/80">
                <tr>
                  <th className="px-3 py-2 font-medium">Order</th>
                  <th className="px-3 py-2 font-medium hidden sm:table-cell">Customer</th>
                  <th className="px-3 py-2 font-medium">Product</th>
                  <th className="px-3 py-2 font-medium text-right">Amount</th>
                  <th className="px-2 sm:px-3 py-2 font-medium text-center">
                    <span className="sm:hidden">Pay</span>
                    <span className="hidden sm:inline">Payment</span>
                  </th>
                  <th className="px-2 sm:px-3 py-2 font-medium text-center">
                    <span className="sm:hidden">Delivery</span>
                    <span className="hidden sm:inline">Fulfillment</span>
                  </th>
                  <th className="px-3 py-2 font-medium text-right">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/50 text-slate-300">
                {orders.map((order) => {
                  const displayId =
                    order.internal_order_id.length > 8
                      ? `#${order.internal_order_id.slice(-6)}`
                      : `#${order.internal_order_id}`;

                  const customerDisplay = order.username
                    ? `@${order.username}`
                    : `tg:${order.telegram_user_id}`;

                  const paymentVariant = getPaymentBadgeVariant(order.payment_status);
                  const fulfillment = getFulfillmentBadge(
                    order.supplier_status,
                    order.status
                  );

                  return (
                    <tr
                      key={order.id}
                      onClick={() =>
                        router.push(`/orders?search=${order.internal_order_id}`)
                      }
                      className="hover:bg-slate-800/40 cursor-pointer transition-colors group"
                      title={`Click to inspect order ${order.internal_order_id}`}
                    >
                      {/* Order ID */}
                      <td className="px-3 py-2.5 font-mono text-[11px] font-bold text-slate-200 group-hover:text-emerald-400 transition-colors">
                        {displayId}
                      </td>

                      {/* Customer (hidden on small mobile to avoid overflow) */}
                      <td className="px-3 py-2.5 text-slate-300 max-w-[110px] truncate text-[11px] hidden sm:table-cell">
                        <span className="flex items-center gap-1 truncate">
                          <User className="w-3 h-3 text-slate-500 shrink-0" />
                          <span className="truncate">{customerDisplay}</span>
                        </span>
                      </td>

                      {/* Product */}
                      <td className="px-3 py-2.5 text-slate-200 font-medium max-w-[130px] truncate text-[11px]">
                        {order.product_name || "Product"}
                      </td>

                      {/* Amount */}
                      <td className="px-3 py-2.5 text-right font-mono font-semibold text-emerald-400 text-[11px]">
                        {formatMoney(order.customer_amount, order.currency || "EGP")}
                      </td>

                      {/* Payment Status Badge */}
                      <td className="px-2 sm:px-3 py-2.5 text-center">
                        <Badge
                          variant={paymentVariant}
                          className="text-[9px] sm:text-[10px] py-0 px-1.5 font-mono uppercase tracking-tight"
                        >
                          {order.payment_status || "—"}
                        </Badge>
                      </td>

                      {/* Fulfillment Status Badge */}
                      <td className="px-2 sm:px-3 py-2.5 text-center">
                        <Badge
                          variant={fulfillment.variant}
                          className="text-[9px] sm:text-[10px] py-0 px-1.5 font-mono uppercase tracking-tight"
                        >
                          {fulfillment.label}
                        </Badge>
                      </td>

                      {/* Time */}
                      <td className="px-3 py-2.5 text-right font-mono text-[10px] text-slate-400">
                        {formatRelativeTime(order.created_at)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
