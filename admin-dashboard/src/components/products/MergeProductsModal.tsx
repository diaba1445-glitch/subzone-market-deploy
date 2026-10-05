"use client";

import React, { useState, useMemo } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AdminProductListItem,
  Category,
  MergeProductsPayload,
  ProductRoutingDetail,
} from "@/types/models";
import { mergeProducts } from "@/lib/api/products";
import { ApiError } from "@/lib/api/client";
import { formatMoney } from "@/lib/utils";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Badge } from "@/components/ui/Badge";
import { Alert } from "@/components/ui/Alert";
import { ImageUploadInput } from "@/components/ui/ImageUploadInput";
import { normalizeUploadUrl } from "@/lib/marketImages";
import {
  Layers,
  ArrowUp,
  ArrowDown,
  CheckCircle2,
  AlertTriangle,
  AlertCircle,
  Sparkles,
  Loader2,
  Check,
  ChevronRight,
  ChevronLeft,
  X,
  Package,
} from "lucide-react";

interface MergeProductsModalProps {
  isOpen: boolean;
  onClose: () => void;
  selectedProducts: AdminProductListItem[];
  categories: Category[];
  onSuccess?: (master: ProductRoutingDetail) => void;
}

interface LocalChildState {
  product: AdminProductListItem;
  priority: number;
  isEnabled: boolean;
}

