"use client";

import React, { useState } from "react";
import { transitionOrder } from "@/lib/api/orders";
import { ApiError } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { ArrowRight, AlertTriangle, CheckCircle2 } from "lucide-react";

export interface OrderTransitionDialogProps {
  isOpen: boolean;
  onClose: () => void;
  orderId: number;
  internalOrderId: string;
  currentStatus: string;
  allowedTransitions: string[];
  initialTargetStatus?: string | null;
  onSuccess: () => void;
  refetchOrder: () => Promise<unknown>;
}

export function getOrderStatusBadgeVariant(
  status: string | null | undefined
): "default" | "success" | "warning" | "danger" | "info" | "neutral" {
  switch (status?.toUpperCase()) {
    case "FULFILLED":
      return "success";
    case "PAYMENT_CONFIRMED":
    case "FULFILLMENT_PROCESSING":
      return "info";
    case "PENDING_PAYMENT":
    case "PAYMENT_CREATED":
    case "PAYMENT_PENDING":
    case "FULFILLMENT_PENDING":
    case "FULFILLMENT_REVIEW":
    case "REFUND_PENDING":
      return "warning";
    case "FAILED":
    case "CANCELLED":
      return "danger";
    case "REFUNDED":
      return "neutral";
    default:
      return "default";
  }
}

interface OrderTransitionFormProps {
  orderId: number;
  internalOrderId: string;
  currentStatus: string;
  allowedTransitions: string[];
  initialTargetStatus?: string | null;
  onClose: () => void;
  onSuccess: () => void;
  refetchOrder: () => Promise<unknown>;
}

