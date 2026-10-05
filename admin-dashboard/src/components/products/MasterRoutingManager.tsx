"use client";

import React, { useState, useMemo } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AdminProductListItem,
  ChildRoutingItem,
  ProductRoutingDetail,
  UpdateProductRoutingPayload,
} from "@/types/models";
import {
  getProductRouting,
  updateProductRouting,
  unmergeProduct,
  getProducts,
} from "@/lib/api/products";
import { ApiError } from "@/lib/api/client";
import { formatMoney } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Alert } from "@/components/ui/Alert";
import { Dialog } from "@/components/ui/Dialog";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  Layers,
  ArrowUp,
  ArrowDown,
  Plus,
  Trash2,
  CheckCircle2,
  AlertTriangle,
  AlertCircle,
  Sparkles,
  Loader2,
  RefreshCw,
  Power,
  Split,
  Eye,
  Info,
} from "lucide-react";

function getRouteStatusBadge(status?: string, isEnabled?: boolean) {
  if (isEnabled === false || status === "DISABLED") {
    return <Badge variant="warning" className="text-[10px]">Route Disabled</Badge>;
  }
  switch (status) {
    case "ELIGIBLE":
      return (
        <Badge variant="success" className="text-[10px] bg-emerald-950/80 text-emerald-300 border-emerald-800">
          ✓ Eligible
        </Badge>
      );
    case "UNPROFITABLE":
      return <Badge variant="warning" className="text-[10px]">⚠ Below Min Profit</Badge>;
    case "UNAVAILABLE":
      return <Badge variant="danger" className="text-[10px]">Out of Stock</Badge>;
    case "INACTIVE_CHILD":
      return <Badge variant="danger" className="text-[10px]">Inactive Product</Badge>;
    case "INACTIVE_PROVIDER":
      return <Badge variant="danger" className="text-[10px]">Provider Inactive</Badge>;
    case "INCOMPATIBLE":
      return <Badge variant="danger" className="text-[10px]">Incompatible</Badge>;
    default:
      return null;
  }
}

interface MasterRoutingManagerProps {
  masterProductId: number;
  onUnmergeSuccess?: () => void;
  className?: string;
}

