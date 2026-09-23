"use client";

import React, { useState, useEffect, useMemo } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Alert } from "@/components/ui/Alert";
import {
  Sparkles,
  Star,
  StarOff,
  Plus,
  Trash2,
  ExternalLink,
  ChevronLeft,
  ChevronRight,
  Search,
  CheckCircle2,
  AlertTriangle,
  ShoppingBag,
} from "lucide-react";
import { formatMoney } from "@/lib/utils";
import { getProducts, updateProduct } from "@/lib/api/products";
import { AdminProductListItem } from "@/types/models";
import { ApiError } from "@/lib/api/client";
import { normalizeUploadUrl } from "@/lib/marketImages";
import clsx from "clsx";
import Link from "next/link";

export interface TodaysPickManagerModalProps {
  isOpen: boolean;
  onClose: () => void;
  onProductUpdated?: () => void;
}

export function TodaysPickManagerModal({
  isOpen,
  onClose,
  onProductUpdated,
}: TodaysPickManagerModalProps) {
  const queryClient = useQueryClient();

  // Carousel slide state
  const [currentSlide, setCurrentSlide] = useState(0);
  const [isPaused, setIsPaused] = useState(false);

  // Search state for adding a product
  const [addSearch, setAddSearch] = useState("");
  const [selectedToAddId, setSelectedToAddId] = useState<number | null>(null);
  const [notification, setNotification] = useState<{ type: "success" | "error"; message: string } | null>(null);

  // 1. Fetch all Featured Products (Today's Pick)
  const {
    data: featuredData,
    isLoading: isFeaturedLoading,
    refetch: refetchFeatured,
  } = useQuery({
    queryKey: ["products", { is_featured: true, page_size: 50 }],
    queryFn: () => getProducts({ is_featured: true, page_size: 50 }),
    enabled: isOpen,
  });

  const featuredProducts: AdminProductListItem[] = featuredData?.items || [];

  // 2. Fetch Catalog for Add Product selector (active only)
  const { data: allProductsData, isLoading: isAllLoading } = useQuery({
    queryKey: ["products", { is_active: true, page_size: 100 }],
    queryFn: () => getProducts({ is_active: true, page_size: 100 }),
    enabled: isOpen,
  });

  const nonFeaturedProducts = useMemo(() => {
    const all = allProductsData?.items || [];
    const featuredIds = new Set(featuredProducts.map((p) => p.id));
    return all.filter((p) => !featuredIds.has(p.id));
  }, [allProductsData, featuredProducts]);

  const filteredCandidates = useMemo(() => {
    if (!addSearch.trim()) return nonFeaturedProducts.slice(0, 15);
    const q = addSearch.toLowerCase().trim();
    return nonFeaturedProducts
      .filter(
        (p) =>
          p.name.toLowerCase().includes(q) ||
          (p.custom_name && p.custom_name.toLowerCase().includes(q)) ||
          (p.category_name && p.category_name.toLowerCase().includes(q))
      )
      .slice(0, 20);
  }, [nonFeaturedProducts, addSearch]);

  // Auto slide interval (every 3.5s)
  useEffect(() => {
    if (isPaused || featuredProducts.length <= 1) return;
    const interval = setInterval(() => {
      setCurrentSlide((prev) => (prev + 1) % featuredProducts.length);
    }, 3500);
    return () => clearInterval(interval);
  }, [isPaused, featuredProducts.length]);

  // Keep slide in bounds if list changes
  useEffect(() => {
    if (featuredProducts.length === 0) {
      setCurrentSlide(0);
    } else if (currentSlide >= featuredProducts.length) {
      setCurrentSlide(featuredProducts.length - 1);
    }
  }, [featuredProducts.length, currentSlide]);

  // Mutations
  const toggleFeatureMutation = useMutation({
    mutationFn: ({ id, is_featured }: { id: number; is_featured: boolean }) =>
      updateProduct(id, { is_featured }),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["product"] });
      refetchFeatured();
      setNotification({
        type: "success",
        message: variables.is_featured
          ? "Added product to Today's Pick group!"
          : "Removed product from Today's Pick group.",
      });
      setSelectedToAddId(null);
      setAddSearch("");
      if (onProductUpdated) onProductUpdated();
      setTimeout(() => setNotification(null), 3500);
    },
    onError: (err: ApiError) => {
      setNotification({
        type: "error",
        message: err.message || "Failed to update product featured status.",
      });
      setTimeout(() => setNotification(null), 5000);
    },
  });

  const handleRemove = (product: AdminProductListItem) => {
    toggleFeatureMutation.mutate({ id: product.id, is_featured: false });
  };

  const handleAdd = () => {
    if (!selectedToAddId) return;
    toggleFeatureMutation.mutate({ id: selectedToAddId, is_featured: true });
  };

  const currentProduct = featuredProducts[currentSlide] || null;

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title="Today's Pick • Storefront Hero Showcase"
      description="Manage featured products highlighted in the customer Telegram Mini App banner. Preview live slide transitions, add, or remove products."
      footer={
        <Button
          variant="outline"
          onClick={onClose}
          className="border-slate-800 bg-[#0d111a] hover:bg-slate-800"
        >
          Close Manager
        </Button>
      }
    >
      <div className="space-y-6 max-h-[75vh] overflow-y-auto pr-1">
        {notification && (
          <Alert
            variant={notification.type === "success" ? "success" : "error"}
            className="animate-in fade-in duration-200"
          >
            <div className="flex items-center gap-2 text-xs">
              {notification.type === "success" ? (
                <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
              ) : (
                <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
              )}
              <span>{notification.message}</span>
            </div>
          </Alert>
        )}

        {/* 1. Telegram Mini App Live Hero Carousel Preview */}
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles className="w-4 h-4 text-amber-400" />
              <span className="text-xs font-bold uppercase tracking-wider text-slate-300">
                Customer Mini App Live Preview
              </span>
            </div>
            <Badge
              variant="neutral"
              className="text-[11px] bg-indigo-950/80 text-indigo-300 border-indigo-800/60 font-mono"
            >
              {featuredProducts.length} Product{featuredProducts.length === 1 ? "" : "s"} Featured
            </Badge>
          </div>

          <div
            className="relative w-full h-48 sm:h-52 overflow-hidden rounded-2xl border border-slate-700/60 shadow-2xl bg-[#0e1320] select-none"
            onMouseEnter={() => setIsPaused(true)}
            onMouseLeave={() => setIsPaused(false)}
          >
            {featuredProducts.length === 0 ? (
              <div className="h-full flex flex-col items-center justify-center p-6 text-center text-slate-400 space-y-2 bg-[#090d16]/80">
                <Star className="w-8 h-8 text-slate-600 animate-pulse" />
                <p className="text-sm font-semibold text-slate-300">No Products in Today&apos;s Pick</p>
                <p className="text-xs text-slate-500 max-w-sm">
                  Add products below to feature them on the customer storefront&apos;s auto-sliding hero carousel.
                </p>
              </div>
            ) : (
              featuredProducts.map((prod, index) => {
                const isCurrent = index === currentSlide;
                const price = parseFloat(String(prod.customer_price || 0));
                const displayName = prod.custom_name || prod.name;
                const coverImage = prod.broadcast_image_url ? normalizeUploadUrl(prod.broadcast_image_url) : "";

                return (
                  <div
                    key={prod.id}
                    className={clsx(
                      "absolute inset-0 transition-all duration-700 ease-in-out p-4 sm:p-5 flex flex-col justify-between",
                      isCurrent
                        ? "opacity-100 translate-x-0 z-10 pointer-events-auto"
                        : index < currentSlide
                        ? "opacity-0 -translate-x-full z-0 pointer-events-none"
                        : "opacity-0 translate-x-full z-0 pointer-events-none"
                    )}
                  >
                    {/* Top Row: Label + Pagination Dots */}
                    <div className="relative z-10 flex items-center justify-between">
                      <span className="text-[10px] font-mono uppercase tracking-widest text-cyan-400 font-bold flex items-center gap-1.5 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-md border border-cyan-500/30 shadow-sm">
                        <Sparkles className="w-3 h-3 text-cyan-400 animate-pulse" />
                        TODAY&apos;S PICK
                      </span>

                      {/* Pagination dashes */}
                      <div className="flex items-center gap-1.5 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-full border border-white/10">
                        {featuredProducts.map((_, dotIdx) => (
                          <button
                            key={dotIdx}
                            type="button"
                            onClick={() => setCurrentSlide(dotIdx)}
                            className={clsx(
                              "transition-all duration-300 rounded-full h-1.5 cursor-pointer",
                              dotIdx === currentSlide
                                ? "w-6 bg-blue-500 shadow-sm shadow-blue-500/50"
                                : "w-1.5 bg-white/30 hover:bg-white/60"
                            )}
                            title={`Slide ${dotIdx + 1}`}
                          />
                        ))}
                      </div>
                    </div>

                    {/* Middle: Title & Duration */}
                    <div className="relative z-10 space-y-1 my-auto max-w-[85%]">
                      <h2 className="text-base sm:text-lg font-black text-white leading-snug line-clamp-2 drop-shadow-md">
                        {displayName}
                      </h2>
                      <div className="flex items-center gap-2">
                        <span className="text-[11px] text-slate-300 font-medium">
                          {prod.duration || "Instant Activation"}
                        </span>
                        {prod.category_name && (
                          <>
                            <span className="text-slate-600">•</span>
                            <span className="text-[11px] text-slate-400">{prod.category_name}</span>
                          </>
                        )}
                      </div>
                    </div>

                    {/* Bottom Row: Stock Indicator Pill + Simulated Buy Button */}
                    <div className="relative z-10 flex items-center justify-between pt-1">
                      {/* Stock status indicator matching customer storefront */}
                      <div>
                        {(() => {
                          const inStock = prod.is_purchasable ?? (prod.availability && (prod.stock === null || prod.stock === undefined || prod.stock > 0));
                          const qty = prod.stock_override ?? prod.purchasable_quantity ?? prod.stock ?? 10;
                          if (!inStock || qty <= 0) {
                            return (
                              <span className="inline-flex items-center gap-1.5 text-[10px] text-rose-300 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-full border border-rose-500/30 font-semibold shadow-sm">
                                <span className="w-1.5 h-1.5 rounded-full bg-rose-400" />
                                <span>Sold out</span>
                              </span>
                            );
                          }
                          if (qty <= 10) {
                            return (
                              <span className="inline-flex items-center gap-1.5 text-[10px] text-amber-300 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-full border border-amber-500/35 font-semibold shadow-sm">
                                <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
                                <span>{qty} left</span>
                              </span>
                            );
                          }
                          return (
                            <span className="inline-flex items-center gap-1.5 text-[10px] text-emerald-300 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-full border border-emerald-500/30 font-semibold shadow-sm">
                              <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                              <span>{qty} in stock</span>
                            </span>
                          );
                        })()}
                      </div>

                      <div className="px-4 py-1.5 rounded-full bg-blue-600 text-white font-bold text-xs shadow-lg shadow-blue-600/40 flex items-center gap-1.5 select-none">
                        <span>Buy now</span>
                        <span>•</span>
                        <span>{formatMoney(price, "EGP")}</span>
                      </div>
                    </div>

                    {/* Background Visual Overlay */}
                    <div className="absolute inset-0 z-0 bg-gradient-to-br from-indigo-950/70 via-slate-950 to-[#0e1320]">
                      {coverImage && (
                        <img
                          src={coverImage}
                          alt={displayName}
                          className="w-full h-full object-cover mix-blend-overlay opacity-60"
                          onError={(e) => {
                            (e.target as HTMLElement).style.display = "none";
                          }}
                        />
                      )}
                      <div className="absolute inset-0 bg-gradient-to-t from-[#0e1320] via-[#0e1320]/80 to-transparent" />
                    </div>
                  </div>
                );
              })
            )}

            {/* Manual Slide Controls */}
            {featuredProducts.length > 1 && (
              <>
                <button
                  type="button"
                  onClick={() =>
                    setCurrentSlide((prev) =>
                      prev === 0 ? featuredProducts.length - 1 : prev - 1
                    )
                  }
                  className="absolute left-2 top-1/2 -translate-y-1/2 z-20 p-1.5 rounded-full bg-black/60 hover:bg-black/80 text-white/70 hover:text-white border border-white/10 transition-colors backdrop-blur-sm"
                  aria-label="Previous Slide"
                >
                  <ChevronLeft className="w-4 h-4" />
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setCurrentSlide((prev) => (prev + 1) % featuredProducts.length)
                  }
                  className="absolute right-2 top-1/2 -translate-y-1/2 z-20 p-1.5 rounded-full bg-black/60 hover:bg-black/80 text-white/70 hover:text-white border border-white/10 transition-colors backdrop-blur-sm"
                  aria-label="Next Slide"
                >
                  <ChevronRight className="w-4 h-4" />
                </button>
              </>
            )}
          </div>
        </div>

        {/* 2. Add Product to Today's Pick Section */}
        <div className="p-4 rounded-xl bg-[#090d16] border border-indigo-900/40 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-indigo-400 flex items-center gap-1.5">
              <Plus className="w-3.5 h-3.5 text-indigo-400" />
              <span>Add Product to Today&apos;s Pick</span>
            </span>
            <span className="text-[11px] text-slate-500">
              {nonFeaturedProducts.length} available catalog items
            </span>
          </div>

          <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
            <div className="relative flex-1">
              <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                placeholder="Search catalog to feature..."
                value={addSearch}
                onChange={(e) => setAddSearch(e.target.value)}
                className="w-full pl-9 pr-3 py-2 bg-[#050811] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
              />
            </div>

            <select
              value={selectedToAddId ?? ""}
              onChange={(e) => setSelectedToAddId(e.target.value ? Number(e.target.value) : null)}
              className="px-3 py-2 bg-[#050811] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500 max-w-full sm:max-w-xs"
            >
              <option value="">Select product to feature...</option>
              {filteredCandidates.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.custom_name || p.name} ({formatMoney(parseFloat(String(p.customer_price || 0)), "EGP")})
                </option>
              ))}
            </select>

            <Button
              size="sm"
              onClick={handleAdd}
              disabled={!selectedToAddId || toggleFeatureMutation.isPending}
              loading={toggleFeatureMutation.isPending}
              className="gap-1.5 bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shrink-0"
            >
              <Plus className="w-4 h-4" />
              <span>Add to Pick</span>
            </Button>
          </div>
        </div>

        {/* 3. Group Members List / Removal */}
        <div className="space-y-2">
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-400 block">
            Featured Products in Group ({featuredProducts.length})
          </span>

          {isFeaturedLoading ? (
            <div className="p-4 text-center text-xs text-slate-500">Loading Today&apos;s Pick products...</div>
          ) : featuredProducts.length === 0 ? (
            <div className="p-4 rounded-xl border border-dashed border-slate-800 text-center text-xs text-slate-500">
              No products are currently in Today&apos;s Pick.
            </div>
          ) : (
            <div className="divide-y divide-slate-800/80 rounded-xl border border-slate-800 bg-[#090d16] overflow-hidden">
              {featuredProducts.map((p, idx) => {
                const isCurrentSlide = idx === currentSlide;
                return (
                  <div
                    key={p.id}
                    className={clsx(
                      "p-3 flex items-center justify-between gap-3 transition-colors",
                      isCurrentSlide ? "bg-indigo-950/20" : "hover:bg-slate-900/40"
                    )}
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <span className="w-6 h-6 rounded-full bg-slate-800 border border-slate-700 flex items-center justify-center text-[10px] font-bold font-mono text-slate-400 shrink-0">
                        #{idx + 1}
                      </span>
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-semibold text-slate-200 truncate">
                            {p.custom_name || p.name}
                          </span>
                          {p.category_name && (
                            <Badge variant="neutral" className="text-[10px] py-0 px-1.5 border-slate-700/60">
                              {p.category_name}
                            </Badge>
                          )}
                        </div>
                        <div className="flex items-center gap-2 text-[11px] text-slate-400 font-mono mt-0.5">
                          <span className="text-indigo-300 font-bold">
                            {formatMoney(parseFloat(String(p.customer_price || 0)), "EGP")}
                          </span>
                          {p.duration && (
                            <>
                              <span>•</span>
                              <span>{p.duration}</span>
                            </>
                          )}
                          <span>•</span>
                          <span className={p.is_active ? "text-emerald-400" : "text-amber-400"}>
                            {p.is_active ? "Active" : "Inactive"}
                          </span>
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      <Link
                        href={`/products/${p.id}`}
                        target="_blank"
                        className="p-1.5 rounded-lg border border-slate-800 bg-[#050811] hover:bg-slate-800 text-slate-400 hover:text-white transition-colors"
                        title="Edit Product Details"
                      >
                        <ExternalLink className="w-3.5 h-3.5" />
                      </Link>

                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleRemove(p)}
                        disabled={toggleFeatureMutation.isPending}
                        className="h-8 px-2.5 text-xs text-rose-400 hover:text-rose-300 hover:bg-rose-950/30 gap-1.5 border border-rose-900/30"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                        <span className="hidden sm:inline">Remove</span>
                      </Button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </Dialog>
  );
}
