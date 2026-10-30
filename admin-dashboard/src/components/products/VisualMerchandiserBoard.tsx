"use client";

import React, { useState, useEffect, useMemo, useRef } from "react";
import Link from "next/link";
import { AdminProductListItem, Category, Provider } from "@/types/models";
import { getAdminProductCoverUrl } from "@/lib/marketImages";
import { formatMoney } from "@/lib/utils";
import {
  GripVertical,
  Eye,
  EyeOff,
  Star,
  Sparkles,
  Layers,
  Sliders,
  Edit3,
  ArrowUp,
  ArrowDown,
  Check,
  CheckCircle2,
  AlertTriangle,
  Package,
  Layers2,
  Zap,
  Info,
  Loader2,
  ExternalLink,
  ShieldCheck,
  Tag,
  ArrowUpDown,
  Hash,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";

interface VisualMerchandiserBoardProps {
  products: AdminProductListItem[];
  categories: Category[];
  providers?: Provider[];
  selectedProductIds: number[];
  onToggleSelectProduct: (id: number) => void;
  onToggleFeatured: (product: AdminProductListItem) => void;
  onToggleVisibility: (product: AdminProductListItem, newVisible: boolean, newOrder?: number) => Promise<void>;
  onReorder: (items: { id: number; display_order: number }[]) => Promise<void>;
  onOpenApproval: (product: AdminProductListItem) => void;
  onMoveSinglePosition?: (product: AdminProductListItem, delta: number) => void;
  isReordering?: boolean;
}

export function VisualMerchandiserBoard({
  products,
  categories,
  providers = [],
  selectedProductIds,
  onToggleSelectProduct,
  onToggleFeatured,
  onToggleVisibility,
  onReorder,
  onOpenApproval,
  onMoveSinglePosition,
  isReordering = false,
}: VisualMerchandiserBoardProps) {
  // Separate into Visible (Storefront) and Hidden (Off-store) lists
  const [localVisible, setLocalVisible] = useState<AdminProductListItem[]>([]);
  const [localHidden, setLocalHidden] = useState<AdminProductListItem[]>([]);

  // Sync from props whenever products change
  useEffect(() => {
    const visible = products
      .filter((p) => p.store_visible && !p.master_product_id)
      .sort((a, b) => (a.display_order ?? 0) - (b.display_order ?? 0));

    const hidden = products.filter((p) => !p.store_visible || p.master_product_id);
    setLocalVisible(visible);
    setLocalHidden(hidden);
  }, [products]);

  // Drag and Drop State
  const [draggedProduct, setDraggedProduct] = useState<AdminProductListItem | null>(null);
  const [dragSourceColumn, setDragSourceColumn] = useState<"visible" | "hidden" | null>(null);
  const [dragOverColumn, setDragOverColumn] = useState<"visible" | "hidden" | null>(null);
  const [dropTargetId, setDropTargetId] = useState<number | null>(null);
  const [dropPosition, setDropPosition] = useState<"before" | "after">("before");
  const [isProcessingDrop, setIsProcessingDrop] = useState(false);

  // Change Order / Jump Position Modal State
  const [orderingProduct, setOrderingProduct] = useState<{
    product: AdminProductListItem;
    currentRank: number;
  } | null>(null);
  const [targetRankInput, setTargetRankInput] = useState<string>("");
  const [isSubmittingOrder, setIsSubmittingOrder] = useState(false);

  const getProviderName = (providerId?: number) => {
    if (!providerId) return "Unknown";
    const found = providers.find((pr) => pr.id === providerId);
    return found ? found.name : `Provider #${providerId}`;
  };

  const getCategoryName = (categoryId?: number | null) => {
    if (!categoryId) return "DIGITAL";
    const found = categories.find((c) => c.id === categoryId);
    return found ? found.name.toUpperCase() : "DIGITAL";
  };

  // Drag Handlers
  const handleDragStart = (
    e: React.DragEvent,
    product: AdminProductListItem,
    sourceCol: "visible" | "hidden"
  ) => {
    setDraggedProduct(product);
    setDragSourceColumn(sourceCol);
    e.dataTransfer.setData("text/plain", String(product.id));
    e.dataTransfer.effectAllowed = "move";
  };

  const handleDragEnd = () => {
    setDraggedProduct(null);
    setDragSourceColumn(null);
    setDragOverColumn(null);
    setDropTargetId(null);
  };

  const handleCardDragOver = (
    e: React.DragEvent,
    targetProduct: AdminProductListItem,
    targetCol: "visible" | "hidden"
  ) => {
    e.preventDefault();
    e.stopPropagation();
    if (!draggedProduct || draggedProduct.id === targetProduct.id) return;

    setDragOverColumn(targetCol);
    setDropTargetId(targetProduct.id);

    // Calculate whether mouse is in top half (before) or bottom half (after)
    const rect = e.currentTarget.getBoundingClientRect();
    const midPoint = rect.top + rect.height / 2;
    if (e.clientY < midPoint) {
      setDropPosition("before");
    } else {
      setDropPosition("after");
    }
  };

  const handleColumnDragOver = (e: React.DragEvent, targetCol: "visible" | "hidden") => {
    e.preventDefault();
    setDragOverColumn(targetCol);
  };

  // Drop execution
  const handleDrop = async (e: React.DragEvent, targetCol: "visible" | "hidden") => {
    e.preventDefault();
    e.stopPropagation();

    if (!draggedProduct || isProcessingDrop || isReordering) return;
    const item = draggedProduct;
    const sourceCol = dragSourceColumn;

    // Guard: Merged child products cannot be published directly to the storefront
    if (item.master_product_id && targetCol === "visible") {
      alert(
        `"${item.custom_name || item.name}" is a merged fulfillment route. To publish it standalone, unmerge it first in routing settings.`
      );
      setDraggedProduct(null);
      setDragSourceColumn(null);
      setDragOverColumn(null);
      setDropTargetId(null);
      return;
    }

    // Reset drag indicators
    setDraggedProduct(null);
    setDragSourceColumn(null);
    setDragOverColumn(null);
    setDropTargetId(null);

    setIsProcessingDrop(true);

    try {
      if (sourceCol === "visible" && targetCol === "visible") {
        // Reordering inside Visible Storefront
        const oldIndex = localVisible.findIndex((p) => p.id === item.id);
        if (oldIndex === -1) return;

        let newIndex: number;
        if (dropTargetId) {
          const targetIndex = localVisible.findIndex((p) => p.id === dropTargetId);
          if (targetIndex === -1) {
            newIndex = localVisible.length - 1;
          } else {
            newIndex = dropPosition === "before" ? targetIndex : targetIndex + 1;
          }
        } else {
          // Dropped on empty area or end of column
          newIndex = localVisible.length - 1;
        }

        // Create new visible array
        const updated = [...localVisible];
        const [moved] = updated.splice(oldIndex, 1);
        // Correct insertion point if moving downwards
        const insertAt = oldIndex < newIndex ? (dropTargetId ? newIndex - 1 : newIndex) : newIndex;
        updated.splice(Math.max(0, Math.min(insertAt, updated.length)), 0, moved);

        // Extract existing sorted display_orders to preserve catalog slot boundaries if filtered
        const existingSlots = localVisible.map((p) => p.display_order ?? 0).sort((a, b) => a - b);
        const normalizedSlots = existingSlots.every(
          (s, idx) => s > 0 && (idx === 0 || s > existingSlots[idx - 1])
        )
          ? existingSlots
          : updated.map((_, idx) => idx + 1);

        // Optimistic UI update
        setLocalVisible(updated);

        // Compute batch display_orders using normalized slots
        const reorderPayload = updated.map((p, idx) => ({
          id: p.id,
          display_order: normalizedSlots[idx],
        }));
        await onReorder(reorderPayload);
      } else if (sourceCol === "hidden" && targetCol === "visible") {
        // Moving from Hidden -> Visible (Publishing product)
        let insertIndex = localVisible.length;
        if (dropTargetId) {
          const targetIndex = localVisible.findIndex((p) => p.id === dropTargetId);
          if (targetIndex !== -1) {
            insertIndex = dropPosition === "before" ? targetIndex : targetIndex + 1;
          }
        }

        const publishedItem: AdminProductListItem = {
          ...item,
          store_visible: true,
          display_order: insertIndex + 1,
        };

        const updatedVisible = [...localVisible];
        updatedVisible.splice(insertIndex, 0, publishedItem);
        const updatedHidden = localHidden.filter((p) => p.id !== item.id);

        setLocalVisible(updatedVisible);
        setLocalHidden(updatedHidden);

        // First toggle visibility to true
        await onToggleVisibility(item, true, insertIndex + 1);

        // Then reorder all visible products to guarantee contiguous rank
        const reorderPayload = updatedVisible.map((p, idx) => ({
          id: p.id,
          display_order: idx + 1,
        }));
        await onReorder(reorderPayload);
      } else if (sourceCol === "visible" && targetCol === "hidden") {
        // Moving from Visible -> Hidden (Hiding product)
        const updatedVisible = localVisible.filter((p) => p.id !== item.id);
        const hiddenItem: AdminProductListItem = {
          ...item,
          store_visible: false,
        };
        const updatedHidden = [hiddenItem, ...localHidden];

        setLocalVisible(updatedVisible);
        setLocalHidden(updatedHidden);

        // Toggle visibility to false
        await onToggleVisibility(item, false);

        // Reorder remaining visible items to preserve contiguous sequence without gaps
        const reorderPayload = updatedVisible.map((p, idx) => ({
          id: p.id,
          display_order: idx + 1,
        }));
        if (reorderPayload.length > 0) {
          await onReorder(reorderPayload);
        }
      } else if (sourceCol === "hidden" && targetCol === "hidden") {
        // Reordering inside Hidden column
        if (dropTargetId && dropTargetId !== item.id) {
          const oldIndex = localHidden.findIndex((p) => p.id === item.id);
          const targetIndex = localHidden.findIndex((p) => p.id === dropTargetId);
          if (oldIndex !== -1 && targetIndex !== -1) {
            const updated = [...localHidden];
            const [moved] = updated.splice(oldIndex, 1);
            const insertAt = dropPosition === "before" ? targetIndex : targetIndex + 1;
            const finalIndex = oldIndex < targetIndex ? insertAt - 1 : insertAt;
            updated.splice(Math.max(0, Math.min(finalIndex, updated.length)), 0, moved);
            setLocalHidden(updated);
          }
        }
      }
    } catch (err) {
      console.error("Failed to complete drag and drop update:", err);
      // Revert to props snapshot on failure
      setLocalVisible(products.filter((p) => p.store_visible && !p.master_product_id));
      setLocalHidden(products.filter((p) => !p.store_visible || p.master_product_id));
    } finally {
      setIsProcessingDrop(false);
    }
  };

  // 1-Click quick move between columns
  const handleQuickMove = async (product: AdminProductListItem, targetCol: "visible" | "hidden") => {
    if (isProcessingDrop || isReordering) return;

    if (product.master_product_id && targetCol === "visible") {
      alert(
        `"${product.custom_name || product.name}" is a merged fulfillment route. To publish it standalone, unmerge it first in routing settings.`
      );
      return;
    }

    setIsProcessingDrop(true);
    try {
      if (targetCol === "visible") {
        const insertIndex = localVisible.length;
        const publishedItem = { ...product, store_visible: true, display_order: insertIndex + 1 };
        const updatedVisible = [...localVisible, publishedItem];
        const updatedHidden = localHidden.filter((p) => p.id !== product.id);
        setLocalVisible(updatedVisible);
        setLocalHidden(updatedHidden);

        await onToggleVisibility(product, true, insertIndex + 1);
        const reorderPayload = updatedVisible.map((p, idx) => ({
          id: p.id,
          display_order: idx + 1,
        }));
        await onReorder(reorderPayload);
      } else {
        const updatedVisible = localVisible.filter((p) => p.id !== product.id);
        const hiddenItem = { ...product, store_visible: false };
        const updatedHidden = [hiddenItem, ...localHidden];
        setLocalVisible(updatedVisible);
        setLocalHidden(updatedHidden);

        await onToggleVisibility(product, false);
        const reorderPayload = updatedVisible.map((p, idx) => ({
          id: p.id,
          display_order: idx + 1,
        }));
        if (reorderPayload.length > 0) {
          await onReorder(reorderPayload);
        }
      }
    } catch (err) {
      console.error("Quick move failed:", err);
      // Revert to props snapshot on failure
      setLocalVisible(products.filter((p) => p.store_visible && !p.master_product_id));
      setLocalHidden(products.filter((p) => !p.store_visible || p.master_product_id));
    } finally {
      setIsProcessingDrop(false);
    }
  };

  // Move product to specific rank X
  const handleMoveToRank = async (product: AdminProductListItem, targetRank: number) => {
    const currentIndex = localVisible.findIndex((p) => p.id === product.id);
    if (currentIndex === -1) return;
    const targetIndex = Math.max(0, Math.min(targetRank - 1, localVisible.length - 1));
    if (currentIndex === targetIndex) {
      setOrderingProduct(null);
      return;
    }

    setIsSubmittingOrder(true);
    try {
      const updated = [...localVisible];
      const [moved] = updated.splice(currentIndex, 1);
      updated.splice(targetIndex, 0, moved);

      setLocalVisible(updated);

      const reorderPayload = updated.map((p, idx) => ({
        id: p.id,
        display_order: idx + 1,
      }));
      await onReorder(reorderPayload);
      setOrderingProduct(null);
    } catch (err) {
      console.error("Failed to reorder product to target rank:", err);
      // Revert to snapshot on failure
      setLocalVisible(products.filter((p) => p.store_visible && !p.master_product_id));
    } finally {
      setIsSubmittingOrder(false);
    }
  };

  const handleConfirmOrderChange = (e: React.FormEvent) => {
    e.preventDefault();
    if (!orderingProduct) return;
    const target = parseInt(targetRankInput, 10);
    if (isNaN(target) || target < 1 || target > localVisible.length) {
      alert(`Please enter a valid position between 1 and ${localVisible.length}.`);
      return;
    }
    handleMoveToRank(orderingProduct.product, target);
  };

  return (
    <div className="space-y-4">
      {/* Visual Merchandiser Helper Banner */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 p-3.5 rounded-xl bg-gradient-to-r from-indigo-950/40 via-purple-950/20 to-slate-900/60 border border-indigo-500/20 text-xs">
        <div className="flex items-center gap-2.5 text-slate-300">
          <div className="w-7 h-7 rounded-lg bg-indigo-500/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400 shrink-0">
            <Sparkles className="w-4 h-4" />
          </div>
          <div>
            <span className="font-semibold text-white">Interactive Visual Merchandiser</span>
            <p className="text-[11px] text-slate-400">
              Drag cards to arrange your live Telegram Mini App product order. Drag between lists to publish or hide products instantly.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {(isProcessingDrop || isReordering) && (
            <div className="flex items-center gap-1.5 px-3 py-1 rounded-full bg-indigo-500/15 border border-indigo-500/30 text-indigo-300 text-[11px] font-medium animate-pulse">
              <Loader2 className="w-3 h-3 animate-spin" />
              <span>Saving catalog order...</span>
            </div>
          )}
          <div className="flex items-center gap-2 text-[11px] text-slate-400 font-mono">
            <span className="px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 font-bold">
              {localVisible.length} Live
            </span>
            <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
              {localHidden.length} Hidden
            </span>
          </div>
        </div>
      </div>

      {/* DUAL-COLUMN KANBAN BOARD */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        {/* ========================================================================= */}
        {/* COLUMN 1: VISIBLE ON STORE (7 or 8 Cols)                                   */}
        {/* ========================================================================= */}
        <div
          onDragOver={(e) => handleColumnDragOver(e, "visible")}
          onDrop={(e) => handleDrop(e, "visible")}
          className={`lg:col-span-7 xl:col-span-8 flex flex-col rounded-2xl border transition-all duration-200 bg-[#0b0f19]/90 backdrop-blur-sm min-h-[580px] p-4 ${
            dragOverColumn === "visible"
              ? "border-indigo-500 ring-2 ring-indigo-500/20 bg-indigo-950/15"
              : "border-slate-800/90 shadow-xl"
          }`}
        >
          {/* Column Header */}
          <div className="flex items-center justify-between pb-3.5 mb-3 border-b border-slate-800/80">
            <div className="flex items-center gap-2.5">
              <div className="w-3 h-3 rounded-full bg-emerald-500 shadow-sm shadow-emerald-500/50 animate-pulse" />
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-extrabold uppercase tracking-wider text-white">
                    Storefront Visible
                  </h2>
                  <span className="px-2 py-0.2 rounded-full text-[11px] font-mono font-bold bg-indigo-600/30 text-indigo-300 border border-indigo-500/30">
                    {localVisible.length}
                  </span>
                </div>
                <p className="text-[11px] text-slate-400 mt-0.5">
                  Live sequence in customer Mini App from #1 to #{localVisible.length}.
                </p>
              </div>
            </div>

            <div className="text-right">
              <span className="text-[10px] font-mono uppercase tracking-widest text-emerald-400 bg-emerald-500/10 px-2.5 py-1 rounded-full border border-emerald-500/20">
                ● Live on Market
              </span>
            </div>
          </div>

          {/* Cards Grid / List */}
          {localVisible.length === 0 ? (
            <div className="flex-1 flex flex-col items-center justify-center p-8 text-center border-2 border-dashed border-slate-800 rounded-xl my-4 text-slate-500 space-y-2">
              <Package className="w-8 h-8 text-slate-600" />
              <p className="text-xs font-semibold text-slate-300">No products are currently visible on store.</p>
              <p className="text-[11px] text-slate-500 max-w-xs">
                Drag products from the Hidden list on the right and drop them here to publish them.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
              {localVisible.map((product, index) => {
                const coverImg = getAdminProductCoverUrl(product);
                const rank = index + 1;
                const isSelected = selectedProductIds.includes(product.id);
                const isBeingDragged = draggedProduct?.id === product.id;
                const isTarget = dropTargetId === product.id && dragOverColumn === "visible";
                const isMaster = product.is_master;
                const hasPendingApprovals = (product.pending_approvals_count ?? 0) > 0;
                const providerName = getProviderName(product.provider_id);
                const categoryName = getCategoryName(product.category_id);

                return (
                  <React.Fragment key={product.id}>
                    {/* Drop slot indicator before */}
                    {isTarget && dropPosition === "before" && (
                      <div className="col-span-full h-1.5 bg-indigo-500 rounded-full shadow-lg shadow-indigo-500/50 animate-pulse my-0.5" />
                    )}

                    <div
                      draggable
                      onDragStart={(e) => handleDragStart(e, product, "visible")}
                      onDragEnd={handleDragEnd}
                      onDragOver={(e) => handleCardDragOver(e, product, "visible")}
                      className={`group relative rounded-2xl bg-[#0e1320] border transition-all duration-200 flex flex-col justify-between overflow-hidden shadow-md select-none ${
                        isBeingDragged
                          ? "opacity-40 scale-[0.98] border-indigo-500"
                          : isSelected
                          ? "border-indigo-500 ring-2 ring-indigo-500/30"
                          : "border-slate-800/90 hover:border-indigo-500/50 hover:shadow-xl hover:shadow-indigo-500/10"
                      }`}
                    >
                      {/* Top Image Banner (Accurately mirrors Market View card) */}
                      <div className="relative w-full h-32 sm:h-36 overflow-hidden bg-slate-950/80 rounded-t-2xl">
                        <img
                          src={coverImg}
                          alt={product.custom_name || product.name}
                          className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-300"
                          loading="lazy"
                          onError={(e) => {
                            (e.target as HTMLElement).style.display = "none";
                          }}
                        />
                        {/* Dark Vignette Overlay */}
                        <div className="absolute inset-0 bg-gradient-to-t from-[#0e1320] via-transparent to-black/40" />

                        {/* Top-Left: Store Position Rank + Multi-Select Checkbox */}
                        <div className="absolute top-2.5 left-2.5 z-10 flex items-center gap-1.5">
                          {/* Selection Checkbox */}
                          <input
                            type="checkbox"
                            checked={isSelected}
                            onChange={(e) => {
                              e.stopPropagation();
                              onToggleSelectProduct(product.id);
                            }}
                            className="rounded border-slate-700 bg-black/60 text-indigo-500 focus:ring-indigo-500 cursor-pointer w-4 h-4 shadow"
                            title="Select for batch merge"
                          />

                          {/* Position Badge with Change Order Click */}
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setOrderingProduct({ product, currentRank: rank });
                              setTargetRankInput(String(rank));
                            }}
                            className="group/badge inline-flex items-center justify-center gap-1 font-black text-[11px] font-mono px-2 py-0.5 rounded-md bg-indigo-600/90 hover:bg-indigo-500 text-white shadow-md shadow-indigo-950/50 border border-indigo-400/30 backdrop-blur-md transition-all hover:scale-105 cursor-pointer"
                            title={`Current position #${rank}. Click to change order to X`}
                          >
                            <span>#{rank}</span>
                            <ArrowUpDown className="w-2.5 h-2.5 opacity-60 group-hover/badge:opacity-100 transition-opacity" />
                          </button>
                        </div>

                        {/* Top-Right: Badges (Today's Pick / Delivery / Master) */}
                        <div className="absolute top-2.5 right-2.5 z-10 flex items-center gap-1">
                          {product.is_featured && (
                            <span className="bg-gradient-to-r from-amber-500 to-orange-500 text-slate-950 font-black text-[9px] px-2 py-0.5 rounded shadow-sm flex items-center gap-0.5">
                              <Sparkles className="w-2.5 h-2.5" />
                              TODAY&apos;S PICK
                            </span>
                          )}

                          {isMaster ? (
                            <span className="bg-cyan-600/90 backdrop-blur-sm text-white font-bold text-[9px] px-2 py-0.5 rounded shadow-sm flex items-center gap-0.5">
                              <Layers className="w-2.5 h-2.5" />
                              MERGED ({product.routing_sources_count ?? 1})
                            </span>
                          ) : (
                            <span className="bg-slate-900/80 backdrop-blur-sm text-slate-300 font-bold text-[9px] px-1.5 py-0.5 rounded border border-white/10">
                              {product.delivery_type === "TEAM_INVITE" ? "Invite" : "Instant"}
                            </span>
                          )}
                        </div>

                        {/* Pending Approvals Warning Pill (Bottom Right of Image) */}
                        {hasPendingApprovals && (
                          <div className="absolute bottom-2 right-2 z-10">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onOpenApproval(product);
                              }}
                              className="inline-flex items-center gap-1 bg-amber-500/90 text-slate-950 font-bold text-[9px] px-2 py-0.5 rounded-full shadow-md hover:bg-amber-400 transition-colors"
                            >
                              <Zap className="w-2.5 h-2.5 fill-current" />
                              <span>{product.pending_approvals_count} Pending</span>
                            </button>
                          </div>
                        )}

                        {/* Drag Handle Overlay in Center Header */}
                        <div
                          className="absolute top-2 left-1/2 -translate-x-1/2 z-10 cursor-grab active:cursor-grabbing p-1 rounded-md bg-black/40 hover:bg-black/70 text-slate-300 hover:text-white backdrop-blur-sm border border-white/10 transition-colors"
                          title="Drag to reorder store position"
                        >
                          <GripVertical className="w-3.5 h-3.5" />
                        </div>
                      </div>

                      {/* Card Body */}
                      <div className="p-3.5 flex-1 flex flex-col justify-between space-y-2.5">
                        <div className="space-y-1">
                          {/* Category Tag + Duration Pill */}
                          <div className="flex items-center justify-between text-[9px] font-mono tracking-wider text-slate-400 uppercase truncate">
                            <span>{categoryName}</span>
                            {product.duration && (
                              <span className="text-slate-400 font-semibold">{product.duration}</span>
                            )}
                          </div>

                          {/* Product Title */}
                          <Link
                            href={`/products/${product.id}`}
                            className="block font-bold text-xs sm:text-sm text-white hover:text-indigo-300 transition-colors line-clamp-2 leading-snug min-h-[2.25rem]"
                            title={product.custom_name || product.name}
                          >
                            {product.custom_name || product.name}
                          </Link>

                          {/* Sourcing Info / Provider Tag */}
                          <div className="flex items-center gap-1.5 pt-0.5">
                            <span className="text-[10px] text-slate-400 font-medium truncate">
                              {isMaster ? "Multi-Provider Dynamic" : providerName}
                            </span>
                            {product.supplier_cost && parseFloat(product.supplier_cost) > 0 && (
                              <span className="text-[9px] font-mono text-slate-500">
                                • Cost: {formatMoney(product.supplier_cost)}
                              </span>
                            )}
                          </div>
                        </div>

                        {/* Price & Stock Row */}
                        <div className="pt-2 border-t border-slate-800/80 flex items-center justify-between gap-1.5">
                          <div className="shrink-0 flex items-baseline gap-1.5 flex-wrap">
                            <span className="font-black text-indigo-400 text-sm sm:text-base font-mono">
                              {formatMoney(product.customer_price)}{" "}
                              <span className="text-[10px] font-normal text-slate-400">EGP</span>
                            </span>
                            {product.original_price && parseFloat(product.original_price) > 0 && (
                              <span className="text-[11px] text-slate-500 line-through font-mono">
                                {formatMoney(product.original_price)}
                              </span>
                            )}
                          </div>

                          {/* Live Stock Badge */}
                          <div className="shrink-0 flex flex-col items-end gap-1">
                            {(() => {
                              const liveStock = product.stock_override ?? product.purchasable_quantity ?? product.stock ?? 0;
                              if (!product.availability || liveStock <= 0) {
                                return (
                                  <span className="inline-flex items-center gap-1 text-[10px] text-rose-400 bg-rose-500/10 px-2 py-0.5 rounded-md border border-rose-500/20 font-medium">
                                    <span className="w-1.5 h-1.5 rounded-full bg-rose-400" />
                                    <span>Out of Stock</span>
                                  </span>
                                );
                              }
                              if (liveStock <= 10) {
                                return (
                                  <span className="inline-flex items-center gap-1 text-[10px] text-amber-300 bg-amber-500/10 px-2 py-0.5 rounded-md border border-amber-500/25 font-semibold">
                                    <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
                                    <span>{liveStock} left</span>
                                  </span>
                                );
                              }
                              return (
                                <span className="inline-flex items-center gap-1 text-[10px] text-emerald-400 bg-emerald-500/10 px-2 py-0.5 rounded-md border border-emerald-500/20 font-medium">
                                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                                  <span>In Stock ({liveStock})</span>
                                </span>
                              );
                            })()}
                            {product.provider_stock !== null && product.provider_stock !== undefined && (
                              <span
                                className="text-[9px] font-mono text-cyan-300"
                                title="Finite stock count reported by the provider catalog, independent of wallet balance"
                              >
                                {product.is_master ? "Provider total" : "Provider bot"}: {product.provider_stock}
                              </span>
                            )}
                          </div>
                        </div>

                        {/* Quick Admin Action Toolbar */}
                        <div className="pt-2 border-t border-slate-800/70 flex items-center justify-between gap-1 text-slate-400">
                          <div className="flex items-center gap-1">
                            {/* Edit Link */}
                            <Link href={`/products/${product.id}`}>
                              <button
                                type="button"
                                className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 hover:text-white transition-colors"
                                title="Edit product"
                              >
                                <Edit3 className="w-3.5 h-3.5" />
                              </button>
                            </Link>

                            {/* Today's Pick Star Toggle */}
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onToggleFeatured(product);
                              }}
                              className={`p-1.5 rounded-lg transition-colors ${
                                product.is_featured
                                  ? "text-amber-400 bg-amber-500/15 hover:bg-amber-500/25"
                                  : "hover:bg-slate-800 hover:text-amber-400"
                              }`}
                              title={product.is_featured ? "Remove from Today's Pick" : "Add to Today's Pick"}
                            >
                              <Star className={`w-3.5 h-3.5 ${product.is_featured ? "fill-current" : ""}`} />
                            </button>

                            {/* Waterfall Routing Button (if master) */}
                            {isMaster && (
                              <Link href={`/products/${product.id}`}>
                                <button
                                  type="button"
                                  className="p-1.5 rounded-lg hover:bg-cyan-950/40 text-cyan-400 transition-colors"
                                  title="Waterfall routing sources"
                                >
                                  <Layers className="w-3.5 h-3.5" />
                                </button>
                              </Link>
                            )}
                          </div>

                          {/* Quick Step Buttons & 1-Click Hide */}
                          <div className="flex items-center gap-1">
                            {onMoveSinglePosition && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => onMoveSinglePosition(product, -1)}
                                  disabled={rank === 1}
                                  className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white disabled:opacity-30 disabled:cursor-not-allowed"
                                  title="Move up one position"
                                >
                                  <ArrowUp className="w-3 h-3" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => onMoveSinglePosition(product, 1)}
                                  disabled={rank === localVisible.length}
                                  className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white disabled:opacity-30 disabled:cursor-not-allowed"
                                  title="Move down one position"
                                >
                                  <ArrowDown className="w-3 h-3" />
                                </button>
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    setOrderingProduct({ product, currentRank: rank });
                                    setTargetRankInput(String(rank));
                                  }}
                                  className="px-1.5 py-0.5 rounded hover:bg-slate-800 text-slate-400 hover:text-indigo-300 text-[10px] font-mono font-bold flex items-center gap-0.5 border border-slate-800 hover:border-slate-700 transition-colors"
                                  title="Change order to X"
                                >
                                  <span>#X</span>
                                </button>
                              </>
                            )}

                            {/* 1-Click Hide Action Button */}
                            <button
                              type="button"
                              onClick={() => handleQuickMove(product, "hidden")}
                              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg text-[10px] font-semibold bg-rose-500/10 hover:bg-rose-500/20 text-rose-300 border border-rose-500/20 transition-colors"
                              title="Hide from store"
                            >
                              <EyeOff className="w-3 h-3" />
                              <span>Hide</span>
                            </button>
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* Drop slot indicator after */}
                    {isTarget && dropPosition === "after" && (
                      <div className="col-span-full h-1.5 bg-indigo-500 rounded-full shadow-lg shadow-indigo-500/50 animate-pulse my-0.5" />
                    )}
                  </React.Fragment>
                );
              })}
            </div>
          )}
        </div>

        {/* ========================================================================= */}
        {/* COLUMN 2: HIDDEN / OFF-STORE (5 or 4 Cols)                                 */}
        {/* ========================================================================= */}
        <div
          onDragOver={(e) => handleColumnDragOver(e, "hidden")}
          onDrop={(e) => handleDrop(e, "hidden")}
          className={`lg:col-span-5 xl:col-span-4 flex flex-col rounded-2xl border transition-all duration-200 bg-[#090d16]/90 backdrop-blur-sm min-h-[580px] p-4 ${
            dragOverColumn === "hidden"
              ? "border-rose-500/80 ring-2 ring-rose-500/20 bg-rose-950/10"
              : "border-slate-800/80 shadow-xl"
          }`}
        >
          {/* Column Header */}
          <div className="flex items-center justify-between pb-3.5 mb-3 border-b border-slate-800/80">
            <div className="flex items-center gap-2.5">
              <div className="w-3 h-3 rounded-full bg-slate-500" />
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-extrabold uppercase tracking-wider text-slate-300">
                    Hidden / Off-Store
                  </h2>
                  <span className="px-2 py-0.2 rounded-full text-[11px] font-mono font-bold bg-slate-800 text-slate-400 border border-slate-700">
                    {localHidden.length}
                  </span>
                </div>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  Unpublished products. Drop here to hide from storefront.
                </p>
              </div>
            </div>

            <span className="text-[10px] font-mono uppercase tracking-widest text-slate-400 bg-slate-800 px-2 py-0.5 rounded-full border border-slate-700">
              Off Store
            </span>
          </div>

          {/* Hidden Cards List */}
          {localHidden.length === 0 ? (
            <div className="flex-1 flex flex-col items-center justify-center p-8 text-center border-2 border-dashed border-slate-800/70 rounded-xl my-4 text-slate-600 space-y-2">
              <EyeOff className="w-7 h-7 text-slate-600" />
              <p className="text-xs font-semibold text-slate-400">All products are currently visible!</p>
              <p className="text-[11px] text-slate-600 max-w-xs">
                To hide any product from customer eyes, drag its card and drop it here.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {localHidden.map((product) => {
                const coverImg = getAdminProductCoverUrl(product);
                const isSelected = selectedProductIds.includes(product.id);
                const isBeingDragged = draggedProduct?.id === product.id;
                const isTarget = dropTargetId === product.id && dragOverColumn === "hidden";
                const isMaster = product.is_master;
                const providerName = getProviderName(product.provider_id);

                return (
                  <React.Fragment key={product.id}>
                    {isTarget && dropPosition === "before" && (
                      <div className="h-1.5 bg-rose-500 rounded-full shadow-lg shadow-rose-500/50 animate-pulse my-0.5" />
                    )}

                    <div
                      draggable={!product.master_product_id}
                      onDragStart={(e) => handleDragStart(e, product, "hidden")}
                      onDragEnd={handleDragEnd}
                      onDragOver={(e) => handleCardDragOver(e, product, "hidden")}
                      className={`group relative rounded-xl bg-[#0c101c] border transition-all duration-200 flex flex-col p-3 overflow-hidden select-none ${
                        isBeingDragged
                          ? "opacity-40 scale-[0.98] border-rose-500"
                          : isSelected
                          ? "border-indigo-500 ring-2 ring-indigo-500/30"
                          : "border-slate-800/80 hover:border-slate-700 hover:bg-[#0f1424]"
                      }`}
                    >
                      <div className="flex items-start gap-3">
                        {/* Drag Handle & Checkbox */}
                        <div className="flex flex-col items-center gap-2 pt-1 shrink-0">
                          <div
                            className={
                              product.master_product_id
                                ? "text-slate-600 cursor-not-allowed"
                                : "cursor-grab active:cursor-grabbing text-slate-500 hover:text-slate-300"
                            }
                            title={
                              product.master_product_id
                                ? "Merged child routes cannot be dragged to storefront directly"
                                : "Drag to Visible list to publish"
                            }
                          >
                            <GripVertical className="w-4 h-4" />
                          </div>
                          <input
                            type="checkbox"
                            checked={isSelected}
                            onChange={(e) => {
                              e.stopPropagation();
                              onToggleSelectProduct(product.id);
                            }}
                            className="rounded border-slate-700 bg-slate-900 text-indigo-500 focus:ring-indigo-500 cursor-pointer w-3.5 h-3.5"
                          />
                        </div>

                        {/* Thumbnail Image */}
                        <div className="relative w-16 h-16 rounded-lg overflow-hidden bg-slate-950 shrink-0 border border-slate-800">
                          <img
                            src={coverImg}
                            alt={product.custom_name || product.name}
                            className="w-full h-full object-cover opacity-75 group-hover:opacity-100 transition-opacity"
                            loading="lazy"
                            onError={(e) => {
                              (e.target as HTMLElement).style.display = "none";
                            }}
                          />
                          <div className="absolute inset-0 bg-black/25" />
                        </div>

                        {/* Details */}
                        <div className="flex-1 min-w-0 space-y-1">
                          <div className="flex items-center justify-between gap-1">
                            <span className="text-[9px] font-mono uppercase text-slate-500 tracking-wider">
                              {getCategoryName(product.category_id)}
                            </span>
                            {product.master_product_id ? (
                              <span className="text-[9px] font-bold text-slate-400 bg-slate-800 px-1.5 py-0.2 rounded">
                                Merged Child
                              </span>
                            ) : (
                              <span className="text-[9px] font-bold text-slate-400 bg-slate-800/80 px-1.5 py-0.2 rounded">
                                Off Store
                              </span>
                            )}
                          </div>

                          <Link
                            href={`/products/${product.id}`}
                            className="block font-semibold text-xs text-slate-200 hover:text-indigo-300 transition-colors truncate"
                            title={product.custom_name || product.name}
                          >
                            {product.custom_name || product.name}
                          </Link>

                          <div className="flex items-center justify-between text-[11px] pt-0.5">
                            <span className="font-mono font-bold text-slate-300">
                              {formatMoney(product.customer_price)} EGP
                            </span>
                            <span className="text-[10px] text-slate-500 truncate max-w-[90px]">
                              {providerName}
                            </span>
                          </div>

                          {/* Live Available Stock Badge */}
                          <div className="flex flex-wrap items-center justify-between gap-1 pt-1">
                            {(() => {
                              const liveStock = product.stock_override ?? product.purchasable_quantity ?? product.stock ?? 0;
                              if (!product.availability || liveStock <= 0) {
                                return (
                                  <span className="inline-flex items-center gap-1 text-[9px] text-rose-400 bg-rose-500/10 px-1.5 py-0.5 rounded border border-rose-500/20 font-medium">
                                    <span className="w-1 h-1 rounded-full bg-rose-400" />
                                    <span>Out of Stock (0)</span>
                                  </span>
                                );
                              }
                              if (liveStock <= 10) {
                                return (
                                  <span className="inline-flex items-center gap-1 text-[9px] text-amber-300 bg-amber-500/10 px-1.5 py-0.5 rounded border border-amber-500/25 font-semibold">
                                    <span className="w-1 h-1 rounded-full bg-amber-400 animate-pulse" />
                                    <span>{liveStock} in stock</span>
                                  </span>
                                );
                              }
                              return (
                                <span className="inline-flex items-center gap-1 text-[9px] text-emerald-400 bg-emerald-500/10 px-1.5 py-0.5 rounded border border-emerald-500/20 font-medium">
                                  <span className="w-1 h-1 rounded-full bg-emerald-400" />
                                  <span>{liveStock} in stock</span>
                                </span>
                              );
                            })()}

                            {product.balance_capacity !== null && product.balance_capacity !== undefined && (
                              <span className="text-[9px] font-mono text-slate-500" title="Purchasable via source wallet balance">
                                {product.purchasable_quantity ?? product.balance_capacity} via balance
                              </span>
                            )}
                            {product.provider_stock !== null && product.provider_stock !== undefined && (
                              <span
                                className="text-[9px] font-mono text-cyan-300"
                                title="Finite stock count reported by the provider catalog"
                              >
                                Provider: {product.provider_stock}
                              </span>
                            )}
                          </div>
                        </div>
                      </div>

                      {/* Card Footer / Quick Publish Button */}
                      <div className="mt-2.5 pt-2 border-t border-slate-800/60 flex items-center justify-between">
                        <Link
                          href={`/products/${product.id}`}
                          className="text-[10px] text-slate-400 hover:text-slate-200 flex items-center gap-1 font-medium"
                        >
                          <Edit3 className="w-3 h-3" />
                          <span>Edit</span>
                        </Link>

                        {/* 1-Click Publish Button or Master Link */}
                        {product.master_product_id ? (
                          <Link
                            href={`/products/${product.master_product_id}`}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded text-[10px] font-semibold text-cyan-400 bg-cyan-950/30 border border-cyan-800/40 hover:bg-cyan-900/40 transition-colors"
                            title={`Fulfillment route for master product #${product.master_product_id}`}
                          >
                            <Layers className="w-3 h-3" />
                            <span>Merged in Master</span>
                          </Link>
                        ) : (
                          <button
                            type="button"
                            onClick={() => handleQuickMove(product, "visible")}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[10px] font-bold bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/30 shadow-sm transition-colors"
                            title="Publish to storefront"
                          >
                            <Eye className="w-3 h-3" />
                            <span>Publish to Store</span>
                          </button>
                        )}
                      </div>
                    </div>

                    {isTarget && dropPosition === "after" && (
                      <div className="h-1.5 bg-rose-500 rounded-full shadow-lg shadow-rose-500/50 animate-pulse my-0.5" />
                    )}
                  </React.Fragment>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* Change Order to X Dialog */}
      <Dialog
        isOpen={!!orderingProduct}
        onClose={() => {
          if (!isSubmittingOrder) setOrderingProduct(null);
        }}
        title="Change Order Position"
        description={
          orderingProduct
            ? `Choose the storefront position for "${orderingProduct.product.custom_name || orderingProduct.product.name}".`
            : undefined
        }
        footer={
          <div className="flex items-center justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setOrderingProduct(null)}
              disabled={isSubmittingOrder}
            >
              Cancel
            </Button>
            <Button
              type="button"
              onClick={handleConfirmOrderChange}
              loading={isSubmittingOrder}
              className="bg-indigo-600 hover:bg-indigo-500 text-white shadow-md shadow-indigo-950/50 border border-indigo-400/30"
            >
              Move to #{targetRankInput || "X"}
            </Button>
          </div>
        }
      >
        <form onSubmit={handleConfirmOrderChange} className="space-y-4">
          <div className="p-3.5 rounded-xl bg-slate-950/80 border border-slate-800 text-xs text-slate-300 flex items-center justify-between">
            <div>
              <span className="text-slate-400">Current Position:</span>{" "}
              <span className="font-bold font-mono text-indigo-400 text-sm">
                #{orderingProduct?.currentRank}
              </span>
            </div>
            <div className="text-[11px] text-slate-400">
              Total Visible: <strong className="text-slate-200">{localVisible.length}</strong> products
            </div>
          </div>

          <div className="space-y-2">
            <label className="block text-xs font-semibold text-slate-300">
              New Position (between 1 and {localVisible.length}):
            </label>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  const val = Math.max(1, (parseInt(targetRankInput, 10) || 1) - 1);
                  setTargetRankInput(String(val));
                }}
                className="w-10 h-10 rounded-lg bg-slate-900 border border-slate-700 hover:bg-slate-800 text-slate-200 font-bold text-lg flex items-center justify-center transition-colors"
                title="Decrease position"
              >
                -
              </button>
              <input
                type="number"
                min={1}
                max={localVisible.length}
                value={targetRankInput}
                onChange={(e) => setTargetRankInput(e.target.value)}
                autoFocus
                className="flex-1 h-10 rounded-lg bg-slate-950 border border-slate-700 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 text-center font-mono font-bold text-lg text-white"
                placeholder={`1 - ${localVisible.length}`}
              />
              <button
                type="button"
                onClick={() => {
                  const val = Math.min(localVisible.length, (parseInt(targetRankInput, 10) || 1) + 1);
                  setTargetRankInput(String(val));
                }}
                className="w-10 h-10 rounded-lg bg-slate-900 border border-slate-700 hover:bg-slate-800 text-slate-200 font-bold text-lg flex items-center justify-center transition-colors"
                title="Increase position"
              >
                +
              </button>
            </div>
          </div>

          {/* Quick Presets */}
          <div className="space-y-1.5 pt-1">
            <span className="text-[11px] text-slate-400 block font-medium">Quick Presets:</span>
            <div className="flex items-center gap-2 flex-wrap">
              <button
                type="button"
                onClick={() => setTargetRankInput("1")}
                className="px-2.5 py-1 rounded-md text-[11px] font-mono font-semibold bg-slate-900 hover:bg-indigo-950/60 border border-slate-800 hover:border-indigo-500/40 text-slate-300 hover:text-indigo-300 transition-colors"
              >
                #1 (Top)
              </button>
              {localVisible.length >= 5 && (
                <button
                  type="button"
                  onClick={() => setTargetRankInput("5")}
                  className="px-2.5 py-1 rounded-md text-[11px] font-mono font-semibold bg-slate-900 hover:bg-indigo-950/60 border border-slate-800 hover:border-indigo-500/40 text-slate-300 hover:text-indigo-300 transition-colors"
                >
                  #5
                </button>
              )}
              {localVisible.length >= 10 && (
                <button
                  type="button"
                  onClick={() => setTargetRankInput("10")}
                  className="px-2.5 py-1 rounded-md text-[11px] font-mono font-semibold bg-slate-900 hover:bg-indigo-950/60 border border-slate-800 hover:border-indigo-500/40 text-slate-300 hover:text-indigo-300 transition-colors"
                >
                  #10
                </button>
              )}
              <button
                type="button"
                onClick={() => setTargetRankInput(String(localVisible.length))}
                className="px-2.5 py-1 rounded-md text-[11px] font-mono font-semibold bg-slate-900 hover:bg-indigo-950/60 border border-slate-800 hover:border-indigo-500/40 text-slate-300 hover:text-indigo-300 transition-colors"
              >
                #{localVisible.length} (Last)
              </button>
            </div>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
