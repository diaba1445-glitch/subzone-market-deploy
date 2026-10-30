"use client";

import React, { useState } from "react";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { getProduct, updateProduct, archiveProduct, UpdateProductPayload } from "@/lib/api/products";
import { getCategories } from "@/lib/api/categories";
import { AdminProductDetail, Category, CatalogChange } from "@/types/models";
import { ApiError } from "@/lib/api/client";
import { formatMoney, formatPercent } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import { PendingApprovalsBanner } from "@/components/products/PendingApprovalsBanner";
import { ConditionedApprovalModal } from "@/components/approvals/ConditionedApprovalModal";
import { ImageUploadInput } from "@/components/ui/ImageUploadInput";
import { MasterRoutingManager } from "@/components/products/MasterRoutingManager";
import { OwnStockInventory } from "@/components/products/OwnStockInventory";
import { normalizeUploadUrl } from "@/lib/marketImages";
import {
  ArrowLeft,
  DollarSign,
  Archive,
  Save,
  CheckCircle2,
  AlertTriangle,
  RefreshCw,
  ExternalLink,
  ShieldAlert,
  Info,
  Sparkles,
  Star,
  StarOff,
  Layers,
} from "lucide-react";

interface ProductEditFormProps {
  product: AdminProductDetail;
  categories: Category[];
}

