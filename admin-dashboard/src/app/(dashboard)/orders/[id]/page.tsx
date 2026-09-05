"use client";

import React, { useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getOrder } from "@/lib/api/orders";
import { AdminOrderDetail } from "@/types/models";
import { formatMoney, formatDate } from "@/lib/utils";
import {
  OrderTransitionDialog,
  getOrderStatusBadgeVariant,
} from "@/components/orders/OrderTransitionDialog";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  ArrowLeft,
  Copy,
  Check,
  RefreshCw,
  ExternalLink,
  Shield,
  CreditCard,
  Truck,
  User,
  Package,
  AlertTriangle,
  Clock,
  Lock,
  ArrowRightCircle,
} from "lucide-react";

export default function OrderDetailPage() {
  const params = useParams();
  const orderId = Number(params?.id);
  const queryClient = useQueryClient();

  // State for transition dialog
  const [isTransitionDialogOpen, setIsTransitionDialogOpen] = useState(false);
  const [selectedTargetStatus, setSelectedTargetStatus] = useState<string | null>(null);
  const [copiedReference, setCopiedReference] = useState(false);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);

  const {
    data: order,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useQuery<AdminOrderDetail>({
    queryKey: ["order", orderId],
    queryFn: () => getOrder(orderId),
    enabled: !isNaN(orderId) && orderId > 0,
  });

  const handleCopyReference = (ref: string) => {
    if (typeof navigator !== "undefined" && navigator.clipboard) {
      navigator.clipboard.writeText(ref).then(() => {
        setCopiedReference(true);
        setTimeout(() => setCopiedReference(false), 2000);
      });
    }
  };

  const openTransitionDialog = (targetStatus?: string) => {
    setSelectedTargetStatus(targetStatus ?? null);
    setIsTransitionDialogOpen(true);
  };

  const handleTransitionSuccess = () => {
    queryClient.invalidateQueries({ queryKey: ["order", orderId] });
    queryClient.invalidateQueries({ queryKey: ["orders"] });
    setSuccessNotice("Order state transition executed and recorded in audit log.");
    setTimeout(() => setSuccessNotice(null), 5000);
  };

  if (isLoading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-8 w-40 rounded-xl" />
        <Card className="p-6 space-y-4 bg-slate-900 border-slate-800">
          <Skeleton className="h-10 w-72 rounded-xl" />
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <Skeleton className="h-28 rounded-xl" />
            <Skeleton className="h-28 rounded-xl" />
            <Skeleton className="h-28 rounded-xl" />
          </div>
        </Card>
      </div>
    );
  }

  if (isError || !order) {
    return (
      <div className="space-y-6">
        <Link
          href="/orders"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Orders</span>
        </Link>
        <Card className="border-rose-900/40 bg-rose-950/20 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <AlertTriangle className="w-6 h-6 text-rose-400 shrink-0" />
              <div>
                <h3 className="text-sm font-semibold text-rose-200">Order Not Found</h3>
                <p className="text-xs text-rose-300/80">
                  {(error as Error)?.message || "The requested order record does not exist or has been removed."}
                </p>
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => refetch()}>
              <RefreshCw className="w-3.5 h-3.5 mr-1" /> Retry
            </Button>
          </div>
        </Card>
      </div>
    );
  }

  const statusVariant = getOrderStatusBadgeVariant(order.status);
  const allowedTransitions = order.allowed_transitions ?? [];

  return (
    <div className="space-y-6">
      {/* Top Breadcrumb & Actions */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <Link
          href="/orders"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Orders List</span>
        </Link>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            className="h-8 px-2.5 text-slate-300 hover:text-white text-xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isFetching ? "animate-spin text-emerald-400" : ""}`} />
            <span>Refresh State</span>
          </Button>

          {allowedTransitions.length > 0 && (
            <Button
              variant="primary"
              size="sm"
              onClick={() => openTransitionDialog()}
              className="h-8 px-3 text-xs"
            >
              <ArrowRightCircle className="w-3.5 h-3.5 mr-1.5" />
              <span>Transition State</span>
            </Button>
          )}
        </div>
      </div>

      {/* Success Banner */}
      {successNotice && (
        <Alert variant="success" title="State Updated">
          {successNotice}
        </Alert>
      )}

      {/* Header Card */}
      <Card className="p-6 bg-slate-900/90 border-slate-800">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex items-center gap-3">
              <span className="text-xs text-slate-400 uppercase tracking-wider font-semibold">Order ID</span>
              <h1 className="text-xl sm:text-2xl font-mono font-bold text-white tracking-tight">
                {order.internal_order_id}
              </h1>
              <button
                type="button"
                onClick={() => handleCopyReference(order.internal_order_id)}
                className="p-1 rounded-md text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
                title="Copy internal order reference"
              >
                {copiedReference ? (
                  <Check className="w-4 h-4 text-emerald-400" />
                ) : (
                  <Copy className="w-4 h-4" />
                )}
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-4 text-xs text-slate-400">
              <span className="inline-flex items-center gap-1">
                <Clock className="w-3.5 h-3.5 text-slate-500" />
                Created: {formatDate(order.created_at)}
              </span>
              <span>•</span>
              <span>Updated: {formatDate(order.updated_at)}</span>
              {order.payment_confirmed_at && (
                <>
                  <span>•</span>
                  <span className="text-emerald-400/90">
                    Paid: {formatDate(order.payment_confirmed_at)}
                  </span>
                </>
              )}
              {order.fulfilled_at && (
                <>
                  <span>•</span>
                  <span className="text-cyan-400/90">
                    Fulfilled: {formatDate(order.fulfilled_at)}
                  </span>
                </>
              )}
            </div>
          </div>

          <div className="flex flex-col items-start md:items-end gap-2">
            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-400">Status:</span>
              <Badge variant={statusVariant} className="font-mono text-xs px-3 py-1">
                {order.status}
              </Badge>
            </div>
            <span className="text-[11px] text-slate-500">Database Record #{order.id}</span>
          </div>
        </div>

        {/* Diagnostic Banners */}
        {order.status === "FAILED" && order.failure_reason && (
          <div className="mt-4">
            <Alert variant="error" title="Order Failure Recorded">
              <span className="font-mono text-xs text-rose-200">{order.failure_reason}</span>
            </Alert>
          </div>
        )}

        {order.awaiting_input_correction && (
          <div className="mt-4">
            <Alert variant="warning" title="Awaiting Customer Input Correction">
              This order requires the customer to provide corrected delivery parameters in the Telegram bot interface.
            </Alert>
          </div>
        )}
      </Card>

      {/* State Transitions Card */}
      <Card className="border-slate-800 bg-slate-900/80">
        <CardHeader>
          <div className="flex items-center justify-between">
            <div>
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <ArrowRightCircle className="w-4 h-4 text-emerald-400" />
                <span>Authorized State Machine Transitions</span>
              </CardTitle>
              <CardDescription className="text-xs text-slate-400">
                Transitions are authoritatively governed by the backend state machine. Frontend rules never bypass backend validation.
              </CardDescription>
            </div>
            <span className="text-[11px] text-slate-500 font-mono">
              Current: <strong className="text-slate-200">{order.status}</strong>
            </span>
          </div>
        </CardHeader>
        <CardContent>
          {allowedTransitions.length === 0 ? (
            <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800 text-xs text-slate-400">
              <span className="font-medium text-slate-300">Terminal State Reached:</span> This order is in status{" "}
              <strong className="text-white font-mono">{order.status}</strong>. No further state transitions are permitted by domain rules.
            </div>
          ) : (
            <div className="space-y-3">
              <p className="text-xs text-slate-300">
                The following transitions are currently permitted from state <span className="font-mono font-semibold text-white">{order.status}</span>:
              </p>
              <div className="flex flex-wrap gap-2.5">
                {allowedTransitions.map((target) => {
                  const targetVariant = getOrderStatusBadgeVariant(target);
                  return (
                    <Button
                      key={target}
                      variant="outline"
                      size="sm"
                      onClick={() => openTransitionDialog(target)}
                      className="h-9 px-3 text-xs bg-slate-950/60 hover:bg-slate-800 border-slate-700 hover:border-slate-600 text-slate-200"
                    >
                      <span className="text-slate-400 mr-1.5">Transition to</span>
                      <Badge variant={targetVariant} className="font-mono text-[10px]">
                        {target}
                      </Badge>
                    </Button>
                  );
                })}
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Main Content Grid: Customer & Product & Payment & Supplier */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Customer Card */}
        <Card className="border-slate-800 bg-slate-900/80">
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <User className="w-4 h-4 text-emerald-400" />
                <span>Customer Summary</span>
              </CardTitle>
              {order.customer?.id && (
                <Link
                  href={`/customers/${order.customer.id}`}
                  className="text-xs text-emerald-400 hover:text-emerald-300 hover:underline inline-flex items-center gap-1"
                >
                  <span>View Customer Profile</span>
                  <ExternalLink className="w-3 h-3" />
                </Link>
              )}
            </div>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {order.customer ? (
              <div className="grid grid-cols-2 gap-3">
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Telegram User ID</span>
                  <span className="font-mono font-semibold text-slate-200">
                    {order.customer.telegram_user_id}
                  </span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Username</span>
                  <span className="font-semibold text-slate-200">
                    {order.customer.username ? `@${order.customer.username}` : "None"}
                  </span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">First Name</span>
                  <span className="text-slate-300">{order.customer.first_name || "—"}</span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Last Name</span>
                  <span className="text-slate-300">{order.customer.last_name || "—"}</span>
                </div>
              </div>
            ) : (
              <div className="text-slate-400 italic">No customer account associated with this record.</div>
            )}
            <p className="text-[11px] text-slate-500 pt-1">
              Customer identities are managed via Telegram. All profile fields are strictly read-only.
            </p>
          </CardContent>
        </Card>

        {/* Product Card */}
        <Card className="border-slate-800 bg-slate-900/80">
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <Package className="w-4 h-4 text-emerald-400" />
                <span>Product & Order Parameters</span>
              </CardTitle>
              {order.product?.id && (
                <Link
                  href={`/products/${order.product.id}`}
                  className="text-xs text-emerald-400 hover:text-emerald-300 hover:underline inline-flex items-center gap-1"
                >
                  <span>View Product in Catalog</span>
                  <ExternalLink className="w-3 h-3" />
                </Link>
              )}
            </div>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {order.product ? (
              <div className="grid grid-cols-2 gap-3">
                <div className="col-span-2 p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Product Name</span>
                  <span className="text-sm font-semibold text-white">{order.product.name}</span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Supplier Product ID</span>
                  <span className="font-mono text-slate-300">{order.product.supplier_product_id}</span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Ordered Quantity</span>
                  <span className="font-semibold text-slate-200">{order.quantity} unit(s)</span>
                </div>
                <div className="col-span-2 p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Customer Delivery Inputs</span>
                  <span className={order.has_collected_inputs ? "text-cyan-400 font-medium" : "text-slate-500"}>
                    {order.has_collected_inputs ? "Customer Inputs Provided (Sanitized)" : "None Required"}
                  </span>
                </div>
              </div>
            ) : (
              <div className="text-slate-400 italic">No product catalog entry linked.</div>
            )}
          </CardContent>
        </Card>

        {/* Payment Card */}
        <Card className="border-slate-800 bg-slate-900/80">
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <CreditCard className="w-4 h-4 text-emerald-400" />
                <span>Payment & Gateway Reference</span>
              </CardTitle>
              {order.payment?.status && (
                <Badge
                  variant={
                    order.payment.status === "COMPLETED" || order.payment.status === "PAID"
                      ? "success"
                      : order.payment.status === "PENDING"
                      ? "warning"
                      : "default"
                  }
                  className="font-mono text-[10px]"
                >
                  {order.payment.status}
                </Badge>
              )}
            </div>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {order.payment ? (
              <div className="grid grid-cols-2 gap-3">
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Paid Amount</span>
                  <span className="font-semibold text-white text-sm">
                    {formatMoney(order.payment.amount, order.payment.currency)}
                  </span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Wallet Method</span>
                  <span className="text-slate-200 font-medium">{order.payment.wallet_method}</span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Masked Wallet</span>
                  <span className="font-mono text-slate-300">
                    **** **** **** {order.payment.wallet_number_last4}
                  </span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Gateway Reference</span>
                  <span className="font-mono text-slate-300 truncate block" title={order.payment.gateway_reference || ""}>
                    {order.payment.gateway_reference || "—"}
                  </span>
                </div>
                {order.payment.gateway_transaction_id && (
                  <div className="col-span-2 p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                    <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Gateway Transaction ID</span>
                    <span className="font-mono text-slate-300 truncate block">
                      {order.payment.gateway_transaction_id}
                    </span>
                  </div>
                )}
              </div>
            ) : (
              <div className="text-slate-400 italic">No payment record attached to this transaction.</div>
            )}
            <p className="text-[10px] text-slate-500">
              Raw payment gateway payloads and customer card numbers are scrubbed from the API.
            </p>
          </CardContent>
        </Card>

        {/* Supplier / Fulfillment Card */}
        <Card className="border-slate-800 bg-slate-900/80">
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <Truck className="w-4 h-4 text-emerald-400" />
                <span>Supplier Fulfillment</span>
              </CardTitle>
              {order.supplier_order?.status && (
                <Badge
                  variant={
                    order.supplier_order.status === "COMPLETED" || order.supplier_order.status === "FULFILLED"
                      ? "success"
                      : order.supplier_order.status === "PENDING"
                      ? "info"
                      : "default"
                  }
                  className="font-mono text-[10px]"
                >
                  {order.supplier_order.status}
                </Badge>
              )}
            </div>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {order.supplier_order ? (
              <div className="grid grid-cols-2 gap-3">
                <div className="col-span-2 p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Supplier Order ID</span>
                  <span className="font-mono text-slate-200">
                    {order.supplier_order.supplier_order_id || "Pending dispatch"}
                  </span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Delivery Result</span>
                  <span className={order.supplier_order.has_delivery_result ? "text-emerald-400 font-medium" : "text-slate-500"}>
                    {order.supplier_order.has_delivery_result ? "Delivered (Sanitized Payload)" : "Not Available"}
                  </span>
                </div>
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800/80">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Fulfillment Timestamp</span>
                  <span className="text-slate-300">
                    {order.supplier_order.fulfilled_at ? formatDate(order.supplier_order.fulfilled_at) : "Pending fulfillment"}
                  </span>
                </div>
              </div>
            ) : (
              <div className="text-slate-400 italic">No supplier fulfillment dispatch created yet.</div>
            )}
            <p className="text-[10px] text-slate-500">
              Supplier API payloads and customer credentials are not exposed in the dashboard.
            </p>
          </CardContent>
        </Card>
      </div>

      {/* Immutable Financial Snapshot Card */}
      <Card className="border-slate-800 bg-slate-900/90 shadow-xl overflow-hidden">
        <CardHeader className="bg-slate-950/40 border-b border-slate-800">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <div className="p-2 rounded-lg bg-emerald-950/40 border border-emerald-800/40 text-emerald-400">
                <Shield className="w-4 h-4" />
              </div>
              <div>
                <CardTitle className="text-base font-semibold text-white flex items-center gap-2">
                  <span>Immutable Financial Snapshot</span>
                  <span className="inline-flex items-center gap-1 text-[10px] font-normal px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">
                    <Lock className="w-2.5 h-2.5" /> Read-Only
                  </span>
                </CardTitle>
                <CardDescription className="text-xs text-slate-400 mt-0.5">
                  Captured at order creation and not recalculated from current pricing settings.
                </CardDescription>
              </div>
            </div>
            <Badge variant="neutral" className="text-[11px] self-start sm:self-auto font-mono">
              Currency: {order.currency}
            </Badge>
          </div>
        </CardHeader>

        <CardContent className="p-5">
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-3">
            {/* Customer Price */}
            <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800">
              <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                Customer Unit Price
              </span>
              <span className="text-sm font-semibold text-slate-100">
                {formatMoney(order.customer_price_egp ?? order.customer_price, order.currency)}
              </span>
            </div>

            {/* Total Customer Amount */}
            <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800">
              <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                Total Customer Amount
              </span>
              <span className="text-sm font-bold text-emerald-400">
                {formatMoney(order.customer_amount, order.currency)}
              </span>
            </div>

            {/* Supplier Cost EGP */}
            <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800">
              <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                Supplier Cost (EGP)
              </span>
              <span className="text-sm font-semibold text-slate-200">
                {formatMoney(order.supplier_cost_egp ?? order.supplier_cost, "EGP")}
              </span>
            </div>

            {/* Payment Fee */}
            <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800">
              <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                Gateway Fee (EGP)
              </span>
              <span className="text-sm font-semibold text-slate-200">
                {formatMoney(order.gateway_fee_egp ?? order.payment_fee, "EGP")}
              </span>
            </div>

            {/* Risk Reserve */}
            <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800">
              <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                Risk Reserve (EGP)
              </span>
              <span className="text-sm font-semibold text-slate-200">
                {formatMoney(order.risk_reserve_egp ?? order.risk_reserve, "EGP")}
              </span>
            </div>

            {/* Profit EGP */}
            <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800">
              <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                Profit (EGP)
              </span>
              <span className="text-sm font-bold text-emerald-400">
                {formatMoney(order.profit_egp ?? order.gross_profit, "EGP")}
              </span>
            </div>

            {/* Net Profit */}
            <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800">
              <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                Net Profit
              </span>
              <span className="text-sm font-bold text-emerald-400">
                {formatMoney(order.net_profit, order.currency)}
              </span>
            </div>

            {/* Supplier Cost USDT */}
            <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800">
              <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                Supplier Cost (USDT)
              </span>
              <span className="text-sm font-mono text-slate-200">
                {order.supplier_cost_usdt ? `${order.supplier_cost_usdt} USDT` : "—"}
              </span>
            </div>

            {/* Exchange Rate Snapshot */}
            {order.exchange_rate_snapshot && (
              <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800 col-span-2">
                <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wider block mb-1">
                  Exchange Rate Snapshot
                </span>
                <span className="text-sm font-mono text-slate-200">
                  {order.exchange_rate_snapshot} EGP/USDT
                </span>
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      {/* State Transition Dialog */}
      <OrderTransitionDialog
        isOpen={isTransitionDialogOpen}
        onClose={() => setIsTransitionDialogOpen(false)}
        orderId={order.id}
        internalOrderId={order.internal_order_id}
        currentStatus={order.status}
        allowedTransitions={allowedTransitions}
        initialTargetStatus={selectedTargetStatus}
        onSuccess={handleTransitionSuccess}
        refetchOrder={refetch}
      />
    </div>
  );
}
