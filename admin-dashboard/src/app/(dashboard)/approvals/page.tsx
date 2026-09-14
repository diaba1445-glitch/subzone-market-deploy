"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getCatalogChanges,
  approveCatalogChange,
  rejectCatalogChange,
  batchApproveCatalogChanges,
  ApproveCatalogChangePayload,
} from "@/lib/api/approvals";
import { getProviders } from "@/lib/api/providers";
import { getCategories } from "@/lib/api/categories";
import { CatalogChange } from "@/types/models";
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
  ChevronDown,
  ChevronUp,
  Percent,
  DollarSign,
  Clock,
  Truck,
  Tag,
  Eye,
  Sliders,
} from "lucide-react";

function cleanTelegramHtml(text: string | null | undefined): string {
  if (!text) return "";
  return text
    .replace(/<tg-emoji[^>]*>(.*?)<\/tg-emoji>/gi, "$1")
    .replace(/<\/?blockquote>/gi, " ")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]+>/g, "")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/\s+/g, " ")
    .trim();
}

export default function ApprovalsPage() {
  const queryClient = useQueryClient();

  // Filters
  const [providerFilter, setProviderFilter] = useState<number | undefined>(undefined);
  const [typeFilter, setTypeFilter] = useState<string>("");

  // Modals state
  const [approvingChange, setApprovingChange] = useState<CatalogChange | null>(null);
  const [conditionedChange, setConditionedChange] = useState<CatalogChange | null>(null);
  const [rejectingChange, setRejectingChange] = useState<CatalogChange | null>(null);
  const [isBatchApproveOpen, setIsBatchApproveOpen] = useState(false);
  const [actionNote, setActionNote] = useState("");
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Conditioned Approval Form State
  const [condPrice, setCondPrice] = useState<string>("");
  const [condCustomName, setCondCustomName] = useState<string>("");
  const [condCategoryId, setCondCategoryId] = useState<number | undefined>(undefined);
  const [condStoreVisible, setCondStoreVisible] = useState<boolean>(true);
  const [condDescription, setCondDescription] = useState<string>("");
  const [condDuration, setCondDuration] = useState<string>("");
  const [condDeliveryType, setCondDeliveryType] = useState<string>("Instant");
  const [condNote, setCondNote] = useState<string>("");

  // Expandable proposal details state
  const [expandedIds, setExpandedIds] = useState<Set<number>>(new Set());

  const toggleExpand = (id: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  // 1. Fetch Providers
  const { data: providers = [] } = useQuery({
    queryKey: ["providers"],
    queryFn: getProviders,
  });

  // 1b. Fetch Categories for Conditioned Approval
  const { data: categories = [] } = useQuery({
    queryKey: ["categories"],
    queryFn: getCategories,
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

  // 3. Approve Mutation (Normal & Conditioned)
  const approveMutation = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload?: string | ApproveCatalogChangePayload }) =>
      approveCatalogChange(id, payload),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["catalogChanges"] });
      queryClient.invalidateQueries({ queryKey: ["approvalsCount"] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setApprovingChange(null);
      setConditionedChange(null);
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

  const handleOpenConditionedApprove = (ch: CatalogChange) => {
    setConditionedChange(ch);
    const prop = ch.proposed_data || {};
    const curr = ch.current_data || {};
    const defaultPrice = prop.customer_price ?? prop.suggested_price ?? curr.customer_price ?? "";
    setCondPrice(defaultPrice !== "" ? String(defaultPrice) : "");
    setCondCustomName(prop.name || ch.product_name || "");

    const catName = String(prop.category_name || "Digital Products").toLowerCase();
    const matchedCat = categories.find(
      (c) => c.name.toLowerCase() === catName || c.slug.toLowerCase() === catName
    );
    setCondCategoryId(matchedCat ? matchedCat.id : (categories[0]?.id || undefined));

    const isInvite = Boolean(prop.hidden_from_store) || String(prop.product_type || "").toLowerCase() === "team_invite";
    setCondStoreVisible(!isInvite);
    setCondDescription(cleanTelegramHtml(prop.description || curr.description || ""));
    setCondDuration(prop.duration || curr.duration || "");
    setCondDeliveryType(prop.delivery_type || curr.delivery_type || "Instant");
    setCondNote("");
  };

  const handleOpenReject = (ch: CatalogChange) => {
    setActionNote("");
    setRejectingChange(ch);
  };

  const handleConfirmApprove = () => {
    if (!approvingChange) return;
    approveMutation.mutate({ id: approvingChange.id, payload: actionNote.trim() || undefined });
  };

  const handleConfirmConditionedApprove = () => {
    if (!conditionedChange) return;
    const priceNum = parseFloat(condPrice);
    if (isNaN(priceNum) || priceNum <= 0) {
      setErrorMessage("Please enter a valid customer price greater than 0.");
      return;
    }
    const supCost = parseFloat(
      String(conditionedChange.proposed_data?.supplier_cost ?? conditionedChange.current_data?.supplier_cost ?? 0)
    ) || 0;
    if (priceNum < supCost) {
      setErrorMessage(`Customer price (${formatMoney(priceNum, "EGP")}) cannot be lower than supplier cost (${formatMoney(supCost, "EGP")}).`);
      return;
    }

    const payload: ApproveCatalogChangePayload = {
      customer_price: priceNum,
      custom_name: condCustomName.trim() || undefined,
      category_id: condCategoryId,
      store_visible: condStoreVisible,
      description: condDescription.trim() || undefined,
      duration: condDuration.trim() || undefined,
      delivery_type: condDeliveryType.trim() || undefined,
      note: condNote.trim() || undefined,
    };
    approveMutation.mutate({ id: conditionedChange.id, payload });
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
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-6 rounded-2xl bg-gradient-to-r from-[#0d111a] via-[#0f1424] to-indigo-950/30 border border-indigo-900/30 shadow-xl">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-indigo-400">
              Catalog Staging & Governance
            </span>
            <Badge variant="neutral" className="bg-indigo-950/80 text-indigo-300 border-indigo-800/60">
              Decoupled Approval Layer
            </Badge>
          </div>
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-white flex items-center gap-2.5">
            <CheckCheck className="w-6 h-6 text-indigo-400" />
            <span>Catalog Approvals</span>
          </h1>
          <p className="text-xs sm:text-sm text-slate-400">
            Review incoming supplier offerings, price changes, and metadata updates before publishing them to the live customer store.
          </p>
        </div>

        <div className="flex items-center gap-2.5 shrink-0">
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            loading={isFetching}
            className="gap-2 border-slate-800 bg-[#0d111a] hover:bg-slate-800 text-slate-300"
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
              className="gap-2 bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shadow-md shadow-indigo-950/50"
            >
              <ShieldCheck className="w-4 h-4" />
              <span>Approve All ({changes.length})</span>
            </Button>
          )}
        </div>
      </div>

      {/* Notifications */}
      {successMessage && (
        <Alert variant="success" className="animate-in fade-in duration-200 bg-emerald-950/30 border-emerald-800/60">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-400" />
            <span>{successMessage}</span>
          </div>
        </Alert>
      )}

      {errorMessage && (
        <Alert variant="error" className="animate-in fade-in duration-200 bg-red-950/30 border-red-800/60">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-red-400" />
            <span>{errorMessage}</span>
          </div>
        </Alert>
      )}

      {/* Summary KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <Card className="p-4 border-slate-800/80 bg-[#0d111a] flex items-center gap-4">
          <div className="w-11 h-11 rounded-xl bg-indigo-500/10 border border-indigo-500/20 flex items-center justify-center text-indigo-400">
            <Sparkles className="w-5 h-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-400 block">New Offerings</span>
            <span className="text-xl font-bold text-white">{newProductCount}</span>
            <span className="text-[11px] text-slate-500">Unpublished products</span>
          </div>
        </Card>

        <Card className="p-4 border-slate-800/80 bg-[#0d111a] flex items-center gap-4">
          <div className="w-11 h-11 rounded-xl bg-violet-500/10 border border-violet-500/20 flex items-center justify-center text-violet-400">
            <TrendingUp className="w-5 h-5" />
          </div>
          <div>
            <span className="text-xs font-medium text-slate-400 block">Price Changes</span>
            <span className="text-xl font-bold text-white">{priceChangeCount}</span>
            <span className="text-[11px] text-slate-500">Supplier cost updates</span>
          </div>
        </Card>

        <Card className="p-4 border-slate-800/80 bg-[#0d111a] flex items-center gap-4">
          <div className="w-11 h-11 rounded-xl bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400">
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
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-all ${
              typeFilter === ""
                ? "bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm shadow-indigo-950/50"
                : "bg-[#0d111a] text-slate-400 hover:text-slate-200 border border-slate-800"
            }`}
          >
            All Proposals ({changes.length})
          </button>
          <button
            onClick={() => setTypeFilter("NEW_PRODUCT")}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-all ${
              typeFilter === "NEW_PRODUCT"
                ? "bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm shadow-indigo-950/50"
                : "bg-[#0d111a] text-slate-400 hover:text-slate-200 border border-slate-800"
            }`}
          >
            New Offerings ({newProductCount})
          </button>
          <button
            onClick={() => setTypeFilter("PRICE_CHANGE")}
            className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-all ${
              typeFilter === "PRICE_CHANGE"
                ? "bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm shadow-indigo-950/50"
                : "bg-[#0d111a] text-slate-400 hover:text-slate-200 border border-slate-800"
            }`}
          >
            Price Changes ({priceChangeCount})
          </button>
          {otherCount > 0 && (
            <button
              onClick={() => setTypeFilter("PRODUCT_UPDATE")}
              className={`px-3 py-1.5 rounded-xl text-xs font-medium transition-all ${
                typeFilter === "PRODUCT_UPDATE"
                  ? "bg-gradient-to-r from-indigo-600 to-violet-600 text-white shadow-sm shadow-indigo-950/50"
                  : "bg-[#0d111a] text-slate-400 hover:text-slate-200 border border-slate-800"
              }`}
            >
              Metadata Updates ({otherCount})
            </button>
          )}
        </div>

        {/* Provider Filter */}
        <div className="w-full sm:w-64">
          <select
            value={providerFilter ?? ""}
            onChange={(e) => setProviderFilter(e.target.value ? Number(e.target.value) : undefined)}
            className="w-full px-3 py-2 bg-[#0d111a] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500 transition-colors"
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
        <Card className="border-slate-800/80 bg-[#0d111a] p-6 space-y-4">
          <Skeleton className="h-10 w-full rounded-xl bg-slate-800/50" />
          <Skeleton className="h-20 w-full rounded-xl bg-slate-800/50" />
          <Skeleton className="h-20 w-full rounded-xl bg-slate-800/50" />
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
            <Button variant="outline" size="sm" onClick={() => refetch()} className="gap-2 border-slate-800 bg-[#0d111a]">
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Retry</span>
            </Button>
          </div>
        </Card>
      ) : changes.length === 0 ? (
        <EmptyState
          icon={<ShieldCheck className="w-12 h-12 text-indigo-400" />}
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
            const isProductUpdate = ch.change_type === "PRODUCT_UPDATE";
            const isExpanded = expandedIds.has(ch.id);

            // Clean descriptions for both card snippet and diff drawer
            const rawDescription = proposed.description || current.description || "";
            const cleanDescription = cleanTelegramHtml(rawDescription);
            const cleanCurrDescription = cleanTelegramHtml(current.description || "");
            const cleanPropDescription = cleanTelegramHtml(proposed.description || "");

            // Price change financial metrics
            const currPrice = parseFloat(current.customer_price || "0");
            const propPrice = parseFloat(proposed.customer_price ?? proposed.suggested_price ?? "0");
            const priceDelta = propPrice - currPrice;
            const pricePct = currPrice > 0 ? ((priceDelta / currPrice) * 100) : 0;

            const currCost = parseFloat(current.supplier_cost || "0");
            const propCost = parseFloat(proposed.supplier_cost || "0");
            const costDelta = propCost - currCost;
            const costPct = currCost > 0 ? ((costDelta / currCost) * 100) : 0;

            const currMargin = currPrice - currCost;
            const propMargin = propPrice - propCost;
            const marginDelta = propMargin - currMargin;
            const propMarginPct = propPrice > 0 ? ((propMargin / propPrice) * 100) : 0;

            // Metadata changes detection
            const nameChanged = Boolean(current.name && proposed.name && current.name !== proposed.name);
            const durationChanged = Boolean(current.duration !== proposed.duration && (current.duration || proposed.duration));
            const deliveryChanged = Boolean(current.delivery_type !== proposed.delivery_type && (current.delivery_type || proposed.delivery_type));
            const descChanged = Boolean(cleanCurrDescription !== cleanPropDescription && (cleanCurrDescription || cleanPropDescription));

            // New product financials
            const newCost = parseFloat(proposed.supplier_cost || "0");
            const newPrice = parseFloat(proposed.customer_price ?? proposed.suggested_price ?? "0");
            const newMargin = newPrice - newCost;
            const newMarginPct = newPrice > 0 ? ((newMargin / newPrice) * 100) : 0;

            return (
              <Card
                key={ch.id}
                className="border-slate-800/90 bg-[#0d111a] rounded-2xl shadow-lg hover:border-slate-700/80 transition-all overflow-hidden"
              >
                <div className="p-5">
                  <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                    {/* Left Column: Info & Provider */}
                    <div className="space-y-2 max-w-xl min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-semibold bg-indigo-950/60 text-indigo-300 border border-indigo-800/60">
                          {ch.provider_name || `Provider #${ch.provider_id}`}
                        </span>

                        {isNewProduct && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-emerald-950/60 text-emerald-300 border border-emerald-800/60">
                            <Sparkles className="w-3 h-3" />
                            <span>New Offering</span>
                          </span>
                        )}
                        {isPriceChange && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-blue-950/60 text-blue-300 border border-blue-800/60">
                            <TrendingUp className="w-3 h-3" />
                            <span>Price Change</span>
                          </span>
                        )}
                        {isProductUpdate && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-semibold bg-amber-950/60 text-amber-300 border border-amber-800/60">
                            <Sliders className="w-3 h-3" />
                            <span>Product Update</span>
                          </span>
                        )}
                        {!isNewProduct && !isPriceChange && !isProductUpdate && (
                          <Badge variant="warning">{ch.change_type}</Badge>
                        )}

                        <span className="text-[11px] font-mono text-slate-500">
                          Supplier ID: {ch.supplier_product_id}
                        </span>
                      </div>

                      <h3 className="text-base font-bold text-white truncate">
                        {ch.product_name || proposed.name || "Product Offering"}
                      </h3>

                      {cleanDescription && (
                        <p className="text-xs text-slate-400 line-clamp-2 leading-relaxed">
                          {cleanDescription.replace(/\n+/g, " • ")}
                        </p>
                      )}
                    </div>

                    {/* Middle Column: Visual Delta & Financial Metrics */}
                    <div className="p-3.5 rounded-xl bg-[#090d16] border border-slate-800/90 shrink-0 min-w-[280px]">
                      {isNewProduct ? (
                        <div className="space-y-2 text-xs">
                          <div className="grid grid-cols-2 gap-3">
                            <div>
                              <span className="text-slate-500 block text-[10px] uppercase font-semibold">Procurement Cost</span>
                              <span className="font-mono text-slate-300 font-medium">
                                {formatMoney(newCost, proposed.currency || "EGP")}
                              </span>
                            </div>
                            <div>
                              <span className="text-slate-500 block text-[10px] uppercase font-semibold">Customer Price</span>
                              <span className="font-mono font-bold text-emerald-400">
                                {formatMoney(newPrice, proposed.currency || "EGP")}
                              </span>
                            </div>
                          </div>
                          <div className="flex items-center justify-between pt-1 border-t border-slate-800/60 text-[11px]">
                            <span className="text-slate-400">Est. Profit Margin</span>
                            <span className="font-mono font-semibold text-indigo-300">
                              +{formatMoney(newMargin, "EGP")} ({newMarginPct.toFixed(1)}%)
                            </span>
                          </div>
                        </div>
                      ) : isPriceChange ? (
                        <div className="space-y-2 text-xs">
                          {/* Price Before -> After */}
                          <div className="flex items-center justify-between gap-3">
                            <div>
                              <span className="text-slate-500 block text-[10px] uppercase font-semibold">Store Price</span>
                              <span className="font-mono text-slate-400 line-through">
                                {formatMoney(currPrice, current.currency || "EGP")}
                              </span>
                            </div>
                            <ArrowRight className="w-3.5 h-3.5 text-slate-600 shrink-0" />
                            <div className="text-right">
                              <span className="text-slate-500 block text-[10px] uppercase font-semibold">Proposed Price</span>
                              <span className="font-mono font-bold text-white">
                                {formatMoney(propPrice, proposed.currency || "EGP")}
                              </span>
                            </div>
                          </div>

                          {/* Delta Badges & Supplier Cost */}
                          <div className="flex items-center justify-between pt-1.5 border-t border-slate-800/60 text-[11px]">
                            <span className="text-slate-400 flex items-center gap-1">
                              <span>Delta:</span>
                              <span className={`font-mono font-semibold flex items-center gap-0.5 ${
                                priceDelta > 0 ? "text-emerald-400" : priceDelta < 0 ? "text-amber-400" : "text-slate-300"
                              }`}>
                                {priceDelta > 0 ? (
                                  <TrendingUp className="w-3 h-3" />
                                ) : priceDelta < 0 ? (
                                  <TrendingDown className="w-3 h-3" />
                                ) : null}
                                {priceDelta > 0 ? "+" : ""}{formatMoney(priceDelta, "EGP")} ({pricePct > 0 ? "+" : ""}{pricePct.toFixed(1)}%)
                              </span>
                            </span>
                            <span className="text-[10px] text-slate-500 font-mono">
                              Cost: {formatMoney(currCost, "EGP")} → {formatMoney(propCost, "EGP")}
                            </span>
                          </div>
                        </div>
                      ) : isProductUpdate ? (
                        <div className="space-y-1.5 text-xs">
                          <span className="text-slate-500 block text-[10px] uppercase font-semibold">Detected Metadata Changes</span>
                          <div className="flex flex-wrap gap-1.5">
                            {nameChanged && (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-medium bg-indigo-950/60 text-indigo-300 border border-indigo-800/50">
                                <Tag className="w-2.5 h-2.5" />
                                <span>Name Changed</span>
                              </span>
                            )}
                            {durationChanged && (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-medium bg-violet-950/60 text-violet-300 border border-violet-800/50">
                                <Clock className="w-2.5 h-2.5" />
                                <span>Duration: {current.duration || "None"} → {proposed.duration || "None"}</span>
                              </span>
                            )}
                            {deliveryChanged && (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-medium bg-blue-950/60 text-blue-300 border border-blue-800/50">
                                <Truck className="w-2.5 h-2.5" />
                                <span>Delivery: {current.delivery_type || "None"} → {proposed.delivery_type || "None"}</span>
                              </span>
                            )}
                            {descChanged && (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-medium bg-amber-950/60 text-amber-300 border border-amber-800/50">
                                <FileText className="w-2.5 h-2.5" />
                                <span>Description Updated</span>
                              </span>
                            )}
                            {!nameChanged && !durationChanged && !deliveryChanged && !descChanged && (
                              <span className="text-[11px] text-slate-400">
                                Upstream metadata refreshed
                              </span>
                            )}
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
                        onClick={() => toggleExpand(ch.id)}
                        className={`gap-1.5 border-slate-800 text-xs transition-colors ${
                          isExpanded
                            ? "bg-indigo-950/50 text-indigo-300 border-indigo-800/60"
                            : "bg-[#090d16] text-slate-400 hover:text-slate-200"
                        }`}
                      >
                        <Eye className="w-3.5 h-3.5" />
                        <span>{isExpanded ? "Hide Diff" : "Inspect Diff"}</span>
                        {isExpanded ? (
                          <ChevronUp className="w-3.5 h-3.5" />
                        ) : (
                          <ChevronDown className="w-3.5 h-3.5" />
                        )}
                      </Button>

                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => handleOpenReject(ch)}
                        className="gap-1.5 text-red-400 hover:text-red-300 hover:bg-red-950/30 border-red-900/40 bg-[#090d16]"
                      >
                        <XCircle className="w-3.5 h-3.5" />
                        <span>Reject</span>
                      </Button>

                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => handleOpenConditionedApprove(ch)}
                        className="gap-1.5 text-indigo-300 hover:text-indigo-200 hover:bg-indigo-950/40 border-indigo-800/60 bg-[#090d16]"
                      >
                        <Sliders className="w-3.5 h-3.5 text-indigo-400" />
                        <span>Conditioned Approval</span>
                      </Button>

                      <Button
                        size="sm"
                        onClick={() => handleOpenApprove(ch)}
                        className="gap-1.5 bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shadow-md shadow-indigo-950/50"
                      >
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        <span>Approve & Publish</span>
                      </Button>
                    </div>
                  </div>
                </div>

                {/* Expandable Side-by-Side Diff Drawer */}
                {isExpanded && (
                  <div className="border-t border-slate-800/80 bg-[#070a11] p-5 space-y-4 animate-in slide-in-from-top-2 duration-200">
                    <div className="flex items-center justify-between">
                      <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300 flex items-center gap-2">
                        <Sliders className="w-4 h-4 text-indigo-400" />
                        <span>Side-by-Side Field Comparison</span>
                      </h4>
                      <span className="text-[11px] text-slate-500 font-mono">
                        Synced: {ch.updated_at ? new Date(ch.updated_at).toLocaleString() : "Recently"}
                      </span>
                    </div>

                    {/* Comparison Table */}
                    <div className="overflow-x-auto rounded-xl border border-slate-800/80">
                      <table className="w-full text-left text-xs text-slate-300">
                        <thead className="bg-[#0b0f19] text-[11px] uppercase tracking-wider text-slate-400 border-b border-slate-800/80">
                          <tr>
                            <th className="p-3 font-semibold">Attribute</th>
                            <th className="p-3 font-semibold">Current (Live Store)</th>
                            <th className="p-3 font-semibold">Proposed (Supplier Sync)</th>
                            <th className="p-3 font-semibold">Delta / Status</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/60 bg-[#080c14]">
                          {/* Product Name */}
                          <tr className={nameChanged ? "bg-indigo-950/20" : ""}>
                            <td className="p-3 font-medium text-slate-400 flex items-center gap-1.5">
                              <Tag className="w-3.5 h-3.5 text-slate-500" />
                              <span>Name</span>
                            </td>
                            <td className="p-3 text-slate-300">{current.name || ch.product_name || "—"}</td>
                            <td className="p-3 font-medium text-white">{proposed.name || ch.product_name || "—"}</td>
                            <td className="p-3">
                              {nameChanged ? (
                                <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-indigo-500/20 text-indigo-300">
                                  Updated
                                </span>
                              ) : (
                                <span className="text-slate-500 text-[11px]">Unchanged</span>
                              )}
                            </td>
                          </tr>

                          {/* Customer Selling Price */}
                          <tr className={isPriceChange ? "bg-blue-950/20" : ""}>
                            <td className="p-3 font-medium text-slate-400 flex items-center gap-1.5">
                              <DollarSign className="w-3.5 h-3.5 text-slate-500" />
                              <span>Customer Price</span>
                            </td>
                            <td className="p-3 font-mono text-slate-300">
                              {current.customer_price ? formatMoney(currPrice, current.currency || "EGP") : "—"}
                            </td>
                            <td className="p-3 font-mono font-bold text-emerald-400">
                              {proposed.customer_price || proposed.suggested_price
                                ? formatMoney(propPrice, proposed.currency || "EGP")
                                : "—"}
                            </td>
                            <td className="p-3">
                              {isPriceChange ? (
                                <span className={`font-mono text-xs font-semibold ${
                                  priceDelta > 0 ? "text-emerald-400" : priceDelta < 0 ? "text-amber-400" : "text-slate-400"
                                }`}>
                                  {priceDelta > 0 ? "+" : ""}{formatMoney(priceDelta, "EGP")} ({pricePct > 0 ? "+" : ""}{pricePct.toFixed(1)}%)
                                </span>
                              ) : isNewProduct ? (
                                <span className="text-emerald-400 text-[11px] font-semibold">New Price</span>
                              ) : (
                                <span className="text-slate-500 text-[11px]">Unchanged</span>
                              )}
                            </td>
                          </tr>

                          {/* Supplier Cost */}
                          <tr className={costDelta !== 0 ? "bg-indigo-950/10" : ""}>
                            <td className="p-3 font-medium text-slate-400 flex items-center gap-1.5">
                              <Percent className="w-3.5 h-3.5 text-slate-500" />
                              <span>Supplier Cost</span>
                            </td>
                            <td className="p-3 font-mono text-slate-400">
                              {current.supplier_cost ? formatMoney(currCost, current.currency || "EGP") : "—"}
                            </td>
                            <td className="p-3 font-mono font-medium text-slate-200">
                              {proposed.supplier_cost ? formatMoney(propCost, proposed.currency || "EGP") : "—"}
                            </td>
                            <td className="p-3">
                              {costDelta !== 0 ? (
                                <span className={`font-mono text-xs ${costDelta > 0 ? "text-amber-400" : "text-emerald-400"}`}>
                                  {costDelta > 0 ? "+" : ""}{formatMoney(costDelta, "EGP")} ({costPct > 0 ? "+" : ""}{costPct.toFixed(1)}%)
                                </span>
                              ) : isNewProduct ? (
                                <span className="text-slate-400 text-[11px]">Base Cost</span>
                              ) : (
                                <span className="text-slate-500 text-[11px]">Unchanged</span>
                              )}
                            </td>
                          </tr>

                          {/* Unit Profit Margin */}
                          {(currPrice > 0 || propPrice > 0) && (
                            <tr>
                              <td className="p-3 font-medium text-slate-400 flex items-center gap-1.5">
                                <TrendingUp className="w-3.5 h-3.5 text-slate-500" />
                                <span>Unit Profit Margin</span>
                              </td>
                              <td className="p-3 font-mono text-slate-400">
                                {currPrice > 0 ? `${formatMoney(currMargin, "EGP")} (${((currMargin / currPrice) * 100).toFixed(1)}%)` : "—"}
                              </td>
                              <td className="p-3 font-mono font-semibold text-indigo-300">
                                {propPrice > 0 ? `${formatMoney(propMargin, "EGP")} (${propMarginPct.toFixed(1)}%)` : "—"}
                              </td>
                              <td className="p-3">
                                {isPriceChange ? (
                                  <span className={`font-mono text-xs font-semibold ${
                                    marginDelta >= 0 ? "text-emerald-400" : "text-red-400"
                                  }`}>
                                    {marginDelta >= 0 ? "+" : ""}{formatMoney(marginDelta, "EGP")} margin shift
                                  </span>
                                ) : (
                                  <span className="text-slate-500 text-[11px]">—</span>
                                )}
                              </td>
                            </tr>
                          )}

                          {/* Duration */}
                          <tr className={durationChanged ? "bg-violet-950/20" : ""}>
                            <td className="p-3 font-medium text-slate-400 flex items-center gap-1.5">
                              <Clock className="w-3.5 h-3.5 text-slate-500" />
                              <span>Duration</span>
                            </td>
                            <td className="p-3 text-slate-300">{current.duration || "None"}</td>
                            <td className="p-3 font-medium text-white">{proposed.duration || "None"}</td>
                            <td className="p-3">
                              {durationChanged ? (
                                <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-violet-500/20 text-violet-300">
                                  Changed
                                </span>
                              ) : (
                                <span className="text-slate-500 text-[11px]">Unchanged</span>
                              )}
                            </td>
                          </tr>

                          {/* Delivery Type */}
                          <tr className={deliveryChanged ? "bg-blue-950/20" : ""}>
                            <td className="p-3 font-medium text-slate-400 flex items-center gap-1.5">
                              <Truck className="w-3.5 h-3.5 text-slate-500" />
                              <span>Delivery Type</span>
                            </td>
                            <td className="p-3 text-slate-300">{current.delivery_type || "None"}</td>
                            <td className="p-3 font-medium text-white">{proposed.delivery_type || "None"}</td>
                            <td className="p-3">
                              {deliveryChanged ? (
                                <span className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-semibold bg-blue-500/20 text-blue-300">
                                  Changed
                                </span>
                              ) : (
                                <span className="text-slate-500 text-[11px]">Unchanged</span>
                              )}
                            </td>
                          </tr>
                        </tbody>
                      </table>
                    </div>

                    {/* Side-by-Side Clean Description View */}
                    {(cleanPropDescription || cleanCurrDescription) && (
                      <div className="space-y-2 pt-2">
                        <h5 className="text-xs font-semibold text-slate-300 flex items-center gap-2">
                          <FileText className="w-3.5 h-3.5 text-indigo-400" />
                          <span>Sanitized Description Comparison</span>
                          {descChanged && (
                            <span className="text-[10px] px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/30">
                              Content Modified
                            </span>
                          )}
                        </h5>
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                          <div className="p-3 rounded-xl bg-[#090d16] border border-slate-800/80">
                            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500 block mb-1">
                              Current Store Description
                            </span>
                            <p className="text-xs text-slate-400 whitespace-pre-line leading-relaxed max-h-48 overflow-y-auto pr-1">
                              {cleanCurrDescription || <span className="italic text-slate-600">No previous description</span>}
                            </p>
                          </div>
                          <div className="p-3 rounded-xl bg-[#090d16] border border-indigo-900/40">
                            <span className="text-[10px] font-semibold uppercase tracking-wider text-indigo-400 block mb-1">
                              Proposed Supplier Description (Cleaned)
                            </span>
                            <p className="text-xs text-slate-200 whitespace-pre-line leading-relaxed max-h-48 overflow-y-auto pr-1">
                              {cleanPropDescription || <span className="italic text-slate-600">No description proposed</span>}
                            </p>
                          </div>
                        </div>
                      </div>
                    )}

                    {/* Additional Supplier Metadata details */}
                    {proposed.product_metadata && (
                      <div className="p-3 rounded-xl bg-[#090d16] border border-slate-800/60 flex flex-wrap items-center gap-x-6 gap-y-2 text-[11px] text-slate-400">
                        {proposed.product_metadata.supplier_source_cost && (
                          <div>
                            <span className="text-slate-500">Source Cost: </span>
                            <span className="font-mono text-slate-300">
                              {proposed.product_metadata.supplier_source_cost} {proposed.product_metadata.supplier_currency || ""}
                            </span>
                          </div>
                        )}
                        {proposed.product_metadata.supplier_source_cost_usdt && (
                          <div>
                            <span className="text-slate-500">Cost (USDT): </span>
                            <span className="font-mono text-slate-300">
                              ${proposed.product_metadata.supplier_source_cost_usdt}
                            </span>
                          </div>
                        )}
                        {proposed.product_metadata.exchange_rate_at_sync && (
                          <div>
                            <span className="text-slate-500">Sync FX Rate: </span>
                            <span className="font-mono text-slate-300">
                              {proposed.product_metadata.exchange_rate_at_sync} EGP/USD
                            </span>
                          </div>
                        )}
                        <div>
                          <span className="text-slate-500">Provider: </span>
                          <span className="text-slate-300 font-medium">
                            {ch.provider_name || `ID #${ch.provider_id}`}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>
                )}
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
              className="border-slate-800 bg-[#0d111a]"
            >
              Cancel
            </Button>
            <Button
              onClick={handleConfirmApprove}
              loading={approveMutation.isPending}
              className="bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shadow-md shadow-indigo-950/50"
            >
              Confirm Approval
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-indigo-950/30 border border-indigo-800/60 text-xs text-indigo-200 space-y-1">
            <span className="font-semibold block text-indigo-300">Atomic Catalog Publication</span>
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
              className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
            />
          </div>

          <div className="pt-1 text-center">
            <button
              type="button"
              onClick={() => {
                const ch = approvingChange;
                setApprovingChange(null);
                if (ch) handleOpenConditionedApprove(ch);
              }}
              className="text-xs text-indigo-400 hover:text-indigo-300 underline font-medium"
            >
              Need to customize selling price, title, or category? Switch to Conditioned Approval
            </button>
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
              className="border-slate-800 bg-[#0d111a]"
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
              className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-red-500"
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
              className="border-slate-800 bg-[#0d111a]"
            >
              Cancel
            </Button>
            <Button
              onClick={handleConfirmBatchApprove}
              loading={batchApproveMutation.isPending}
              className="bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shadow-md shadow-indigo-950/50"
            >
              Approve All {changes.length} Changes
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-indigo-950/30 border border-indigo-800/60 text-xs text-indigo-200">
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
              className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
            />
          </div>
        </div>
      </Dialog>

      {/* Conditioned Approval Modal */}
      {(() => {
        const condSupplierCost = conditionedChange
          ? parseFloat(String(conditionedChange.proposed_data?.supplier_cost ?? conditionedChange.current_data?.supplier_cost ?? 0)) || 0
          : 0;
        const condPriceNum = parseFloat(condPrice) || 0;
        const condProfit = condPriceNum - condSupplierCost;
        const condMarginPct = condPriceNum > 0 ? (condProfit / condPriceNum) * 100 : 0;
        const isCondBelowCost = condPriceNum > 0 && condPriceNum < condSupplierCost;
        const isCondZero = !condPrice || condPriceNum <= 0;
        const isCondTightMargin = !isCondBelowCost && condPriceNum > 0 && condMarginPct < 15;

        return (
          <Dialog
            isOpen={!!conditionedChange}
            onClose={() => setConditionedChange(null)}
            title="Conditioned Catalog Approval"
            description={`Customize variables and publish "${conditionedChange?.product_name || conditionedChange?.supplier_product_id}" to the store.`}
            footer={
              <>
                <Button
                  variant="outline"
                  onClick={() => setConditionedChange(null)}
                  disabled={approveMutation.isPending}
                  className="border-slate-800 bg-[#0d111a]"
                >
                  Cancel
                </Button>
                <Button
                  onClick={handleConfirmConditionedApprove}
                  loading={approveMutation.isPending}
                  disabled={isCondBelowCost || isCondZero || approveMutation.isPending}
                  className="bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shadow-md shadow-indigo-950/50 disabled:opacity-50"
                >
                  Confirm & Publish to Store
                </Button>
              </>
            }
          >
            <div className="space-y-4 max-h-[70vh] overflow-y-auto pr-1">
              {/* Financial Section: Procurement Cost & Selling Price */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {/* Read-Only Supplier Cost */}
                <div className="p-3 rounded-xl bg-[#090d16] border border-slate-800/80 space-y-1">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
                    <Percent className="w-3.5 h-3.5 text-slate-400" />
                    <span>Supplier Procurement Cost</span>
                  </span>
                  <div className="text-base font-bold font-mono text-slate-200">
                    {formatMoney(condSupplierCost, conditionedChange?.proposed_data?.currency || "EGP")}
                  </div>
                  <span className="text-[11px] text-slate-500 block">
                    Authoritative base cost from provider
                  </span>
                </div>

                {/* Editable Customer Selling Price */}
                <div className="p-3 rounded-xl bg-[#090d16] border border-indigo-900/40 space-y-1">
                  <label className="text-[10px] font-semibold uppercase tracking-wider text-indigo-400 flex items-center gap-1.5">
                    <DollarSign className="w-3.5 h-3.5 text-indigo-400" />
                    <span>Customer Selling Price (EGP)</span>
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    value={condPrice}
                    onChange={(e) => setCondPrice(e.target.value)}
                    placeholder="e.g., 85.00"
                    className="w-full px-2.5 py-1 bg-[#050811] border border-indigo-800/80 rounded-lg text-sm font-bold font-mono text-white focus:outline-none focus:border-indigo-400"
                  />
                  <span className="text-[11px] text-slate-400 block">
                    Sets permanent selling price override
                  </span>
                </div>
              </div>

              {/* Live Profit Margin Feedback Card */}
              {isCondBelowCost ? (
                <div className="p-3 rounded-xl bg-red-950/40 border border-red-800/80 flex items-start gap-2.5 text-xs text-red-200 animate-in fade-in duration-150">
                  <AlertTriangle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
                  <div>
                    <span className="font-bold text-red-300 block">Below Procurement Cost!</span>
                    <span>
                      Customer price ({formatMoney(condPriceNum, "EGP")}) is below supplier procurement cost ({formatMoney(condSupplierCost, "EGP")}).
                      Net Loss: <span className="font-mono font-bold text-red-300">{formatMoney(condProfit, "EGP")}</span> ({condMarginPct.toFixed(1)}%).
                      Publishing is disabled until price is profitable.
                    </span>
                  </div>
                </div>
              ) : isCondTightMargin ? (
                <div className="p-3 rounded-xl bg-amber-950/30 border border-amber-800/70 flex items-start gap-2.5 text-xs text-amber-200 animate-in fade-in duration-150">
                  <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                  <div>
                    <span className="font-bold text-amber-300 block">Tight Margin Alert</span>
                    <span>
                      Unit Profit: <span className="font-mono font-bold text-amber-300">+{formatMoney(condProfit, "EGP")}</span> ({condMarginPct.toFixed(1)}% margin).
                      Ensure this covers payment gateway fees.
                    </span>
                  </div>
                </div>
              ) : condPriceNum > 0 ? (
                <div className="p-3 rounded-xl bg-emerald-950/20 border border-emerald-800/60 flex items-center justify-between text-xs text-emerald-200 animate-in fade-in duration-150">
                  <div className="flex items-center gap-2">
                    <TrendingUp className="w-4 h-4 text-emerald-400" />
                    <div>
                      <span className="font-bold text-emerald-300 block">Profitable Pricing Structure</span>
                      <span className="text-[11px] text-emerald-400/80">Est. Unit Profit: +{formatMoney(condProfit, "EGP")}</span>
                    </div>
                  </div>
                  <Badge variant="success" className="bg-emerald-900/60 text-emerald-300 border-emerald-700/60 font-mono text-xs">
                    +{condMarginPct.toFixed(1)}% Margin
                  </Badge>
                </div>
              ) : null}

              {/* Display Title / Custom Name */}
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Display Title / Custom Name
                </label>
                <input
                  type="text"
                  placeholder="e.g., Adobe Express Premium 1-Month"
                  value={condCustomName}
                  onChange={(e) => setCondCustomName(e.target.value)}
                  className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
                />
                <span className="text-[11px] text-slate-500 mt-1 block">
                  Customer-facing presentation name (overrides supplier default name in the store).
                </span>
              </div>

              {/* Category Selection */}
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Store Category
                </label>
                <select
                  value={condCategoryId ?? ""}
                  onChange={(e) => setCondCategoryId(e.target.value ? Number(e.target.value) : undefined)}
                  className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500"
                >
                  <option value="">Default (Auto-assign / Create if needed)</option>
                  {categories.map((cat) => (
                    <option key={cat.id} value={cat.id}>
                      {cat.name} {!cat.is_active ? "(Inactive)" : ""}
                    </option>
                  ))}
                </select>
              </div>

              {/* Storefront Visibility Toggle */}
              <label className="flex items-center gap-3 p-3 rounded-xl bg-[#090d16] border border-slate-800/80 cursor-pointer hover:border-slate-700 transition-colors">
                <input
                  type="checkbox"
                  checked={condStoreVisible}
                  onChange={(e) => setCondStoreVisible(e.target.checked)}
                  className="rounded border-slate-700 text-indigo-600 focus:ring-indigo-500 w-4 h-4 cursor-pointer"
                />
                <div className="text-xs">
                  <span className="font-semibold text-slate-200 block">
                    {condStoreVisible ? "Visible in Storefront (Published)" : "Hidden Draft / Staging"}
                  </span>
                  <span className="text-[11px] text-slate-500">
                    {condStoreVisible
                      ? "Product will immediately be browsable and purchasable by customers in the store."
                      : "Product will be approved and saved, but kept hidden from customers until enabled manually."}
                  </span>
                </div>
              </label>

              {/* Duration and Delivery Type */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-300 mb-1">
                    Duration
                  </label>
                  <input
                    type="text"
                    placeholder="e.g., 1 Month, 1 Year"
                    value={condDuration}
                    onChange={(e) => setCondDuration(e.target.value)}
                    className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-300 mb-1">
                    Delivery Type
                  </label>
                  <input
                    type="text"
                    placeholder="e.g., Instant, Manual"
                    value={condDeliveryType}
                    onChange={(e) => setCondDeliveryType(e.target.value)}
                    className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
                  />
                </div>
              </div>

              {/* Sanitized Description */}
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Product Description
                </label>
                <textarea
                  rows={3}
                  placeholder="Product description for store detail view..."
                  value={condDescription}
                  onChange={(e) => setCondDescription(e.target.value)}
                  className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500 resize-y"
                />
              </div>

              {/* Review Note */}
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Approval Note (Optional)
                </label>
                <input
                  type="text"
                  placeholder="e.g., Adjusted margin and category before publication"
                  value={condNote}
                  onChange={(e) => setCondNote(e.target.value)}
                  className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
                />
              </div>
            </div>
          </Dialog>
        );
      })()}
    </div>
  );
}