export function MasterRoutingManager({
  masterProductId,
  onUnmergeSuccess,
  className = "",
}: MasterRoutingManagerProps) {
  const queryClient = useQueryClient();

  // Local notifications / feedback
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Modal states
  const [isAddSourceOpen, setIsAddSourceOpen] = useState(false);
  const [selectedChildToAdd, setSelectedChildToAdd] = useState<number | null>(null);
  const [removingChild, setRemovingChild] = useState<ChildRoutingItem | null>(null);
  const [isUnmergeDialogOpen, setIsUnmergeDialogOpen] = useState(false);

  // Fetch live routing configuration
  const {
    data: routingData,
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: ["product-routing", masterProductId],
    queryFn: () => getProductRouting(masterProductId),
    staleTime: 10_000,
  });

  // Fetch available candidate products for "Add Fulfillment Source"
  const { data: candidatesData } = useQuery({
    queryKey: ["eligible-candidates-for-merge", masterProductId],
    queryFn: () =>
      getProducts({
        page: 1,
        page_size: 100,
        is_active: true,
      }),
    enabled: isAddSourceOpen,
  });

  // Filter candidates that can join this Master
  const eligibleCandidates = useMemo(() => {
    if (!candidatesData?.items || !routingData) return [];
    const currentChildIds = new Set(routingData.children.map((c) => c.child_product_id));
    const masterDelivery = (routingData.delivery_type || "cdk").toLowerCase();

    return candidatesData.items.filter((p) => {
      // Cannot add self
      if (p.id === masterProductId) return false;
      // Cannot add another Master product
      if (p.is_master) return false;
      // Cannot add already routed child
      if (currentChildIds.has(p.id)) return false;
      if (p.master_product_id) return false;
      // Check delivery type compatibility
      const childDelivery = (p.delivery_type || "cdk").toLowerCase();
      if (childDelivery !== masterDelivery) return false;
      return true;
    });
  }, [candidatesData, routingData, masterProductId]);

  // Update Routing Mutation
  const updateRoutingMutation = useMutation({
    mutationFn: (payload: UpdateProductRoutingPayload) =>
      updateProductRouting(masterProductId, payload),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["product-routing", masterProductId] });
      queryClient.invalidateQueries({ queryKey: ["product", masterProductId] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setSuccessMessage("Fulfillment routing updated successfully.");
      setTimeout(() => setSuccessMessage(null), 3500);
      setErrorMessage(null);
      setIsAddSourceOpen(false);
      setSelectedChildToAdd(null);
      setRemovingChild(null);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | string | undefined;
      if (typeof detail === "string") {
        setErrorMessage(detail);
      } else if (detail && typeof detail === "object") {
        setErrorMessage(detail.message || detail.error || err.message || "Failed to update routing.");
      } else {
        setErrorMessage(err.message || "Failed to update routing.");
      }
    },
  });

  // Unmerge Mutation
  const unmergeMutation = useMutation({
    mutationFn: () => unmergeProduct(masterProductId),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["product", masterProductId] });
      queryClient.invalidateQueries({ queryKey: ["product-routing", masterProductId] });
      setSuccessMessage("Product group successfully unmerged.");
      setIsUnmergeDialogOpen(false);
      if (onUnmergeSuccess) {
        onUnmergeSuccess();
      }
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | string | undefined;
      setErrorMessage(
        typeof detail === "string" ? detail : err.message || "Failed to unmerge product group."
      );
    },
  });

  // Action: Toggle Enable/Disable Route
  const handleToggleEnable = (childId: number, currentEnabled: boolean) => {
    if (!routingData) return;
    const updatedRules = routingData.children.map((c) => ({
      child_product_id: c.child_product_id,
      priority: c.priority,
      is_enabled: c.child_product_id === childId ? !currentEnabled : c.is_enabled,
    }));

    updateRoutingMutation.mutate({ rules: updatedRules });
  };

  // Action: Move Priority Up/Down
  const handleMovePriority = (childId: number, direction: "up" | "down") => {
    if (!routingData) return;
    const sorted = [...routingData.children].sort((a, b) => a.priority - b.priority);
    const index = sorted.findIndex((c) => c.child_product_id === childId);
    if (index === -1) return;

    const targetIndex = direction === "up" ? index - 1 : index + 1;
    if (targetIndex < 0 || targetIndex >= sorted.length) return;

    // Swap positions
    const [moved] = sorted.splice(index, 1);
    sorted.splice(targetIndex, 0, moved);

    // Re-index priorities 1..N
    const updatedRules = sorted.map((c, idx) => ({
      child_product_id: c.child_product_id,
      priority: idx + 1,
      is_enabled: c.is_enabled,
    }));

    updateRoutingMutation.mutate({ rules: updatedRules });
  };

  // Action: Remove Child
  const handleConfirmRemoveChild = () => {
    if (!routingData || !removingChild) return;
    const remaining = routingData.children.filter(
      (c) => c.child_product_id !== removingChild.child_product_id
    );

    if (remaining.length === 0) {
      setErrorMessage("A master product must have at least one fulfillment source. Use 'Unmerge' instead to dissolve the card.");
      setRemovingChild(null);
      return;
    }

    // Re-index remaining to contiguous 1..N
    const updatedRules = remaining
      .sort((a, b) => a.priority - b.priority)
      .map((c, idx) => ({
        child_product_id: c.child_product_id,
        priority: idx + 1,
        is_enabled: c.is_enabled,
      }));

    updateRoutingMutation.mutate({ rules: updatedRules });
  };

  // Action: Add Child
  const handleConfirmAddChild = () => {
    if (!routingData || !selectedChildToAdd) return;
    const currentMaxPriority = routingData.children.reduce(
      (max, c) => (c.priority > max ? c.priority : max),
      0
    );

    const updatedRules = [
      ...routingData.children.map((c) => ({
        child_product_id: c.child_product_id,
        priority: c.priority,
        is_enabled: c.is_enabled,
      })),
      {
        child_product_id: selectedChildToAdd,
        priority: currentMaxPriority + 1,
        is_enabled: true,
      },
    ];

    updateRoutingMutation.mutate({ rules: updatedRules });
  };

  if (isLoading) {
    return (
      <div className="p-6 rounded-2xl bg-slate-900/60 border border-slate-800 space-y-4">
        <Skeleton className="h-6 w-48 bg-slate-800" />
        <Skeleton className="h-20 w-full bg-slate-800/60" />
        <Skeleton className="h-20 w-full bg-slate-800/60" />
      </div>
    );
  }

  if (isError || !routingData) {
    return (
      <div className="p-6 rounded-2xl bg-slate-900/60 border border-slate-800 space-y-3">
        <div className="flex items-center gap-2 text-rose-400 font-semibold text-sm">
          <AlertCircle className="w-5 h-5" />
          <span>Failed to load routing configuration</span>
        </div>
        <p className="text-xs text-slate-400">
          {(error as Error)?.message || "Could not retrieve master product routing data."}
        </p>
        <Button variant="outline" size="sm" onClick={() => refetch()}>
          <RefreshCw className="w-3.5 h-3.5 mr-1" />
          Retry
        </Button>
      </div>
    );
  }

  const sortedChildren = [...routingData.children].sort((a, b) => a.priority - b.priority);
  const activeSourcesCount = sortedChildren.filter((c) => c.is_enabled).length;

  return (
    <div className={`space-y-6 ${className}`}>
      {/* Header Banner */}
      <div className="p-5 rounded-2xl bg-gradient-to-r from-slate-900/90 via-indigo-950/20 to-slate-900/90 border border-slate-800 shadow-xl backdrop-blur-md">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 flex-wrap">
              <Layers className="w-5 h-5 text-indigo-400" />
              <h3 className="text-base sm:text-lg font-bold text-white tracking-tight">
                Fulfillment Sources & Waterfall Routing
              </h3>
              <Badge variant="info">
                Merged · {sortedChildren.length} Sources
              </Badge>
            </div>
            <p className="text-xs text-slate-400">
              Customers buy <strong>{routingData.name}</strong> as one product. The engine fulfills from{" "}
              <strong>Priority 1</strong> first, failing over to lower priority sources when depleted.
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setIsAddSourceOpen(true)}
              className="border-indigo-800/80 bg-indigo-950/30 text-indigo-200 hover:bg-indigo-900/50 hover:text-white"
            >
              <Plus className="w-4 h-4 mr-1.5" />
              <span>Add Fulfillment Source</span>
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => refetch()}
              disabled={isFetching}
              className="border-slate-800 text-slate-400 hover:text-white"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isFetching ? "animate-spin" : ""}`} />
            </Button>
          </div>
        </div>

        {/* High-level metrics row */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mt-4 pt-4 border-t border-slate-800/80">
          <div className="p-2.5 rounded-xl bg-slate-950/60 border border-slate-800/60">
            <span className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
              Customer Price
            </span>
            <div className="text-sm font-bold font-mono text-emerald-400 mt-0.5">
              {formatMoney(routingData.customer_price)}
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-950/60 border border-slate-800/60">
            <span className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
              Aggregate Available Capacity
            </span>
            <div className="text-sm font-bold font-mono text-white mt-0.5">
              {routingData.aggregate_capacity} units
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-950/60 border border-slate-800/60">
            <span className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
              Delivery Type
            </span>
            <div className="text-sm font-bold uppercase text-slate-200 mt-0.5">
              {routingData.delivery_type || "CDK"}
            </div>
          </div>
          <div className="p-2.5 rounded-xl bg-slate-950/60 border border-slate-800/60">
            <span className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">
              Active Routing Routes
            </span>
            <div className="text-sm font-bold text-indigo-300 mt-0.5">
              {activeSourcesCount} of {sortedChildren.length} enabled
            </div>
          </div>
        </div>

        {/* Operational Health Breakdown */}
        {routingData.health_summary && (
          <div className="flex items-center gap-2 mt-3 pt-3 border-t border-slate-800/60 text-xs text-slate-400 flex-wrap">
            <span className="font-semibold text-slate-300">Route Health:</span>
            <span className="px-2 py-0.5 rounded-md bg-emerald-950/50 text-emerald-300 border border-emerald-800/60 font-mono text-[11px]">
              {routingData.health_summary.eligible_routes} Eligible
            </span>
            {routingData.health_summary.unprofitable_routes > 0 && (
              <span className="px-2 py-0.5 rounded-md bg-amber-950/50 text-amber-300 border border-amber-800/60 font-mono text-[11px]">
                {routingData.health_summary.unprofitable_routes} Unprofitable
              </span>
            )}
            {routingData.health_summary.unavailable_routes > 0 && (
              <span className="px-2 py-0.5 rounded-md bg-rose-950/50 text-rose-300 border border-rose-800/60 font-mono text-[11px]">
                {routingData.health_summary.unavailable_routes} Unavailable
              </span>
            )}
            {routingData.health_summary.disabled_routes > 0 && (
              <span className="px-2 py-0.5 rounded-md bg-slate-800/50 text-slate-400 border border-slate-700/60 font-mono text-[11px]">
                {routingData.health_summary.disabled_routes} Disabled
              </span>
            )}
          </div>
        )}
      </div>

      {/* Capacity Mismatch Alert */}
      {routingData.capacity_mismatch && (
        <Alert variant="warning">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
            <span className="text-xs sm:text-sm text-amber-200">
              <strong>Capacity Mismatch Detected:</strong> Advertised master capacity diverges from live aggregate supplier capacity. Review child route availability and manual stock overrides.
            </span>
          </div>
        </Alert>
      )}

      {/* Feedback Messages */}
      {successMessage && (
        <Alert variant="success">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
            <span className="text-xs sm:text-sm text-emerald-200">{successMessage}</span>
          </div>
        </Alert>
      )}

      {errorMessage && (
        <Alert variant="error">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 text-rose-400 shrink-0" />
            <span className="text-xs sm:text-sm text-rose-200">{errorMessage}</span>
          </div>
        </Alert>
      )}

      {/* Children Routing List */}
      <div className="space-y-3">
        {sortedChildren.map((child, index) => {
          const isFirst = index === 0;
          const isLast = index === sortedChildren.length - 1;
          const isOutOfStock = child.effective_capacity <= 0;

          return (
            <div
              key={child.child_product_id}
              className={`p-4 rounded-2xl border transition-all ${
                child.is_enabled
                  ? "bg-[#0d121f] border-slate-800/90 shadow-md"
                  : "bg-slate-950/40 border-slate-800/40 opacity-60"
              }`}
            >
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                {/* Left: Priority Badge & Details */}
                <div className="flex items-start sm:items-center gap-3">
                  <div className="flex flex-col items-center shrink-0">
                    <span
                      className={`w-8 h-8 rounded-xl flex items-center justify-center text-xs font-bold border ${
                        isFirst
                          ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40 shadow-sm shadow-emerald-950/30"
                          : "bg-slate-800 text-slate-300 border-slate-700"
                      }`}
                    >
                      P{child.priority}
                    </span>
                    <span className="text-[9px] uppercase font-bold text-slate-500 mt-1">
                      {isFirst ? "Primary" : "Fallback"}
                    </span>
                  </div>

                  <div className="space-y-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-semibold text-white text-sm">
                        {child.custom_name || child.name}
                      </span>
                      <Badge variant="neutral" className="text-[10px]">
                        {child.provider_name} ({child.provider_slug})
                      </Badge>
                      <Badge variant="default" className="text-[10px] uppercase">
                        {child.delivery_type || "cdk"}
                      </Badge>
                      {getRouteStatusBadge(child.route_status, child.is_enabled)}
                    </div>

                    <div className="flex items-center gap-3 text-xs text-slate-400 flex-wrap">
                      <span>
                        Supplier Cost:{" "}
                        <strong className="text-slate-200 font-mono">
                          {formatMoney(child.supplier_cost)}
                        </strong>
                      </span>
                      <span>•</span>
                      <span>
                        Live Stock:{" "}
                        <strong
                          className={`font-mono ${
                            isOutOfStock ? "text-rose-400 font-bold" : "text-emerald-300 font-bold"
                          }`}
                        >
                          {child.effective_capacity} available
                        </strong>
                      </span>
                      <span>•</span>
                      <span
                        className={
                          child.is_profitable
                            ? "text-emerald-300 font-medium"
                            : "text-amber-400 font-medium"
                        }
                        title={
                          child.payment_fee && child.risk_reserve
                            ? `Customer Price ${formatMoney(routingData.customer_price)} - Cost ${formatMoney(child.supplier_cost)} - Gateway Fee ${formatMoney(child.payment_fee)} - Risk Reserve ${formatMoney(child.risk_reserve)} = Net Profit ${formatMoney(child.calculated_profit)} (Min Required: ${formatMoney(child.minimum_required_profit || 0)})`
                            : undefined
                        }
                      >
                        Projected Profit: {formatMoney(child.calculated_profit)}{" "}
                        {child.is_profitable ? "✓ Profitable" : "⚠ Below Min Profit"}
                        {child.payment_fee && child.risk_reserve && (
                          <span className="text-[10px] text-slate-500 hidden md:inline ml-1 font-mono">
                            (fee: {formatMoney(child.payment_fee)}, res: {formatMoney(child.risk_reserve)})
                          </span>
                        )}
                      </span>
                    </div>
                  </div>
                </div>

                {/* Right: Actions (Priority Up/Down, Enable/Disable, Remove) */}
                <div className="flex items-center gap-2 self-end sm:self-center shrink-0">
                  {/* Priority Arrows */}
                  <div className="flex items-center bg-slate-900 border border-slate-800 rounded-lg p-0.5">
                    <button
                      type="button"
                      onClick={() => handleMovePriority(child.child_product_id, "up")}
                      disabled={isFirst || updateRoutingMutation.isPending}
                      aria-label="Move priority up"
                      className="p-1 rounded text-slate-400 hover:text-white disabled:opacity-25 disabled:cursor-not-allowed transition-colors"
                      title="Promote to higher priority"
                    >
                      <ArrowUp className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => handleMovePriority(child.child_product_id, "down")}
                      disabled={isLast || updateRoutingMutation.isPending}
                      aria-label="Move priority down"
                      className="p-1 rounded text-slate-400 hover:text-white disabled:opacity-25 disabled:cursor-not-allowed transition-colors"
                      title="Demote to lower priority"
                    >
                      <ArrowDown className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  {/* Enable / Disable Route Toggle */}
                  <button
                    type="button"
                    onClick={() =>
                      handleToggleEnable(child.child_product_id, child.is_enabled)
                    }
                    disabled={updateRoutingMutation.isPending}
                    className={`px-3 py-1.5 rounded-lg text-xs font-semibold border transition-all ${
                      child.is_enabled
                        ? "bg-emerald-950/60 text-emerald-300 border-emerald-800/80 hover:bg-emerald-900/60"
                        : "bg-slate-800 text-slate-400 border-slate-700 hover:bg-slate-700 hover:text-white"
                    }`}
                  >
                    {child.is_enabled ? "Enabled" : "Disabled"}
                  </button>

                  {/* Remove Route Button */}
                  <button
                    type="button"
                    onClick={() => setRemovingChild(child)}
                    disabled={updateRoutingMutation.isPending}
                    aria-label="Remove fulfillment source"
                    className="p-1.5 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-rose-950/30 border border-transparent hover:border-rose-900/50 transition-colors"
                    title="Remove from master group"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {/* Dangerous Operations Section: Unmerge */}
      <div className="pt-6 border-t border-slate-800/80 flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-4 rounded-2xl bg-rose-950/10 border border-rose-900/30">
        <div className="space-y-0.5">
          <div className="text-xs font-semibold text-rose-300">
            Dissolve Product Group (Unmerge)
          </div>
          <p className="text-[11px] text-slate-400 max-w-xl">
            Unmerging will delete all waterfall routing rules and restore child products to the
            storefront. Existing orders and fulfillment allocations will remain intact.
          </p>
        </div>
        <Button
          type="button"
          variant="danger"
          size="sm"
          onClick={() => setIsUnmergeDialogOpen(true)}
          disabled={unmergeMutation.isPending}
          className="shrink-0 bg-rose-600/80 hover:bg-rose-600 text-white font-medium"
        >
          <Split className="w-4 h-4 mr-1.5" />
          <span>Unmerge Product Group</span>
        </Button>
      </div>

      {/* Modal: Add Fulfillment Source */}
      <Dialog
        isOpen={isAddSourceOpen}
        onClose={() => setIsAddSourceOpen(false)}
        title="Add Fulfillment Source"
        description="Select an eligible standalone product to attach to this Master waterfall group."
        size="md"
        footer={
          <div className="flex items-center justify-end gap-2 w-full">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setIsAddSourceOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              onClick={handleConfirmAddChild}
              disabled={!selectedChildToAdd || updateRoutingMutation.isPending}
              className="bg-indigo-600 hover:bg-indigo-500 text-white"
            >
              {updateRoutingMutation.isPending ? (
                <>
                  <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />
                  <span>Adding...</span>
                </>
              ) : (
                <span>Add Source</span>
              )}
            </Button>
          </div>
        }
      >
        <div className="space-y-4">
          {eligibleCandidates.length === 0 ? (
            <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800 text-center text-xs text-slate-400">
              No eligible standalone products found matching delivery type (
              <strong className="text-slate-200 uppercase">{routingData.delivery_type || "CDK"}</strong>
              ). Products already in another group or inactive are excluded.
            </div>
          ) : (
            <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
              {eligibleCandidates.map((cand) => (
                <label
                  key={cand.id}
                  className={`flex items-center justify-between p-3 rounded-xl border cursor-pointer transition-colors ${
                    selectedChildToAdd === cand.id
                      ? "bg-indigo-950/40 border-indigo-500/60 text-white"
                      : "bg-[#0b0e17] border-slate-800 text-slate-300 hover:bg-slate-800/40"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <input
                      type="radio"
                      name="add_child_selection"
                      checked={selectedChildToAdd === cand.id}
                      onChange={() => setSelectedChildToAdd(cand.id)}
                      className="text-indigo-600 focus:ring-indigo-500"
                    />
                    <div>
                      <div className="font-semibold text-xs sm:text-sm">
                        {cand.custom_name || cand.name}
                      </div>
                      <div className="text-[11px] text-slate-400">
                        {cand.provider_name} • Cost: {formatMoney(cand.supplier_cost)} • Stock:{" "}
                        {cand.stock ?? "N/A"}
                      </div>
                    </div>
                  </div>
                  <Badge variant="neutral" className="text-[10px] uppercase">
                    {cand.delivery_type || "cdk"}
                  </Badge>
                </label>
              ))}
            </div>
          )}
        </div>
      </Dialog>

      {/* Modal: Confirmation Remove Child */}
      <Dialog
        isOpen={Boolean(removingChild)}
        onClose={() => setRemovingChild(null)}
        title="Remove Fulfillment Source?"
        description="The product will no longer be used as a fulfillment fallback for this Master card."
        size="sm"
        footer={
          <div className="flex items-center justify-end gap-2 w-full">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setRemovingChild(null)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="danger"
              size="sm"
              onClick={handleConfirmRemoveChild}
              disabled={updateRoutingMutation.isPending}
            >
              {updateRoutingMutation.isPending ? "Removing..." : "Remove Source"}
            </Button>
          </div>
        }
      >
        <div className="text-xs text-slate-300 space-y-2">
          <p>
            Are you sure you want to remove{" "}
            <strong className="text-white">{removingChild?.name}</strong> from this master product?
          </p>
          <p className="text-slate-400">
            The supplier product will remain intact, and historical orders and fulfillment allocations
            will not be affected.
          </p>
        </div>
      </Dialog>

      {/* Modal: Confirmation Unmerge Master */}
      <Dialog
        isOpen={isUnmergeDialogOpen}
        onClose={() => setIsUnmergeDialogOpen(false)}
        title="Dissolve Fulfillment Group (Unmerge)?"
        description="This action will dismantle the master grouping and restore children to standalone status."
        size="md"
        footer={
          <div className="flex items-center justify-end gap-2 w-full">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setIsUnmergeDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="danger"
              size="sm"
              onClick={() => unmergeMutation.mutate()}
              disabled={unmergeMutation.isPending}
              className="bg-rose-600 hover:bg-rose-500 text-white"
            >
              {unmergeMutation.isPending ? (
                <>
                  <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />
                  <span>Unmerging...</span>
                </>
              ) : (
                <span>Confirm Unmerge</span>
              )}
            </Button>
          </div>
        }
      >
        <div className="text-xs sm:text-sm text-slate-300 space-y-3">
          <p>
            You are about to unmerge <strong>{routingData.name}</strong>.
          </p>
          <div className="p-3 rounded-xl bg-slate-950 border border-slate-800 text-xs space-y-1 text-slate-400">
            <div>
              ✓ <strong>{sortedChildren.length} child products</strong> will be restored to storefront
              visibility (<code className="text-indigo-300">store_visible = true</code>).
            </div>
            <div>
              ✓ This Master Product will be safely archived without deleting past orders.
            </div>
            <div>
              ✓ Historical supplier fulfillment allocations remain fully preserved in database.
            </div>
          </div>
          <p className="text-amber-300 text-xs">
            This action cannot be undone automatically; you would have to re-merge the products if
            desired.
          </p>
        </div>
      </Dialog>
    </div>
  );
}
