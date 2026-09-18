"use client";

import React, { useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "@/context/AuthContext";
import { getDeposit, completeDeposit, failDeposit, AdminDepositDetail } from "@/lib/api/deposits";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import { formatMoney, formatDate, formatRelativeTime } from "@/lib/utils";
import {
  ArrowDownToLine,
  ArrowLeft,
  RotateCw,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Clock,
  ShieldCheck,
  CreditCard,
  Smartphone,
  Wallet,
  User,
  ExternalLink,
  Lock,
  Copy,
  Check,
} from "lucide-react";

export default function DepositDetailPage() {
  const params = useParams();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const isSuperadmin = user?.role === "superadmin";

  const id = Number(params?.id);

  // Modals & Action States
  const [completeModalOpen, setCompleteModalOpen] = useState(false);
  const [completeReason, setCompleteReason] = useState("Manual completion by admin");

  const [failModalOpen, setFailModalOpen] = useState(false);
  const [failReason, setFailReason] = useState("Manual failure by admin");

  const [actionError, setActionError] = useState<string | null>(null);
  const [copiedField, setCopiedField] = useState<string | null>(null);

  const {
    data: deposit,
    isLoading,
    isError,
    refetch,
    isFetching,
  } = useQuery<AdminDepositDetail>({
    queryKey: ["adminDepositDetail", id],
    queryFn: () => getDeposit(id),
    enabled: !isNaN(id),
  });

  const refreshAll = () => {
    setActionError(null);
    queryClient.invalidateQueries({ queryKey: ["adminDepositDetail", id] });
    queryClient.invalidateQueries({ queryKey: ["adminDepositsList"] });
    refetch();
  };

  // Mutations
  const completeMutation = useMutation({
    mutationFn: () => completeDeposit(id, completeReason),
    onSuccess: () => {
      setCompleteModalOpen(false);
      refreshAll();
    },
    onError: (err: any) => setActionError(err.message || "Failed to complete deposit"),
  });

  const failMutation = useMutation({
    mutationFn: () => failDeposit(id, failReason),
    onSuccess: () => {
      setFailModalOpen(false);
      refreshAll();
    },
    onError: (err: any) => setActionError(err.message || "Failed to mark deposit as failed"),
  });

  const copyToClipboard = (text: string, fieldName: string) => {
    navigator.clipboard.writeText(text);
    setCopiedField(fieldName);
    setTimeout(() => setCopiedField(null), 2000);
  };

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "PENDING":
        return <Badge variant="warning">Pending Settlement</Badge>;
      case "COMPLETED":
        return <Badge variant="success">Completed</Badge>;
      case "FAILED":
        return <Badge variant="danger">Failed</Badge>;
      case "CANCELLED":
        return <Badge variant="neutral">Cancelled</Badge>;
      default:
        return <Badge variant="neutral">{status}</Badge>;
    }
  };

  const formatMethodLabel = (method: string) => {
    switch (method.toLowerCase()) {
      case "vodafone_cash":
        return "Vodafone Cash";
      case "instapay":
        return "InstaPay";
      case "orange_cash":
        return "Orange Cash";
      case "etisalat_cash":
        return "Etisalat Cash";
      case "we_pay":
        return "WE Pay";
      case "card":
        return "Bank Card";
      default:
        return method.replace(/_/g, " ");
    }
  };

  if (isLoading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-8 w-48 bg-slate-800" />
        <Skeleton className="h-28 w-full bg-slate-800 rounded-2xl" />
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
          <Skeleton className="h-64 bg-slate-800 rounded-2xl md:col-span-2" />
          <Skeleton className="h-64 bg-slate-800 rounded-2xl" />
        </div>
      </div>
    );
  }

  if (isError || !deposit) {
    return (
      <div className="space-y-6">
        <Link
          href="/deposits"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Deposits</span>
        </Link>
        <Card className="p-8 border-rose-800/60 bg-rose-950/20 text-center">
          <AlertTriangle className="w-12 h-12 text-rose-400 mx-auto mb-3" />
          <h2 className="text-lg font-bold text-white mb-1">Deposit Not Found</h2>
          <p className="text-slate-400 text-sm mb-4">
            The requested deposit record #{id} could not be retrieved.
          </p>
          <Link href="/deposits">
            <Button variant="secondary" size="sm">
              Return to Deposits List
            </Button>
          </Link>
        </Card>
      </div>
    );
  }

  const isPending = deposit.status === "PENDING";
  const isCompleted = deposit.status === "COMPLETED";

  return (
    <div className="space-y-6">
      {/* Top Breadcrumb & Refresh */}
      <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
        <Link
          href="/deposits"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Deposits List</span>
        </Link>

        <Button
          variant="secondary"
          size="sm"
          onClick={refreshAll}
          disabled={isFetching}
          className="flex items-center gap-2"
        >
          <RotateCw className={`w-4 h-4 ${isFetching ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {/* Action Error Alert */}
      {actionError && (
        <Alert variant="error" title="Action Failed">
          {actionError}
        </Alert>
      )}

      {/* Header Banner */}
      <Card className="border-slate-800 bg-slate-900/90 shadow-xl overflow-hidden">
        <div className="p-6 flex flex-col md:flex-row justify-between items-start md:items-center gap-6 border-b border-slate-800/80">
          <div>
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-xl sm:text-2xl font-bold font-mono text-white">
                {deposit.internal_deposit_id}
              </h1>
              {getStatusBadge(deposit.status)}
            </div>
            <p className="text-xs text-slate-400 mt-1.5 flex items-center gap-2">
              <span>Database ID #{deposit.id}</span>
              <span>•</span>
              <span>Created {formatDate(deposit.created_at)}</span>
              <span>•</span>
              <span>{formatRelativeTime(deposit.created_at)}</span>
            </p>
          </div>

          <div className="flex flex-col items-start md:items-end">
            <span className="text-xs text-slate-400 font-medium">Deposit Amount</span>
            <div className="text-2xl sm:text-3xl font-black font-mono text-emerald-400 tracking-tight">
              {formatMoney(deposit.amount, deposit.currency)}
            </div>
          </div>
        </div>

        {/* Quick Info Grid */}
        <div className="grid grid-cols-2 sm:grid-cols-4 divide-x divide-y sm:divide-y-0 divide-slate-800/80 bg-slate-950/40">
          <div className="p-4">
            <span className="text-[10px] text-slate-400 uppercase font-semibold block mb-1">
              Payment Method
            </span>
            <span className="text-sm font-semibold text-slate-200 block">
              {formatMethodLabel(deposit.wallet_method)}
            </span>
          </div>

          <div className="p-4">
            <span className="text-[10px] text-slate-400 uppercase font-semibold block mb-1">
              Account Last 4
            </span>
            <span className="text-sm font-mono text-slate-200 block">
              {deposit.wallet_number_last4 ? `**** ${deposit.wallet_number_last4}` : "—"}
            </span>
          </div>

          <div className="p-4">
            <span className="text-[10px] text-slate-400 uppercase font-semibold block mb-1">
              Provider Status
            </span>
            <span className="text-sm font-mono text-slate-200 block">
              {deposit.provider_status || "—"}
            </span>
          </div>

          <div className="p-4">
            <span className="text-[10px] text-slate-400 uppercase font-semibold block mb-1">
              Customer
            </span>
            <Link
              href={`/customers/${deposit.customer_id}`}
              className="text-sm font-medium text-indigo-400 hover:underline flex items-center gap-1"
            >
              <span>Customer #{deposit.customer_id}</span>
              <ExternalLink className="w-3 h-3" />
            </Link>
          </div>
        </div>
      </Card>

      {/* Main Content Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Left 2 Cols: Transaction & Gateway Reconcile */}
        <div className="lg:col-span-2 space-y-6">
          <Card className="border-slate-800 bg-slate-900/80">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-white">
                <ShieldCheck className="w-5 h-5 text-indigo-400" />
                <span>Payment Gateway & Audit Trail</span>
              </CardTitle>
              <CardDescription>
                Verification details received from the external payment processor.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {/* Failure Reason Banner if exists */}
              {deposit.failure_reason && (
                <Alert variant="error" title="Deposit Failed or Rejected">
                  <span className="font-mono text-xs">{deposit.failure_reason}</span>
                </Alert>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
                {/* Internal ID */}
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                    Internal Deposit Reference
                  </span>
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-slate-200 font-semibold truncate mr-2">
                      {deposit.internal_deposit_id}
                    </span>
                    <button
                      onClick={() => copyToClipboard(deposit.internal_deposit_id, "internal_id")}
                      className="p-1 text-slate-400 hover:text-white transition-colors"
                      title="Copy Internal ID"
                    >
                      {copiedField === "internal_id" ? (
                        <Check className="w-3.5 h-3.5 text-emerald-400" />
                      ) : (
                        <Copy className="w-3.5 h-3.5" />
                      )}
                    </button>
                  </div>
                </div>

                {/* Gateway Tx ID */}
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                    Gateway Transaction ID
                  </span>
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-slate-200 font-semibold truncate mr-2">
                      {deposit.gateway_transaction_id || "None (pending/unassigned)"}
                    </span>
                    {deposit.gateway_transaction_id && (
                      <button
                        onClick={() => copyToClipboard(deposit.gateway_transaction_id!, "tx_id")}
                        className="p-1 text-slate-400 hover:text-white transition-colors"
                        title="Copy Tx ID"
                      >
                        {copiedField === "tx_id" ? (
                          <Check className="w-3.5 h-3.5 text-emerald-400" />
                        ) : (
                          <Copy className="w-3.5 h-3.5" />
                        )}
                      </button>
                    )}
                  </div>
                </div>

                {/* Gateway Reference */}
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                    Gateway External Reference
                  </span>
                  <span className="font-mono text-slate-200 block truncate">
                    {deposit.gateway_reference || "—"}
                  </span>
                </div>

                {/* Wallet Ledger Tx ID */}
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                    Wallet Ledger Transaction ID
                  </span>
                  <span className="font-mono text-slate-200 block">
                    {deposit.wallet_tx_id ? `#${deposit.wallet_tx_id}` : "None (not settled yet)"}
                  </span>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Superadmin Manual Governance Actions Card */}
          <Card className="border-slate-800 bg-slate-900/80">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-white">
                <Lock className="w-5 h-5 text-amber-400" />
                <span>Operator Governance Actions</span>
              </CardTitle>
              <CardDescription>
                Manual interventions for stuck or lost-webhook payment reconciliations.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              {isPending ? (
                <div className="space-y-4">
                  <div className="p-4 rounded-xl border border-amber-800/60 bg-amber-950/30 text-amber-200 text-xs leading-relaxed space-y-2">
                    <div className="flex items-center gap-2 font-semibold text-amber-300">
                      <AlertTriangle className="w-4 h-4 text-amber-400" />
                      <span>Pending Deposit Governance</span>
                    </div>
                    <p>
                      If the customer completed payment via Vodafone Cash or InstaPay and you have verified the funds in your merchant portal, you can manually credit the customer&apos;s wallet balance immediately.
                    </p>
                  </div>

                  {isSuperadmin ? (
                    <div className="flex flex-wrap items-center gap-3 pt-2">
                      <Button
                        variant="primary"
                        onClick={() => setCompleteModalOpen(true)}
                        className="flex items-center gap-2 bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 border-emerald-500/30"
                      >
                        <CheckCircle2 className="w-4 h-4" />
                        <span>Manually Credit & Complete</span>
                      </Button>

                      <Button
                        variant="danger"
                        onClick={() => setFailModalOpen(true)}
                        className="flex items-center gap-2"
                      >
                        <XCircle className="w-4 h-4" />
                        <span>Mark as Failed</span>
                      </Button>
                    </div>
                  ) : (
                    <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800 text-slate-400 text-xs flex items-center gap-2">
                      <Lock className="w-4 h-4 text-slate-500" />
                      <span>Superadmin privileges required to manually complete or fail deposits.</span>
                    </div>
                  )}
                </div>
              ) : isCompleted ? (
                <div className="p-4 rounded-xl border border-emerald-800/60 bg-emerald-950/30 text-emerald-200 text-xs flex items-start gap-3">
                  <CheckCircle2 className="w-5 h-5 text-emerald-400 shrink-0 mt-0.5" />
                  <div>
                    <h4 className="font-semibold text-emerald-300">Deposit Fully Settled</h4>
                    <p className="mt-1 opacity-90">
                      This deposit completed successfully and the customer&apos;s wallet balance was credited. The record is immutable.
                    </p>
                  </div>
                </div>
              ) : (
                <div className="p-4 rounded-xl border border-slate-800 bg-slate-950/60 text-slate-400 text-xs flex items-start gap-3">
                  <AlertTriangle className="w-5 h-5 text-slate-500 shrink-0 mt-0.5" />
                  <div>
                    <h4 className="font-semibold text-slate-300">Terminal Deposit</h4>
                    <p className="mt-1 opacity-90">
                      This deposit is closed in status <span className="font-mono text-white">{deposit.status}</span>. No wallet balance was credited.
                    </p>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Right 1 Col: Customer & Timestamps */}
        <div className="space-y-6">
          {/* Customer Profile Card */}
          <Card className="border-slate-800 bg-slate-900/80">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-white">
                <User className="w-5 h-5 text-emerald-400" />
                <span>Customer Profile</span>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-xs">
              <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                  Customer ID
                </span>
                <span className="font-mono text-slate-200 font-semibold">#{deposit.customer_id}</span>
              </div>

              <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                  Telegram Username
                </span>
                <span className="text-slate-200 font-medium">
                  {deposit.customer_username ? `@${deposit.customer_username}` : "—"}
                </span>
              </div>

              <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                  Telegram User ID
                </span>
                <span className="font-mono text-slate-200 font-medium">
                  {deposit.customer_telegram_id || "—"}
                </span>
              </div>

              <Link href={`/customers/${deposit.customer_id}`} className="block pt-2">
                <Button variant="outline" size="sm" className="w-full text-xs flex items-center justify-center gap-1.5">
                  <span>View Customer Account</span>
                  <ExternalLink className="w-3.5 h-3.5 text-slate-400" />
                </Button>
              </Link>
            </CardContent>
          </Card>

          {/* Timestamps Card */}
          <Card className="border-slate-800 bg-slate-900/80">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-white">
                <Clock className="w-5 h-5 text-cyan-400" />
                <span>Audit Timestamps</span>
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-xs">
              <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                  Created At
                </span>
                <span className="text-slate-200">{formatDate(deposit.created_at)}</span>
              </div>

              <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                  Last Updated
                </span>
                <span className="text-slate-200">{formatDate(deposit.updated_at)}</span>
              </div>

              <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                  Completed At
                </span>
                <span className="text-slate-200">
                  {deposit.completed_at ? formatDate(deposit.completed_at) : "Not completed yet"}
                </span>
              </div>
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Complete Deposit Confirmation Modal */}
      <Dialog
        isOpen={completeModalOpen}
        onClose={() => setCompleteModalOpen(false)}
        title="Manually Complete Deposit"
        description="This emergency action immediately credits the customer's wallet balance."
        footer={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setCompleteModalOpen(false)}
              disabled={completeMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              size="sm"
              onClick={() => completeMutation.mutate()}
              isLoading={completeMutation.isPending}
              className="bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500"
            >
              Confirm Credit ({formatMoney(deposit.amount, deposit.currency)})
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-3 bg-emerald-950/40 border border-emerald-800/60 rounded-xl text-emerald-200 text-xs">
            <strong>Credit amount:</strong> {formatMoney(deposit.amount, deposit.currency)} will be credited to Customer #{deposit.customer_id}&apos;s wallet immediately.
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
              Audit Reason / Note
            </label>
            <Input
              value={completeReason}
              onChange={(e) => setCompleteReason(e.target.value)}
              placeholder="e.g. Verified payment in Vodafone Cash portal"
              className="bg-slate-800 border-slate-700 text-xs"
            />
            <p className="text-[11px] text-slate-400">
              This note is recorded in the administrative audit logs.
            </p>
          </div>
        </div>
      </Dialog>

      {/* Fail Deposit Confirmation Modal */}
      <Dialog
        isOpen={failModalOpen}
        onClose={() => setFailModalOpen(false)}
        title="Mark Deposit as Failed"
        description="This marks the deposit as terminal failure without crediting wallet balance."
        footer={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setFailModalOpen(false)}
              disabled={failMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={() => failMutation.mutate()}
              isLoading={failMutation.isPending}
            >
              Confirm Failure
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-3 bg-rose-950/40 border border-rose-800/60 rounded-xl text-rose-200 text-xs">
            <strong>Warning:</strong> No funds will be credited to the customer. This deposit will be closed as FAILED.
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
              Failure Reason
            </label>
            <Input
              value={failReason}
              onChange={(e) => setFailReason(e.target.value)}
              placeholder="e.g. Customer cancelled or payment was rejected"
              className="bg-slate-800 border-slate-700 text-xs"
            />
            <p className="text-[11px] text-slate-400">
              This reason will be stored on the deposit record.
            </p>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
