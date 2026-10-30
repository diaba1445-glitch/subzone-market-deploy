"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getProducts,
  createProduct,
  updateProduct,
  archiveProduct,
  reorderProductPosition,
  reorderProducts,
  CreateProductPayload,
} from "@/lib/api/products";
import { getCatalogChanges } from "@/lib/api/approvals";
import { getCategories } from "@/lib/api/categories";
import { getProviders } from "@/lib/api/providers";
import { AdminProductListItem, CatalogChange } from "@/types/models";
import { ApiError } from "@/lib/api/client";
import { formatMoney } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { ConditionedApprovalModal } from "@/components/approvals/ConditionedApprovalModal";
import { TodaysPickManagerModal } from "@/components/products/TodaysPickManagerModal";
import { MergeProductsModal } from "@/components/products/MergeProductsModal";
import { VisualMerchandiserBoard } from "@/components/products/VisualMerchandiserBoard";
import { ImageUploadInput } from "@/components/ui/ImageUploadInput";
import { normalizeUploadUrl } from "@/lib/marketImages";
import {
  Package,
  Plus,
  Search,
  RefreshCw,
  Archive,
  DollarSign,
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Edit3,
  ArrowUp,
  ArrowDown,
  ListOrdered,
  LayoutGrid,
  Layers,
  Hash,
  Eye,
  EyeOff,
  CheckCircle,
  XCircle,
  Zap,
  AlertCircle,
  Wallet,
  Sparkles,
  Star,
  StarOff,
  CheckCheck,
  Sliders,
  Loader2,
} from "lucide-react";

