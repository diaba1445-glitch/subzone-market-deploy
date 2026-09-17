"use client";

import React, { useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "@/context/AuthContext";
import {
  getWithdrawal,
  approveWithdrawal,
  rejectWithdrawal,
  dispatchWithdrawal,
  takeoverClaim,
  extendClaimLease,
  revealDestination,
  emergencyRevealDestination,
  settleWithdrawal,
  failWithdrawal,
  AdminWithdrawalDetail,
} from "@/lib/api/withdrawals";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  Banknote,
  ArrowLeft,
  RotateCw,
  Eye,
  EyeOff,
  Copy,
  Check,
  AlertTriangle,
  Clock,
  ShieldCheck,
  CheckCircle2,
  XCircle,
  ExternalLink,
  Lock,
  Wallet,
  User,
  FileText,
} from "lucide-react";

export default function WithdrawalDetailPage() {
  const params = useParams();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const isSuperadmin = user?.role === "superadmin";

  const id = Number(params.id);

  // Modals & Action States
  const [rejectModalOpen, setRejectModalOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState("");

  const [settleModalOpen, setSettleModalOpen] = useState(false);
  const [payoutRef, setPayoutRef] = useState("");

  const [failModalOpen, setFailModalOpen] = useState(false);
  const [failReason, setFailReason] = useState("");

  const [emergencyModalOpen, setEmergencyModalOpen] = useState(false);
  const [emergencyReason, setEmergencyReason] = useState("");

  const [unmaskedDestination, setUnmaskedDestination] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: withdrawal, isLoading, isError, refetch, isFetching } = useQuery<AdminWithdrawalDetail>({
    queryKey: ["adminWithdrawalDetail", id],
    queryFn: () => getWithdrawal(id),
    enabled: !isNaN(id),
  });

  const refreshAll = () => {
    setActionError(null);
    queryClient.invalidateQueries({ queryKey: ["adminWithdrawalDetail", id] });
    queryClient.invalidateQueries({ queryKey: ["adminWithdrawalsList"] });
    refetch();
  };

  // Mutations
  const approveMutation = useMutation({
    mutationFn: () => approveWithdrawal(id, withdrawal?.updated_at),
    onSuccess: refreshAll,
    onError: (err: any) => setActionError(err.message || "Failed to approve withdrawal"),
  });

  const rejectMutation = useMutation({
    mutationFn: () => rejectWithdrawal(id, rejectReason, withdrawal?.updated_at),
    onSuccess: () => {
      setRejectModalOpen(false);
      setRejectReason("");
      refreshAll();
    },
    onError: (err: any) => setActionError(err.message || "Failed to reject withdrawal"),
  });

  const dispatchMutation = useMutation({
    mutationFn: () => dispatchWithdrawal(id, withdrawal?.updated_at),
    onSuccess: refreshAll,
    onError: (err: any) => setActionError(err.message || "Failed to dispatch withdrawal"),
  });

  const takeoverMutation = useMutation({
    mutationFn: () => takeoverClaim(id, withdrawal?.updated_at),
    onSuccess: refreshAll,
    onError: (err: any) => setActionError(err.message || "Failed to take over claim"),
  });

  const extendLeaseMutation = useMutation({
    mutationFn: () => extendClaimLease(id, withdrawal?.claim_generation || 0, 30),
    onSuccess: refreshAll,
    onError: (err: any) => setActionError(err.message || "Failed to extend claim lease"),
  });

  const revealMutation = useMutation({
    mutationFn: () => revealDestination(id, withdrawal?.claim_generation || 0),
    onSuccess: (data) => {
      setUnmaskedDestination(data.destination_account);
      setActionError(null);
    },
    onError: (err: any) => setActionError(err.message || "Failed to reveal destination"),
  });

  const emergencyRevealMutation = useMutation({
    mutationFn: () => emergencyRevealDestination(id, emergencyReason),
    onSuccess: (data) => {
      setUnmaskedDestination(data.destination_account);
      setEmergencyModalOpen(false);
      setEmergencyReason("");
      setActionError(null);
    },
    onError: (err: any) => setActionError(err.message || "Failed to emergency-reveal destination"),
  });

  const settleMutation = useMutation({
    mutationFn: () =>
      settleWithdrawal(id, withdrawal?.claim_generation || 0, payoutRef, withdrawal?.updated_at),
    onSuccess: () => {
      setSettleModalOpen(false);
      setPayoutRef("");
      refreshAll();
    },
    onError: (err: any) => setActionError(err.message || "Failed to settle withdrawal"),
  });

  const failMutation = useMutation({
    mutationFn: () =>
      failWithdrawal(id, withdrawal?.claim_generation || 0, failReason, withdrawal?.updated_at),
    onSuccess: () => {
      setFailModalOpen(false);
      setFailReason("");
      refreshAll();
    },
    onError: (err: any) => setActionError(err.message || "Failed to mark withdrawal as failed"),
  });

  const handleCopyDestination = () => {
    if (unmaskedDestination) {
      navigator.clipboard.writeText(unmaskedDestination);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  if (isLoading) {
    return (
      <div className="space-y-6 max-w-5xl mx-auto">
        <Skeleton className="h-10 w-48 bg-slate-800" />
        <Skeleton className="h-64 w-full bg-slate-800 rounded-xl" />
        <Skeleton className="h-48 w-full bg-slate-800 rounded-xl" />
      </div>
    );
  }

  if (isError || !withdrawal) {
    return (
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-8 text-center max-w-md mx-auto my-12">
        <AlertTriangle className="w-12 h-12 text-rose-500 mx-auto mb-4" />
        <h2 className="text-lg font-semibold text-white mb-2">Withdrawal Request Not Found</h2>
        <p className="text-slate-400 text-sm mb-6">
          The requested withdrawal #{id} could not be located or has invalid parameters.
        </p>
        <Link href="/withdrawals">
          <Button variant="secondary" className="w-full">
            Back to Withdrawals List
          </Button>
        </Link>
      </div>
    );
  }

  const isClaimant =
    withdrawal.status === "PROCESSING" &&
    withdrawal.processing_claimed_by_admin_id === user?.id;

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "REQUESTED":
        return <Badge variant="warning">Requested</Badge>;
      case "APPROVED":
        return <Badge variant="info">Approved</Badge>;
      case "PROCESSING":
        return <Badge variant="info">Processing</Badge>;
      case "PAID":
        return <Badge variant="success">Paid</Badge>;
      case "REJECTED":
        return <Badge variant="danger">Rejected</Badge>;
      case "FAILED":
        return <Badge variant="danger">Failed</Badge>;
      case "CANCELLED":
        return <Badge variant="neutral">Cancelled</Badge>;
      default:
        return <Badge variant="neutral">{status}</Badge>;
    }
  };

  return (
    <div className="space-y-6 max-w-5xl mx-auto pb-12">
      {/* Back Button & Top Bar */}
      <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
        <Link
          href="/withdrawals"
          className="inline-flex items-center text-sm text-slate-400 hover:text-white transition-colors"
        >
          <ArrowLeft className="w-4 h-4 mr-1.5" /> Back to Withdrawals
        </Link>
        <div className="flex items-center gap-3">
          <Button
            variant="secondary"
            size="sm"
            onClick={refreshAll}
            disabled={isFetching}
            className="flex items-center gap-1.5"
          >
            <RotateCw className={`w-4 h-4 ${isFetching ? "animate-spin" : ""}`} /> Refresh
          </Button>
        </div>
      </div>

      {/* Error Alert Banner */}
      {actionError && (
        <div className="bg-rose-500/10 border border-rose-500/30 rounded-xl p-4 flex items-center gap-3 text-rose-400 text-sm">
          <AlertTriangle className="w-5 h-5 shrink-0" />
          <div className="flex-1 font-medium">{actionError}</div>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setActionError(null)}
            className="text-xs text-rose-300 hover:text-white h-7 px-2"
          >
            Dismiss
          </Button>
        </div>
      )}

      {/* Primary Dossier Header Card */}
      <div className="bg-slate-900/70 border border-slate-800 rounded-2xl p-6 relative overflow-hidden">
        <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
          <div>
            <div className="flex items-center gap-3">
              <span className="font-mono text-xl font-bold text-emerald-400">
                {withdrawal.internal_withdrawal_id}
              </span>
              <span className="text-slate-500 text-sm">#{withdrawal.id}</span>
              {getStatusBadge(withdrawal.status)}
            </div>
            <p className="text-slate-400 text-xs mt-1">
              Created {new Date(withdrawal.created_at).toLocaleString("en-GB")} • Concurrency Token:{" "}
              <span className="font-mono text-slate-300">{new Date(withdrawal.updated_at).toISOString()}</span>
            </p>
          </div>

          <div className="text-right">
            <div className="text-xs uppercase tracking-wider text-slate-400 font-semibold">
              Withdrawal Amount
            </div>
            <div className="text-3xl font-mono font-bold text-white mt-0.5">
              {parseFloat(String(withdrawal.amount)).toLocaleString("en-US", {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
              })}{" "}
              <span className="text-emerald-400 text-lg font-normal">{withdrawal.currency}</span>
            </div>
          </div>
        </div>

        {/* Customer & Wallet Quick Stats Bar */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mt-6 pt-6 border-t border-slate-800/80">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-slate-800 flex items-center justify-center text-slate-300">
              <User className="w-5 h-5" />
            </div>
            <div>
              <div className="text-xs text-slate-400">Customer</div>
              <div className="text-sm font-semibold text-white">
                #{withdrawal.customer_id}
                {withdrawal.customer_username ? ` (@${withdrawal.customer_username})` : ""}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-slate-800 flex items-center justify-center text-slate-300">
              <Wallet className="w-5 h-5" />
            </div>
            <div>
              <div className="text-xs text-slate-400">Available Wallet Balance</div>
              <div className="text-sm font-semibold text-white font-mono">
                {parseFloat(String(withdrawal.wallet_balance)).toLocaleString("en-US", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                })}{" "}
                {withdrawal.currency}
              </div>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-slate-800 flex items-center justify-center text-amber-400">
              <Lock className="w-5 h-5" />
            </div>
            <div>
              <div className="text-xs text-slate-400">Locked Escrow Balance</div>
              <div className="text-sm font-semibold text-amber-400 font-mono">
                {parseFloat(String(withdrawal.wallet_locked_balance)).toLocaleString("en-US", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                })}{" "}
                {withdrawal.currency}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Grid: Destination Card & Claim Status Card */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Destination Account Card */}
        <div className="bg-slate-900/60 border border-slate-800 rounded-2xl p-6 flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-300 uppercase tracking-wider flex items-center gap-2">
                <Banknote className="w-4 h-4 text-emerald-400" /> Destination Payout Account
              </h3>
              <Badge variant="neutral">{withdrawal.destination_type.replace("_", " ").toUpperCase()}</Badge>
            </div>

            <div className="mt-4 p-4 rounded-xl bg-slate-950/70 border border-slate-800/80">
              <div className="text-xs text-slate-400 mb-1">Account Representation:</div>
              <div className="font-mono text-base font-semibold text-white break-all">
                {unmaskedDestination || withdrawal.destination_account}
              </div>
            </div>

            {unmaskedDestination && (
              <div className="mt-3 flex items-center justify-between text-xs text-emerald-400 bg-emerald-500/10 p-2.5 rounded-lg border border-emerald-500/20">
                <span className="flex items-center gap-1.5">
                  <ShieldCheck className="w-4 h-4" /> Plaintext destination revealed (Logged to audit trail)
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={handleCopyDestination}
                  className="h-6 px-2 text-xs text-emerald-300 hover:text-white"
                >
                  {copied ? <Check className="w-3.5 h-3.5 mr-1 text-emerald-400" /> : <Copy className="w-3.5 h-3.5 mr-1" />}
                  {copied ? "Copied" : "Copy"}
                </Button>
              </div>
            )}
          </div>

          <div className="mt-6 pt-4 border-t border-slate-800/60 flex flex-wrap gap-2">
            {/* Reveal Destination Action */}
            {withdrawal.status === "PROCESSING" && isClaimant && !unmaskedDestination && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => revealMutation.mutate()}
                disabled={revealMutation.isPending}
                className="flex items-center gap-1.5"
              >
                <Eye className="w-4 h-4" />
                {revealMutation.isPending ? "Revealing..." : "Reveal Plaintext (Audit Logged)"}
              </Button>
            )}

            {/* Superadmin Emergency Reveal */}
            {isSuperadmin && !unmaskedDestination && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => setEmergencyModalOpen(true)}
                className="flex items-center gap-1.5 text-amber-400 border-amber-500/30 hover:bg-amber-500/10"
              >
                <AlertTriangle className="w-4 h-4" /> Emergency Reveal (Superadmin)
              </Button>
            )}
          </div>
        </div>

        {/* Operational Claim Status Card */}
        <div className="bg-slate-900/60 border border-slate-800 rounded-2xl p-6 flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-slate-300 uppercase tracking-wider flex items-center gap-2">
                <Clock className="w-4 h-4 text-blue-400" /> Operational Claim & Dispatch Lease
              </h3>
              {withdrawal.status === "PROCESSING" && (
                withdrawal.is_claim_stale ? (
                  <Badge variant="danger">Claim Expired</Badge>
                ) : (
                  <Badge variant="info">Active Claim</Badge>
                )
              )}
            </div>

            {withdrawal.status === "PROCESSING" ? (
              <div className="mt-4 space-y-3">
                <div className="flex justify-between text-sm py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Claim Owner:</span>
                  <span className="font-semibold text-white">
                    Admin #{withdrawal.processing_claimed_by_admin_id}
                    {withdrawal.processing_claimed_by_admin_username ? ` (${withdrawal.processing_claimed_by_admin_username})` : ""}
                  </span>
                </div>
                <div className="flex justify-between text-sm py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Claim Generation:</span>
                  <span className="font-mono text-white">Gen {withdrawal.claim_generation}</span>
                </div>
                <div className="flex justify-between text-sm py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Claim Expires At:</span>
                  <span className="font-mono text-white">
                    {withdrawal.claim_expires_at ? new Date(withdrawal.claim_expires_at).toLocaleTimeString() : "—"}
                  </span>
                </div>
              </div>
            ) : (
              <div className="mt-4 p-4 rounded-xl bg-slate-950/40 border border-slate-800/50 text-slate-400 text-sm">
                No active operational claim. Claims are exclusively held while in <span className="text-blue-400 font-semibold">PROCESSING</span> status.
              </div>
            )}
          </div>

          <div className="mt-6 pt-4 border-t border-slate-800/60 flex flex-wrap gap-2">
            {withdrawal.status === "PROCESSING" && isClaimant && !withdrawal.is_claim_stale && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => extendLeaseMutation.mutate()}
                disabled={extendLeaseMutation.isPending}
              >
                {extendLeaseMutation.isPending ? "Extending..." : "Extend Lease (+30m)"}
              </Button>
            )}

            {withdrawal.status === "PROCESSING" && withdrawal.is_claim_stale && (
              <Button
                variant="primary"
                size="sm"
                onClick={() => takeoverMutation.mutate()}
                disabled={takeoverMutation.isPending}
                className="bg-amber-600 hover:bg-amber-500 text-white"
              >
                {takeoverMutation.isPending ? "Taking over..." : "Take Over Expired Claim"}
              </Button>
            )}
          </div>
        </div>
      </div>

      {/* Governance Actions Bar */}
      <div className="bg-slate-900/80 border border-slate-800 rounded-2xl p-6">
        <h3 className="text-sm font-semibold text-slate-300 uppercase tracking-wider mb-4 flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 text-emerald-400" /> Administrative Governance Actions
        </h3>

        {/* REQUESTED Actions */}
        {withdrawal.status === "REQUESTED" && (
          <div className="flex flex-wrap gap-3">
            <Button
              variant="primary"
              onClick={() => approveMutation.mutate()}
              disabled={approveMutation.isPending}
              className="bg-emerald-600 hover:bg-emerald-500 text-white flex items-center gap-2"
            >
              <CheckCircle2 className="w-4 h-4" />
              {approveMutation.isPending ? "Approving..." : "Approve Withdrawal"}
            </Button>
            <Button
              variant="danger"
              onClick={() => setRejectModalOpen(true)}
              className="flex items-center gap-2"
            >
              <XCircle className="w-4 h-4" /> Reject Request...
            </Button>
          </div>
        )}

        {/* APPROVED Actions */}
        {withdrawal.status === "APPROVED" && (
          <div className="flex flex-wrap gap-3">
            <Button
              variant="primary"
              onClick={() => dispatchMutation.mutate()}
              disabled={dispatchMutation.isPending}
              className="bg-blue-600 hover:bg-blue-500 text-white flex items-center gap-2"
            >
              <Clock className="w-4 h-4" />
              {dispatchMutation.isPending ? "Claiming..." : "Claim & Dispatch into Processing"}
            </Button>
          </div>
        )}

        {/* PROCESSING Actions */}
        {withdrawal.status === "PROCESSING" && isClaimant && (
          <div className="flex flex-wrap gap-3">
            <Button
              variant="primary"
              onClick={() => setSettleModalOpen(true)}
              className="bg-emerald-600 hover:bg-emerald-500 text-white flex items-center gap-2"
            >
              <CheckCircle2 className="w-4 h-4" /> Settle External Payout (Paid)...
            </Button>
            <Button
              variant="danger"
              onClick={() => setFailModalOpen(true)}
              className="flex items-center gap-2"
            >
              <XCircle className="w-4 h-4" /> Mark as Failed Externally...
            </Button>
          </div>
        )}

        {/* Terminal Info Display */}
        {["PAID", "FAILED", "REJECTED", "CANCELLED"].includes(withdrawal.status) && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm bg-slate-950/40 p-4 rounded-xl border border-slate-800/60">
            <div>
              <span className="text-slate-400">Terminal Outcome:</span>{" "}
              <span className="font-semibold text-white">{withdrawal.status}</span>
            </div>
            <div>
              <span className="text-slate-400">Processed By:</span>{" "}
              <span className="text-white">
                {withdrawal.processed_by_admin_id ? `Admin #${withdrawal.processed_by_admin_id}` : "Customer (Cancelled)"}
              </span>
            </div>
            {withdrawal.external_payout_reference && (
              <div className="col-span-2">
                <span className="text-slate-400">External Provider Payout Ref:</span>{" "}
                <span className="font-mono text-emerald-400 font-semibold">
                  {withdrawal.external_payout_reference}
                </span>
              </div>
            )}
            {withdrawal.admin_notes && (
              <div className="col-span-2">
                <span className="text-slate-400">Admin Notes / Rejection Reason:</span>{" "}
                <span className="text-white">{withdrawal.admin_notes}</span>
              </div>
            )}
            {withdrawal.failure_reason && (
              <div className="col-span-2">
                <span className="text-slate-400">Failure Reason:</span>{" "}
                <span className="text-rose-400">{withdrawal.failure_reason}</span>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Reject Modal */}
      {rejectModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-lg font-bold text-white flex items-center gap-2">
              <XCircle className="w-5 h-5 text-rose-500" /> Reject Withdrawal Request
            </h3>
            <p className="text-slate-400 text-sm">
              Rejecting this request will immediately unlock{" "}
              <span className="font-semibold text-white">{withdrawal.amount} EGP</span> back to the customer's available wallet balance.
            </p>
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-400 uppercase">Rejection Reason (Mandatory)</label>
              <textarea
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                placeholder="e.g. Invalid account details or customer requested decline"
                className="w-full bg-slate-800 border border-slate-700 rounded-lg p-3 text-white text-sm focus:ring-rose-500 focus:border-rose-500 h-24"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="ghost" onClick={() => setRejectModalOpen(false)}>
                Cancel
              </Button>
              <Button
                variant="danger"
                disabled={!rejectReason.trim() || rejectMutation.isPending}
                onClick={() => rejectMutation.mutate()}
              >
                {rejectMutation.isPending ? "Rejecting..." : "Confirm Rejection"}
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Settle Modal */}
      {settleModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-lg font-bold text-white flex items-center gap-2">
              <CheckCircle2 className="w-5 h-5 text-emerald-400" /> Settle External Payout
            </h3>
            <p className="text-slate-400 text-sm">
              Enter the external transaction reference from your payout provider (e.g. Vodafone Cash SMS ref, InstaPay reference, or bank transfer confirmation).
            </p>
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-400 uppercase">Provider External Reference (Mandatory)</label>
              <Input
                value={payoutRef}
                onChange={(e) => setPayoutRef(e.target.value)}
                placeholder="e.g. VFC-98472918 or IP-839210"
                className="bg-slate-800 border-slate-700 text-white font-mono"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="ghost" onClick={() => setSettleModalOpen(false)}>
                Cancel
              </Button>
              <Button
                variant="primary"
                disabled={!payoutRef.trim() || settleMutation.isPending}
                onClick={() => settleMutation.mutate()}
                className="bg-emerald-600 hover:bg-emerald-500 text-white"
              >
                {settleMutation.isPending ? "Settling..." : "Finalize Settlement (PAID)"}
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Fail Modal */}
      {failModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-lg font-bold text-white flex items-center gap-2">
              <XCircle className="w-5 h-5 text-rose-500" /> Permanent External Failure
            </h3>
            <p className="text-slate-400 text-sm">
              Confirm that the manual external transfer permanently failed. Locked funds will be released back to the customer.
            </p>
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-400 uppercase">Failure Reason (Mandatory)</label>
              <textarea
                value={failReason}
                onChange={(e) => setFailReason(e.target.value)}
                placeholder="e.g. Destination mobile wallet is closed or deactivated"
                className="w-full bg-slate-800 border border-slate-700 rounded-lg p-3 text-white text-sm focus:ring-rose-500 focus:border-rose-500 h-24"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="ghost" onClick={() => setFailModalOpen(false)}>
                Cancel
              </Button>
              <Button
                variant="danger"
                disabled={!failReason.trim() || failMutation.isPending}
                onClick={() => failMutation.mutate()}
              >
                {failMutation.isPending ? "Failing..." : "Confirm Failure"}
              </Button>
            </div>
          </div>
        </div>
      )}

      {/* Superadmin Emergency Reveal Modal */}
      {emergencyModalOpen && (
        <div className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-slate-900 border border-amber-500/30 rounded-2xl max-w-md w-full p-6 space-y-4">
            <h3 className="text-lg font-bold text-amber-400 flex items-center gap-2">
              <AlertTriangle className="w-5 h-5" /> Emergency Destination Reveal
            </h3>
            <p className="text-slate-300 text-sm">
              Superadmin override: This action will be permanently recorded in the security audit logs along with your justification reason.
            </p>
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-400 uppercase">Justification Reason (Mandatory)</label>
              <textarea
                value={emergencyReason}
                onChange={(e) => setEmergencyReason(e.target.value)}
                placeholder="e.g. Customer support escalation ticket #4819"
                className="w-full bg-slate-800 border border-slate-700 rounded-lg p-3 text-white text-sm focus:ring-amber-500 focus:border-amber-500 h-24"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="ghost" onClick={() => setEmergencyModalOpen(false)}>
                Cancel
              </Button>
              <Button
                variant="primary"
                disabled={!emergencyReason.trim() || emergencyRevealMutation.isPending}
                onClick={() => emergencyRevealMutation.mutate()}
                className="bg-amber-600 hover:bg-amber-500 text-white"
              >
                {emergencyRevealMutation.isPending ? "Logging & Revealing..." : "Confirm Emergency Reveal"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
