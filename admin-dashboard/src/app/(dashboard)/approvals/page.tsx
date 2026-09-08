"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getCatalogChanges,
  approveCatalogChange,
  rejectCatalogChange,
  batchApproveCatalogChanges,
} from "@/lib/api/approvals";
import { getProviders } from "@/lib/api/providers";
import { CatalogChange, Provider } from "@/types/models";
import { ApiError } from "@/lib/api/client";
import { formatMoney } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  CheckCheck,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  RefreshCw,
  Layers,
  ArrowRight,
  TrendingUp,
  TrendingDown,
  Sparkles,
  ShieldCheck,
  FileText,
} from "lucide-react";

export default function ApprovalsPage() {
  const queryClient = useQueryClient();

  // Filters
  const [providerFilter, setProviderFilter] = useState<number | undefined>(undefined);
  const [typeFilter, setTypeFilter] = useState<string>("");

  // Modals state
  const [approvingChange, setApprovingChange] = useState<CatalogChange | null>(null);
  const [rejectingChange, setRejectingChange] = useState<CatalogChange | null>(null);
  const [isBatchApproveOpen, setIsBatchApproveOpen] = useState(false);
  const [actionNote, setActionNote] = useState("");
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // 1. Fetch Providers
  const { data: providers = [] } = useQuery({
    queryKey: ["providers"],
    queryFn: getProviders,
  });

  // 2. Fetch Pending Catalog Changes
  const {
    data: changes = [],
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: ["catalogChanges", providerFilter, typeFilter],
    queryFn: () =>
      getCatalogChanges({
        provider_id: providerFilter,
        change_type: typeFilter || undefined,
        page: 1,
        page_size: 100,
      }),
  });

  // 3. Approve Mutation
  const approveMutation = useMutation({
    mutationFn: ({ id, note }: { id: number; note?: string }) =>
      approveCatalogChange(id, note),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["catalogChanges"] });
      queryClient.invalidateQueries({ queryKey: ["approvalsCount"] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setApprovingChange(null);
      setActionNote("");
      setSuccessMessage(`Approved proposal for "${data.product_name || data.supplier_product_id}".`);
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      setErrorMessage(err.message || "Failed to approve catalog change.");
      setTimeout(() => setErrorMessage(null), 5000);
    },
  });

  // 4. Reject Mutation
  const rejectMutation = useMutation({
    mutationFn: ({ id, note }: { id: number; note?: string }) =>
      rejectCatalogChange(id, note),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["catalogChanges"] });
      queryClient.invalidateQueries({ queryKey: ["approvalsCount"] });
      setRejectingChange(null);
      setActionNote("");
      setSuccessMessage(`Rejected proposal for "${data.product_name || data.supplier_product_id}".`);
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      setErrorMessage(err.message || "Failed to reject catalog change.");
      setTimeout(() => setErrorMessage(null), 5000);
    },
  });

  // 5. Batch Approve Mutation
  const batchApproveMutation = useMutation({
    mutationFn: ({ ids, note }: { ids: number[]; note?: string }) =>
      batchApproveCatalogChanges(ids, note),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["catalogChanges"] });
      queryClient.invalidateQueries({ queryKey: ["approvalsCount"] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setIsBatchApproveOpen(false);
      setActionNote("");
      setSuccessMessage(`Batch approved ${res.approved_count} catalog changes.`);
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      setErrorMessage(err.message || "Failed to batch approve catalog changes.");
      setTimeout(() => setErrorMessage(null), 5000);
    },
  });

  const handleOpenApprove = (ch: CatalogChange) => {
    setActionNote("");
    setApprovingChange(ch);
  };

  const handleOpenReject = (ch: CatalogChange) => {
    setActionNote("");
    setRejectingChange(ch);
  };

  const handleConfirmApprove = () => {
    if (!approvingChange) return;
    approveMutation.mutate({ id: approvingChange.id, note: actionNote.trim() || undefined });
  };

  const handleConfirmReject = () => {
    if (!rejectingChange) return;
    rejectMutation.mutate({ id: rejectingChange.id, note: actionNote.trim() || undefined });
  };

  const handleConfirmBatchApprove = () => {
    const ids = changes.map((c) => c.id);
    if (ids.length === 0) return;
    batchApproveMutation.mutate({ ids, note: actionNote.trim() || undefined });
  };

  // Stats calculation
  const newProductCount = changes.filter((c) => c.change_type === "NEW_PRODUCT").length;
  const priceChangeCount = changes.filter((c) => c.change_type === "PRICE_CHANGE").length;
  const otherCount = changes.length - newProductCount - priceChangeCount;

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-6 rounded-2xl bg-gradient-to-r from-slate-900 via-slate-900 to-emerald-950/30 border border-slate-800 shadow-xl">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
              Catalog Staging & Governance
            </span>
            <Badge variant="warning">Decoupled Approval Layer</Badge>
          </div>
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-white flex items-center gap-2.5">
            <CheckCheck className="w-6 h-6 text-emerald-400" />
            <span>Catalog Approvals</span>
          </h1>
          <p className="text-xs sm:text-sm text-slate-400">
            Review incoming supplier offerings and price updates before publishing them to the live customer store.
          </p>
        </div>

        <div className="flex items-center gap-2.5 shrink-0">
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            loading={isFetching}
            className="gap-2"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Refresh</span>
          </Button>

          {changes.length > 0 && (
            <Button
              size="sm"
              onClick={() => {
                setActionNote("");
                setIsBatchApproveOpen(true);
              }}
              className="gap-2 bg-emerald-600 hover:bg-emerald-500 text-white"
            >
              <ShieldCheck className="w-4 h-4" />
              <span>Approve All ({changes.length})</span>
            </Button>
          )}
        </div>
      </div>

      {/* Notifications */}
      {successMessage && (
        <Alert variant="success" className="animate-in fade-in duration-200">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-400" />
            <span>{successMessage}</span>
          </div>
        </Alert>
      )}

      {errorMessage && (
        <Alert variant="error" className="animate-in fade-in duration-200">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-red-400" />
            <span>{errorMessage}</span>
          </div>
        </Alert>
      )}

      {/* Summary KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <Card className="p-4 border-slate-800/80 bg-slate-900/60 flex items-center gap-4">
          <div className="w-11 h-11 rounded-xl bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-center text-emerald-400">
            <Sparkles className="w-5 h-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-400 block">New Offerings</span>
            <span className="text-xl font-bold text-white">{newProductCount}</span>
            <span className="text-[11px] text-slate-500">Unpublished products</span>
          </div>
        </Card>

        <Card className="p-4 border-slate-800/80 bg-slate-900/60 flex items-center gap-4">
          <div className="w-11 h-11 rounded-xl bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400">
            <TrendingUp className="w-5 h-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-400 block">Price Changes</span>
            <span className="text-xl font-bold text-white">{priceChangeCount}</span>
            <span className="text-[11px] text-slate-500">Supplier cost updates</span>
          </div>
        </Card>

        <Card className="p-4 border-slate-800/80 bg-slate-900/60 flex items-center gap-4">
          <div className="w-11 h-11 rounded-xl bg-purple-500/10 border border-purple-500/20 flex items-center justify-center text-purple-400">
            <Layers className="w-5 h-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-400 block">Active Providers</span>
            <span className="text-xl font-bold text-white">{providers.length}</span>
            <span className="text-[11px] text-slate-500">Integrated supplier bots</span>
          </div>
        </Card>
      </div>

      {/* Filter Toolbar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => setTypeFilter("")}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-colors ${
              typeFilter === ""
                ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
                : "bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800"
            }`}
          >
            All Proposals ({changes.length})
          </button>
          <button
            onClick={() => setTypeFilter("NEW_PRODUCT")}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-colors ${
              typeFilter === "NEW_PRODUCT"
                ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
                : "bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800"
            }`}
          >
            New Offerings ({newProductCount})
          </button>
          <button
            onClick={() => setTypeFilter("PRICE_CHANGE")}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-colors ${
              typeFilter === "PRICE_CHANGE"
                ? "bg-blue-500/20 text-blue-300 border border-blue-500/30"
                : "bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800"
            }`}
          >
            Price Changes ({priceChangeCount})
          </button>
        </div>

        {/* Provider Filter */}
        <div className="w-full sm:w-64">
          <select
            value={providerFilter ?? ""}
            onChange={(e) => setProviderFilter(e.target.value ? Number(e.target.value) : undefined)}
            className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
          >
            <option value="">All Providers ({providers.length})</option>
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* Main Content Area */}
      {isLoading ? (
        <Card className="border-slate-800/80 bg-slate-900/60 p-6 space-y-4">
          <Skeleton className="h-10 w-full rounded-xl" />
          <Skeleton className="h-20 w-full rounded-xl" />
          <Skeleton className="h-20 w-full rounded-xl" />
        </Card>
      ) : isError ? (
        <Card className="border-red-900/40 bg-red-950/20 p-6">
          <div className="flex flex-col sm:flex-row items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <AlertTriangle className="w-6 h-6 text-red-400 shrink-0" />
              <div>
                <h3 className="text-sm font-semibold text-red-200">Failed to load catalog approvals</h3>
                <p className="text-xs text-red-300/80">{(error as ApiError)?.message || "Server error"}</p>
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => refetch()} className="gap-2">
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Retry</span>
            </Button>
          </div>
        </Card>
      ) : changes.length === 0 ? (
        <EmptyState
          icon={<ShieldCheck className="w-12 h-12 text-emerald-400" />}
          title="All Caught Up!"
          description={
            typeFilter || providerFilter
              ? "No pending catalog proposals match your active filter."
              : "No pending catalog changes require approval. All supplier synchronizations are published and up to date."
          }
        />
      ) : (
        <div className="space-y-4">
          {changes.map((ch) => {
            const proposed = ch.proposed_data || {};
            const current = ch.current_data || {};
            const isNewProduct = ch.change_type === "NEW_PRODUCT";
            const isPriceChange = ch.change_type === "PRICE_CHANGE";

            return (
              <Card
                key={ch.id}
                className="border-slate-800/90 bg-slate-900/70 p-5 rounded-2xl shadow-lg hover:border-slate-700/80 transition-all"
              >
                <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                  {/* Left Column: Info & Provider */}
                  <div className="space-y-2 max-w-xl">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-semibold bg-emerald-950/60 text-emerald-300 border border-emerald-800/60">
                        {ch.provider_name || `Provider #${ch.provider_id}`}
                      </span>

                      {isNewProduct && (
                        <Badge variant="success">New Offering</Badge>
                      )}
                      {isPriceChange && (
                        <Badge variant="neutral">Price Change</Badge>
                      )}
                      {!isNewProduct && !isPriceChange && (
                        <Badge variant="warning">{ch.change_type}</Badge>
                      )}

                      <span className="text-[11px] font-mono text-slate-500">
                        Supplier ID: {ch.supplier_product_id}
                      </span>
                    </div>

                    <h3 className="text-base font-bold text-white">
                      {ch.product_name || proposed.name || "Product Offering"}
                    </h3>

                    {proposed.description && (
                      <p className="text-xs text-slate-400 line-clamp-2">
                        {proposed.description}
                      </p>
                    )}
                  </div>

                  {/* Middle Column: Diff Visualization */}
                  <div className="flex items-center gap-4 p-3 rounded-xl bg-slate-950/60 border border-slate-800/80">
                    {isNewProduct ? (
                      <div className="grid grid-cols-2 gap-4 text-xs">
                        <div>
                          <span className="text-slate-500 block text-[10px] uppercase">Supplier Cost</span>
                          <span className="font-mono text-slate-300">
                            {formatMoney(proposed.supplier_cost, proposed.currency || "EGP")}
                          </span>
                        </div>
                        <div>
                          <span className="text-slate-500 block text-[10px] uppercase">Selling Price</span>
                          <span className="font-mono font-semibold text-emerald-400">
                            {formatMoney(proposed.customer_price, proposed.currency || "EGP")}
                          </span>
                        </div>
                      </div>
                    ) : isPriceChange ? (
                      <div className="flex items-center gap-4 text-xs">
                        <div>
                          <span className="text-slate-500 block text-[10px] uppercase">Current Price</span>
                          <span className="font-mono text-slate-400 line-through">
                            {formatMoney(current.customer_price, current.currency || "EGP")}
                          </span>
                        </div>
                        <ArrowRight className="w-4 h-4 text-slate-600" />
                        <div>
                          <span className="text-slate-500 block text-[10px] uppercase">Proposed Price</span>
                          <span className="font-mono font-semibold text-emerald-400">
                            {formatMoney(proposed.customer_price, proposed.currency || "EGP")}
                          </span>
                        </div>
                      </div>
                    ) : (
                      <div className="text-xs text-slate-400">
                        <span>Metadata proposal pending review</span>
                      </div>
                    )}
                  </div>

                  {/* Right Column: Actions */}
                  <div className="flex items-center gap-2 justify-end shrink-0">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => handleOpenReject(ch)}
                      className="gap-1.5 text-red-400 hover:text-red-300 hover:bg-red-950/30 border-red-900/40"
                    >
                      <XCircle className="w-3.5 h-3.5" />
                      <span>Reject</span>
                    </Button>

                    <Button
                      size="sm"
                      onClick={() => handleOpenApprove(ch)}
                      className="gap-1.5 bg-emerald-600 hover:bg-emerald-500 text-white"
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>Approve & Publish</span>
                    </Button>
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {/* Approve Single Modal */}
      <Dialog
        isOpen={!!approvingChange}
        onClose={() => setApprovingChange(null)}
        title="Approve Catalog Change"
        description={`Publish "${approvingChange?.product_name || approvingChange?.supplier_product_id}" to the official customer store.`}
        footer={
          <>
            <Button
              variant="outline"
              onClick={() => setApprovingChange(null)}
              disabled={approveMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              onClick={handleConfirmApprove}
              loading={approveMutation.isPending}
              className="bg-emerald-600 hover:bg-emerald-500 text-white"
            >
              Confirm Approval
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-emerald-950/30 border border-emerald-800/60 text-xs text-emerald-200 space-y-1">
            <span className="font-semibold block text-emerald-300">Atomic Catalog Publication</span>
            <p>
              Approving this change will atomically update or create the product in the official customer catalog.
              The product will instantly become available for browsing and purchasing in the store.
            </p>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Review Note (Optional)
            </label>
            <input
              type="text"
              placeholder="e.g., Verified supplier price and margins"
              value={actionNote}
              onChange={(e) => setActionNote(e.target.value)}
              className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500"
            />
          </div>
        </div>
      </Dialog>

      {/* Reject Single Modal */}
      <Dialog
        isOpen={!!rejectingChange}
        onClose={() => setRejectingChange(null)}
        title="Reject Catalog Change"
        description={`Reject proposal for "${rejectingChange?.product_name || rejectingChange?.supplier_product_id}".`}
        footer={
          <>
            <Button
              variant="outline"
              onClick={() => setRejectingChange(null)}
              disabled={rejectMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              onClick={handleConfirmReject}
              loading={rejectMutation.isPending}
            >
              Reject Proposal
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-amber-950/30 border border-amber-800/60 text-xs text-amber-200 space-y-1">
            <span className="font-semibold block text-amber-300">Catalog Decoupling Safe Reject</span>
            <p>
              Rejecting this proposal leaves the official product catalog completely untouched.
              The change status will be recorded as REJECTED in the audit trail.
            </p>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Rejection Reason (Optional)
            </label>
            <input
              type="text"
              placeholder="e.g., Unprofitable margin, duplicate offering, or discontinued"
              value={actionNote}
              onChange={(e) => setActionNote(e.target.value)}
              className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-red-500"
            />
          </div>
        </div>
      </Dialog>

      {/* Batch Approve Modal */}
      <Dialog
        isOpen={isBatchApproveOpen}
        onClose={() => setIsBatchApproveOpen(false)}
        title="Batch Approve All Proposals"
        description={`You are about to approve ${changes.length} pending catalog changes simultaneously.`}
        footer={
          <>
            <Button
              variant="outline"
              onClick={() => setIsBatchApproveOpen(false)}
              disabled={batchApproveMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              onClick={handleConfirmBatchApprove}
              loading={batchApproveMutation.isPending}
              className="bg-emerald-600 hover:bg-emerald-500 text-white"
            >
              Approve All {changes.length} Changes
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-emerald-950/30 border border-emerald-800/60 text-xs text-emerald-200">
            <p>
              This operation will publish all {changes.length} pending proposals from all providers directly into the official Product catalog.
            </p>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Batch Approval Note (Optional)
            </label>
            <input
              type="text"
              placeholder="e.g., Bulk approved initial multi-provider sync"
              value={actionNote}
              onChange={(e) => setActionNote(e.target.value)}
              className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500"
            />
          </div>
        </div>
      </Dialog>
    </div>
  );
}