export default function ProductsPage() {
  const router = useRouter();
  const queryClient = useQueryClient();

  // View mode: Visual Cards (Interactive Merchandiser) vs Table (Storefront / Inventory)
  const [viewMode, setViewMode] = useState<"visual" | "storefront" | "inventory">("visual");

  // Filters and pagination state
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(100);
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [categoryId, setCategoryId] = useState<number | undefined>(undefined);
  const [providerId, setProviderId] = useState<number | undefined>(undefined);
  const [isActiveFilter, setIsActiveFilter] = useState<boolean | undefined>(undefined);
  const [storeVisibleFilter, setStoreVisibleFilter] = useState<boolean | undefined>(undefined);
  const [availabilityFilter, setAvailabilityFilter] = useState<boolean | undefined>(undefined);
  const [purchasableOnlyFilter, setPurchasableOnlyFilter] = useState<boolean | undefined>(undefined);
  const [isFeaturedFilter, setIsFeaturedFilter] = useState<boolean | undefined>(undefined);
  const [hasPendingApprovalFilter, setHasPendingApprovalFilter] = useState<boolean | undefined>(undefined);

  // Debounce search input
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search);
      setPage(1);
    }, 350);
    return () => clearTimeout(timer);
  }, [search]);

  // Modals state
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [isTodaysPickOpen, setIsTodaysPickOpen] = useState(false);
  const [conditionedModalChange, setConditionedModalChange] = useState<CatalogChange | null>(null);
  const [loadingApprovalId, setLoadingApprovalId] = useState<number | null>(null);
  const [archivingProduct, setArchivingProduct] = useState<AdminProductListItem | null>(null);
  const [jumpProduct, setJumpProduct] = useState<AdminProductListItem | null>(null);
  const [jumpPositionInput, setJumpPositionInput] = useState<string>("");

  // Multi-selection state for Product Grouping / Merge (Phase 4)
  const [selectedProductIds, setSelectedProductIds] = useState<number[]>([]);
  const [isMergeModalOpen, setIsMergeModalOpen] = useState(false);

  // Create product form state
  const [createName, setCreateName] = useState("");
  const [createCustomName, setCreateCustomName] = useState("");
  const [createSupplierCost, setCreateSupplierCost] = useState("");
  const [createCustomerPrice, setCreateCustomerPrice] = useState("");
  const [createOriginalPrice, setCreateOriginalPrice] = useState("");
  const [createCategoryId, setCreateCategoryId] = useState<number | undefined>(undefined);
  const [createProviderId, setCreateProviderId] = useState<number | undefined>(undefined);
  const [createPurchaseMode, setCreatePurchaseMode] = useState<"DIRECT" | "SUPPORT_ASSISTED">("DIRECT");
  const [createSupportPurchaseStatus, setCreateSupportPurchaseStatus] = useState<"AVAILABLE" | "SOLD_OUT">("AVAILABLE");
  const [createDescription, setCreateDescription] = useState("");
  const [createBroadcastImageUrl, setCreateBroadcastImageUrl] = useState("");
  const [createStoreVisible, setCreateStoreVisible] = useState(true);
  const [createIsActive, setCreateIsActive] = useState(true);
  const [createFulfillmentSource, setCreateFulfillmentSource] = useState<"SUPPLIER" | "OWN_STOCK">("SUPPLIER");
  const [createOwnStockDeliveryTemplate, setCreateOwnStockDeliveryTemplate] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  // 1. Fetch Categories
  const { data: categories = [] } = useQuery({
    queryKey: ["categories"],
    queryFn: getCategories,
  });

  // 2. Fetch Providers
  const { data: providers = [] } = useQuery({
    queryKey: ["providers"],
    queryFn: getProviders,
  });

  // 3. Fetch Products with server-side pagination and filters
  const {
    data: productsData,
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: [
      "products",
      page,
      pageSize,
      debouncedSearch,
      categoryId,
      providerId,
      isActiveFilter,
      storeVisibleFilter,
      availabilityFilter,
      purchasableOnlyFilter,
      isFeaturedFilter,
      hasPendingApprovalFilter,
      viewMode,
    ],
    queryFn: () =>
      getProducts({
        page,
        page_size: pageSize,
        search: debouncedSearch || undefined,
        category_id: categoryId,
        provider_id: providerId,
        is_active: isActiveFilter,
        store_visible: storeVisibleFilter,
        availability: availabilityFilter,
        purchasable_only: purchasableOnlyFilter,
        is_featured: isFeaturedFilter,
        has_pending_approval: hasPendingApprovalFilter,
        sort_by: "display_order",
        sort_dir: "asc",
      }),
  });

  // 4. Create Product Mutation
  const createMutation = useMutation({
    mutationFn: (payload: CreateProductPayload) => createProduct(payload),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setIsCreateOpen(false);
      resetCreateForm();
      if (created.fulfillment_source === "OWN_STOCK") {
        router.push(`/products/${created.id}`);
        return;
      }
      setSuccessMessage("Product created successfully.");
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | undefined;
      setFormError(detail?.message || err.message || "Failed to create product.");
    },
  });

  // 5. Archive Product Mutation
  const archiveMutation = useMutation({
    mutationFn: (id: number) => archiveProduct(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setArchivingProduct(null);
      setSuccessMessage("Product archived successfully.");
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      alert((err as ApiError)?.message || "Failed to archive product.");
    },
  });

  // 6. Single Reorder Mutation
  const reorderMutation = useMutation({
    mutationFn: ({ id, newPosition, providerId }: { id: number; newPosition: number; providerId?: number }) =>
      reorderProductPosition(id, newPosition, providerId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setJumpProduct(null);
      setSuccessMessage("Store display order updated successfully.");
      setTimeout(() => setSuccessMessage(null), 3000);
    },
    onError: (err: ApiError) => {
      alert((err as ApiError)?.message || "Failed to reorder product.");
    },
  });

  // 7. Toggle Today's Pick (Featured) Mutation
  const toggleFeatureMutation = useMutation({
    mutationFn: ({ id, is_featured }: { id: number; is_featured: boolean }) =>
      updateProduct(id, { is_featured }),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["product"] });
      setSuccessMessage(
        variables.is_featured
          ? "Added product to Today's Pick group!"
          : "Removed product from Today's Pick group."
      );
      setTimeout(() => setSuccessMessage(null), 3500);
    },
    onError: (err: ApiError) => {
      alert(err.message || "Failed to update Today's Pick status.");
    },
  });

  // 8. Batch Reorder Mutation (Drag and Drop sequence updates)
  const batchReorderMutation = useMutation({
    mutationFn: (items: { id: number; display_order: number }[]) => reorderProducts(items),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setSuccessMessage("Storefront order saved successfully.");
      setTimeout(() => setSuccessMessage(null), 3000);
    },
    onError: (err: ApiError) => {
      alert((err as ApiError)?.message || "Failed to update store order.");
    },
  });

  // 9. Visibility Toggle Mutation
  const updateVisibilityMutation = useMutation({
    mutationFn: ({
      id,
      store_visible,
      display_order,
    }: {
      id: number;
      store_visible: boolean;
      display_order?: number;
    }) => updateProduct(id, { store_visible, display_order }),
    onSuccess: (_, variables) => {
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setSuccessMessage(
        variables.store_visible
          ? "Product published to storefront!"
          : "Product hidden from storefront."
      );
      setTimeout(() => setSuccessMessage(null), 3000);
    },
    onError: (err: ApiError) => {
      alert((err as ApiError)?.message || "Failed to update store visibility.");
    },
  });

  // Open Conditioned Approval for a product
  const handleOpenApprovalForProduct = async (p: AdminProductListItem) => {
    try {
      setLoadingApprovalId(p.id);
      const changes = await getCatalogChanges({ product_id: p.id, page: 1, page_size: 1 });
      if (changes && changes.length > 0) {
        setConditionedModalChange(changes[0]);
      } else {
        alert(`No pending catalog proposals found for "${p.custom_name || p.name}".`);
      }
    } catch (err: any) {
      alert(err.message || "Failed to load approval details.");
    } finally {
      setLoadingApprovalId(null);
    }
  };

  const resetCreateForm = () => {
    setCreateName("");
    setCreateCustomName("");
    setCreateSupplierCost("");
    setCreateCustomerPrice("");
    setCreateOriginalPrice("");
    setCreateCategoryId(undefined);
    setCreateProviderId(undefined);
    setCreatePurchaseMode("DIRECT");
    setCreateSupportPurchaseStatus("AVAILABLE");
    setCreateDescription("");
    setCreateBroadcastImageUrl("");
    setCreateStoreVisible(true);
    setCreateIsActive(true);
    setCreateFulfillmentSource("SUPPLIER");
    setCreateOwnStockDeliveryTemplate("");
    setFormError(null);
  };

  const handleOpenCreate = () => {
    resetCreateForm();
    setIsCreateOpen(true);
  };

  const handleCreateSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!createName.trim()) {
      setFormError("Product name is required.");
      return;
    }
    const cost = createPurchaseMode === "SUPPORT_ASSISTED" ? 0 : parseFloat(createSupplierCost);
    const price = parseFloat(createCustomerPrice);
    const parsedOriginal = createOriginalPrice.trim() !== "" ? parseFloat(createOriginalPrice.trim()) : null;
    if (createPurchaseMode === "DIRECT" && (isNaN(cost) || cost <= 0)) {
      setFormError("Valid supplier cost greater than 0 is required.");
      return;
    }
    if (isNaN(price) || price <= 0) {
      setFormError("Valid customer price greater than 0 is required.");
      return;
    }

    setFormError(null);
    createMutation.mutate({
      name: createName.trim(),
      custom_name: createCustomName.trim() ? createCustomName.trim() : undefined,
      supplier_cost: createPurchaseMode === "SUPPORT_ASSISTED" ? "0" : createSupplierCost.trim(),
      customer_price: createCustomerPrice.trim(),
      original_price: parsedOriginal !== null && !isNaN(parsedOriginal) && parsedOriginal > 0 ? parsedOriginal : undefined,
      category_id: createCategoryId ? Number(createCategoryId) : undefined,
      provider_id: createPurchaseMode === "SUPPORT_ASSISTED" || !createProviderId
        ? undefined
        : Number(createProviderId),
      description: createDescription.trim() ? createDescription.trim() : undefined,
      broadcast_image_url: createBroadcastImageUrl.trim() ? normalizeUploadUrl(createBroadcastImageUrl.trim()) : undefined,
      store_visible: createStoreVisible,
      is_active: createIsActive,
      purchase_mode: createPurchaseMode,
      support_purchase_status: createSupportPurchaseStatus,
      fulfillment_source: createPurchaseMode === "SUPPORT_ASSISTED" ? "SUPPLIER" : createFulfillmentSource,
      own_stock_delivery_template: createOwnStockDeliveryTemplate.trim() || undefined,
      currency: "EGP",
    });
  };

  const handleMoveProduct = (p: AdminProductListItem, delta: number) => {
    const currentIndex = products.findIndex((item) => item.id === p.id);
    if (currentIndex === -1) return;
    const targetPos = currentIndex + 1 + delta;
    if (targetPos < 1 || targetPos > totalProducts) return;
    reorderMutation.mutate({ id: p.id, newPosition: targetPos, providerId });
  };

  const handleOpenJump = (p: AdminProductListItem, currentRank: number) => {
    setJumpProduct(p);
    setJumpPositionInput(String(currentRank));
  };

  const handleConfirmJump = (e: React.FormEvent) => {
    e.preventDefault();
    if (!jumpProduct) return;
    const target = parseInt(jumpPositionInput, 10);
    if (isNaN(target) || target < 1 || target > totalProducts) {
      alert(`Please enter a valid position between 1 and ${totalProducts}.`);
      return;
    }
    reorderMutation.mutate({ id: jumpProduct.id, newPosition: target, providerId });
  };

  const products = productsData?.items || [];
  const totalProducts = productsData?.total || 0;
  const totalPages = productsData?.pages || productsData?.total_pages || 1;
  const availableCount = productsData?.available_count ?? 0;
  const outOfStockCount = productsData?.out_of_stock_count ?? 0;
  const balancePurchasableCount = productsData?.balance_purchasable_count ?? 0;
  const featuredCount = productsData?.featured_count ?? 0;
  const pendingApprovalsCount = productsData?.pending_approvals_count ?? 0;
  const providerBalances = productsData?.provider_balances ?? {};

  const getProviderName = (pId: number) => {
    const prov = providers.find((pr) => pr.id === pId);
    return prov ? prov.name : `Provider #${pId}`;
  };

  return (
    <div className="space-y-6">
      {/* Header Banner with Mode Toggle */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 p-6 rounded-2xl bg-gradient-to-r from-[#0d111a] via-[#0f1424] to-indigo-950/30 border border-indigo-900/30 shadow-2xl">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-indigo-400">
              Catalog Management
            </span>
            <Badge variant="neutral">Multi-Provider Unified</Badge>
          </div>
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-white flex items-center gap-2.5">
            <Package className="w-6 h-6 text-indigo-400" />
            <span>Product Catalog</span>
          </h1>
          <p className="text-xs sm:text-sm text-slate-400">
            Unified catalog across InsightX Store, Reseller API, and custom offerings. View stock status, capacity, and storefront ordering.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {/* Today's Pick Manager Shortcut */}
          <Button
            type="button"
            variant="outline"
            onClick={() => setIsTodaysPickOpen(true)}
            className="gap-1.5 border-amber-500/40 bg-amber-950/20 hover:bg-amber-950/40 text-amber-300 text-xs shadow-md shadow-amber-950/20 shrink-0"
          >
            <Sparkles className="w-3.5 h-3.5 text-amber-400" />
            <span>Today&apos;s Pick Manager ({featuredCount})</span>
          </Button>

          {/* Pending Approvals Shortcut */}
          {pendingApprovalsCount > 0 && (
            <Link href="/approvals">
              <Button
                variant="outline"
                className="gap-1.5 border-amber-500/40 bg-amber-950/30 text-amber-300 hover:bg-amber-900/40 text-xs shrink-0"
              >
                <CheckCheck className="w-3.5 h-3.5" />
                <span>{pendingApprovalsCount} Approvals</span>
              </Button>
            </Link>
          )}

          {/* View Mode Switch */}
          <div className="flex items-center p-1 rounded-xl bg-[#0b0e17] border border-slate-800 text-xs">
            <button
              onClick={() => setViewMode("visual")}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-medium transition-all ${
                viewMode === "visual"
                  ? "bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-md shadow-indigo-950/50 border border-indigo-500/30 font-semibold"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Sparkles className="w-3.5 h-3.5 text-amber-300" />
              <span>Visual Cards (Drag & Drop)</span>
            </button>
            <button
              onClick={() => setViewMode("storefront")}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg font-medium transition-all ${
                viewMode === "storefront" || viewMode === "inventory"
                  ? "bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-md shadow-indigo-950/50 border border-indigo-500/30 font-semibold"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <ListOrdered className="w-3.5 h-3.5" />
              <span>Table View</span>
            </button>
          </div>

          {/* Merge Products Action */}
          <Button
            type="button"
            variant="outline"
            onClick={() => setIsMergeModalOpen(true)}
            disabled={selectedProductIds.length < 2}
            className={`gap-2 shrink-0 border transition-all ${
              selectedProductIds.length >= 2
                ? "bg-gradient-to-r from-cyan-600 to-indigo-600 border-cyan-400/50 text-white shadow-lg shadow-cyan-950/40 hover:from-cyan-500 hover:to-indigo-500"
                : "border-slate-800 text-slate-500 hover:text-slate-400 cursor-not-allowed"
            }`}
            title={
              selectedProductIds.length < 2
                ? "Select 2 or more products in the table below to merge them into a single Master card"
                : `Merge ${selectedProductIds.length} selected products into a Master Card`
            }
          >
            <Layers className="w-4 h-4" />
            <span>Merge Products</span>
            {selectedProductIds.length > 0 && (
              <span className="ml-0.5 px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-white/20 text-white">
                {selectedProductIds.length}
              </span>
            )}
          </Button>

          <Button onClick={handleOpenCreate} className="gap-2 shrink-0">
            <Plus className="w-4 h-4" />
            <span>Create Product</span>
          </Button>
        </div>
      </div>

      {/* Stock & Availability Overview KPI Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3">
        {/* 1. All Products */}
        <button
          type="button"
          onClick={() => {
            setAvailabilityFilter(undefined);
            setPurchasableOnlyFilter(undefined);
            setIsFeaturedFilter(undefined);
            setHasPendingApprovalFilter(undefined);
            setPage(1);
          }}
          className={`p-4 rounded-2xl border text-left transition-all ${
            availabilityFilter === undefined && !purchasableOnlyFilter && !isFeaturedFilter && !hasPendingApprovalFilter
              ? "bg-[#0f1424] border-indigo-500/60 shadow-lg shadow-indigo-950/30 ring-1 ring-indigo-500/40"
              : "bg-[#0d111a]/80 border-slate-800/80 hover:bg-[#0f1424]/60 hover:border-slate-700"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">All Offerings</span>
            <span className="text-[10px] font-semibold text-slate-400 uppercase bg-slate-800/80 px-1.5 py-0.5 rounded border border-slate-700">
              Total
            </span>
          </div>
          <div className="text-2xl font-bold text-white mt-1.5">{totalProducts}</div>
          <span className="text-[11px] text-slate-500 block mt-0.5">Click to show all products</span>
        </button>

        {/* 2. Supplier In Stock */}
        <button
          type="button"
          onClick={() => {
            setPurchasableOnlyFilter(undefined);
            setIsFeaturedFilter(undefined);
            setHasPendingApprovalFilter(undefined);
            setAvailabilityFilter(availabilityFilter === true ? undefined : true);
            setPage(1);
          }}
          className={`p-4 rounded-2xl border text-left transition-all ${
            availabilityFilter === true && !purchasableOnlyFilter
              ? "bg-emerald-950/40 border-emerald-500/60 shadow-lg shadow-emerald-950/30 ring-1 ring-emerald-500/50"
              : "bg-[#0d111a]/80 border-slate-800/80 hover:bg-emerald-950/20 hover:border-emerald-800/40"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs text-emerald-400 font-medium flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
              <span>In Stock</span>
            </span>
            <span className="text-[10px] font-semibold text-emerald-300 uppercase bg-emerald-950/80 px-1.5 py-0.5 rounded border border-emerald-800/60">
              Supplier
            </span>
          </div>
          <div className="text-2xl font-bold text-emerald-400 mt-1.5">{availableCount}</div>
          <span className="text-[11px] text-emerald-500/80 block mt-0.5">
            {availabilityFilter === true && !purchasableOnlyFilter ? "Active filter (click to clear)" : "Click to filter in-stock only"}
          </span>
        </button>

        {/* 3. Purchasable via Balance (Source Bots) */}
        <button
          type="button"
          onClick={() => {
            setAvailabilityFilter(undefined);
            setIsFeaturedFilter(undefined);
            setHasPendingApprovalFilter(undefined);
            setPurchasableOnlyFilter(purchasableOnlyFilter ? undefined : true);
            setPage(1);
          }}
          className={`p-4 rounded-2xl border text-left transition-all ${
            purchasableOnlyFilter
              ? "bg-cyan-950/50 border-cyan-400/70 shadow-lg shadow-cyan-950/40 ring-1 ring-cyan-400/60"
              : "bg-[#0d111a]/80 border-slate-800/80 hover:bg-cyan-950/20 hover:border-cyan-800/40"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs text-cyan-400 font-medium flex items-center gap-1.5">
              <Zap className="w-3.5 h-3.5 text-cyan-400 fill-cyan-400/20" />
              <span>Bot Balance</span>
            </span>
            <span className="text-[10px] font-semibold text-cyan-300 uppercase bg-cyan-950/80 px-1.5 py-0.5 rounded border border-cyan-800/60">
              Wallets
            </span>
          </div>
          <div className="text-2xl font-bold text-cyan-400 mt-1.5">{balancePurchasableCount}</div>
          <div className="flex items-center gap-2 mt-1 text-[10px] text-slate-400 flex-wrap">
            {providerBalances.insightx && (
              <span className="bg-[#07090e] px-1 py-0.5 rounded border border-slate-800 text-slate-300">
                IX: <strong className="text-cyan-300">{providerBalances.insightx}</strong>
              </span>
            )}
            {providerBalances.reseller && (
              <span className="bg-[#07090e] px-1 py-0.5 rounded border border-slate-800 text-slate-300">
                Reseller: <strong className="text-cyan-300">{providerBalances.reseller}</strong>
              </span>
            )}
          </div>
        </button>

        {/* 4. Out of Stock / Unavailable */}
        <button
          type="button"
          onClick={() => {
            setPurchasableOnlyFilter(undefined);
            setIsFeaturedFilter(undefined);
            setHasPendingApprovalFilter(undefined);
            setAvailabilityFilter(availabilityFilter === false ? undefined : false);
            setPage(1);
          }}
          className={`p-4 rounded-2xl border text-left transition-all ${
            availabilityFilter === false && !purchasableOnlyFilter
              ? "bg-rose-950/40 border-rose-500/60 shadow-lg shadow-rose-950/30 ring-1 ring-rose-500/50"
              : "bg-[#0d111a]/80 border-slate-800/80 hover:bg-rose-950/20 hover:border-rose-800/40"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs text-rose-400 font-medium flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-rose-400" />
              <span>Out of Stock</span>
            </span>
            <span className="text-[10px] font-semibold text-rose-300 uppercase bg-rose-950/80 px-1.5 py-0.5 rounded border border-rose-800/60">
              Zero Stock
            </span>
          </div>
          <div className="text-2xl font-bold text-rose-400 mt-1.5">{outOfStockCount}</div>
          <span className="text-[11px] text-rose-500/80 block mt-0.5">
            {availabilityFilter === false && !purchasableOnlyFilter ? "Active filter (click to clear)" : "Click to filter out-of-stock only"}
          </span>
        </button>

        {/* 5. Today's Pick (Featured Showcase) */}
        <button
          type="button"
          onClick={() => {
            setAvailabilityFilter(undefined);
            setPurchasableOnlyFilter(undefined);
            setHasPendingApprovalFilter(undefined);
            setIsFeaturedFilter(isFeaturedFilter ? undefined : true);
            setPage(1);
          }}
          className={`p-4 rounded-2xl border text-left transition-all ${
            isFeaturedFilter
              ? "bg-amber-950/40 border-amber-500/60 shadow-lg shadow-amber-950/30 ring-1 ring-amber-500/50"
              : "bg-[#0d111a]/80 border-slate-800/80 hover:bg-amber-950/20 hover:border-amber-800/40"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs text-amber-300 font-medium flex items-center gap-1.5">
              <Sparkles className="w-3.5 h-3.5 text-amber-400" />
              <span>Today&apos;s Pick</span>
            </span>
            <span className="text-[10px] font-semibold text-amber-300 uppercase bg-amber-950/80 px-1.5 py-0.5 rounded border border-amber-800/60 font-mono">
              Banner
            </span>
          </div>
          <div className="text-2xl font-bold text-amber-300 mt-1.5">{featuredCount}</div>
          <div className="flex items-center justify-between mt-1">
            <span className="text-[11px] text-amber-400/80">
              {isFeaturedFilter ? "Filtered" : "Click to filter"}
            </span>
            <span
              onClick={(e) => {
                e.stopPropagation();
                setIsTodaysPickOpen(true);
              }}
              className="text-[10px] font-semibold text-amber-300 underline hover:text-white cursor-pointer"
            >
              Preview →
            </span>
          </div>
        </button>

        {/* 6. Pending Approvals */}
        <button
          type="button"
          onClick={() => {
            setAvailabilityFilter(undefined);
            setPurchasableOnlyFilter(undefined);
            setIsFeaturedFilter(undefined);
            setHasPendingApprovalFilter(hasPendingApprovalFilter ? undefined : true);
            setPage(1);
          }}
          className={`p-4 rounded-2xl border text-left transition-all ${
            hasPendingApprovalFilter
              ? "bg-indigo-950/50 border-indigo-400/70 shadow-lg shadow-indigo-950/40 ring-1 ring-indigo-400/60"
              : "bg-[#0d111a]/80 border-slate-800/80 hover:bg-indigo-950/20 hover:border-indigo-800/40"
          }`}
        >
          <div className="flex items-center justify-between">
            <span className="text-xs text-indigo-300 font-medium flex items-center gap-1.5">
              <AlertTriangle className="w-3.5 h-3.5 text-indigo-400" />
              <span>Approvals</span>
            </span>
            <span className="text-[10px] font-semibold text-indigo-300 uppercase bg-indigo-950/80 px-1.5 py-0.5 rounded border border-indigo-800/60 font-mono">
              Staged
            </span>
          </div>
          <div className="text-2xl font-bold text-indigo-300 mt-1.5">{pendingApprovalsCount}</div>
          <div className="flex items-center justify-between mt-1">
            <span className="text-[11px] text-indigo-400/80">
              {hasPendingApprovalFilter ? "Filtered" : "Click to filter"}
            </span>
            <Link
              href="/approvals"
              onClick={(e) => e.stopPropagation()}
              className="text-[10px] font-semibold text-indigo-300 underline hover:text-white cursor-pointer"
            >
              Review →
            </Link>
          </div>
        </button>
      </div>

      {/* Success Notification */}
      {successMessage && (
        <Alert variant="success" className="animate-in fade-in duration-200">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-400" />
            <span>{successMessage}</span>
          </div>
        </Alert>
      )}

      {/* Filter and Search Bar */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3">
        {/* Search */}
        <div className="relative lg:col-span-2">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-500" />
          <input
            type="text"
            placeholder="Search product, supplier ID..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full pl-9 pr-4 py-2 bg-[#0b0e17] border border-slate-800/90 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-colors"
          />
        </div>

        {/* Provider Filter */}
        <div>
          <select
            value={providerId ?? ""}
            onChange={(e) => {
              setProviderId(e.target.value ? Number(e.target.value) : undefined);
              setPage(1);
            }}
            className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800/90 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
          >
            <option value="">All Providers ({providers.length})</option>
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>

        {/* Category Filter */}
        <div>
          <select
            value={categoryId ?? ""}
            onChange={(e) => {
              setCategoryId(e.target.value ? Number(e.target.value) : undefined);
              setPage(1);
            }}
            className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800/90 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
          >
            <option value="">All Categories ({categories.length})</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>

        {/* Availability / Stock Filter */}
        <div>
          <select
            value={
              purchasableOnlyFilter
                ? "purchasable"
                : availabilityFilter === undefined
                ? ""
                : availabilityFilter
                ? "true"
                : "false"
            }
            onChange={(e) => {
              const val = e.target.value;
              if (val === "purchasable") {
                setPurchasableOnlyFilter(true);
                setAvailabilityFilter(undefined);
              } else if (val === "true") {
                setAvailabilityFilter(true);
                setPurchasableOnlyFilter(undefined);
              } else if (val === "false") {
                setAvailabilityFilter(false);
                setPurchasableOnlyFilter(undefined);
              } else {
                setAvailabilityFilter(undefined);
                setPurchasableOnlyFilter(undefined);
              }
              setPage(1);
            }}
            className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800/90 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
          >
            <option value="">All Stock Statuses</option>
            <option value="purchasable">⚡ Purchasable via Balance ({balancePurchasableCount})</option>
            <option value="true">🟢 In Stock (Supplier) ({availableCount})</option>
            <option value="false">❌ Out of Stock ({outOfStockCount})</option>
          </select>
        </div>

        {/* Store Visibility Filter */}
        <div>
          <select
            value={storeVisibleFilter === undefined ? "" : storeVisibleFilter ? "true" : "false"}
            onChange={(e) => {
              setStoreVisibleFilter(
                e.target.value === "" ? undefined : e.target.value === "true"
              );
              setPage(1);
            }}
            className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800/90 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
          >
            <option value="">All Visibility States</option>
            <option value="true">Visible in Store Only</option>
            <option value="false">Hidden from Store Only</option>
          </select>
        </div>
      </div>

      {/* Mode Banner Description */}
      {viewMode === "storefront" && (
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 p-3.5 rounded-xl bg-indigo-950/25 border border-indigo-800/40 text-xs text-indigo-200">
          <div className="flex items-center gap-2.5">
            <ListOrdered className="w-4 h-4 text-indigo-400 shrink-0" />
            <span>
              <strong>Storefront Sequence Mode:</strong> Products are listed in their canonical store display sequence across all providers. Visible products appear first (#1..#N); hidden offerings are placed at the bottom.
            </span>
          </div>
          <div className="flex items-center gap-3 shrink-0 font-mono text-[11px]">
            <span className="text-cyan-400 font-semibold">⚡ {balancePurchasableCount} Purchasable via Balance</span>
            <span className="text-slate-600">•</span>
            <span className="text-emerald-400">🟢 {availableCount} In Stock</span>
            <span className="text-slate-600">•</span>
            <span className="text-rose-400">❌ {outOfStockCount} Out of Stock</span>
          </div>
        </div>
      )}

      {/* Main Content Area */}
      {isLoading ? (
        <Card className="border-slate-800/80 bg-slate-900/60 p-6 space-y-4">
          <Skeleton className="h-8 w-full rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
        </Card>
      ) : isError ? (
        <Card className="border-red-900/40 bg-red-950/20 p-6">
          <div className="flex flex-col sm:flex-row items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <AlertTriangle className="w-6 h-6 text-red-400 shrink-0" />
              <div>
                <h3 className="text-sm font-semibold text-red-200">Failed to load products</h3>
                <p className="text-xs text-red-300/80">{(error as ApiError)?.message || "A network or server error occurred."}</p>
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => refetch()} className="gap-2">
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Retry</span>
            </Button>
          </div>
        </Card>
      ) : products.length === 0 ? (
        <EmptyState
          icon={<Package className="w-10 h-10 text-emerald-400" />}
          title={debouncedSearch || categoryId || providerId || availabilityFilter !== undefined ? "No matching products found" : "No products in catalog"}
          description={
            debouncedSearch || categoryId || providerId || availabilityFilter !== undefined
              ? "Try adjusting your search criteria or clearing your stock/provider filters."
              : "Create your first product or approve pending catalog offerings to begin selling."
          }
          action={
            !debouncedSearch && !categoryId && !providerId && availabilityFilter === undefined ? (
              <Button onClick={handleOpenCreate} className="gap-2 mt-4">
                <Plus className="w-4 h-4" />
                <span>Create Product</span>
              </Button>
            ) : (
              <Button
                variant="outline"
                onClick={() => {
                  setSearch("");
                  setDebouncedSearch("");
                  setCategoryId(undefined);
                  setProviderId(undefined);
                  setAvailabilityFilter(undefined);
                  setIsActiveFilter(undefined);
                  setStoreVisibleFilter(undefined);
                  setPage(1);
                }}
                className="gap-2 mt-4"
              >
                <span>Clear All Filters</span>
              </Button>
            )
          }
        />
      ) : (
        <>
          {/* Active Selection Banner for Product Grouping */}
          {selectedProductIds.length > 0 && (
            <div className="p-3.5 rounded-xl bg-gradient-to-r from-cyan-950/40 via-indigo-950/30 to-slate-900 border border-cyan-800/50 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs text-cyan-200 shadow-lg">
              <div className="flex items-center gap-2.5">
                <Layers className="w-4 h-4 text-cyan-400 shrink-0" />
                <div>
                  <span className="font-bold text-white">{selectedProductIds.length} product(s) selected. </span>
                  {selectedProductIds.length < 2 ? (
                    <span className="text-cyan-300/80">Select at least 2 compatible products to combine into a Master Card.</span>
                  ) : (
                    <span className="text-emerald-300 font-medium">Ready to merge with automatic waterfall routing failover.</span>
                  )}
                </div>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                {selectedProductIds.length >= 2 && (
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => setIsMergeModalOpen(true)}
                    className="bg-cyan-600 hover:bg-cyan-500 text-white text-xs h-7 px-3 font-semibold shadow-md"
                  >
                    <Layers className="w-3.5 h-3.5 mr-1" />
                    <span>Merge Selected ({selectedProductIds.length})</span>
                  </Button>
                )}
                <button
                  type="button"
                  onClick={() => setSelectedProductIds([])}
                  className="text-xs text-slate-400 hover:text-white underline px-1"
                >
                  Clear Selection
                </button>
              </div>
            </div>
          )}

          {viewMode === "visual" ? (
            <VisualMerchandiserBoard
              products={products}
              categories={categories}
              providers={providers}
              selectedProductIds={selectedProductIds}
              onToggleSelectProduct={(id) => {
                setSelectedProductIds((prev) =>
                  prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
                );
              }}
              onToggleFeatured={(product) => {
                toggleFeatureMutation.mutate({
                  id: product.id,
                  is_featured: !product.is_featured,
                });
              }}
              onToggleVisibility={async (product, newVisible, newOrder) => {
                await updateVisibilityMutation.mutateAsync({
                  id: product.id,
                  store_visible: newVisible,
                  display_order: newOrder,
                });
              }}
              onReorder={async (items) => {
                await batchReorderMutation.mutateAsync(items);
              }}
              onOpenApproval={handleOpenApprovalForProduct}
              onMoveSinglePosition={(product, delta) => handleMoveProduct(product, delta)}
              isReordering={batchReorderMutation.isPending || updateVisibilityMutation.isPending}
            />
          ) : (
            <Card className="border-slate-800/80 bg-[#0d111a]/85 overflow-hidden shadow-2xl backdrop-blur-md">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs sm:text-sm">
                <thead className="bg-[#07090e]/80 text-slate-400 uppercase text-[10px] tracking-wider border-b border-slate-800">
                  <tr>
                    {/* Multi-select checkbox column */}
                    <th className="px-3 py-3.5 font-medium w-10 text-center">
                      <input
                        type="checkbox"
                        aria-label="Select all products on page"
                        checked={
                          products.length > 0 &&
                          products.every((p) => selectedProductIds.includes(p.id))
                        }
                        onChange={(e) => {
                          if (e.target.checked) {
                            const ids = products.map((p) => p.id);
                            setSelectedProductIds(Array.from(new Set([...selectedProductIds, ...ids])));
                          } else {
                            const pageIds = new Set(products.map((p) => p.id));
                            setSelectedProductIds(selectedProductIds.filter((id) => !pageIds.has(id)));
                          }
                        }}
                        className="rounded border-slate-700 bg-slate-900 text-indigo-500 focus:ring-indigo-500 cursor-pointer"
                      />
                    </th>
                    {viewMode === "storefront" && (
                      <th className="px-4 py-3.5 font-medium w-16 text-center">Store Pos</th>
                    )}
                    <th className="px-5 py-3.5 font-medium">Product</th>
                    <th className="px-4 py-3.5 font-medium">Provider / Process</th>
                    <th className="px-4 py-3.5 font-medium">Category</th>
                    <th className="px-4 py-3.5 font-medium">Customer Price</th>
                    <th className="px-4 py-3.5 font-medium">Stock Status</th>
                    {viewMode === "inventory" && (
                      <th className="px-4 py-3.5 font-medium">Pricing Mode</th>
                    )}
                    <th className="px-4 py-3.5 font-medium">Store Visibility</th>
                    <th className="px-5 py-3.5 font-medium text-right">Actions</th>
                  </tr>
                </thead>
              <tbody className="divide-y divide-slate-800/60 text-slate-300">
                {products.map((p, idx) => {
                  const category = categories.find((c) => c.id === p.category_id);
                  const isOverridden = p.has_price_override;
                  const currentRank = (page - 1) * pageSize + idx + 1;
                  const isFirst = currentRank === 1;
                  const isLast = currentRank === totalProducts;
                  const isFirstHidden = !p.store_visible && (idx === 0 || products[idx - 1]?.store_visible === true);

                  return (
                    <React.Fragment key={p.id}>
                      {/* Divider when transitioning to hidden products placed at the bottom */}
                      {isFirstHidden && (
                        <tr key={`hidden-divider-${p.id}`} className="bg-[#0b0e17] border-y-2 border-slate-800">
                          <td colSpan={viewMode === "storefront" ? 9 : 8} className="px-5 py-2.5">
                            <div className="flex items-center justify-between text-xs text-slate-400">
                              <div className="flex items-center gap-2 font-medium">
                                <EyeOff className="w-4 h-4 text-slate-500 shrink-0" />
                                <span className="text-slate-200 font-semibold">Hidden Products (At Bottom of Catalog)</span>
                                <span className="text-[11px] text-slate-500 hidden sm:inline">
                                  — These products are not visible in store and kept at the bottom so they do not interrupt visible storefront sequence.
                                </span>
                              </div>
                              <span className="text-[10px] font-mono uppercase bg-slate-800 px-2 py-0.5 rounded border border-slate-700 text-slate-300">
                                Off Store
                              </span>
                            </div>
                          </td>
                        </tr>
                      )}

                      <tr className="hover:bg-indigo-950/15 transition-colors">
                        {/* Selection Checkbox */}
                        <td className="px-3 py-4 text-center">
                          <input
                            type="checkbox"
                            aria-label={`Select ${p.name}`}
                            checked={selectedProductIds.includes(p.id)}
                            onChange={(e) => {
                              if (e.target.checked) {
                                setSelectedProductIds([...selectedProductIds, p.id]);
                              } else {
                                setSelectedProductIds(selectedProductIds.filter((id) => id !== p.id));
                              }
                            }}
                            className="rounded border-slate-700 bg-slate-900 text-indigo-500 focus:ring-indigo-500 cursor-pointer"
                          />
                        </td>

                        {/* Storefront Rank Column */}
                        {viewMode === "storefront" && (
                          <td className="px-4 py-4 text-center">
                            {p.store_visible ? (
                              <span className="inline-flex items-center justify-center min-w-7 px-2 py-1 rounded-lg text-xs font-bold bg-indigo-500/15 text-indigo-300 border border-indigo-500/30 shadow-sm shadow-indigo-950/30">
                                #{currentRank}
                              </span>
                            ) : (
                              <span className="inline-flex items-center justify-center min-w-7 px-1.5 py-0.5 rounded text-[10px] font-semibold bg-slate-800/80 text-slate-400 border border-slate-700" title="Hidden from storefront sequence">
                                Hidden
                              </span>
                            )}
                          </td>
                        )}

                        {/* Product Name & Subtitle */}
                        <td className="px-5 py-4">
                          <div className="space-y-1">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <Link
                                href={`/products/${p.id}`}
                                className="font-medium text-slate-100 hover:text-indigo-400 transition-colors"
                              >
                                {p.custom_name || p.name}
                              </Link>
                              {p.is_master ? (
                                <Badge variant="info" className="bg-cyan-950/60 text-cyan-300 border-cyan-800/60 font-semibold text-[10px]">
                                  Merged · {p.routing_sources_count ?? 0} Sources
                                </Badge>
                              ) : p.master_product_id ? (
                                <div className="flex items-center gap-1.5 flex-wrap">
                                  <Badge variant="neutral" className="bg-slate-800 text-slate-300 border-slate-700 text-[10px]">
                                    Merged Child
                                  </Badge>
                                  <span className="text-[11px] text-slate-400">
                                    Master:{" "}
                                    <Link
                                      href={`/products/${p.master_product_id}`}
                                      className="text-indigo-400 hover:underline"
                                    >
                                      {p.master_product_name || `#${p.master_product_id}`}
                                    </Link>
                                  </span>
                                </div>
                              ) : null}
                              {p.is_featured && (
                                <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 text-[10px] font-bold" title="Featured in Mini App Today's Pick slider">
                                  <Sparkles className="w-2.5 h-2.5 text-amber-400" />
                                  <span>Today&apos;s Pick</span>
                                </span>
                              )}
                              {Boolean(p.pending_approvals_count && p.pending_approvals_count > 0) && (
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.preventDefault();
                                    e.stopPropagation();
                                    handleOpenApprovalForProduct(p);
                                  }}
                                  disabled={loadingApprovalId === p.id}
                                  className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 text-[10px] font-bold font-mono hover:bg-amber-500/30 transition-colors cursor-pointer"
                                  title="Click to review and apply Conditioned Approval"
                                >
                                  {loadingApprovalId === p.id ? (
                                    <Loader2 className="w-2.5 h-2.5 animate-spin" />
                                  ) : (
                                    <span>⚡ {p.pending_approvals_count} Pending</span>
                                  )}
                                </button>
                              )}
                            </div>
                            {p.custom_name && (
                              <span className="text-[11px] text-slate-500 block truncate max-w-xs">
                                Catalog: {p.name}
                              </span>
                            )}
                            <span className="text-[10px] font-mono text-slate-500 block">
                              ID: {p.supplier_product_id}
                            </span>
                          </div>
                        </td>

                        {/* Provider Badge */}
                        <td className="px-4 py-4">
                          {p.purchase_mode === "SUPPORT_ASSISTED" ? (
                            <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium bg-amber-950/50 text-amber-300 border border-amber-800/60">
                              Support Assisted
                            </span>
                          ) : p.is_master ? (
                            <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-semibold bg-cyan-950/60 text-cyan-300 border border-cyan-800/80">
                              Multi-Provider ({p.routing_sources_count ?? 0})
                            </span>
                          ) : (
                            <span className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium bg-slate-800/90 text-slate-300 border border-slate-700/60">
                              {getProviderName(p.provider_id)}
                            </span>
                          )}
                        </td>

                        {/* Category Badge */}
                        <td className="px-4 py-4">
                          {category ? (
                            <span className="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium bg-slate-800/90 text-slate-300 border border-slate-700/60">
                              {category.name}
                            </span>
                          ) : (
                            <span className="text-slate-500 text-xs">Uncategorized</span>
                          )}
                        </td>

                        {/* Customer Price */}
                        <td className="px-4 py-4 font-mono">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-semibold text-indigo-300">
                              {formatMoney(p.customer_price, p.currency)}
                            </span>
                            {p.original_price && parseFloat(p.original_price) > 0 && (
                              <span className="text-[11px] text-slate-500 line-through">
                                {formatMoney(p.original_price, p.currency)}
                              </span>
                            )}
                          </div>
                        </td>

                        {/* Stock Status Column */}
                        <td className="px-4 py-4">
                          {p.purchase_mode === "SUPPORT_ASSISTED" ? (
                            <div className="space-y-0.5">
                              {p.support_purchase_status === "SOLD_OUT" ? (
                                <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-rose-950/60 text-rose-400 border border-rose-800/60">
                                  <span className="w-1.5 h-1.5 rounded-full bg-rose-400" />
                                  <span>Sold Out · Support</span>
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-sky-950/60 text-sky-300 border border-sky-800/60">
                                  <span className="w-1.5 h-1.5 rounded-full bg-sky-400" />
                                  <span>Available · Support</span>
                                </span>
                              )}
                              <span className="text-[10px] text-slate-500 block">
                                Requires admin availability and provider availability; wallet ignored
                              </span>
                              {p.provider_stock !== null && p.provider_stock !== undefined && (
                                <span className="text-[10px] text-cyan-300 block">
                                  {p.is_master ? "Provider bots total" : "Provider bot stock"}: {p.provider_stock}
                                </span>
                              )}
                            </div>
                          ) : p.availability ? (
                            <div className="space-y-1">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-emerald-950/60 text-emerald-400 border border-emerald-800/60">
                                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                                  <span>In Stock</span>
                                </span>
                                {p.stock !== null && p.stock !== undefined && (
                                  <span className="text-[10px] text-slate-400 font-mono">
                                    {p.stock > 0 ? `${p.stock.toLocaleString()} units` : "Live"}
                                  </span>
                                )}
                              </div>
                              {/* Real-time Source Bot Balance Capacity */}
                              {p.balance_capacity !== null && p.balance_capacity !== undefined && (
                                <div className="flex items-center gap-1">
                                  {p.is_purchasable ? (
                                    <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-cyan-300 bg-cyan-950/60 px-2 py-0.5 rounded-md border border-cyan-800/60 shadow-sm" title="Units purchasable right now with current upstream bot balance">
                                      <Zap className="w-2.5 h-2.5 fill-cyan-400/20 text-cyan-400" />
                                      <span>{p.purchasable_quantity ?? p.balance_capacity} via balance</span>
                                    </span>
                                  ) : (
                                    <span className="inline-flex items-center gap-1 text-[10px] font-medium text-amber-400 bg-amber-950/40 px-2 py-0.5 rounded-md border border-amber-800/40" title="Source bot balance cannot cover unit cost">
                                      <AlertCircle className="w-2.5 h-2.5 text-amber-400" />
                                      <span>0 via balance (low wallet)</span>
                                    </span>
                                  )}
                                </div>
                              )}
                              {p.provider_stock !== null && p.provider_stock !== undefined && (
                                <span className="text-[10px] text-cyan-300 block">
                                  {p.is_master ? "Provider bots total" : "Provider bot stock"}: {p.provider_stock}
                                </span>
                              )}
                            </div>
                          ) : (
                            <div className="space-y-0.5">
                              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-rose-950/60 text-rose-400 border border-rose-800/60">
                                <span className="w-1.5 h-1.5 rounded-full bg-rose-400" />
                                <span>Out of Stock</span>
                              </span>
                              <span className="text-[10px] text-slate-500 block">
                                Unavailable in source bot
                              </span>
                              {p.provider_stock !== null && p.provider_stock !== undefined && (
                                <span className="text-[10px] text-cyan-300 block">
                                  {p.is_master ? "Provider bots total" : "Provider bot stock"}: {p.provider_stock}
                                </span>
                              )}
                            </div>
                          )}
                        </td>

                        {/* Pricing Mode (Inventory view) */}
                        {viewMode === "inventory" && (
                          <td className="px-4 py-4">
                            {isOverridden ? (
                              <Badge variant="warning">Price Override</Badge>
                            ) : (
                              <Badge variant="neutral">Formula Driven</Badge>
                            )}
                          </td>
                        )}

                        {/* Store Visibility */}
                        <td className="px-4 py-4">
                          {p.master_product_id ? (
                            <span className="inline-flex items-center gap-1 text-xs text-slate-400" title="Hidden from storefront as an internal fulfillment source">
                              <EyeOff className="w-3.5 h-3.5 text-slate-500" />
                              <span>Merged Child</span>
                            </span>
                          ) : p.store_visible ? (
                            <span className="inline-flex items-center gap-1 text-xs text-emerald-400 font-medium">
                              <Eye className="w-3.5 h-3.5" />
                              <span>Visible</span>
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-xs text-slate-500">
                              <EyeOff className="w-3.5 h-3.5" />
                              <span>Hidden</span>
                            </span>
                          )}
                        </td>

                        {/* Actions */}
                        <td className="px-5 py-4 text-right">
                          <div className="flex items-center justify-end gap-1.5 flex-wrap">
                            {/* Routing Manager Shortcut for Master Products */}
                            {p.is_master && (
                              <Link href={`/products/${p.id}`}>
                                <Button
                                  type="button"
                                  variant="outline"
                                  size="sm"
                                  className="h-7 px-2 text-[11px] font-semibold text-cyan-300 border-cyan-800/80 hover:bg-cyan-950/40 gap-1"
                                  title="Manage Waterfall Routing Sources"
                                >
                                  <Layers className="w-3 h-3 text-cyan-400" />
                                  <span>Routing</span>
                                </Button>
                              </Link>
                            )}
                            {/* 1-Click Today's Pick Star Shortcut */}
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              onClick={() =>
                                toggleFeatureMutation.mutate({ id: p.id, is_featured: !p.is_featured })
                              }
                              disabled={toggleFeatureMutation.isPending}
                              className={`h-7 w-7 p-0 transition-colors ${
                                p.is_featured
                                  ? "text-amber-400 hover:text-amber-300 hover:bg-amber-950/30"
                                  : "text-slate-500 hover:text-amber-400 hover:bg-slate-800"
                              }`}
                              title={p.is_featured ? "Remove from Today's Pick" : "Feature in Today's Pick"}
                            >
                              <Star className={`w-3.5 h-3.5 ${p.is_featured ? "fill-amber-400 text-amber-400" : ""}`} />
                            </Button>

                            {/* Pending Proposal Review Shortcut */}
                            {Boolean(p.pending_approvals_count && p.pending_approvals_count > 0) && (
                              <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                onClick={() => handleOpenApprovalForProduct(p)}
                                disabled={loadingApprovalId === p.id}
                                className="h-7 px-2 text-[11px] font-semibold text-amber-400 hover:bg-amber-950/30 border border-amber-800/40 gap-1"
                                title="Review and apply Conditioned Approval"
                              >
                                {loadingApprovalId === p.id ? (
                                  <Loader2 className="w-3 h-3 animate-spin" />
                                ) : (
                                  <>
                                    <Sliders className="w-3 h-3" />
                                    <span>Review</span>
                                  </>
                                )}
                              </Button>
                            )}

                            {viewMode === "storefront" ? (
                              p.store_visible ? (
                                <>
                                  {/* Move Up */}
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() => handleMoveProduct(p, -1)}
                                    disabled={isFirst || reorderMutation.isPending}
                                    className="h-7 w-7 p-0"
                                    title="Move Up in Store Order"
                                  >
                                    <ArrowUp className="w-3.5 h-3.5" />
                                  </Button>

                                  {/* Move Down */}
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() => handleMoveProduct(p, 1)}
                                    disabled={isLast || reorderMutation.isPending}
                                    className="h-7 w-7 p-0"
                                    title="Move Down in Store Order"
                                  >
                                    <ArrowDown className="w-3.5 h-3.5" />
                                  </Button>

                                  {/* Jump to Position Modal Trigger */}
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() => handleOpenJump(p, currentRank)}
                                    className="h-7 px-2 text-[11px] gap-1"
                                    title="Jump to exact position"
                                  >
                                    <Hash className="w-3 h-3" />
                                    <span>Pos</span>
                                  </Button>
                                </>
                              ) : (
                                <span className="text-[11px] text-slate-500 bg-slate-900 px-2 py-1 rounded border border-slate-800" title="Enable store visibility to reorder in storefront sequence">
                                  Hidden (Off Store)
                                </span>
                              )
                            ) : (
                              <>
                                <Link href={`/products/${p.id}`}>
                                  <Button variant="ghost" size="sm" className="h-8 px-2 text-slate-300 hover:text-white gap-1" title="View & Edit Details">
                                    <Edit3 className="w-3.5 h-3.5" />
                                    <span>Edit</span>
                                  </Button>
                                </Link>

                                <Link href={`/pricing?product_id=${p.id}`}>
                                  <Button variant="ghost" size="sm" className="h-8 px-2 text-indigo-400 hover:text-indigo-300 hover:bg-indigo-950/30 gap-1" title="Pricing Engine">
                                    <DollarSign className="w-3.5 h-3.5" />
                                    <span>Pricing</span>
                                  </Button>
                                </Link>

                                {p.is_active && (
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => setArchivingProduct(p)}
                                    className="h-8 px-2 text-amber-400 hover:text-amber-300 hover:bg-amber-950/20 gap-1"
                                    title="Archive Product"
                                  >
                                    <Archive className="w-3.5 h-3.5" />
                                    <span>Archive</span>
                                  </Button>
                                )}
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Pagination Footer */}
          <div className="flex flex-col sm:flex-row items-center justify-between gap-4 px-5 py-4 border-t border-slate-800 bg-slate-950/40 text-xs text-slate-400">
            <div className="flex items-center gap-4">
              <span>
                Showing {products.length > 0 ? (page - 1) * pageSize + 1 : 0} to{" "}
                {Math.min(page * pageSize, totalProducts)} of {totalProducts} products
              </span>
              <div className="flex items-center gap-1">
                <span>Per page:</span>
                <select
                  value={pageSize}
                  onChange={(e) => {
                    setPageSize(Number(e.target.value));
                    setPage(1);
                  }}
                  className="bg-slate-900 border border-slate-800 rounded px-2 py-0.5 text-xs text-slate-200"
                >
                  <option value={25}>25</option>
                  <option value={50}>50</option>
                  <option value={100}>100</option>
                  <option value={200}>200</option>
                </select>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page <= 1}
                className="h-8 px-2.5"
              >
                <ChevronLeft className="w-4 h-4" />
                <span>Previous</span>
              </Button>
              <span className="px-2 text-slate-300 font-medium">
                Page {page} of {totalPages}
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page >= totalPages}
                className="h-8 px-2.5"
              >
                <span>Next</span>
                <ChevronRight className="w-4 h-4" />
              </Button>
            </div>
          </div>
          </Card>
          )}
        </>
      )}

      {/* Jump Position Modal */}
      <Dialog
        isOpen={!!jumpProduct}
        onClose={() => setJumpProduct(null)}
        title="Set Store Display Position"
        description={`Set custom position in the mixed store sequence for "${jumpProduct?.custom_name || jumpProduct?.name}".`}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setJumpProduct(null)}
              disabled={reorderMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              onClick={handleConfirmJump}
              loading={reorderMutation.isPending}
              className="bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shadow-md shadow-indigo-950/50 border border-indigo-500/30"
            >
              Update Position
            </Button>
          </>
        }
      >
        <form onSubmit={handleConfirmJump} className="space-y-4">
          <div className="p-3.5 rounded-xl bg-slate-950/60 border border-slate-800 text-xs text-slate-300 space-y-1">
            <span>Enter a number between <strong>1</strong> and <strong>{totalProducts}</strong>.</span>
            <p className="text-slate-400">
              The canonical store reorder engine will automatically adjust other products and preserve gap spacing.
            </p>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              New Position #
            </label>
            <Input
              type="number"
              min={1}
              max={totalProducts}
              value={jumpPositionInput}
              onChange={(e) => setJumpPositionInput(e.target.value)}
              placeholder="e.g., 1"
              required
              autoFocus
            />
          </div>
        </form>
      </Dialog>

      {/* Create Product Dialog */}
      <Dialog
        isOpen={isCreateOpen}
        onClose={() => setIsCreateOpen(false)}
        title="Create New Product"
        description="Create a product for automatic delivery or for customers to request through support for manual fulfillment."
        size="lg"
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setIsCreateOpen(false)}
              disabled={createMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              onClick={handleCreateSubmit}
              loading={createMutation.isPending}
            >
              Create Product
            </Button>
          </>
        }
      >
        <form onSubmit={handleCreateSubmit} className="space-y-4">
          {formError && <Alert variant="error">{formError}</Alert>}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <Input
              label="Product Catalog Name"
              placeholder="e.g., Discord Nitro 1 Month"
              value={createName}
              onChange={(e) => setCreateName(e.target.value)}
              required
              autoFocus
            />

            <Input
              label="Custom Display Name (Optional)"
              placeholder="e.g., Special Nitro Promo"
              value={createCustomName}
              onChange={(e) => setCreateCustomName(e.target.value)}
              helperText="Overrides catalog name in customer store"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Purchase Process
            </label>
            <select
              value={createPurchaseMode}
              onChange={(e) => {
                const mode = e.target.value as "DIRECT" | "SUPPORT_ASSISTED";
                setCreatePurchaseMode(mode);
                if (mode === "SUPPORT_ASSISTED") setCreateFulfillmentSource("SUPPLIER");
              }}
              className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
            >
              <option value="DIRECT">Direct checkout and automatic delivery</option>
              <option value="SUPPORT_ASSISTED">Contact support and manual delivery</option>
            </select>
            <p className="mt-1 text-[11px] text-slate-400">
              {createPurchaseMode === "SUPPORT_ASSISTED"
                ? "Customers send a tracked request to support. Support confirms availability and price, then arranges delivery."
                : "Customers pay through the store and receive automatic delivery."}
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {createPurchaseMode === "DIRECT" && (
              <Input
                label="Supplier Cost (EGP)"
                placeholder="e.g., 200.00"
                type="number"
                step="0.01"
                min="0.01"
                value={createSupplierCost}
                onChange={(e) => setCreateSupplierCost(e.target.value)}
                required
                helperText="Authoritative base supplier procurement cost"
              />
            )}

            <Input
              label={createPurchaseMode === "SUPPORT_ASSISTED" ? "Displayed Price (EGP)" : "Customer Price (EGP)"}
              placeholder="e.g., 250.00"
              type="number"
              step="0.01"
              min="0.01"
              value={createCustomerPrice}
              onChange={(e) => setCreateCustomerPrice(e.target.value)}
              required
              helperText={createPurchaseMode === "SUPPORT_ASSISTED"
                ? "Starting price shown in the store; support confirms the final price before payment"
                : "Initial selling price in EGP"}
            />

            <Input
              label="Previous Price (Before Discount) (Optional)"
              placeholder="e.g., 350.00"
              type="number"
              step="any"
              min="0"
              value={createOriginalPrice}
              onChange={(e) => setCreateOriginalPrice(e.target.value)}
              helperText="Strikethrough comparison price on storefront"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                Category
              </label>
              <select
                value={createCategoryId ?? ""}
                onChange={(e) => setCreateCategoryId(e.target.value ? Number(e.target.value) : undefined)}
                className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
              >
                <option value="">Select a Category (Optional)</option>
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </div>

            {createPurchaseMode === "SUPPORT_ASSISTED" ? (
              <p className="self-center text-[11px] text-slate-400">
                Support handles these requests manually. No provider is used to fulfill them.
              </p>
            ) : createFulfillmentSource === "SUPPLIER" ? (
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1.5">
                  Provider Origin
                </label>
                <select
                  value={createProviderId ?? ""}
                  onChange={(e) => setCreateProviderId(e.target.value ? Number(e.target.value) : undefined)}
                  className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
                >
                  <option value="">Default Provider (InsightX)</option>
                  {providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
            ) : (
              <p className="self-center text-[11px] text-slate-400">
                Provider origin does not apply when delivery uses your own stock.
              </p>
            )}
          </div>

          {createPurchaseMode === "SUPPORT_ASSISTED" ? (
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                Support Sale Status
              </label>
              <select
                value={createSupportPurchaseStatus}
                onChange={(e) => setCreateSupportPurchaseStatus(e.target.value as "AVAILABLE" | "SOLD_OUT")}
                className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
              >
                <option value="AVAILABLE">Available</option>
                <option value="SOLD_OUT">Sold out</option>
              </select>
              <p className="mt-1 text-[11px] text-slate-400">
                Customers can request this product while support sale status is Available.
              </p>
            </div>
          ) : (
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                Delivery Source
              </label>
              <select
                value={createFulfillmentSource}
                onChange={(e) => setCreateFulfillmentSource(e.target.value as "SUPPLIER" | "OWN_STOCK")}
                className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
              >
                <option value="SUPPLIER">Supplier fulfillment</option>
                <option value="OWN_STOCK">My own stock (codes or links)</option>
              </select>
              <p className="mt-1 text-[11px] text-slate-400">
                {createFulfillmentSource === "OWN_STOCK"
                  ? "Own-stock products are sold only while an unused item is in inventory."
                  : "The selected provider automatically fulfills each paid order."}
              </p>
            </div>
          )}

          {createPurchaseMode === "DIRECT" && createFulfillmentSource === "OWN_STOCK" && (
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1.5">
                Default Delivery Message (Optional)
              </label>
              <textarea
                rows={3}
                maxLength={4000}
                value={createOwnStockDeliveryTemplate}
                onChange={(e) => setCreateOwnStockDeliveryTemplate(e.target.value)}
                placeholder="Thanks for your purchase. Your code or link is below."
                className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500 transition-colors"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Sent with each code or link. You can set a different message for individual stock items later.
              </p>
            </div>
          )}

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Description (Optional)
            </label>
            <textarea
              rows={3}
              placeholder="Product details, delivery instructions, or subscription benefits..."
              value={createDescription}
              onChange={(e) => setCreateDescription(e.target.value)}
              className="w-full px-3 py-2 bg-[#0b0e17] border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500 transition-colors"
            />
          </div>

          <ImageUploadInput
            label="Product Card & Broadcast Cover Image (Optional)"
            placeholder="https://example.com/product-banner.jpg"
            value={createBroadcastImageUrl}
            onChange={setCreateBroadcastImageUrl}
            helperText="Permanent photo attached to customer Mini App cards and automated Telegram broadcasts. Upload an image file directly or paste an external image URL."
          />

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="flex items-center justify-between p-3 rounded-xl bg-[#0b0e17] border border-slate-800">
              <div>
                <span className="text-xs font-medium text-slate-200 block">Store Visibility</span>
                <span className="text-[11px] text-slate-400">Show to customers in store</span>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={createStoreVisible}
                onClick={() => setCreateStoreVisible(!createStoreVisible)}
                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  createStoreVisible ? "bg-indigo-600 shadow-sm shadow-indigo-950/60" : "bg-slate-700"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                    createStoreVisible ? "translate-x-5" : "translate-x-0"
                  }`}
                />
              </button>
            </div>

            <div className="flex items-center justify-between p-3 rounded-xl bg-[#0b0e17] border border-slate-800">
              <div>
                <span className="text-xs font-medium text-slate-200 block">Active Status</span>
                <span className="text-[11px] text-slate-400">Available for catalog operations</span>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={createIsActive}
                onClick={() => setCreateIsActive(!createIsActive)}
                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                  createIsActive ? "bg-indigo-600 shadow-sm shadow-indigo-950/60" : "bg-slate-700"
                }`}
              >
                <span
                  aria-hidden="true"
                  className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                    createIsActive ? "translate-x-5" : "translate-x-0"
                  }`}
                />
              </button>
            </div>
          </div>
        </form>
      </Dialog>

      {/* Archive Product Confirmation Dialog */}
      <Dialog
        isOpen={!!archivingProduct}
        onClose={() => setArchivingProduct(null)}
        title="Archive Product"
        description={`Confirm archiving for "${archivingProduct?.custom_name || archivingProduct?.name}".`}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setArchivingProduct(null)}
              disabled={archiveMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="danger"
              onClick={() => archivingProduct && archiveMutation.mutate(archivingProduct.id)}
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
              <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
              <span>Safe Archive (Soft-Delete)</span>
            </div>
            <p>
              Archiving sets this product to inactive and hides it from store browsing.
              Historical order records, financial snapshots, and giveaways referencing this product will be safely preserved.
            </p>
          </div>

          <p className="text-xs text-slate-400">
            Are you sure you want to archive this product? You can reactivate it later from the product detail page.
          </p>
        </div>
      </Dialog>

      {/* Today's Pick Manager Modal */}
      <TodaysPickManagerModal
        isOpen={isTodaysPickOpen}
        onClose={() => setIsTodaysPickOpen(false)}
        onProductUpdated={() => refetch()}
      />

      {/* Conditioned Approval Modal */}
      <ConditionedApprovalModal
        isOpen={!!conditionedModalChange}
        onClose={() => setConditionedModalChange(null)}
        change={conditionedModalChange}
        categories={categories}
        onSuccess={() => refetch()}
      />

      {/* Product Grouping / Merge Wizard Modal (Phase 4) */}
      <MergeProductsModal
        isOpen={isMergeModalOpen}
        onClose={() => setIsMergeModalOpen(false)}
        selectedProducts={products.filter((p) => selectedProductIds.includes(p.id))}
        categories={categories}
        onSuccess={(master) => {
          setSelectedProductIds([]);
          refetch();
          setSuccessMessage(
            `Product group '${master.name}' created with ${master.children.length} fulfillment sources.`
          );
          setTimeout(() => setSuccessMessage(null), 4500);
        }}
      />
    </div>
  );
}
