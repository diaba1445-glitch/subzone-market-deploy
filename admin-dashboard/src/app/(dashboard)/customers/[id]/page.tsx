"use client";

import React, { useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "@/context/AuthContext";
import { getCustomer, getCustomerWallet, adminAdjustWallet, sendCustomerDirectMessage, WalletAdjustmentRequest } from "@/lib/api/customers";
import { AdminCustomerDetail, AdminCustomerOrderSummary, AdminCustomerWalletDetail } from "@/types/models";
import { formatMoney, formatDate } from "@/lib/utils";
import { getOrderStatusBadgeVariant } from "@/components/orders/OrderTransitionDialog";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { Dialog } from "@/components/ui/Dialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  ArrowLeft,
  RefreshCw,
  User,
  ShoppingBag,
  DollarSign,
  Gift,
  Calendar,
  Clock,
  ChevronRight,
  AlertTriangle,
  Wallet,
  ArrowDownLeft,
  ArrowUpRight,
  PlusCircle,
  MinusCircle,
  MessageSquare,
  Send,
  CheckCircle2,
  ShieldAlert,
} from "lucide-react";

export default function CustomerDetailPage() {
  const params = useParams();
  const customerId = Number(params?.id);
  const { user } = useAuth();
  const isSuperadmin = user?.role === "superadmin";
  const queryClient = useQueryClient();

  // Direct message modal state
  const [showMessageModal, setShowMessageModal] = useState(false);
  const [directMessageText, setDirectMessageText] = useState("");
  const [messageSending, setMessageSending] = useState(false);
  const [messageError, setMessageError] = useState<string | null>(null);
  const [messageSuccess, setMessageSuccess] = useState<string | null>(null);

  // GAP-07: Wallet adjustment form state
  const [showAdjust, setShowAdjust] = useState(false);
  const [adjustType, setAdjustType] = useState<"credit" | "debit">("credit");
  const [adjustAmount, setAdjustAmount] = useState("");
  const [adjustReason, setAdjustReason] = useState("");
  const [adjustLoading, setAdjustLoading] = useState(false);
  const [adjustError, setAdjustError] = useState<string | null>(null);
  const [adjustSuccess, setAdjustSuccess] = useState<string | null>(null);

  const {
    data: customer,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useQuery<AdminCustomerDetail>({
    queryKey: ["customer", customerId],
    queryFn: () => getCustomer(customerId),
    enabled: !isNaN(customerId) && customerId > 0,
  });

  const {
    data: walletDetail,
    isLoading: isWalletLoading,
    refetch: refetchWallet,
  } = useQuery<AdminCustomerWalletDetail>({
    queryKey: ["customer-wallet", customerId],
    queryFn: () => getCustomerWallet(customerId),
    enabled: !isNaN(customerId) && customerId > 0,
  });

  if (isLoading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-8 w-44 rounded-xl" />
        <Card className="p-6 space-y-4 bg-slate-900 border-slate-800">
          <Skeleton className="h-10 w-64 rounded-xl" />
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-24 rounded-xl" />
          </div>
        </Card>
      </div>
    );
  }

  if (isError || !customer) {
    return (
      <div className="space-y-6">
        <Link
          href="/customers"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Customers</span>
        </Link>
        <Card className="border-rose-900/40 bg-rose-950/20 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <AlertTriangle className="w-6 h-6 text-rose-400 shrink-0" />
              <div>
                <h3 className="text-sm font-semibold text-rose-200">Customer Not Found</h3>
                <p className="text-xs text-rose-300/80">
                  {(error as Error)?.message || "The requested customer profile does not exist."}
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

  const fullName = [customer.first_name, customer.last_name].filter(Boolean).join(" ");
  const displayName = customer.username
    ? `@${customer.username}`
    : fullName
    ? fullName
    : `Customer #${customer.id}`;

  const recentOrders = customer.recent_orders ?? [];

  // GAP-07: Wallet adjustment submit handler
  const handleAdjustWallet = async (e: React.FormEvent) => {
    e.preventDefault();
    const amt = parseFloat(adjustAmount);
    if (isNaN(amt) || amt <= 0) {
      setAdjustError("Please enter a valid positive amount.");
      return;
    }
    if (!adjustReason.trim()) {
      setAdjustError("A reason is required for all wallet adjustments.");
      return;
    }
    setAdjustLoading(true);
    setAdjustError(null);
    setAdjustSuccess(null);
    try {
      const targetWalletId = walletDetail?.wallet?.id || customer?.wallet?.id;
      const result = await adminAdjustWallet(
        customerId,
        {
          adjustment_type: adjustType,
          amount: amt,
          reason: adjustReason.trim(),
          idempotency_key: `adj_${customerId}_${Date.now()}`,
        },
        targetWalletId
      );
      setAdjustSuccess(
        `${adjustType === "credit" ? "Credited" : "Debited"} ${result.amount.toFixed(2)} EGP. ` +
          `New balance: ${result.balance_after.toFixed(2)} EGP.`
      );
      setAdjustAmount("");
      setAdjustReason("");
      setShowAdjust(false);
      queryClient.invalidateQueries({ queryKey: ["customer-wallet", customerId] });
      queryClient.invalidateQueries({ queryKey: ["customer", customerId] });
    } catch (err: unknown) {
      setAdjustError(
        err instanceof Error ? err.message : "Wallet adjustment failed. Please retry."
      );
    } finally {
      setAdjustLoading(false);
    }
  };

  // Direct message submit handler
  const handleSendMessage = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!directMessageText.trim()) {
      setMessageError("Message content cannot be empty.");
      return;
    }
    setMessageSending(true);
    setMessageError(null);
    setMessageSuccess(null);
    try {
      await sendCustomerDirectMessage(customerId, directMessageText.trim());
      setMessageSuccess("Message successfully delivered to customer via Telegram bot!");
      setDirectMessageText("");
      queryClient.invalidateQueries({ queryKey: ["customer", customerId] });
    } catch (err: unknown) {
      const errMsg = err instanceof Error ? err.message : "Failed to send message.";
      setMessageError(errMsg);
      if (errMsg.toLowerCase().includes("blocked") || errMsg.toLowerCase().includes("deactivated")) {
        queryClient.invalidateQueries({ queryKey: ["customer", customerId] });
      }
    } finally {
      setMessageSending(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Top Breadcrumbs & Actions */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <Link
          href="/customers"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Customers List</span>
        </Link>

        <div className="flex items-center gap-2 self-start sm:self-auto">
          <Button
            variant="primary"
            size="sm"
            onClick={() => {
              setMessageError(null);
              setMessageSuccess(null);
              setShowMessageModal(true);
            }}
            className="h-8 px-3 text-xs bg-emerald-600 hover:bg-emerald-500 text-white shadow-sm flex items-center gap-1.5"
          >
            <MessageSquare className="w-3.5 h-3.5" />
            <span>Send Direct Message</span>
          </Button>

          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              refetch();
              refetchWallet();
            }}
            disabled={isFetching || isWalletLoading}
            className="h-8 px-2.5 text-slate-300 hover:text-white text-xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isFetching || isWalletLoading ? "animate-spin text-emerald-400" : ""}`} />
            <span>Refresh</span>
          </Button>
        </div>
      </div>

      {/* Profile Header Card */}
      <Card className="p-6 bg-slate-900/90 border-slate-800">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="flex items-start gap-4">
            <div className="p-3.5 rounded-2xl bg-slate-800 border border-slate-700 text-emerald-400 shrink-0">
              <User className="w-6 h-6" />
            </div>
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="text-xl font-bold text-white tracking-tight">{displayName}</h1>
                <Badge variant="neutral" className="font-mono text-xs">
                  TG: {customer.telegram_user_id}
                </Badge>
                {customer.is_bot_blocked ? (
                  <span
                    className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-rose-950/70 text-rose-300 border border-rose-800/70 shadow-sm"
                    title={customer.blocked_at ? `Bot blocked on ${formatDate(customer.blocked_at)}` : "Customer blocked or stopped the bot"}
                  >
                    <ShieldAlert className="w-3.5 h-3.5 text-rose-400" />
                    <span>Bot Blocked</span>
                  </span>
                ) : (
                  <span
                    className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-emerald-950/60 text-emerald-300 border border-emerald-800/50 shadow-sm"
                    title="Bot is active and reachable"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                    <span>Bot Active</span>
                  </span>
                )}
                {customer.language_code && (
                  <Badge variant="neutral" className="text-[10px] font-mono uppercase">
                    {customer.language_code}
                  </Badge>
                )}
              </div>
              {customer.username && fullName && (
                <p className="text-xs text-slate-300 font-medium">{fullName}</p>
              )}
              <div className="flex flex-wrap items-center gap-4 text-xs text-slate-400 pt-1">
                <span className="inline-flex items-center gap-1">
                  <Calendar className="w-3.5 h-3.5 text-slate-500" />
                  Registered: {formatDate(customer.registered_at)}
                </span>
                <span>•</span>
                <span className="inline-flex items-center gap-1">
                  <Clock className="w-3.5 h-3.5 text-slate-500" />
                  Last Active: {formatDate(customer.last_activity_at)}
                </span>
              </div>
            </div>
          </div>

          <div className="text-right self-start md:self-auto">
            <span className="text-[11px] text-slate-500 font-mono">System User ID #{customer.id}</span>
          </div>
        </div>

        {/* Bot Blocked Warning Alert */}
        {customer.is_bot_blocked && (
          <div className="mt-4">
            <Alert variant="error" title="Bot Blocked by Customer">
              This customer stopped or blocked the Subzone Telegram storefront bot{customer.blocked_at ? ` on ${formatDate(customer.blocked_at)}` : ""}.
              Automated notifications, announcement broadcasts, and direct messages cannot be delivered until the customer restarts the bot.
            </Alert>
          </div>
        )}

        {/* Read-Only Governance Banner */}
        <div className="mt-4">
          <Alert variant="info" title="Read-Only Telegram Profile">
            Customer authentication, wallet accounts, and identity credentials are governed exclusively via Telegram.
            No admin moderation actions (ban, block, suspend, balance adjustments, or profile edits) are supported by the domain.
          </Alert>
        </div>
      </Card>

      {/* Server-Computed Metric Cards (NO Local Frontend Calculations) */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Total Spent */}
        <Card className="p-4 bg-slate-900/80 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Total Lifetime Spent</span>
            <div className="p-2 rounded-lg bg-emerald-950/50 text-emerald-400 border border-emerald-800/40">
              <DollarSign className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-2">
            <span className="text-xl font-bold text-white tracking-tight">
              {formatMoney(customer.total_spent, "EGP")}
            </span>
            <p className="text-[11px] text-slate-500 mt-1">Fulfilled and completed purchases</p>
          </div>
        </Card>

        {/* Completed Orders Count */}
        <Card className="p-4 bg-slate-900/80 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Completed Orders</span>
            <div className="p-2 rounded-lg bg-cyan-950/50 text-cyan-400 border border-cyan-800/40">
              <ShoppingBag className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-2">
            <span className="text-xl font-bold text-white tracking-tight">
              {customer.order_count}
            </span>
            <p className="text-[11px] text-slate-500 mt-1">Paid and delivered transactions</p>
          </div>
        </Card>

        {/* Last Order Date */}
        <Card className="p-4 bg-slate-900/80 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Last Purchase</span>
            <div className="p-2 rounded-lg bg-indigo-950/50 text-indigo-400 border border-indigo-800/40">
              <Clock className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-2">
            <span className="text-sm font-semibold text-slate-200 block truncate" title={customer.last_order_at ? formatDate(customer.last_order_at) : "No orders"}>
              {customer.last_order_at ? formatDate(customer.last_order_at) : "No purchases yet"}
            </span>
            <p className="text-[11px] text-slate-500 mt-1">Most recent completed order</p>
          </div>
        </Card>

        {/* Giveaway Participations */}
        <Card className="p-4 bg-slate-900/80 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Giveaways Entered</span>
            <div className="p-2 rounded-lg bg-amber-950/50 text-amber-400 border border-amber-800/40">
              <Gift className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-2">
            <span className="text-xl font-bold text-white tracking-tight">
              {customer.giveaway_participation_count}
            </span>
            <p className="text-[11px] text-slate-500 mt-1">Promotional campaigns participated in</p>
          </div>
        </Card>
      </div>

      {/* Customer Identity Card */}
      <Card className="border-slate-800 bg-slate-900/80">
        <CardHeader>
          <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
            <User className="w-4 h-4 text-emerald-400" />
            <span>Customer Account Identity</span>
          </CardTitle>
          <CardDescription className="text-xs text-slate-400">
            Immutable user attributes stored in the Subzone database.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-xs">
            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Database ID</span>
              <span className="font-mono text-slate-200 font-semibold">#{customer.id}</span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Telegram User ID</span>
              <span className="font-mono text-slate-200 font-semibold">{customer.telegram_user_id}</span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Telegram Username</span>
              <span className="text-slate-200 font-semibold">
                {customer.username ? `@${customer.username}` : "None"}
              </span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Language Code</span>
              <span className="font-mono text-slate-200 uppercase">
                {customer.language_code || "Not set"}
              </span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">First Name</span>
              <span className="text-slate-300">{customer.first_name || "—"}</span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Last Name</span>
              <span className="text-slate-300">{customer.last_name || "—"}</span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Registered Timestamp</span>
              <span className="text-slate-300 whitespace-nowrap">{formatDate(customer.registered_at)}</span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Last Activity Timestamp</span>
              <span className="text-slate-300 whitespace-nowrap">{formatDate(customer.last_activity_at)}</span>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Customer Subzone Wallet Overview & Transactions */}
      <Card className="border-slate-800 bg-slate-900/80 overflow-hidden">
        <CardHeader className="border-b border-slate-800 bg-slate-950/30">
          <div className="flex items-center justify-between">
            <div>
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <Wallet className="w-4 h-4 text-indigo-400" />
                <span>Customer Subzone Wallet (Financial Ledger)</span>
              </CardTitle>
              <CardDescription className="text-xs text-slate-400">
                Server-enforced balance derived from immutable financial ledger transactions.
              </CardDescription>
            </div>
            {walletDetail?.wallet && (
              <Badge variant="success" className="font-mono text-xs">
                Active Wallet
              </Badge>
            )}
          </div>
        </CardHeader>

        <CardContent className="p-5 space-y-5">
          {/* Wallet Balances Summary Strip */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Available Balance</span>
              <span className="font-mono text-base text-emerald-400 font-bold">
                {formatMoney(walletDetail?.wallet?.balance ?? 0, "EGP")}
              </span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Locked Balance</span>
              <span className="font-mono text-base text-amber-400 font-bold">
                {formatMoney(walletDetail?.wallet?.locked_balance ?? 0, "EGP")}
              </span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Total Earned</span>
              <span className="font-mono text-base text-indigo-300 font-bold">
                {formatMoney(walletDetail?.wallet?.total_earned ?? 0, "EGP")}
              </span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Total Spent</span>
              <span className="font-mono text-base text-rose-300 font-bold">
                {formatMoney(walletDetail?.wallet?.total_spent ?? 0, "EGP")}
              </span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Total Withdrawn</span>
              <span className="font-mono text-base text-slate-400 font-bold">
                {formatMoney(walletDetail?.wallet?.total_withdrawn ?? 0, "EGP")}
              </span>
            </div>
          </div>

          {/* GAP-07: Superadmin Wallet Adjustment — visible to superadmin only */}
          {isSuperadmin && (
            <div className="border border-amber-800/40 rounded-xl overflow-hidden bg-amber-950/10">
              <div className="px-4 py-2.5 flex items-center justify-between border-b border-amber-800/30">
                <span className="text-xs font-semibold text-amber-300 flex items-center gap-1.5">
                  <Wallet className="w-3.5 h-3.5" />
                  Superadmin: Manual Wallet Adjustment
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => { setShowAdjust((v) => !v); setAdjustError(null); setAdjustSuccess(null); }}
                  className="h-7 px-2 text-xs border-amber-700/50 text-amber-300 hover:text-white"
                >
                  {showAdjust ? "Cancel" : "Adjust Balance"}
                </Button>
              </div>

              {adjustSuccess && (
                <div className="px-4 py-3 text-xs text-emerald-400 bg-emerald-950/20 border-b border-emerald-800/30 font-mono">
                  ✓ {adjustSuccess}
                </div>
              )}

              {showAdjust && (
                <form onSubmit={handleAdjustWallet} className="p-4 space-y-3">
                  {adjustError && (
                    <div className="p-2.5 rounded-lg bg-rose-950/30 border border-rose-700/40 text-xs text-rose-400">
                      {adjustError}
                    </div>
                  )}
                  <div className="grid grid-cols-2 gap-2">
                    <button
                      type="button"
                      onClick={() => setAdjustType("credit")}
                      className={`flex items-center justify-center gap-1.5 py-2 rounded-lg text-xs font-bold transition border ${
                        adjustType === "credit"
                          ? "bg-emerald-600 border-emerald-500 text-white"
                          : "bg-slate-900 border-slate-700 text-slate-400 hover:text-white"
                      }`}
                    >
                      <PlusCircle className="w-3.5 h-3.5" /> Credit
                    </button>
                    <button
                      type="button"
                      onClick={() => setAdjustType("debit")}
                      className={`flex items-center justify-center gap-1.5 py-2 rounded-lg text-xs font-bold transition border ${
                        adjustType === "debit"
                          ? "bg-rose-600 border-rose-500 text-white"
                          : "bg-slate-900 border-slate-700 text-slate-400 hover:text-white"
                      }`}
                    >
                      <MinusCircle className="w-3.5 h-3.5" /> Debit
                    </button>
                  </div>
                  <input
                    type="number"
                    min="0.01"
                    step="0.01"
                    placeholder="Amount (EGP)"
                    value={adjustAmount}
                    onChange={(e) => setAdjustAmount(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs font-mono focus:outline-none focus:border-amber-500/60 placeholder-slate-600"
                    required
                  />
                  <input
                    type="text"
                    placeholder="Reason (required for audit trail)"
                    value={adjustReason}
                    onChange={(e) => setAdjustReason(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-white text-xs focus:outline-none focus:border-amber-500/60 placeholder-slate-600"
                    required
                    maxLength={250}
                  />
                  <Button
                    type="submit"
                    variant="primary"
                    size="sm"
                    disabled={adjustLoading || !adjustAmount || !adjustReason.trim()}
                    className={`w-full ${adjustType === "credit" ? "bg-emerald-700 hover:bg-emerald-600" : "bg-rose-700 hover:bg-rose-600"}`}
                  >
                    {adjustLoading
                      ? "Processing..."
                      : adjustType === "credit"
                      ? `Credit ${parseFloat(adjustAmount || "0").toFixed(2)} EGP`
                      : `Debit ${parseFloat(adjustAmount || "0").toFixed(2)} EGP`}
                  </Button>
                  <p className="text-[10px] text-amber-400/70 text-center">
                    ⚠ Irreversible ledger entry. Confirm amount and reason before submitting.
                  </p>
                </form>
              )}
            </div>
          )}

          {/* Recent Wallet Transactions Table */}
          <div className="border border-slate-800/80 rounded-xl overflow-hidden">
            <div className="px-4 py-2.5 bg-slate-950/50 border-b border-slate-800 flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-300">Recent Wallet Ledger Entries (Last 50)</span>
              <span className="text-[11px] text-slate-500 font-mono">
                {walletDetail?.recent_transactions.length ?? 0} transaction(s)
              </span>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-800 bg-slate-950/30 text-[10px] font-semibold text-slate-400 uppercase tracking-wider">
                    <th className="px-4 py-2.5">Seq #</th>
                    <th className="px-4 py-2.5">Date (UTC)</th>
                    <th className="px-4 py-2.5">Type</th>
                    <th className="px-4 py-2.5">Amount</th>
                    <th className="px-4 py-2.5">Balance After</th>
                    <th className="px-4 py-2.5">Reference</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 text-xs font-mono">
                  {isWalletLoading ? (
                    <tr>
                      <td colSpan={6} className="py-6 text-center text-slate-500 text-xs font-sans">
                        Loading wallet transactions...
                      </td>
                    </tr>
                  ) : !walletDetail || walletDetail.recent_transactions.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-6 text-center text-slate-500 text-xs font-sans">
                        No wallet transactions recorded for this customer.
                      </td>
                    </tr>
                  ) : (
                    walletDetail.recent_transactions.map((tx) => {
                      const deltaNum = Number(tx.available_delta);
                      const isCredit = deltaNum > 0;
                      return (
                        <tr key={tx.id} className="hover:bg-slate-800/30 transition-colors">
                          <td className="px-4 py-2.5 text-slate-400">#{tx.wallet_sequence}</td>
                          <td className="px-4 py-2.5 text-slate-400 text-[11px] whitespace-nowrap">
                            {formatDate(tx.created_at)}
                          </td>
                          <td className="px-4 py-2.5 font-sans">
                            <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-800 border border-slate-700 text-slate-200">
                              {tx.type}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 whitespace-nowrap font-semibold">
                            <span className={isCredit ? "text-emerald-400" : "text-rose-400"}>
                              {isCredit ? `+${deltaNum.toFixed(2)}` : deltaNum.toFixed(2)} EGP
                            </span>
                          </td>
                          <td className="px-4 py-2.5 text-slate-300 whitespace-nowrap">
                            {formatMoney(tx.balance_after, "EGP")}
                          </td>
                          <td className="px-4 py-2.5 text-slate-400 text-[11px]">
                            {tx.reference_type ? `${tx.reference_type}:${tx.reference_id}` : "—"}
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Recent Completed Orders Table */}
      <Card className="border-slate-800 bg-slate-900/80 overflow-hidden">
        <CardHeader className="border-b border-slate-800 bg-slate-950/30">
          <div className="flex items-center justify-between">
            <div>
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <ShoppingBag className="w-4 h-4 text-emerald-400" />
                <span>Recent Completed Orders</span>
              </CardTitle>
              <CardDescription className="text-xs text-slate-400">
                The most recent 10 completed or fulfilled purchases by this customer.
              </CardDescription>
            </div>
            <Badge variant="neutral" className="text-xs">
              {recentOrders.length} Order(s)
            </Badge>
          </div>
        </CardHeader>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/50 text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                <th className="px-5 py-3">Order Reference</th>
                <th className="px-5 py-3">Date (UTC)</th>
                <th className="px-5 py-3">Product</th>
                <th className="px-5 py-3">Amount</th>
                <th className="px-5 py-3">Status</th>
                <th className="px-5 py-3 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-xs">
              {recentOrders.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-8 text-center">
                    <EmptyState
                      icon={<ShoppingBag className="w-8 h-8 text-slate-500" />}
                      title="No completed orders recorded"
                      description="This customer has not yet completed any fulfilled purchases."
                    />
                  </td>
                </tr>
              ) : (
                recentOrders.map((order: AdminCustomerOrderSummary) => {
                  const statusVariant = getOrderStatusBadgeVariant(order.status);
                  return (
                    <tr
                      key={order.id}
                      className="hover:bg-slate-800/40 transition-colors"
                    >
                      <td className="px-5 py-3.5">
                        <Link
                          href={`/orders/${order.id}`}
                          className="font-mono text-xs font-semibold text-emerald-400 hover:text-emerald-300 hover:underline"
                        >
                          {order.internal_order_id}
                        </Link>
                      </td>
                      <td className="px-5 py-3.5 text-slate-400 whitespace-nowrap">
                        {formatDate(order.created_at)}
                      </td>
                      <td className="px-5 py-3.5 text-slate-200 font-medium">
                        {order.product_name || "—"}
                      </td>
                      <td className="px-5 py-3.5 font-semibold text-slate-100 whitespace-nowrap">
                        {formatMoney(order.customer_amount, order.currency)}
                      </td>
                      <td className="px-5 py-3.5 whitespace-nowrap">
                        <Badge variant={statusVariant} className="font-mono text-[10px]">
                          {order.status}
                        </Badge>
                      </td>
                      <td className="px-5 py-3.5 text-right whitespace-nowrap">
                        <Link href={`/orders/${order.id}`}>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-7 px-2 text-slate-300 hover:text-white text-xs"
                          >
                            <span>View Order</span>
                            <ChevronRight className="w-3.5 h-3.5 ml-1 text-slate-500" />
                          </Button>
                        </Link>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </Card>

      {/* Direct Message Dialog */}
      <Dialog
        isOpen={showMessageModal}
        onClose={() => {
          if (!messageSending) {
            setShowMessageModal(false);
            setMessageError(null);
            setMessageSuccess(null);
          }
        }}
        title="Send Direct Message"
        description={`Send a direct Telegram message to ${displayName} from the Subzone bot.`}
        size="md"
      >
        <form onSubmit={handleSendMessage} className="space-y-4 pt-2">
          {messageSuccess && (
            <Alert variant="success" title="Message Delivered">
              {messageSuccess}
            </Alert>
          )}

          {messageError && (
            <Alert variant="error" title="Delivery Error">
              {messageError}
            </Alert>
          )}

          {customer.is_bot_blocked ? (
            <div className="space-y-4">
              <Alert variant="error" title="Cannot Send to Blocked Account">
                This customer has blocked the bot. Messages will fail with a 403 Forbidden error from Telegram until the customer starts or unblocks the bot.
              </Alert>
              <div className="flex justify-end">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setShowMessageModal(false)}
                >
                  Close
                </Button>
              </div>
            </div>
          ) : (
            <>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Message Content (HTML formatting supported)
                </label>
                <textarea
                  rows={5}
                  value={directMessageText}
                  onChange={(e) => setDirectMessageText(e.target.value)}
                  placeholder="Write your announcement, support response, or message here..."
                  disabled={messageSending}
                  maxLength={4000}
                  className="w-full px-3.5 py-2.5 bg-slate-950 border border-slate-800 rounded-xl text-xs text-slate-100 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors resize-y"
                />
                <div className="flex justify-between items-center text-[11px] text-slate-500 mt-1">
                  <span>Supports &lt;b&gt;, &lt;i&gt;, &lt;code&gt; tags</span>
                  <span>{directMessageText.length} / 4000</span>
                </div>
              </div>

              <div className="flex items-center justify-end gap-2.5 pt-2 border-t border-slate-800">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={messageSending}
                  onClick={() => setShowMessageModal(false)}
                  className="text-xs"
                >
                  Cancel
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  size="sm"
                  disabled={messageSending || !directMessageText.trim()}
                  className="text-xs bg-emerald-600 hover:bg-emerald-500 text-white flex items-center gap-1.5"
                >
                  {messageSending ? (
                    <>
                      <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                      <span>Sending...</span>
                    </>
                  ) : (
                    <>
                      <Send className="w-3.5 h-3.5" />
                      <span>Send Message</span>
                    </>
                  )}
                </Button>
              </div>
            </>
          )}
        </form>
      </Dialog>
    </div>
  );
}