function OrderTransitionForm({
  orderId,
  internalOrderId,
  currentStatus,
  allowedTransitions,
  initialTargetStatus,
  onClose,
  onSuccess,
  refetchOrder,
}: OrderTransitionFormProps) {
  // Initialize target status from passed initial target or the first allowed transition
  const defaultTarget =
    initialTargetStatus && allowedTransitions.includes(initialTargetStatus)
      ? initialTargetStatus
      : allowedTransitions[0] || "";

  const [targetStatus, setTargetStatus] = useState<string>(defaultTarget);
  const [reason, setReason] = useState<string>("");
  const [failureReason, setFailureReason] = useState<string>("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [conflictError, setConflictError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setValidationError(null);
    setConflictError(null);

    const trimmedReason = reason.trim();
    if (!trimmedReason) {
      setValidationError("A valid, non-empty transition reason is required by audit and domain policy.");
      return;
    }

    if (!targetStatus) {
      setValidationError("Please select an authorized target status.");
      return;
    }

    setIsSubmitting(true);
    try {
      await transitionOrder(orderId, {
        status: targetStatus,
        reason: trimmedReason,
        failure_reason:
          targetStatus === "FAILED" && failureReason.trim() ? failureReason.trim() : undefined,
      });

      onSuccess();
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        // 409 Conflict: State may have changed concurrently
        setConflictError(
          "Transition rejected. The order state may have changed since this page was loaded. The latest order state has been loaded."
        );
        // Authoritatively refetch the latest order state without losing the admin's entered reason
        await refetchOrder();
      } else if (err instanceof ApiError && err.status === 422) {
        setValidationError(err.message || "Validation failed: Reason cannot be empty or invalid.");
      } else if (err instanceof ApiError) {
        setValidationError(err.message || "Failed to execute state transition.");
      } else {
        setValidationError((err as Error)?.message || "An unexpected error occurred.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-5">
      {/* State Transition Visual Banner */}
      <div className="flex items-center justify-between p-4 bg-slate-950/60 rounded-xl border border-slate-800">
        <div className="flex flex-col gap-1">
          <span className="text-[10px] font-semibold tracking-wider text-slate-400 uppercase">
            Current State ({internalOrderId})
          </span>
          <Badge variant={getOrderStatusBadgeVariant(currentStatus)} className="font-mono text-xs">
            {currentStatus}
          </Badge>
        </div>

        <ArrowRight className="w-5 h-5 text-slate-500 shrink-0" />

        <div className="flex flex-col gap-1 items-end">
          <span className="text-[10px] font-semibold tracking-wider text-slate-400 uppercase">Target State</span>
          {targetStatus ? (
            <Badge variant={getOrderStatusBadgeVariant(targetStatus)} className="font-mono text-xs">
              {targetStatus}
            </Badge>
          ) : (
            <span className="text-xs text-slate-500 italic">None selected</span>
          )}
        </div>
      </div>

      {/* Target Status Selector */}
      {allowedTransitions.length > 0 ? (
        <div className="space-y-2">
          <label className="block text-xs font-medium text-slate-300">
            Select Authorized Target Status <span className="text-rose-400">*</span>
          </label>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            {allowedTransitions.map((status) => {
              const isSelected = targetStatus === status;
              return (
                <button
                  key={status}
                  type="button"
                  onClick={() => {
                    setTargetStatus(status);
                    setValidationError(null);
                  }}
                  className={`px-3 py-2 rounded-xl text-xs font-medium border text-left transition-all ${
                    isSelected
                      ? "border-emerald-500 bg-emerald-950/30 text-emerald-300 ring-1 ring-emerald-500/50"
                      : "border-slate-800 bg-slate-900/80 text-slate-300 hover:border-slate-700 hover:bg-slate-800/60"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[11px]">{status}</span>
                    {isSelected && <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      ) : (
        <Alert variant="warning" title="Terminal Status">
          This order is in a terminal status ({currentStatus}). No further transitions are permitted by the state machine.
        </Alert>
      )}

      {/* Conflict Error Notice (409) */}
      {conflictError && (
        <Alert variant="warning" title="State Conflict Detected">
          {conflictError}
        </Alert>
      )}

      {/* Validation Error Notice */}
      {validationError && (
        <Alert variant="error" title="Action Denied">
          {validationError}
        </Alert>
      )}

      {/* Mandatory Reason Textarea */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between">
          <label htmlFor="transition-reason" className="block text-xs font-medium text-slate-300">
            Operational Reason <span className="text-rose-400">*</span>
          </label>
          <span className="text-[10px] text-slate-400">Required for AdminAuditLog</span>
        </div>
        <textarea
          id="transition-reason"
          rows={3}
          value={reason}
          onChange={(e) => {
            setReason(e.target.value);
            if (validationError) setValidationError(null);
          }}
          disabled={isSubmitting}
          placeholder="State the operational reason for this transition (e.g., customer requested cancellation, supplier API failure)..."
          className="w-full px-3.5 py-2.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 focus:ring-1 focus:ring-emerald-500/40 transition-colors disabled:opacity-50"
        />
      </div>

      {/* Optional Failure Reason (Only shown when target is FAILED) */}
      {targetStatus === "FAILED" && (
        <div className="space-y-1.5 p-3.5 bg-rose-950/20 border border-rose-900/40 rounded-xl">
          <div className="flex items-center gap-1.5 text-rose-300 text-xs font-medium">
            <AlertTriangle className="w-3.5 h-3.5" />
            <span>Failure Note (Optional)</span>
          </div>
          <p className="text-[11px] text-slate-400">
            Specific diagnostic note saved to order.failure_reason (up to 1,000 characters).
          </p>
          <input
            type="text"
            maxLength={1000}
            value={failureReason}
            onChange={(e) => setFailureReason(e.target.value)}
            disabled={isSubmitting}
            placeholder="e.g., Supplier returned out_of_stock, invalid delivery email..."
            className="w-full px-3 py-2 bg-slate-900 border border-rose-900/50 rounded-lg text-xs text-rose-100 placeholder-rose-400/40 focus:outline-none focus:border-rose-500 transition-colors"
          />
        </div>
      )}

      {/* Actions */}
      <div className="flex items-center justify-end gap-3 pt-2">
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={isSubmitting}
          onClick={onClose}
        >
          Cancel
        </Button>
        <Button
          type="submit"
          variant="primary"
          size="sm"
          disabled={isSubmitting || allowedTransitions.length === 0 || !targetStatus}
          isLoading={isSubmitting}
        >
          Confirm Transition
        </Button>
      </div>
    </form>
  );
}

export function OrderTransitionDialog(props: OrderTransitionDialogProps) {
  if (!props.isOpen) return null;

  return (
    <Dialog
      isOpen={props.isOpen}
      onClose={props.onClose}
      title="Execute Order State Transition"
      description={`Authoritative lifecycle transition for order ${props.internalOrderId}`}
      size="md"
    >
      <OrderTransitionForm
        key={`${props.orderId}-${props.currentStatus}-${props.initialTargetStatus ?? ""}`}
        {...props}
      />
    </Dialog>
  );
}
