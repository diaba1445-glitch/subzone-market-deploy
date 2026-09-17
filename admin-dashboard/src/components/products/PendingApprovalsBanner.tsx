"use client";

import React, { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CatalogChange } from "@/types/models";
import { rejectCatalogChange } from "@/lib/api/approvals";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import {
  AlertTriangle,
  CheckCircle2,
  Sliders,
  XCircle,
  TrendingUp,
  TrendingDown,
  ArrowRight,
  Sparkles,
  DollarSign,
  Percent,
} from "lucide-react";
import { formatMoney } from "@/lib/utils";
import { ApiError } from "@/lib/api/client";
import clsx from "clsx";

export interface PendingApprovalsBannerProps {
  productId: number;
  pendingChanges: CatalogChange[];
  onOpenConditionedApproval: (change: CatalogChange) => void;
  onRefresh?: () => void;
}

export function PendingApprovalsBanner({
  productId,
  pendingChanges,
  onOpenConditionedApproval,
  onRefresh,
}: PendingApprovalsBannerProps) {
  const queryClient = useQueryClient();
  const [rejectingChange, setRejectingChange] = useState<CatalogChange | null>(null);
  const [rejectNote, setRejectNote] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const rejectMutation = useMutation({
    mutationFn: ({ id, note }: { id: number; note?: string }) =>
      rejectCatalogChange(id, note),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["product", productId] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["catalogChanges"] });
      queryClient.invalidateQueries({ queryKey: ["approvalsCount"] });
      setRejectingChange(null);
      setRejectNote("");
      if (onRefresh) onRefresh();
    },
    onError: (err: ApiError) => {
      setErrorMessage(err.message || "Failed to reject catalog proposal.");
    },
  });

  if (!pendingChanges || pendingChanges.length === 0) return null;

  return (
    <div className="space-y-4">
      <div className="p-4 sm:p-5 rounded-2xl bg-gradient-to-r from-amber-950/40 via-[#161208] to-amber-950/20 border border-amber-500/40 shadow-xl shadow-amber-950/10">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-amber-800/30">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-400 shrink-0">
              <AlertTriangle className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h3 className="text-sm sm:text-base font-bold text-amber-200">
                  Pending Catalog Approvals Detected
                </h3>
                <Badge
                  variant="warning"
                  className="bg-amber-500/20 text-amber-300 border-amber-500/40 font-mono text-[11px]"
                >
                  {pendingChanges.length} Pending Proposal{pendingChanges.length === 1 ? "" : "s"}
                </Badge>
              </div>
              <p className="text-xs text-amber-300/80">
                Supplier updates are queued for this product. Use Conditioned Approval to adjust selling price and margin before applying.
              </p>
            </div>
          </div>
        </div>

        {/* Change proposals list */}
        <div className="mt-3 space-y-3">
          {pendingChanges.map((change) => {
            const curr = change.current_data || {};
            const prop = change.proposed_data || {};

            const currCost = parseFloat(String(curr.supplier_cost || 0));
            const propCost = parseFloat(String(prop.supplier_cost || 0));
            const hasCostDiff = propCost > 0 && propCost !== currCost;

            const currCustPrice = parseFloat(String(curr.customer_price || 0));
            const propCustPrice = parseFloat(String(prop.customer_price ?? prop.suggested_price ?? 0));
            const hasPriceDiff = propCustPrice > 0 && propCustPrice !== currCustPrice;

            return (
              <div
                key={change.id}
                className="p-3.5 rounded-xl bg-[#0d0e15]/90 border border-slate-800 flex flex-col md:flex-row md:items-center justify-between gap-4"
              >
                <div className="space-y-2 min-w-0 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <Badge
                      variant="neutral"
                      className="bg-indigo-950/80 text-indigo-300 border-indigo-800/60 font-mono text-[10px]"
                    >
                      {change.change_type}
                    </Badge>
                    <span className="text-xs font-semibold text-slate-200">
                      {change.product_name || `Proposal #${change.id}`}
                    </span>
                    {change.provider_name && (
                      <span className="text-[11px] text-slate-500">
                        via {change.provider_name}
                      </span>
                    )}
                  </div>

                  {/* Financial comparison cards */}
                  <div className="flex flex-wrap items-center gap-3 text-xs">
                    {/* Supplier Cost Diff */}
                    <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#070a12] border border-slate-800 font-mono">
                      <span className="text-slate-500 text-[11px]">Supplier Cost:</span>
                      {currCost > 0 && (
                        <>
                          <span className="text-slate-400 line-through">
                            {formatMoney(currCost, "EGP")}
                          </span>
                          <ArrowRight className="w-3 h-3 text-slate-600" />
                        </>
                      )}
                      <span className={clsx("font-bold", propCost > currCost ? "text-amber-400" : "text-emerald-400")}>
                        {formatMoney(propCost, "EGP")}
                      </span>
                    </div>

                    {/* Proposed Selling Price */}
                    {propCustPrice > 0 && (
                      <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#070a12] border border-indigo-950 font-mono">
                        <span className="text-slate-500 text-[11px]">Proposed Price:</span>
                        {currCustPrice > 0 && (
                          <>
                            <span className="text-slate-400 line-through">
                              {formatMoney(currCustPrice, "EGP")}
                            </span>
                            <ArrowRight className="w-3 h-3 text-slate-600" />
                          </>
                        )}
                        <span className="font-bold text-indigo-300">
                          {formatMoney(propCustPrice, "EGP")}
                        </span>
                      </div>
                    )}

                    {/* Duration diff if present */}
                    {prop.duration && prop.duration !== curr.duration && (
                      <div className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#070a12] border border-slate-800 text-[11px] text-slate-300">
                        <span className="text-slate-500">Duration:</span>
                        <span>{prop.duration}</span>
                      </div>
                    )}
                  </div>
                </div>

                {/* Actions */}
                <div className="flex items-center gap-2 shrink-0 self-end md:self-center">
                  <Button
                    size="sm"
                    onClick={() => onOpenConditionedApproval(change)}
                    className="gap-1.5 bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shadow-md shadow-indigo-950/50 text-xs font-semibold"
                  >
                    <Sliders className="w-3.5 h-3.5" />
                    <span>Conditioned Approval</span>
                  </Button>

                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setRejectNote("");
                      setRejectingChange(change);
                    }}
                    className="gap-1.5 border-rose-900/40 text-rose-400 hover:bg-rose-950/30 hover:border-rose-800 text-xs"
                  >
                    <XCircle className="w-3.5 h-3.5" />
                    <span>Reject</span>
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Reject Confirmation Dialog */}
      <Dialog
        isOpen={!!rejectingChange}
        onClose={() => setRejectingChange(null)}
        title="Reject Catalog Proposal"
        description={`Are you sure you want to reject this proposal for "${rejectingChange?.product_name || rejectingChange?.supplier_product_id}"?`}
        footer={
          <>
            <Button
              variant="outline"
              onClick={() => setRejectingChange(null)}
              disabled={rejectMutation.isPending}
              className="border-slate-800 bg-[#0d111a]"
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              onClick={() => {
                if (!rejectingChange) return;
                rejectMutation.mutate({ id: rejectingChange.id, note: rejectNote.trim() || undefined });
              }}
              loading={rejectMutation.isPending}
            >
              Confirm Rejection
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          {errorMessage && (
            <Alert variant="error" className="text-xs">
              {errorMessage}
            </Alert>
          )}
          <p className="text-xs text-slate-400">
            The supplier change will be rejected and removed from pending proposals. The current product in the catalog will remain unchanged.
          </p>
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">
              Rejection Reason / Note (Optional)
            </label>
            <input
              type="text"
              placeholder="e.g., Unfavorable supplier price increase"
              value={rejectNote}
              onChange={(e) => setRejectNote(e.target.value)}
              className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-rose-500"
            />
          </div>
        </div>
      </Dialog>
    </div>
  );
}