export function MergeProductsModal({
  isOpen,
  onClose,
  selectedProducts,
  categories,
  onSuccess,
}: MergeProductsModalProps) {
  const queryClient = useQueryClient();

  // Wizard step: "configure" | "review"
  const [step, setStep] = useState<"configure" | "review">("configure");

  // Master presentation fields
  const [masterName, setMasterName] = useState("");
  const [customerPrice, setCustomerPrice] = useState("");
  const [description, setDescription] = useState("");
  const [categoryId, setCategoryId] = useState<number | undefined>(undefined);
  const [broadcastImageUrl, setBroadcastImageUrl] = useState("");

  // Routing list with local order/enabled state
  const [childrenState, setChildrenState] = useState<LocalChildState[]>([]);

  // Mutation error / feedback
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Initialize form when opened or selectedProducts changes
  React.useEffect(() => {
    if (isOpen && selectedProducts.length > 0) {
      // Suggest clean master title (strip provider prefixes if common)
      const first = selectedProducts[0];
      const baseName = first.name
        .replace(/\s*\([^)]*\)/g, "")
        .replace(/\s*V\d+/gi, "")
        .trim();
      setMasterName(baseName || first.name);
      setCustomerPrice(first.customer_price || "");
      setDescription((first as any).description || "");
      setCategoryId(first.category_id ?? undefined);
      setBroadcastImageUrl(
        first.broadcast_image_url ? normalizeUploadUrl(first.broadcast_image_url) : ""
      );

      // Initialize children in submitted order (1..N)
      setChildrenState(
        selectedProducts.map((p, idx) => ({
          product: p,
          priority: idx + 1,
          isEnabled: true,
        }))
      );
      setStep("configure");
      setErrorMessage(null);
    }
  }, [isOpen, selectedProducts]);

  // Compatibility Analysis (Immediate Frontend Warnings)
  const compatibilityWarnings = useMemo(() => {
    const warnings: string[] = [];
    if (childrenState.length < 2) {
      warnings.push("At least two products must be selected to create a fulfillment group.");
      return warnings;
    }

    // 1. Delivery Type Check
    const deliveryTypes = new Set(
      childrenState.map((c) => (c.product.delivery_type || "cdk").toLowerCase())
    );
    if (deliveryTypes.size > 1) {
      warnings.push(
        "Cannot merge: Selected products use conflicting delivery methods (e.g. CDK vs Team Invite). All products must share the same delivery type."
      );
    }

    // 2. Duration Check
    const durations = new Set(
      childrenState
        .map((c) => (c.product.duration || "").trim().toLowerCase())
        .filter(Boolean)
    );
    if (durations.size > 1) {
      warnings.push(
        "Cannot merge: Selected products have different durations (e.g. 1 Month vs 18 Months)."
      );
    }

    // 3. Already Grouped Check
    const alreadyGrouped = childrenState.filter(
      (c) => c.product.is_master || c.product.master_product_id
    );
    if (alreadyGrouped.length > 0) {
      const names = alreadyGrouped.map((c) => c.product.name).join(", ");
      warnings.push(
        `Cannot merge: The following product(s) are already grouped or are Master products: ${names}`
      );
    }

    return warnings;
  }, [childrenState]);

  // Profitability Analysis against Master Customer Price
  const numericPrice = parseFloat(customerPrice) || 0;
  const childMargins = useMemo(() => {
    return childrenState.map((c) => {
      const cost = parseFloat(c.product.supplier_cost) || 0;
      // Gateway fee estimate (~3%)
      const estimatedFee = numericPrice * 0.03;
      const profit = numericPrice - cost - estimatedFee;
      const isProfitable = profit > 0 && numericPrice > cost;
      return {
        childId: c.product.id,
        name: c.product.name,
        providerName: c.product.provider_name || `Provider #${c.product.provider_id}`,
        cost,
        profit,
        isProfitable,
      };
    });
  }, [childrenState, numericPrice]);

  const allUnprofitable =
    numericPrice > 0 &&
    childMargins.length > 0 &&
    childMargins.every((m) => !m.isProfitable);

  // Aggregate Capacity Calculation
  const aggregateCapacity = useMemo(() => {
    return childrenState
      .filter((c) => c.isEnabled)
      .reduce((sum, c) => sum + (c.product.stock || 0), 0);
  }, [childrenState]);

  // Priority Reordering Handlers
  const movePriority = (index: number, direction: "up" | "down") => {
    const targetIndex = direction === "up" ? index - 1 : index + 1;
    if (targetIndex < 0 || targetIndex >= childrenState.length) return;

    const newChildren = [...childrenState];
    const [moved] = newChildren.splice(index, 1);
    newChildren.splice(targetIndex, 0, moved);

    // Re-normalize priorities contiguous 1..N
    setChildrenState(
      newChildren.map((item, idx) => ({
        ...item,
        priority: idx + 1,
      }))
    );
  };

  const toggleChildEnabled = (index: number) => {
    setChildrenState((prev) =>
      prev.map((item, idx) =>
        idx === index ? { ...item, isEnabled: !item.isEnabled } : item
      )
    );
  };

  // Merge Mutation
  const mergeMutation = useMutation({
    mutationFn: (payload: MergeProductsPayload) => mergeProducts(payload),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      if (onSuccess) {
        onSuccess(data);
      }
      onClose();
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | string | undefined;
      if (typeof detail === "string") {
        setErrorMessage(detail);
      } else if (detail && typeof detail === "object") {
        setErrorMessage(detail.message || detail.error || err.message || "Failed to create merged product.");
      } else {
        setErrorMessage(err.message || "Failed to create merged product.");
      }
    },
  });

  const handleCreateMerge = () => {
    setErrorMessage(null);
    if (!masterName.trim()) {
      setErrorMessage("Please specify a customer-facing Master Product name.");
      return;
    }
    if (numericPrice <= 0) {
      setErrorMessage("Please specify a valid customer retail price greater than 0.");
      return;
    }
    if (compatibilityWarnings.length > 0) {
      setErrorMessage("Please resolve compatibility errors before merging.");
      return;
    }

    const payload: MergeProductsPayload = {
      name: masterName.trim(),
      customer_price: customerPrice,
      description: description.trim() || null,
      category_id: categoryId || null,
      broadcast_image_url: broadcastImageUrl.trim() || null,
      children: childrenState.map((c) => ({
        child_product_id: c.product.id,
        priority: c.priority,
        is_enabled: c.isEnabled,
      })),
    };

    mergeMutation.mutate(payload);
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title="Merge Products into Master Card"
      description="Unify multiple supplier offerings under a single customer-facing card with automatic waterfall routing."
      size="xl"
      footer={
        <div className="flex items-center justify-between w-full">
          <div>
            {step === "review" && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setStep("configure")}
                disabled={mergeMutation.isPending}
                className="border-slate-700 text-slate-300 hover:text-white"
              >
                <ChevronLeft className="w-4 h-4 mr-1" />
                Back to Edit
              </Button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onClose}
              disabled={mergeMutation.isPending}
              className="border-slate-700 text-slate-300"
            >
              Cancel
            </Button>
            {step === "configure" ? (
              <Button
                type="button"
                variant="primary"
                size="sm"
                onClick={() => {
                  if (!masterName.trim()) {
                    setErrorMessage("Master Product title is required.");
                    return;
                  }
                  if (numericPrice <= 0) {
                    setErrorMessage("Valid customer price is required.");
                    return;
                  }
                  if (compatibilityWarnings.length > 0) {
                    setErrorMessage("Resolve compatibility warnings before proceeding.");
                    return;
                  }
                  setErrorMessage(null);
                  setStep("review");
                }}
                disabled={compatibilityWarnings.length > 0 || allUnprofitable}
                className="bg-indigo-600 hover:bg-indigo-500 text-white font-medium"
              >
                <span>Review & Confirm</span>
                <ChevronRight className="w-4 h-4 ml-1" />
              </Button>
            ) : (
              <Button
                type="button"
                variant="primary"
                size="sm"
                onClick={handleCreateMerge}
                disabled={mergeMutation.isPending}
                className="bg-emerald-600 hover:bg-emerald-500 text-white font-medium shadow-lg shadow-emerald-950/40"
              >
                {mergeMutation.isPending ? (
                  <>
                    <Loader2 className="w-4 h-4 mr-1.5 animate-spin" />
                    <span>Creating Group...</span>
                  </>
                ) : (
                  <>
                    <Sparkles className="w-4 h-4 mr-1.5" />
                    <span>Create Merged Product</span>
                  </>
                )}
              </Button>
            )}
          </div>
        </div>
      }
    >
      {/* Error Feedback */}
      {errorMessage && (
        <Alert variant="error" className="mb-4">
          <div className="flex items-start gap-2">
            <AlertCircle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
            <div className="text-xs sm:text-sm text-rose-200">{errorMessage}</div>
          </div>
        </Alert>
      )}

      {/* Compatibility Warning Box */}
      {compatibilityWarnings.length > 0 && (
        <Alert variant="warning" className="mb-4">
          <div className="space-y-1">
            <div className="flex items-center gap-1.5 font-semibold text-amber-300 text-xs">
              <AlertTriangle className="w-4 h-4" />
              <span>Grouping Compatibility Issues Detected:</span>
            </div>
            <ul className="list-disc list-inside text-xs text-amber-200/90 pl-1 space-y-0.5">
              {compatibilityWarnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </div>
        </Alert>
      )}

      {step === "configure" ? (
        <div className="space-y-6">
          {/* SECTION A: Master Product Presentation */}
          <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800 space-y-4">
            <div className="flex items-center justify-between border-b border-slate-800/80 pb-2.5">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <Package className="w-4 h-4 text-indigo-400" />
                <span>Section A — Master Product Presentation (Customer Facing)</span>
              </div>
              <Badge variant="info">Storefront Card</Badge>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Master Product Name <span className="text-rose-400">*</span>
                </label>
                <Input
                  value={masterName}
                  onChange={(e) => setMasterName(e.target.value)}
                  placeholder="e.g. Gemini Pro 18 Months"
                  className="bg-[#0b0e17] border-slate-800 text-sm"
                  required
                />
                <p className="text-[11px] text-slate-500 mt-1">
                  Clean public title shown to store buyers. Do NOT include provider names.
                </p>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Customer Price (EGP) <span className="text-rose-400">*</span>
                </label>
                <Input
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={customerPrice}
                  onChange={(e) => setCustomerPrice(e.target.value)}
                  placeholder="e.g. 120.00"
                  className="bg-[#0b0e17] border-slate-800 text-sm"
                  required
                />
                <p className="text-[11px] text-slate-500 mt-1">
                  Unified retail price charged to buyers regardless of fallback route.
                </p>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Category
                </label>
                <select
                  value={categoryId ?? ""}
                  onChange={(e) =>
                    setCategoryId(e.target.value ? Number(e.target.value) : undefined)
                  }
                  className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500"
                >
                  <option value="">Unassigned</option>
                  {categories.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Cover / Broadcast Image URL
                </label>
                <ImageUploadInput
                  value={broadcastImageUrl}
                  onChange={setBroadcastImageUrl}
                  placeholder="https://... image URL"
                />
              </div>

              <div className="sm:col-span-2">
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Description
                </label>
                <textarea
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  rows={2}
                  placeholder="Customer-facing description of the unified offering..."
                  className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 resize-none"
                />
              </div>
            </div>
          </div>

          {/* SECTION B: Provider Routing & Priority */}
          <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800 space-y-4">
            <div className="flex items-center justify-between border-b border-slate-800/80 pb-2.5">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <Layers className="w-4 h-4 text-emerald-400" />
                <span>Section B — Fulfillment Sources (Waterfall Priority)</span>
              </div>
              <div className="text-xs text-slate-400">
                Priority 1 = <strong className="text-emerald-400">First Choice</strong>
              </div>
            </div>

            <p className="text-xs text-slate-400">
              When a buyer purchases this master product, the routing engine attempts fulfillment from{" "}
              <strong>Priority 1</strong> first. If exhausted or out of stock, it automatically fails over to{" "}
              <strong>Priority 2</strong>, and so forth.
            </p>

            <div className="space-y-3">
              {childrenState.map((item, index) => {
                const isFirst = index === 0;
                const isLast = index === childrenState.length - 1;
                const margin = childMargins.find((m) => m.childId === item.product.id);
                const isOutOfStock = (item.product.stock || 0) <= 0;

                return (
                  <div
                    key={item.product.id}
                    className={`p-3.5 rounded-xl border transition-all ${
                      item.isEnabled
                        ? "bg-[#0c101b] border-slate-800/90 shadow-sm"
                        : "bg-slate-950/40 border-slate-800/40 opacity-60"
                    }`}
                  >
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                      {/* Priority Tag & Title */}
                      <div className="flex items-center gap-3">
                        <div className="flex flex-col items-center">
                          <span
                            className={`w-7 h-7 rounded-lg flex items-center justify-center text-xs font-bold border ${
                              isFirst
                                ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40 shadow-sm shadow-emerald-950/30"
                                : "bg-slate-800 text-slate-300 border-slate-700"
                            }`}
                          >
                            P{item.priority}
                          </span>
                        </div>

                        <div>
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="font-semibold text-slate-200 text-xs sm:text-sm">
                              {item.product.name}
                            </span>
                            <Badge variant="neutral" className="text-[10px]">
                              {item.product.provider_name || `Provider #${item.product.provider_id}`}
                            </Badge>
                            <Badge variant="default" className="text-[10px] uppercase">
                              {item.product.delivery_type || "cdk"}
                            </Badge>
                          </div>
                          <div className="flex items-center gap-3 text-[11px] text-slate-400 mt-1 flex-wrap">
                            <span>
                              Supplier Cost:{" "}
                              <strong className="text-slate-200 font-mono">
                                {formatMoney(item.product.supplier_cost)}
                              </strong>
                            </span>
                            <span>•</span>
                            <span>
                              Stock:{" "}
                              <strong
                                className={`font-mono ${
                                  isOutOfStock ? "text-rose-400" : "text-emerald-400"
                                }`}
                              >
                                {item.product.stock ?? "N/A"} available
                              </strong>
                            </span>
                            {margin && (
                              <>
                                <span>•</span>
                                <span
                                  className={
                                    margin.isProfitable
                                      ? "text-emerald-300 font-medium"
                                      : "text-amber-400 font-medium"
                                  }
                                >
                                  Margin: ~{formatMoney(margin.profit)}{" "}
                                  {margin.isProfitable ? "✓ Profitable" : "⚠ Below Min"}
                                </span>
                              </>
                            )}
                          </div>
                        </div>
                      </div>

                      {/* Controls: Reorder & Enable Toggle */}
                      <div className="flex items-center gap-2 self-end sm:self-center shrink-0">
                        {/* Priority Arrows */}
                        <div className="flex items-center bg-slate-900 border border-slate-800 rounded-lg p-0.5">
                          <button
                            type="button"
                            onClick={() => movePriority(index, "up")}
                            disabled={isFirst}
                            aria-label="Move priority up"
                            className="p-1 rounded text-slate-400 hover:text-white disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
                          >
                            <ArrowUp className="w-3.5 h-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => movePriority(index, "down")}
                            disabled={isLast}
                            aria-label="Move priority down"
                            className="p-1 rounded text-slate-400 hover:text-white disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
                          >
                            <ArrowDown className="w-3.5 h-3.5" />
                          </button>
                        </div>

                        {/* Enable/Disable Toggle */}
                        <button
                          type="button"
                          onClick={() => toggleChildEnabled(index)}
                          className={`px-2.5 py-1 rounded-lg text-xs font-semibold border transition-colors ${
                            item.isEnabled
                              ? "bg-emerald-950/60 text-emerald-300 border-emerald-800/80 hover:bg-emerald-900/60"
                              : "bg-slate-800 text-slate-400 border-slate-700 hover:bg-slate-700"
                          }`}
                        >
                          {item.isEnabled ? "Enabled" : "Disabled"}
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      ) : (
        /* SECTION C: Review Step */
        <div className="space-y-6">
          <div className="p-4 rounded-xl bg-slate-950/80 border border-slate-800 space-y-4">
            <div className="flex items-center gap-2 text-sm font-semibold text-emerald-300 border-b border-slate-800/80 pb-2.5">
              <CheckCircle2 className="w-4 h-4 text-emerald-400" />
              <span>Review Merged Product Configuration</span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="p-3 rounded-lg bg-slate-900/90 border border-slate-800">
                <span className="text-[11px] uppercase tracking-wider text-slate-400 font-medium">
                  What Customer Sees in Store
                </span>
                <div className="mt-1">
                  <div className="font-bold text-white text-base">{masterName}</div>
                  <div className="text-emerald-400 font-bold font-mono text-sm mt-0.5">
                    {formatMoney(customerPrice)}
                  </div>
                  <div className="text-xs text-slate-400 mt-1">
                    {description || "No public description specified"}
                  </div>
                </div>
              </div>

              <div className="p-3 rounded-lg bg-slate-900/90 border border-slate-800">
                <span className="text-[11px] uppercase tracking-wider text-slate-400 font-medium">
                  Aggregate Capacity & Delivery
                </span>
                <div className="mt-1 space-y-1 text-xs text-slate-300">
                  <div>
                    Total Available Stock:{" "}
                    <strong className="text-emerald-300 font-mono text-sm">
                      {aggregateCapacity} units
                    </strong>
                  </div>
                  <div>
                    Delivery Mechanism:{" "}
                    <strong className="text-slate-100 uppercase">
                      {childrenState[0]?.product.delivery_type || "CDK"}
                    </strong>
                  </div>
                  <div>
                    Active Fulfillment Sources:{" "}
                    <strong className="text-indigo-300">
                      {childrenState.filter((c) => c.isEnabled).length} of {childrenState.length}
                    </strong>
                  </div>
                </div>
              </div>
            </div>

            {/* Waterfall Ordering Sequence */}
            <div className="p-3 rounded-lg bg-slate-900/90 border border-slate-800 space-y-2">
              <span className="text-[11px] uppercase tracking-wider text-slate-400 font-medium">
                Waterfall Fulfillment Failover Order
              </span>
              <div className="space-y-1.5">
                {childrenState
                  .filter((c) => c.isEnabled)
                  .map((item, i) => (
                    <div
                      key={item.product.id}
                      className="flex items-center justify-between text-xs p-2 rounded bg-slate-950/60 border border-slate-800"
                    >
                      <div className="flex items-center gap-2">
                        <span className="w-5 h-5 rounded bg-emerald-500/20 text-emerald-300 flex items-center justify-center font-bold text-[10px]">
                          {i + 1}
                        </span>
                        <span className="text-slate-200 font-medium">{item.product.name}</span>
                        <span className="text-slate-500">
                          ({item.product.provider_name || `Provider #${item.product.provider_id}`})
                        </span>
                      </div>
                      <div className="text-slate-400 font-mono">
                        Cost: {formatMoney(item.product.supplier_cost)} | Stock:{" "}
                        {item.product.stock ?? 0}
                      </div>
                    </div>
                  ))}
              </div>
            </div>
          </div>
        </div>
      )}
    </Dialog>
  );
}