function ProductEditForm({ product, categories }: ProductEditFormProps) {
  const queryClient = useQueryClient();

  const [customName, setCustomName] = useState(product.custom_name || "");
  const [resetCustomName, setResetCustomName] = useState(false);
  const [categoryId, setCategoryId] = useState<number | undefined>(product.category_id ?? undefined);
  const [description, setDescription] = useState(product.description || "");
  const [displayOrder, setDisplayOrder] = useState(product.display_order ?? 0);
  const rawBroadcastUrl = product.broadcast_image_url || ((product.product_metadata as any)?.broadcast_image_url || "");
  const [broadcastImageUrl, setBroadcastImageUrl] = useState(
    rawBroadcastUrl ? normalizeUploadUrl(rawBroadcastUrl) : ""
  );
  const [storeVisible, setStoreVisible] = useState(product.store_visible);
  const [purchaseMode, setPurchaseMode] = useState<"DIRECT" | "SUPPORT_ASSISTED">(
    product.purchase_mode === "SUPPORT_ASSISTED" ? "SUPPORT_ASSISTED" : "DIRECT"
  );
  const [supportPurchaseStatus, setSupportPurchaseStatus] = useState<"AVAILABLE" | "SOLD_OUT">(
    product.support_purchase_status === "SOLD_OUT" ? "SOLD_OUT" : "AVAILABLE"
  );
  const [fulfillmentSource, setFulfillmentSource] = useState<"SUPPLIER" | "OWN_STOCK">(
    product.fulfillment_source === "OWN_STOCK" ? "OWN_STOCK" : "SUPPLIER"
  );
  const [ownStockDeliveryTemplate, setOwnStockDeliveryTemplate] = useState(
    product.own_stock_delivery_template || ""
  );
  const [isActive, setIsActive] = useState(product.is_active);
  const [isFeatured, setIsFeatured] = useState<boolean>(
    Boolean(product.is_featured || (product.product_metadata as any)?.is_featured || (product.product_metadata as any)?.todays_pick)
  );
  const [stockOverride, setStockOverride] = useState<string>(
    product.stock_override !== undefined && product.stock_override !== null
      ? String(product.stock_override)
      : (product.product_metadata as any)?.stock_override !== undefined && (product.product_metadata as any)?.stock_override !== null
      ? String((product.product_metadata as any)?.stock_override)
      : ""
  );
  const [originalPrice, setOriginalPrice] = useState<string>(
    product.original_price !== undefined && product.original_price !== null
      ? String(product.original_price)
      : (product.product_metadata as any)?.original_price !== undefined && (product.product_metadata as any)?.original_price !== null
      ? String((product.product_metadata as any)?.original_price)
      : ""
  );

  const [formError, setFormError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const updateMutation = useMutation({
    mutationFn: (payload: UpdateProductPayload) => updateProduct(product.id, payload),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["product", product.id] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setSuccessMessage("Product metadata updated successfully.");
      setResetCustomName(false);
      setCustomName(updated.custom_name || "");
      if (updated.original_price !== undefined) {
        setOriginalPrice(updated.original_price ? String(updated.original_price) : "");
      }
      setPurchaseMode(updated.purchase_mode === "SUPPORT_ASSISTED" ? "SUPPORT_ASSISTED" : "DIRECT");
      setSupportPurchaseStatus(updated.support_purchase_status === "SOLD_OUT" ? "SOLD_OUT" : "AVAILABLE");
      setFulfillmentSource(updated.fulfillment_source === "OWN_STOCK" ? "OWN_STOCK" : "SUPPLIER");
      setOwnStockDeliveryTemplate(updated.own_stock_delivery_template || "");
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | undefined;
      setFormError(detail?.message || err.message || "Failed to update product.");
    },
  });

  const handleUpdateSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    const parsedStock = stockOverride.trim() !== "" ? parseInt(stockOverride.trim(), 10) : -1;
    const parsedOriginalPrice = originalPrice.trim() !== "" ? parseFloat(originalPrice.trim()) : null;
    const cleanBroadcastUrl = broadcastImageUrl.trim() ? normalizeUploadUrl(broadcastImageUrl.trim()) : null;
    updateMutation.mutate({
      custom_name: resetCustomName ? undefined : customName.trim() ? customName.trim() : undefined,
      reset_custom_name: resetCustomName,
      category_id: categoryId,
      description: description.trim() ? description.trim() : null,
      display_order: displayOrder,
      broadcast_image_url: cleanBroadcastUrl,
      store_visible: storeVisible,
      purchase_mode: purchaseMode,
      support_purchase_status: supportPurchaseStatus,
      fulfillment_source: fulfillmentSource,
      own_stock_delivery_template: ownStockDeliveryTemplate,
      is_active: isActive,
      is_featured: isFeatured,
      stock_override: isNaN(parsedStock) ? undefined : parsedStock,
      original_price: parsedOriginalPrice !== null && !isNaN(parsedOriginalPrice) && parsedOriginalPrice > 0 ? parsedOriginalPrice : undefined,
      clear_original_price: originalPrice.trim() === "" || (parsedOriginalPrice !== null && parsedOriginalPrice <= 0),
    });
  };

  return (
    <Card className="border-slate-800/80 bg-slate-900/70 shadow-xl">
      <CardHeader className="border-b border-slate-800 pb-4">
        <CardTitle className="text-sm font-semibold text-white">
          Product Details & Metadata
        </CardTitle>
        <CardDescription className="text-xs text-slate-400">
          Update naming, categorization, and storefront visibility. Prices are strictly managed in the Pricing Engine.
        </CardDescription>
      </CardHeader>

      <CardContent className="pt-6">
        {successMessage && (
          <Alert variant="success" className="mb-4">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-400" />
              <span>{successMessage}</span>
            </div>
          </Alert>
        )}

        <form onSubmit={handleUpdateSubmit} className="space-y-4">
          {formError && <Alert variant="error">{formError}</Alert>}

          {/* Catalog Original Name (Read-Only) */}
          <div className="space-y-1">
            <label className="block text-xs font-medium text-slate-400">
              Original Catalog Name (Immutable from Supplier)
            </label>
            <input
              type="text"
              disabled
              value={product.name}
              className="w-full px-3 py-2 bg-slate-950/60 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-400 cursor-not-allowed"
            />
          </div>

          {/* Custom Display Name */}
          <div className="space-y-2">
            <Input
              label="Custom Storefront Display Name"
              placeholder="e.g., Special Premium Nitro"
              value={customName}
              disabled={resetCustomName}
              onChange={(e) => setCustomName(e.target.value)}
              helperText="Displayed to customers in Telegram bot and web store"
            />

            {product.custom_name && (
              <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer pt-1">
                <input
                  type="checkbox"
                  checked={resetCustomName}
                  onChange={(e) => setResetCustomName(e.target.checked)}
                  className="rounded border-slate-700 bg-slate-900 text-emerald-500 focus:ring-emerald-500"
                />
                <span>Reset to original catalog name ({product.name})</span>
              </label>
            )}
          </div>

          {/* Category Selection */}
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Category Assignment
            </label>
            <select
              value={categoryId ?? ""}
              onChange={(e) => setCategoryId(e.target.value ? Number(e.target.value) : undefined)}
              className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
            >
              <option value="">Uncategorized</option>
              {categories.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </div>

          {/* Description */}
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Description & Benefit Notes
            </label>
            <textarea
              rows={4}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Add product specifications, duration details, or redemption instructions..."
              className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors"
            />
          </div>

          {/* Display Order */}
          <div className="w-full sm:w-48">
            <Input
              label="Display Order"
              type="number"
              value={displayOrder}
              onChange={(e) => setDisplayOrder(parseInt(e.target.value) || 0)}
              helperText="Lower numbers appear first"
            />
          </div>

          {/* Product Card & Broadcast Image URL */}
          <ImageUploadInput
            label="Product Card & Broadcast Cover Image (Optional)"
            placeholder="https://example.com/product-cover.jpg"
            value={broadcastImageUrl}
            onChange={setBroadcastImageUrl}
            helperText="Cover photo displayed on Telegram Mini App product cards, details drawer, and automated broadcasts. Upload an image file directly or paste an external image URL."
          />

          {/* Toggles */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-2">
            <div className="flex items-center justify-between p-3 rounded-xl bg-slate-950/50 border border-slate-800">
              <div>
                <span className="text-xs font-medium text-slate-200 block">Store Visibility</span>
                <span className="text-[11px] text-slate-400">Show in customer catalog</span>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={storeVisible}
                onClick={() => setStoreVisible(!storeVisible)}
                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  storeVisible ? "bg-emerald-500" : "bg-slate-700"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                    storeVisible ? "translate-x-5" : "translate-x-0"
                  }`}
                />
              </button>
            </div>

            <div className="space-y-1 sm:col-span-2">
              <label htmlFor="purchase-mode" className="block text-xs font-medium text-slate-200">
                Purchase Process
              </label>
              <select
                id="purchase-mode"
                value={purchaseMode}
                onChange={(event) => {
                  const mode = event.target.value as "DIRECT" | "SUPPORT_ASSISTED";
                  setPurchaseMode(mode);
                  if (mode === "SUPPORT_ASSISTED") setFulfillmentSource("SUPPLIER");
                }}
                className="h-10 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
              >
                <option value="DIRECT">Direct checkout and automatic delivery</option>
                <option value="SUPPORT_ASSISTED">Contact support and manual delivery</option>
              </select>
              <p className="text-[11px] text-slate-400">
                Support-assisted products create a tracked request. Support confirms availability and price, then delivers manually.
              </p>
            </div>

            {purchaseMode === "SUPPORT_ASSISTED" && (
              <div className="space-y-1 sm:col-span-2">
                <label htmlFor="support-purchase-status" className="block text-xs font-medium text-slate-200">
                  Support Sale Status
                </label>
                <select
                  id="support-purchase-status"
                  value={supportPurchaseStatus}
                  onChange={(event) => setSupportPurchaseStatus(event.target.value as "AVAILABLE" | "SOLD_OUT")}
                  className="h-10 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
                >
                  <option value="AVAILABLE">Available</option>
                  <option value="SOLD_OUT">Sold out</option>
                </select>
                <p className="text-[11px] text-slate-400">
                  Customers can request it only when this is Available and the latest provider catalog sync reports it available. Provider wallet balance is ignored.
                </p>
              </div>
            )}

            {purchaseMode === "DIRECT" && (
              <div className="space-y-1 sm:col-span-2">
                <label htmlFor="fulfillment-source" className="block text-xs font-medium text-slate-200">
                  Delivery Source
                </label>
                <select
                  id="fulfillment-source"
                  value={fulfillmentSource}
                  onChange={(event) => setFulfillmentSource(event.target.value as "SUPPLIER" | "OWN_STOCK")}
                  className="h-10 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 text-sm text-slate-100 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30"
                >
                  <option value="SUPPLIER">Supplier fulfillment</option>
                  <option value="OWN_STOCK">My own stock (codes or links)</option>
                </select>
                <p className="text-[11px] text-slate-400">
                  Own-stock checkout reserves an unused item and delivers it after payment is confirmed.
                </p>
              </div>
            )}

            {purchaseMode === "DIRECT" && fulfillmentSource === "OWN_STOCK" && (
              <div className="space-y-1 sm:col-span-2">
                <label htmlFor="own-stock-delivery-template" className="block text-xs font-medium text-slate-200">
                  Default Delivery Message
                </label>
                <textarea
                  id="own-stock-delivery-template"
                  rows={3}
                  maxLength={4000}
                  value={ownStockDeliveryTemplate}
                  onChange={(event) => setOwnStockDeliveryTemplate(event.target.value)}
                  placeholder="Thanks for your purchase. Your code or link is below."
                  className="w-full resize-y rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-slate-100 placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                />
                <p className="text-[11px] text-slate-400">
                  This message is sent with each code or link. A stock item can have its own message to override this default.
                </p>
              </div>
            )}

            <div className="flex items-center justify-between p-3 rounded-xl bg-slate-950/50 border border-slate-800">
              <div>
                <span className="text-xs font-medium text-slate-200 block">Active Status</span>
                <span className="text-[11px] text-slate-400">Enabled for orders</span>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={isActive}
                onClick={() => setIsActive(!isActive)}
                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  isActive ? "bg-emerald-500" : "bg-slate-700"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                    isActive ? "translate-x-5" : "translate-x-0"
                  }`}
                />
              </button>
            </div>

            {fulfillmentSource === "SUPPLIER" && purchaseMode === "DIRECT" && <div className="space-y-1 sm:col-span-2">
              <Input
                label="Manual Stock Count Override (Leave blank for automatic)"
                type="number"
                min="0"
                placeholder="e.g. 5 (Leave blank to use supplier automatic stock)"
                value={stockOverride}
                onChange={(e) => setStockOverride(e.target.value)}
                helperText="Overrides the displayed inventory count in the Mini App (e.g. set to 5 to show '● 5 left'). If blank, uses automated supplier capacity."
              />
            </div>}

            <div className="space-y-1 sm:col-span-2">
              <Input
                label="Previous / Original Price (Before Discount) (Optional)"
                type="number"
                step="any"
                min="0"
                placeholder="e.g. 99.99 (Leave blank for no strikethrough comparison)"
                value={originalPrice}
                onChange={(e) => setOriginalPrice(e.target.value)}
                helperText="Displays a strikethrough comparison price next to our selling price on customer storefronts (e.g. $1 $99.99). Leave blank to disable."
              />
            </div>

            <div className="flex items-center justify-between p-3 rounded-xl bg-slate-950/50 border border-slate-800 sm:col-span-2">
              <div>
                <span className="text-xs font-medium text-slate-200 flex items-center gap-1.5">
                  <Sparkles className="w-4 h-4 text-amber-400 shrink-0" />
                  <span>Today&apos;s Pick (Mini App Hero Slider)</span>
                </span>
                <span className="text-[11px] text-slate-400">
                  Feature this product in the top auto-sliding carousel on the customer Telegram Mini App
                </span>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={isFeatured}
                onClick={() => setIsFeatured(!isFeatured)}
                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  isFeatured ? "bg-amber-500" : "bg-slate-700"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                    isFeatured ? "translate-x-5" : "translate-x-0"
                  }`}
                />
              </button>
            </div>
          </div>

          <div className="pt-4 flex justify-end">
            <Button
              type="submit"
              loading={updateMutation.isPending}
              className="gap-2"
            >
              <Save className="w-4 h-4" />
              <span>Save Metadata Changes</span>
            </Button>
          </div>
        </form>
      </CardContent>
      {product.fulfillment_source === "OWN_STOCK" && (
        <div className="border-t border-slate-800 p-5">
          <OwnStockInventory productId={product.id} />
        </div>
      )}
    </Card>
  );
}

export default function ProductDetailPage() {
  const params = useParams();
  const router = useRouter();
  const queryClient = useQueryClient();
  const productId = Number(params.id);

  const [isArchiveOpen, setIsArchiveOpen] = useState(false);
  const [selectedConditionedChange, setSelectedConditionedChange] = useState<CatalogChange | null>(null);

  // 1. Fetch Categories
  const { data: categories = [] } = useQuery({
    queryKey: ["categories"],
    queryFn: getCategories,
  });

  // 2. Fetch Product Detail
  const {
    data: product,
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["product", productId],
    queryFn: () => getProduct(productId),
    enabled: !isNaN(productId),
  });

  // 3. Archive Product Mutation
  const archiveMutation = useMutation({
    mutationFn: () => archiveProduct(productId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["product", productId] });
      setIsArchiveOpen(false);
      router.push("/products");
    },
    onError: (err: ApiError) => {
      alert((err as ApiError)?.message || "Failed to archive product.");
    },
  });

  // 4. Toggle Today's Pick (Featured) Mutation
  const toggleFeatureMutation = useMutation({
    mutationFn: (is_featured: boolean) => updateProduct(productId, { is_featured }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["product", productId] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      refetch();
    },
    onError: (err: ApiError) => {
      alert(err.message || "Failed to update Today's Pick status.");
    },
  });

  if (isNaN(productId)) {
    return (
      <div className="p-6">
        <Alert variant="error">Invalid product ID.</Alert>
      </div>
    );
  }

  if (isLoading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-10 w-48 rounded-xl" />
        <Card className="p-6 space-y-4 bg-slate-900 border-slate-800">
          <Skeleton className="h-8 w-64 rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
        </Card>
      </div>
    );
  }

  if (isError || !product) {
    return (
      <div className="space-y-6">
        <Link href="/products" className="inline-flex items-center text-xs text-slate-400 hover:text-white gap-1">
          <ArrowLeft className="w-3.5 h-3.5" /> Back to Products Catalog
        </Link>
        <Card className="border-red-900/40 bg-red-950/20 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <AlertTriangle className="w-6 h-6 text-red-400" />
              <div>
                <h3 className="text-sm font-semibold text-red-200">Product Not Found</h3>
                <p className="text-xs text-red-300/80">{(error as ApiError)?.message || "The requested product does not exist."}</p>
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

  const breakdown = product.pricing_breakdown;

  return (
    <div className="space-y-6">
      {/* Navigation & Header */}
      <div className="flex items-center justify-between">
        <Link
          href="/products"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Products Catalog</span>
        </Link>

        <div className="flex items-center gap-2">
          {product.is_active && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsArchiveOpen(true)}
              className="text-amber-400 border-amber-800/60 hover:bg-amber-950/30 gap-1.5"
            >
              <Archive className="w-3.5 h-3.5" />
              <span>Archive Product</span>
            </Button>
          )}
        </div>
      </div>

      {/* Product Banner */}
      <div className="p-6 rounded-2xl bg-gradient-to-r from-slate-900 via-slate-900 to-emerald-950/30 border border-slate-800 shadow-xl flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
              Product ID: #{product.id}
            </span>
            {product.is_active ? (
              <Badge variant="success">Active</Badge>
            ) : (
              <Badge variant="neutral">Archived</Badge>
            )}
            {product.store_visible ? (
              <Badge variant="info">Visible in Store</Badge>
            ) : (
              <Badge variant="neutral">Hidden</Badge>
            )}
            {product.is_master ? (
              <Badge variant="info" className="bg-cyan-950/60 text-cyan-300 border-cyan-800/60 font-semibold">
                Merged · {product.routing_sources_count ?? 0} Sources
              </Badge>
            ) : product.master_product_id ? (
              <Badge variant="neutral" className="bg-slate-800 text-slate-300 border-slate-700">
                Merged Child
              </Badge>
            ) : null}
            {product.is_featured && (
              <Badge variant="warning" className="bg-amber-500/20 text-amber-300 border-amber-500/40 flex items-center gap-1">
                <Sparkles className="w-3 h-3 text-amber-400" />
                <span>Today&apos;s Pick</span>
              </Badge>
            )}
            {Boolean(product.pending_approvals_count && product.pending_approvals_count > 0) && (
              <Badge variant="warning" className="bg-amber-500/20 text-amber-300 border-amber-500/40 flex items-center gap-1 font-mono">
                <span>⚡ {product.pending_approvals_count} Pending Approval{product.pending_approvals_count === 1 ? "" : "s"}</span>
              </Badge>
            )}
          </div>
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-white">
            {product.custom_name || product.name}
          </h1>
          <p className="text-xs text-slate-400 font-mono">
            Supplier Code: {product.supplier_product_id}
          </p>
        </div>

        <div className="flex items-center gap-2.5 flex-wrap">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => toggleFeatureMutation.mutate(!product.is_featured)}
            loading={toggleFeatureMutation.isPending}
            className={`gap-1.5 transition-colors ${
              product.is_featured
                ? "border-amber-700/60 text-amber-300 hover:bg-amber-950/40"
                : "border-slate-700 text-slate-300 hover:bg-slate-800"
            }`}
          >
            {product.is_featured ? (
              <>
                <StarOff className="w-4 h-4 text-amber-400" />
                <span>Remove from Today&apos;s Pick</span>
              </>
            ) : (
              <>
                <Star className="w-4 h-4 text-amber-400" />
                <span>Feature in Today&apos;s Pick</span>
              </>
            )}
          </Button>

          <Link href={`/pricing?product_id=${product.id}`}>
            <Button className="gap-2 bg-emerald-600 hover:bg-emerald-500 text-white shadow-lg">
              <DollarSign className="w-4 h-4" />
              <span>Manage Pricing</span>
              <ExternalLink className="w-3.5 h-3.5 ml-0.5" />
            </Button>
          </Link>
        </div>
      </div>

      {/* Pending Catalog Approvals Banner */}
      {product.pending_changes && product.pending_changes.length > 0 && (
        <PendingApprovalsBanner
          productId={product.id}
          pendingChanges={product.pending_changes}
          onOpenConditionedApproval={(ch) => setSelectedConditionedChange(ch)}
          onRefresh={() => refetch()}
        />
      )}

      {/* Merged Child Relationship Notice */}
      {product.master_product_id && (
        <div className="p-4 rounded-2xl bg-slate-900/90 border border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs text-slate-300 shadow-md">
          <div className="flex items-center gap-2.5">
            <Layers className="w-5 h-5 text-indigo-400 shrink-0" />
            <div>
              <span className="font-semibold text-white">Internal Fulfillment Source: </span>
              <span>This product is routed as a supplier fallback for Master Card </span>
              <strong className="text-indigo-300 font-bold">
                {product.master_product_name || `Master #${product.master_product_id}`}
              </strong>.
              <span className="text-slate-400 block sm:inline sm:ml-1">Hidden from storefront catalog presentation.</span>
            </div>
          </div>
          <Link href={`/products/${product.master_product_id}`} className="shrink-0">
            <Button variant="outline" size="sm" className="text-xs border-indigo-800/80 text-indigo-200 hover:text-white">
              View Master Card
            </Button>
          </Link>
        </div>
      )}

      {/* Master Product Fulfillment Sources & Waterfall Routing Manager */}
      {product.is_master && (
        <MasterRoutingManager
          masterProductId={product.id}
          onUnmergeSuccess={() => router.push("/products")}
        />
      )}

      {/* Two Column Layout: Edit Form & Pricing Summary */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Left 2 Columns: Product Information Form (NON-PRICE) */}
        <div className="lg:col-span-2 space-y-6">
          <ProductEditForm
            key={`${product.id}-${product.updated_at}`}
            product={product}
            categories={categories}
          />
        </div>

        {/* Right 1 Column: Pricing Summary (READ-ONLY) */}
        <div className="space-y-6">
          <Card className="border-slate-800/80 bg-slate-900/70 shadow-xl">
            <CardHeader className="border-b border-slate-800 pb-4">
              <div className="flex items-center justify-between">
                <CardTitle className="text-sm font-semibold text-white">
                  Pricing Summary
                </CardTitle>
                <Badge variant="neutral">Read-Only</Badge>
              </div>
              <CardDescription className="text-xs text-slate-400">
                Authoritative financial values computed by backend pricing rules
              </CardDescription>
            </CardHeader>

            <CardContent className="pt-6 space-y-4">
              {/* Security/Decoupling callout */}
              <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800 text-xs space-y-1.5">
                <div className="flex items-center gap-1.5 font-medium text-slate-200">
                  <Info className="w-4 h-4 text-emerald-400 shrink-0" />
                  <span>Separation of Concerns</span>
                </div>
                <p className="text-slate-400 text-[11px] leading-relaxed">
                  Price cannot be edited here. To set manual price overrides or view expected profit margins, open this product in the Pricing Engine.
                </p>
              </div>

              {/* Price Figures */}
              <div className="space-y-3">
                <div className="flex items-center justify-between py-2 border-b border-slate-800/60 text-xs">
                  <span className="text-slate-400">Current Selling Price</span>
                  <span className="text-base font-bold text-emerald-400">
                    {formatMoney(product.customer_price, product.currency)}
                  </span>
                </div>

                <div className="flex items-center justify-between py-2 border-b border-slate-800/60 text-xs">
                  <span className="text-slate-400">Previous / Original Price</span>
                  {product.original_price && parseFloat(product.original_price) > 0 ? (
                    <span className="font-medium text-slate-400 line-through">
                      {formatMoney(product.original_price, product.currency)}
                    </span>
                  ) : (
                    <span className="text-slate-500 italic">Not set (no strikethrough)</span>
                  )}
                </div>

                <div className="flex items-center justify-between py-2 border-b border-slate-800/60 text-xs">
                  <span className="text-slate-400">Supplier Procurement Cost</span>
                  <span className="font-medium text-slate-200">
                    {formatMoney(product.supplier_cost, product.currency)}
                  </span>
                </div>

                {product.suggested_price && (
                  <div className="flex items-center justify-between py-2 border-b border-slate-800/60 text-xs">
                    <span className="text-slate-400">Suggested Formula Price</span>
                    <span className="font-medium text-slate-300">
                      {formatMoney(product.suggested_price, product.currency)}
                    </span>
                  </div>
                )}

                {breakdown && (
                  <>
                    <div className="flex items-center justify-between py-2 border-b border-slate-800/60 text-xs">
                      <span className="text-slate-400">Expected Profit</span>
                      <span className="font-semibold text-emerald-400">
                        {formatMoney(breakdown.expected_profit_egp, "EGP")}
                      </span>
                    </div>

                    <div className="flex items-center justify-between py-2 border-b border-slate-800/60 text-xs">
                      <span className="text-slate-400">Profit Margin</span>
                      <span className="font-semibold text-emerald-400">
                        {formatPercent(breakdown.profit_margin_pct)}
                      </span>
                    </div>

                    <div className="flex items-center justify-between py-2 border-b border-slate-800/60 text-xs">
                      <span className="text-slate-400">Pricing Mode</span>
                      {breakdown.override_active ? (
                        <Badge variant="warning">Active Override</Badge>
                      ) : (
                        <Badge variant="neutral">Formula Driven</Badge>
                      )}
                    </div>

                    <div className="flex items-center justify-between py-2 border-b border-slate-800/60 text-xs">
                      <span className="text-slate-400">Profitability Status</span>
                      {breakdown.is_profitable ? (
                        <Badge variant="success">Profitable</Badge>
                      ) : (
                        <Badge variant="danger">Unprofitable</Badge>
                      )}
                    </div>
                  </>
                )}
              </div>

              {/* Action Link */}
              <div className="pt-2">
                <Link href={`/pricing?product_id=${product.id}`} className="w-full block">
                  <Button variant="outline" className="w-full justify-center gap-2 text-emerald-400 border-emerald-900/60 hover:bg-emerald-950/30">
                    <DollarSign className="w-4 h-4" />
                    <span>Manage Pricing in Pricing Engine</span>
                    <ExternalLink className="w-3.5 h-3.5 ml-1" />
                  </Button>
                </Link>
              </div>
            </CardContent>
          </Card>
        </div>
      </div>

      {/* Archive Product Confirmation Dialog */}
      <Dialog
        isOpen={isArchiveOpen}
        onClose={() => setIsArchiveOpen(false)}
        title="Archive Product"
        description={`Confirm archiving for "${product.custom_name || product.name}".`}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setIsArchiveOpen(false)}
              disabled={archiveMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="danger"
              onClick={() => archiveMutation.mutate()}
              loading={archiveMutation.isPending}
            >
              Archive Product
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-4 rounded-xl bg-amber-950/30 border border-amber-800/60 text-xs text-amber-200 space-y-2">
            <div className="flex items-center gap-2 font-semibold">
              <ShieldAlert className="w-4 h-4 text-amber-400 shrink-0" />
              <span>Safe Archival Notice</span>
            </div>
            <p>
              This operation marks the product as inactive and hides it from the store catalog.
              All existing orders, customer records, and financial transaction histories remain safe and intact.
            </p>
          </div>
          <p className="text-xs text-slate-400">
            Are you sure you want to proceed with archiving this product?
          </p>
        </div>
      </Dialog>

      {/* Conditioned Approval Modal */}
      <ConditionedApprovalModal
        isOpen={!!selectedConditionedChange}
        onClose={() => setSelectedConditionedChange(null)}
        change={selectedConditionedChange}
        categories={categories}
        onSuccess={() => refetch()}
      />
    </div>
  );
}
