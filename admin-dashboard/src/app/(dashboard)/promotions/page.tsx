"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { getPromotions, updatePromotions, resetPromotions } from "@/lib/api/promotions";
import { getGiveaways } from "@/lib/api/giveaways";
import { getProducts } from "@/lib/api/products";
import {
  listPromoCodes,
  createPromoCode,
  updatePromoCode,
  deletePromoCode,
  getPromoCodeUsages,
} from "@/lib/api/promocodes";
import {
  AdminPromotionsResponse,
  AdminPromoCodeItem,
  PromoCodeListResponse,
  PromoCodeCreateRequest,
  PromoCodeUpdateRequest,
  PromoCodeUsageResponse,
} from "@/types/models";
import { ApiError } from "@/lib/api/client";
import { formatDate } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  Megaphone,
  Edit3,
  RotateCcw,
  RefreshCw,
  CheckCircle2,
  Clock,
  Sparkles,
  Send,
  Tag,
  Ticket,
  Package,
  MessageSquareText,
  Plus,
  Search,
  Trash2,
  History,
  Check,
  Copy,
  AlertTriangle,
  Percent,
  DollarSign,
  ShieldCheck,
  ShieldAlert,
  Users,
  Layers,
  Gift,
} from "lucide-react";

export default function PromotionsPage() {
  const queryClient = useQueryClient();

  // Active Tab
  const [activeTab, setActiveTab] = useState<"promocodes" | "banner">("promocodes");

  // Notifications
  const [successNotice, setSuccessNotice] = useState<string | null>(null);

  const showSuccess = (msg: string) => {
    setSuccessNotice(msg);
    setTimeout(() => setSuccessNotice(null), 5000);
  };

  // =========================================================================
  // TAB 1: PROMO CODES ENGINE STATE & LOGIC
  // =========================================================================
  const [promoSearch, setPromoSearch] = useState("");
  const [discountTypeFilter, setDiscountTypeFilter] = useState<string>("");
  const [activeFilter, setActiveFilter] = useState<string>("");
  const [promoPage, setPromoPage] = useState(1);

  // Modals state
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [isEditCodeOpen, setIsEditCodeOpen] = useState(false);
  const [editingCode, setEditingCode] = useState<AdminPromoCodeItem | null>(null);
  const [isUsagesOpen, setIsUsagesOpen] = useState(false);
  const [viewingUsagesCode, setViewingUsagesCode] = useState<AdminPromoCodeItem | null>(null);
  const [usagesPage, setUsagesPage] = useState(1);
  const [isDeleteConfirmOpen, setIsDeleteConfirmOpen] = useState(false);
  const [deletingCode, setDeletingCode] = useState<AdminPromoCodeItem | null>(null);

  // Form states
  const [formError, setFormError] = useState<string | null>(null);
  const [copiedCode, setCopiedCode] = useState<string | null>(null);

  const [formData, setFormData] = useState({
    code: "",
    description: "",
    reward_type: "DISCOUNT" as "DISCOUNT" | "GIVEAWAY_CHANCE" | "PRODUCT" | "MESSAGE",
    discount_type: "PERCENTAGE" as "PERCENTAGE" | "FIXED",
    discount_value: 10,
    max_discount_amount: "" as string | number,
    min_order_amount: 0,
    max_uses: "" as string | number,
    max_uses_per_user: 1,
    is_active: true,
    allow_below_cost: false,
    valid_from: "",
    valid_until: "",
    applicable_product_id: "" as string | number,
    applicable_category_id: "" as string | number,
    giveaway_id: "" as string | number,
    giveaway_chance_count: 1,
    reward_product_id: "" as string | number,
    reward_message: "",
    exhausted_message: "",
  });

  // Query Active Giveaways for Target Selector
  const { data: giveawaysLookup } = useQuery({
    queryKey: ["admin_giveaways_lookup"],
    queryFn: () => getGiveaways({ page: 1, page_size: 100 }),
    enabled: activeTab === "promocodes",
  });
  const availableGiveaways = giveawaysLookup?.items || [];

  // Query Active Fulfillable Products for Product Reward Selector
  const { data: productsLookup } = useQuery({
    queryKey: ["admin_products_lookup_promotions"],
    queryFn: () => getProducts({ page_size: 100, is_active: true }),
    enabled: activeTab === "promocodes",
  });
  const availableProducts = productsLookup?.items || [];

  // Query Promo Codes
  const {
    data: promoCodesData,
    isLoading: isLoadingCodes,
    isFetching: isFetchingCodes,
    refetch: refetchCodes,
  } = useQuery<PromoCodeListResponse>({
    queryKey: ["admin_promocodes", promoPage, promoSearch, discountTypeFilter, activeFilter],
    queryFn: () =>
      listPromoCodes({
        page: promoPage,
        page_size: 15,
        search: promoSearch || undefined,
        discount_type: discountTypeFilter || undefined,
        is_active: activeFilter ? activeFilter === "true" : undefined,
      }),
    enabled: activeTab === "promocodes",
  });

  // Query Usages Ledger
  const {
    data: usagesData,
    isLoading: isLoadingUsages,
    refetch: refetchUsages,
  } = useQuery<PromoCodeUsageResponse>({
    queryKey: ["admin_promocode_usages", viewingUsagesCode?.id, usagesPage],
    queryFn: () =>
      getPromoCodeUsages(viewingUsagesCode!.id, {
        page: usagesPage,
        page_size: 10,
      }),
    enabled: !!viewingUsagesCode && isUsagesOpen,
  });

  // Mutations for Promo Codes
  const createCodeMutation = useMutation({
    mutationFn: (data: PromoCodeCreateRequest) => createPromoCode(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin_promocodes"] });
      setIsCreateOpen(false);
      showSuccess("Promo code created successfully!");
    },
    onError: (err: ApiError) => {
      setFormError(err.message || "Failed to create promo code.");
    },
  });

  const updateCodeMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: PromoCodeUpdateRequest }) =>
      updatePromoCode(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["admin_promocodes"] });
      setIsEditCodeOpen(false);
      showSuccess("Promo code updated successfully!");
    },
    onError: (err: ApiError) => {
      setFormError(err.message || "Failed to update promo code.");
    },
  });

  const deleteCodeMutation = useMutation({
    mutationFn: (id: number) => deletePromoCode(id),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["admin_promocodes"] });
      setIsDeleteConfirmOpen(false);
      showSuccess(res.message);
    },
    onError: (err: ApiError) => {
      setFormError(err.message || "Failed to delete promo code.");
    },
  });

  const toggleActiveMutation = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      updatePromoCode(id, { is_active }),
    onSuccess: (_, vars) => {
      queryClient.invalidateQueries({ queryKey: ["admin_promocodes"] });
      showSuccess(`Promo code ${vars.is_active ? "activated" : "disabled"}.`);
    },
  });

  const handleOpenCreate = () => {
    setFormData({
      code: "",
      description: "",
      reward_type: "DISCOUNT",
      discount_type: "PERCENTAGE",
      discount_value: 10,
      max_discount_amount: "",
      min_order_amount: 0,
      max_uses: "",
      max_uses_per_user: 1,
      is_active: true,
      allow_below_cost: false,
      valid_from: "",
      valid_until: "",
      applicable_product_id: "",
      applicable_category_id: "",
      giveaway_id: "",
      giveaway_chance_count: 1,
      reward_product_id: "",
      reward_message: "",
      exhausted_message: "",
    });
    setFormError(null);
    setIsCreateOpen(true);
  };

  const handleOpenEditCode = (item: AdminPromoCodeItem) => {
    setEditingCode(item);
    setFormData({
      code: item.code,
      description: item.description || "",
      reward_type: item.reward_type || "DISCOUNT",
      discount_type: item.discount_type,
      discount_value: item.discount_value,
      max_discount_amount: item.max_discount_amount !== null ? item.max_discount_amount : "",
      min_order_amount: item.min_order_amount,
      max_uses: item.max_uses !== null ? item.max_uses : "",
      max_uses_per_user: item.max_uses_per_user,
      is_active: item.is_active,
      allow_below_cost: item.allow_below_cost,
      valid_from: item.valid_from ? item.valid_from.slice(0, 16) : "",
      valid_until: item.valid_until ? item.valid_until.slice(0, 16) : "",
      applicable_product_id: item.applicable_product_id || "",
      applicable_category_id: item.applicable_category_id || "",
      giveaway_id: item.giveaway_id !== null && item.giveaway_id !== undefined ? item.giveaway_id : "",
      giveaway_chance_count: item.giveaway_chance_count || 1,
      reward_product_id: item.reward_product_id !== null && item.reward_product_id !== undefined ? item.reward_product_id : "",
      reward_message: item.reward_message || "",
      exhausted_message: item.exhausted_message || "",
    });
    setFormError(null);
    setIsEditCodeOpen(true);
  };

  const handleSaveCreate = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    if (!formData.code.trim()) {
      setFormError("Promo code is required.");
      return;
    }

    const isGiveaway = formData.reward_type === "GIVEAWAY_CHANCE";
    const isProduct = formData.reward_type === "PRODUCT";
    const isMessage = formData.reward_type === "MESSAGE";
    const isDirectReward = isGiveaway || isProduct || isMessage;

    if (isProduct && !formData.reward_product_id) {
      setFormError("Please select a target reward product from the catalog.");
      return;
    }
    if (isMessage && !formData.reward_message.trim()) {
      setFormError("Custom message cannot be empty for message reward promo codes.");
      return;
    }

    const payload: PromoCodeCreateRequest = {
      code: formData.code.trim().toUpperCase(),
      description: formData.description.trim() || null,
      reward_type: formData.reward_type,
      discount_type: isDirectReward ? "PERCENTAGE" : formData.discount_type,
      discount_value: isDirectReward ? 0 : Number(formData.discount_value),
      max_discount_amount:
        !isDirectReward && formData.discount_type === "PERCENTAGE" && formData.max_discount_amount !== ""
          ? Number(formData.max_discount_amount)
          : null,
      min_order_amount: isDirectReward ? 0 : (Number(formData.min_order_amount) || 0),
      max_uses: formData.max_uses !== "" ? Number(formData.max_uses) : null,
      max_uses_per_user: Number(formData.max_uses_per_user) || 1,
      is_active: formData.is_active,
      allow_below_cost: isDirectReward ? false : formData.allow_below_cost,
      valid_from: formData.valid_from ? new Date(formData.valid_from).toISOString() : null,
      valid_until: formData.valid_until ? new Date(formData.valid_until).toISOString() : null,
      applicable_product_id:
        !isDirectReward && formData.applicable_product_id !== "" ? Number(formData.applicable_product_id) : null,
      applicable_category_id:
        !isDirectReward && formData.applicable_category_id !== "" ? Number(formData.applicable_category_id) : null,
      giveaway_id:
        isGiveaway && formData.giveaway_id !== "" ? Number(formData.giveaway_id) : null,
      giveaway_chance_count:
        isGiveaway ? (Number(formData.giveaway_chance_count) || 1) : 1,
      reward_product_id:
        isProduct && formData.reward_product_id !== "" ? Number(formData.reward_product_id) : null,
      reward_message:
        formData.reward_message.trim() || null,
      exhausted_message:
        formData.exhausted_message.trim() || null,
    };

    createCodeMutation.mutate(payload);
  };

  const handleSaveEditCode = (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingCode) return;
    setFormError(null);

    const isGiveaway = formData.reward_type === "GIVEAWAY_CHANCE";
    const isProduct = formData.reward_type === "PRODUCT";
    const isMessage = formData.reward_type === "MESSAGE";
    const isDirectReward = isGiveaway || isProduct || isMessage;

    if (isProduct && !formData.reward_product_id) {
      setFormError("Please select a target reward product from the catalog.");
      return;
    }
    if (isMessage && !formData.reward_message.trim()) {
      setFormError("Custom message cannot be empty for message reward promo codes.");
      return;
    }

    const payload: PromoCodeUpdateRequest = {
      description: formData.description.trim() || null,
      reward_type: formData.reward_type,
      discount_type: isDirectReward ? "PERCENTAGE" : formData.discount_type,
      discount_value: isDirectReward ? 0 : Number(formData.discount_value),
      max_discount_amount:
        !isDirectReward && formData.discount_type === "PERCENTAGE" && formData.max_discount_amount !== ""
          ? Number(formData.max_discount_amount)
          : null,
      min_order_amount: isDirectReward ? 0 : (Number(formData.min_order_amount) || 0),
      max_uses: formData.max_uses !== "" ? Number(formData.max_uses) : null,
      max_uses_per_user: Number(formData.max_uses_per_user) || 1,
      is_active: formData.is_active,
      allow_below_cost: isDirectReward ? false : formData.allow_below_cost,
      valid_from: formData.valid_from ? new Date(formData.valid_from).toISOString() : null,
      valid_until: formData.valid_until ? new Date(formData.valid_until).toISOString() : null,
      applicable_product_id:
        !isDirectReward && formData.applicable_product_id !== "" ? Number(formData.applicable_product_id) : null,
      applicable_category_id:
        !isDirectReward && formData.applicable_category_id !== "" ? Number(formData.applicable_category_id) : null,
      giveaway_id:
        isGiveaway ? (formData.giveaway_id !== "" ? Number(formData.giveaway_id) : null) : null,
      giveaway_chance_count:
        isGiveaway ? (Number(formData.giveaway_chance_count) || 1) : 1,
      reward_product_id:
        isProduct && formData.reward_product_id !== "" ? Number(formData.reward_product_id) : null,
      reward_message:
        formData.reward_message.trim() || null,
      exhausted_message:
        formData.exhausted_message.trim() || null,
    };

    updateCodeMutation.mutate({ id: editingCode.id, data: payload });
  };

  const copyToClipboard = (text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedCode(text);
    setTimeout(() => setCopiedCode(null), 2000);
  };

  // =========================================================================
  // TAB 2: TELEGRAM ANNOUNCEMENT BANNER STATE & LOGIC
  // =========================================================================
  const [isEditBannerOpen, setIsEditBannerOpen] = useState(false);
  const [isResetBannerConfirmOpen, setIsResetBannerConfirmOpen] = useState(false);
  const [editBannerText, setEditBannerText] = useState("");
  const [bannerFormError, setBannerFormError] = useState<string | null>(null);

  const {
    data: promoBanner,
    isLoading: isLoadingBanner,
    isFetching: isFetchingBanner,
    refetch: refetchBanner,
  } = useQuery<AdminPromotionsResponse>({
    queryKey: ["promotions_banner"],
    queryFn: getPromotions,
    enabled: activeTab === "banner",
  });

  const updateBannerMutation = useMutation({
    mutationFn: (text: string) => updatePromotions(text),
    onSuccess: (updated) => {
      queryClient.setQueryData(["promotions_banner"], updated);
      setIsEditBannerOpen(false);
      showSuccess("Promotion banner updated and broadcasted to Telegram.");
    },
    onError: (err: ApiError) => {
      setBannerFormError(err.message || "Failed to update promotion text.");
    },
  });

  const resetBannerMutation = useMutation({
    mutationFn: resetPromotions,
    onSuccess: (resetData) => {
      queryClient.setQueryData(["promotions_banner"], resetData);
      setIsResetBannerConfirmOpen(false);
      showSuccess("Promotion banner reverted to default announcement.");
    },
    onError: (err: ApiError) => {
      setBannerFormError(err.message || "Failed to reset promotion text.");
    },
  });

  const handleOpenEditBanner = () => {
    setEditBannerText(promoBanner?.text || "");
    setBannerFormError(null);
    setIsEditBannerOpen(true);
  };

  const handleSaveEditBanner = (e: React.FormEvent) => {
    e.preventDefault();
    setBannerFormError(null);
    const trimmed = editBannerText.trim();
    if (!trimmed) {
      setBannerFormError("Promotion banner text cannot be empty or whitespace.");
      return;
    }
    if (promoBanner?.max_length && trimmed.length > promoBanner.max_length) {
      setBannerFormError(`Promotion banner text cannot exceed ${promoBanner.max_length} characters.`);
      return;
    }
    updateBannerMutation.mutate(trimmed);
  };

  return (
    <div className="p-4 sm:p-6 lg:p-8 max-w-7xl mx-auto space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <div className="p-2 bg-emerald-500/10 rounded-xl border border-emerald-500/20 text-emerald-400">
              <Tag className="w-5 h-5" />
            </div>
            <h1 className="text-xl sm:text-2xl font-bold text-slate-100 tracking-tight">
              Promotions & Marketing
            </h1>
          </div>
          <p className="text-xs sm:text-sm text-slate-400 mt-1">
            Manage coupons, discount promo codes, usage limits, and Telegram announcement banners.
          </p>
        </div>

        {/* Tab Toggle */}
        <div className="flex bg-slate-900/80 p-1 rounded-xl border border-slate-800 self-start sm:self-auto">
          <button
            onClick={() => setActiveTab("promocodes")}
            className={`flex items-center gap-2 px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-all ${
              activeTab === "promocodes"
                ? "bg-emerald-600 text-white shadow-md"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Ticket className="w-3.5 h-3.5" />
            Promo Codes & Coupons
          </button>
          <button
            onClick={() => setActiveTab("banner")}
            className={`flex items-center gap-2 px-3.5 py-1.5 rounded-lg text-xs font-semibold transition-all ${
              activeTab === "banner"
                ? "bg-emerald-600 text-white shadow-md"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Megaphone className="w-3.5 h-3.5" />
            Telegram Banner
          </button>
        </div>
      </div>

      {/* Global Success Notification */}
      {successNotice && (
        <Alert variant="success" title="Action Completed">
          {successNotice}
        </Alert>
      )}

      {/* ===================================================================== */}
      {/* TAB 1: PROMO CODES ENGINE */}
      {/* ===================================================================== */}
      {activeTab === "promocodes" && (
        <div className="space-y-6">
          {/* Summary Metrics Bar */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 sm:gap-4">
            <Card className="bg-slate-900/60 border-slate-800/80">
              <CardContent className="p-4 sm:p-5 flex items-center gap-3">
                <div className="p-2.5 rounded-xl bg-blue-500/10 border border-blue-500/20 text-blue-400">
                  <Ticket className="w-5 h-5" />
                </div>
                <div>
                  <span className="text-[11px] text-slate-400 font-medium block">Total Codes</span>
                  <span className="text-lg sm:text-xl font-bold text-slate-100">
                    {promoCodesData?.metrics.total_codes ?? 0}
                  </span>
                </div>
              </CardContent>
            </Card>

            <Card className="bg-slate-900/60 border-slate-800/80">
              <CardContent className="p-4 sm:p-5 flex items-center gap-3">
                <div className="p-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/20 text-emerald-400">
                  <CheckCircle2 className="w-5 h-5" />
                </div>
                <div>
                  <span className="text-[11px] text-slate-400 font-medium block">Active Campaigns</span>
                  <span className="text-lg sm:text-xl font-bold text-slate-100">
                    {promoCodesData?.metrics.active_codes ?? 0}
                  </span>
                </div>
              </CardContent>
            </Card>

            <Card className="bg-slate-900/60 border-slate-800/80">
              <CardContent className="p-4 sm:p-5 flex items-center gap-3">
                <div className="p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-400">
                  <Users className="w-5 h-5" />
                </div>
                <div>
                  <span className="text-[11px] text-slate-400 font-medium block">Total Redemptions</span>
                  <span className="text-lg sm:text-xl font-bold text-slate-100">
                    {promoCodesData?.metrics.total_redemptions ?? 0}
                  </span>
                </div>
              </CardContent>
            </Card>

            <Card className="bg-slate-900/60 border-slate-800/80">
              <CardContent className="p-4 sm:p-5 flex items-center gap-3">
                <div className="p-2.5 rounded-xl bg-purple-500/10 border border-purple-500/20 text-purple-400">
                  <DollarSign className="w-5 h-5" />
                </div>
                <div>
                  <span className="text-[11px] text-slate-400 font-medium block">Total Discount Given</span>
                  <span className="text-lg sm:text-xl font-bold text-slate-100">
                    {promoCodesData?.metrics.total_discount_given?.toFixed(2) ?? "0.00"} EGP
                  </span>
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Action Bar */}
          <div className="flex flex-col md:flex-row items-stretch md:items-center justify-between gap-3 bg-slate-900/60 p-3 rounded-2xl border border-slate-800/80">
            <div className="flex flex-1 flex-wrap items-center gap-2.5">
              {/* Search */}
              <div className="relative flex-1 min-w-[200px]">
                <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  placeholder="Search by code or description..."
                  value={promoSearch}
                  onChange={(e) => {
                    setPromoSearch(e.target.value);
                    setPromoPage(1);
                  }}
                  className="w-full pl-8 pr-3 py-1.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors"
                />
              </div>

              {/* Discount Type Filter */}
              <select
                value={discountTypeFilter}
                onChange={(e) => {
                  setDiscountTypeFilter(e.target.value);
                  setPromoPage(1);
                }}
                className="px-2.5 py-1.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-300 focus:outline-none focus:border-emerald-500"
              >
                <option value="">All Types</option>
                <option value="PERCENTAGE">Percentage (%)</option>
                <option value="FIXED">Fixed Amount (EGP)</option>
              </select>

              {/* Status Filter */}
              <select
                value={activeFilter}
                onChange={(e) => {
                  setActiveFilter(e.target.value);
                  setPromoPage(1);
                }}
                className="px-2.5 py-1.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-300 focus:outline-none focus:border-emerald-500"
              >
                <option value="">All Statuses</option>
                <option value="true">Active Only</option>
                <option value="false">Disabled Only</option>
              </select>

              {/* Refresh */}
              <Button
                variant="outline"
                size="sm"
                onClick={() => refetchCodes()}
                disabled={isFetchingCodes}
                className="h-8 px-2.5 text-slate-400"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${isFetchingCodes ? "animate-spin" : ""}`} />
              </Button>
            </div>

            {/* Create Button */}
            <Button
              variant="primary"
              size="sm"
              onClick={handleOpenCreate}
              className="gap-1.5 h-8 font-semibold shadow-md shadow-emerald-950/40"
            >
              <Plus className="w-3.5 h-3.5" />
              Create Promo Code
            </Button>
          </div>

          {/* Promo Codes Table */}
          <Card className="bg-slate-900/60 border-slate-800/80 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs text-slate-300 border-collapse">
                <thead className="bg-slate-950/60 text-[10px] font-semibold text-slate-400 uppercase tracking-wider border-b border-slate-800">
                  <tr>
                    <th className="py-3 px-4">Promo Code</th>
                    <th className="py-3 px-4">Discount</th>
                    <th className="py-3 px-4">Min. Spend</th>
                    <th className="py-3 px-4">Redemptions</th>
                    <th className="py-3 px-4">User Limit</th>
                    <th className="py-3 px-4">Profit Guard</th>
                    <th className="py-3 px-4">Validity</th>
                    <th className="py-3 px-4">Status</th>
                    <th className="py-3 px-4 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-sans">
                  {isLoadingCodes ? (
                    Array.from({ length: 4 }).map((_, idx) => (
                      <tr key={idx}>
                        <td colSpan={9} className="p-4">
                          <Skeleton className="h-6 w-full bg-slate-800/40" />
                        </td>
                      </tr>
                    ))
                  ) : !promoCodesData?.items || promoCodesData.items.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="p-8 text-center">
                        <EmptyState
                          title="No promo codes found"
                          description="Create your first discount promo code to launch special campaigns."
                          action={
                            <Button variant="outline" size="sm" onClick={handleOpenCreate}>
                              <Plus className="w-3.5 h-3.5 mr-1" /> Create Code
                            </Button>
                          }
                        />
                      </td>
                    </tr>
                  ) : (
                    promoCodesData.items.map((item) => {
                      const now = new Date();
                      const from = item.valid_from ? new Date(item.valid_from) : null;
                      const until = item.valid_until ? new Date(item.valid_until) : null;
                      const isExpired = until && now > until;
                      const isScheduled = from && now < from;

                      return (
                        <tr
                          key={item.id}
                          className="hover:bg-slate-800/30 transition-colors group"
                        >
                          {/* Code */}
                          <td className="py-3 px-4 font-mono font-bold text-slate-100">
                            <div className="flex items-center gap-1.5">
                              <span className="px-2 py-0.5 rounded-md bg-slate-800 text-emerald-400 border border-slate-700/80">
                                {item.code}
                              </span>
                              <button
                                onClick={() => copyToClipboard(item.code)}
                                className="text-slate-500 hover:text-slate-300 p-1"
                                title="Copy code"
                              >
                                {copiedCode === item.code ? (
                                  <Check className="w-3 h-3 text-emerald-400" />
                                ) : (
                                  <Copy className="w-3 h-3" />
                                )}
                              </button>
                            </div>
                            {item.description && (
                              <span className="text-[11px] font-sans font-normal text-slate-400 block truncate max-w-[200px] mt-0.5">
                                {item.description}
                              </span>
                            )}
                          </td>

                          {/* Discount / Reward */}
                          <td className="py-3 px-4">
                            {item.reward_type === "GIVEAWAY_CHANCE" ? (
                              <div>
                                <span className="font-semibold text-amber-400 flex items-center gap-1">
                                  <Ticket className="w-3.5 h-3.5" />
                                  {item.giveaway_chance_count || 1} Ticket{(item.giveaway_chance_count || 1) > 1 ? "s" : ""}
                                </span>
                                <span className="text-[10px] text-slate-400 block truncate max-w-[150px]" title={item.giveaway_name || "Global Package"}>
                                  {item.giveaway_name || (item.giveaway_id ? `Giveaway #${item.giveaway_id}` : "Global Package")}
                                </span>
                              </div>
                            ) : item.reward_type === "PRODUCT" ? (
                              <div>
                                <span className="font-semibold text-sky-400 flex items-center gap-1">
                                  <Package className="w-3.5 h-3.5" />
                                  Free Product
                                </span>
                                <span className="text-[10px] text-slate-300 block truncate max-w-[150px]" title={item.reward_product_name || `Product #${item.reward_product_id}`}>
                                  {item.reward_product_name || `Product #${item.reward_product_id}`}
                                </span>
                              </div>
                            ) : item.reward_type === "MESSAGE" ? (
                              <div>
                                <span className="font-semibold text-purple-400 flex items-center gap-1">
                                  <MessageSquareText className="w-3.5 h-3.5" />
                                  Custom Message
                                </span>
                                <span className="text-[10px] text-slate-400 block truncate max-w-[150px]" title={item.reward_message || ""}>
                                  {item.reward_message ? `"${item.reward_message}"` : "Direct Message"}
                                </span>
                              </div>
                            ) : item.discount_type === "PERCENTAGE" ? (
                              <div>
                                <span className="font-semibold text-purple-400">
                                  {item.discount_value}% OFF
                                </span>
                                {item.max_discount_amount ? (
                                  <span className="text-[10px] text-slate-400 block">
                                    Capped at {item.max_discount_amount} EGP
                                  </span>
                                ) : (
                                  <span className="text-[10px] text-slate-500 block">No cap</span>
                                )}
                              </div>
                            ) : (
                              <div>
                                <span className="font-semibold text-emerald-400">
                                  {item.discount_value.toFixed(2)} EGP
                                </span>
                                <span className="text-[10px] text-slate-400 block">Fixed deduction</span>
                              </div>
                            )}
                          </td>

                          {/* Min. Spend */}
                          <td className="py-3 px-4 font-mono">
                            {item.reward_type === "GIVEAWAY_CHANCE" || item.reward_type === "PRODUCT" || item.reward_type === "MESSAGE" ? (
                              <span className="text-slate-500 font-sans text-xs">— (Direct Claim)</span>
                            ) : item.min_order_amount > 0 ? (
                              <span>{item.min_order_amount.toFixed(2)} EGP</span>
                            ) : (
                              <span className="text-slate-500 font-sans">None</span>
                            )}
                          </td>

                          {/* Redemptions */}
                          <td className="py-3 px-4 font-mono">
                            <div className="flex items-center gap-1.5">
                              <span className="font-semibold text-slate-200">
                                {item.used_count}
                              </span>
                              <span className="text-slate-500">
                                / {item.max_uses !== null ? item.max_uses : "∞"}
                              </span>
                            </div>
                            {item.max_uses !== null && item.max_uses > 0 && (
                              <div className="w-20 h-1.5 bg-slate-800 rounded-full mt-1 overflow-hidden">
                                <div
                                  className={`h-full ${
                                    item.used_count >= item.max_uses
                                      ? "bg-rose-500"
                                      : "bg-emerald-500"
                                  }`}
                                  style={{
                                    width: `${Math.min(
                                      100,
                                      (item.used_count / item.max_uses) * 100
                                    )}%`,
                                  }}
                                />
                              </div>
                            )}
                          </td>

                          {/* User Limit */}
                          <td className="py-3 px-4">
                            <span className="text-slate-300 font-mono">
                              {item.max_uses_per_user}
                            </span>{" "}
                            <span className="text-[10px] text-slate-500">/ user</span>
                          </td>

                          {/* Profit Guard */}
                          <td className="py-3 px-4">
                            {item.reward_type === "GIVEAWAY_CHANCE" || item.reward_type === "PRODUCT" || item.reward_type === "MESSAGE" ? (
                              <span className="text-slate-500 font-sans text-xs">—</span>
                            ) : item.allow_below_cost ? (
                              <Badge variant="warning" className="gap-1 text-[10px]">
                                <ShieldAlert className="w-3 h-3" /> Below Cost
                              </Badge>
                            ) : (
                              <Badge variant="success" className="gap-1 text-[10px]">
                                <ShieldCheck className="w-3 h-3" /> Protected
                              </Badge>
                            )}
                          </td>

                          {/* Validity Window */}
                          <td className="py-3 px-4 text-[11px]">
                            {isExpired ? (
                              <span className="text-rose-400 font-semibold">Expired</span>
                            ) : isScheduled ? (
                              <span className="text-amber-400 font-semibold">Scheduled</span>
                            ) : (
                              <span className="text-emerald-400 font-semibold">Live</span>
                            )}
                            {item.valid_until && (
                              <span className="text-[10px] text-slate-500 block">
                                Ends {formatDate(item.valid_until)}
                              </span>
                            )}
                          </td>

                          {/* Status */}
                          <td className="py-3 px-4">
                            <button
                              onClick={() =>
                                toggleActiveMutation.mutate({
                                  id: item.id,
                                  is_active: !item.is_active,
                                })
                              }
                              className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border transition-all ${
                                item.is_active
                                  ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/30 hover:bg-emerald-500/20"
                                  : "bg-slate-800 text-slate-400 border-slate-700 hover:bg-slate-700"
                              }`}
                            >
                              {item.is_active ? "Active" : "Disabled"}
                            </button>
                          </td>

                          {/* Actions */}
                          <td className="py-3 px-4 text-right space-x-1.5">
                            <button
                              onClick={() => {
                                setViewingUsagesCode(item);
                                setUsagesPage(1);
                                setIsUsagesOpen(true);
                              }}
                              className="p-1.5 text-slate-400 hover:text-blue-400 transition-colors"
                              title="View Redemption History Ledger"
                            >
                              <History className="w-3.5 h-3.5" />
                            </button>
                            <button
                              onClick={() => handleOpenEditCode(item)}
                              className="p-1.5 text-slate-400 hover:text-emerald-400 transition-colors"
                              title="Edit Promo Code"
                            >
                              <Edit3 className="w-3.5 h-3.5" />
                            </button>
                            <button
                              onClick={() => {
                                setDeletingCode(item);
                                setIsDeleteConfirmOpen(true);
                              }}
                              className="p-1.5 text-slate-400 hover:text-rose-400 transition-colors"
                              title="Delete or Deactivate"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>

            {/* Pagination */}
            {promoCodesData && promoCodesData.total_pages > 1 && (
              <div className="flex items-center justify-between p-4 border-t border-slate-800 bg-slate-950/40 text-xs text-slate-400">
                <span>
                  Showing page {promoCodesData.page} of {promoCodesData.total_pages} (
                  {promoCodesData.total} total)
                </span>
                <div className="flex gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={promoPage <= 1}
                    onClick={() => setPromoPage((p) => Math.max(1, p - 1))}
                  >
                    Previous
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={promoPage >= promoCodesData.total_pages}
                    onClick={() => setPromoPage((p) => p + 1)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
          </Card>
        </div>
      )}

      {/* ===================================================================== */}
      {/* TAB 2: TELEGRAM ANNOUNCEMENT BANNER */}
      {/* ===================================================================== */}
      {activeTab === "banner" && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
            {/* Banner Preview Card */}
            <div className="lg:col-span-2">
              <Card className="bg-slate-900/60 border-slate-800/80 shadow-xl overflow-hidden">
                <CardHeader className="border-b border-slate-800/80 bg-slate-950/40 p-5">
                  <div className="flex items-center justify-between">
                    <div>
                      <CardTitle className="text-base font-bold text-slate-100 flex items-center gap-2">
                        <Megaphone className="w-4 h-4 text-emerald-400" />
                        Live Telegram Announcement
                      </CardTitle>
                      <CardDescription className="text-xs text-slate-400 mt-1">
                        Active message rendered when customers view promotions in the bot.
                      </CardDescription>
                    </div>
                    <Badge variant={promoBanner?.is_customized ? "success" : "neutral"}>
                      {promoBanner?.is_customized ? "Customized" : "Default Template"}
                    </Badge>
                  </div>
                </CardHeader>

                <CardContent className="p-6 space-y-6">
                  {isLoadingBanner ? (
                    <Skeleton className="h-32 w-full bg-slate-800/40" />
                  ) : (
                    <div className="relative rounded-2xl bg-slate-950/90 border border-slate-800 p-5 shadow-inner">
                      <div className="flex items-center gap-2 text-[11px] text-slate-500 font-mono mb-3 pb-2 border-b border-slate-800/60">
                        <Clock className="w-3 h-3" />
                        <span>Last updated: {formatDate(promoBanner?.updated_at)}</span>
                      </div>
                      <p className="text-xs sm:text-sm text-slate-200 whitespace-pre-wrap leading-relaxed font-sans">
                        {promoBanner?.text}
                      </p>
                    </div>
                  )}

                  <div className="flex flex-wrap items-center gap-3 pt-2">
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={handleOpenEditBanner}
                      className="gap-2"
                    >
                      <Edit3 className="w-3.5 h-3.5" />
                      Edit Announcement
                    </Button>
                    {promoBanner?.is_customized && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setIsResetBannerConfirmOpen(true)}
                        className="gap-2 text-rose-400 hover:text-rose-300"
                      >
                        <RotateCcw className="w-3.5 h-3.5" />
                        Revert to Default
                      </Button>
                    )}
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => refetchBanner()}
                      disabled={isFetchingBanner}
                      className="h-8 px-2.5 text-slate-400"
                    >
                      <RefreshCw
                        className={`w-3.5 h-3.5 ${isFetchingBanner ? "animate-spin" : ""}`}
                      />
                    </Button>
                  </div>
                </CardContent>
              </Card>
            </div>

            {/* Banner Guide Sidebar */}
            <div>
              <Card className="bg-slate-900/60 border-slate-800/80">
                <CardHeader className="border-b border-slate-800/80 bg-slate-950/40 p-4">
                  <CardTitle className="text-xs font-bold text-slate-300 uppercase tracking-wider flex items-center gap-2">
                    <Sparkles className="w-3.5 h-3.5 text-amber-400" />
                    Announcement Best Practices
                  </CardTitle>
                </CardHeader>
                <CardContent className="p-5 space-y-4 text-xs text-slate-400 leading-relaxed">
                  <p>
                    This announcement banner is displayed when users click the <b>Offers / Promotions</b>{" "}
                    button in the Telegram bot menu.
                  </p>
                  <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800 space-y-2">
                    <span className="text-[10px] uppercase font-bold text-slate-300 block">
                      💡 Pro Tip
                    </span>
                    <p className="text-[11px] text-slate-400">
                      Share your active promo code here (e.g. <code>SUB10</code>) so customers know what to
                      enter during checkout!
                    </p>
                  </div>
                </CardContent>
              </Card>
            </div>
          </div>
        </div>
      )}

      {/* ===================================================================== */}
      {/* MODAL: CREATE PROMO CODE */}
      {/* ===================================================================== */}
      <Dialog
        isOpen={isCreateOpen}
        onClose={() => !createCodeMutation.isPending && setIsCreateOpen(false)}
        title="Create New Promo Code"
        description="Configure discount values, thresholds, usage limits, and profit margin guards."
        size="lg"
      >
        <form onSubmit={handleSaveCreate} className="space-y-4">
          {formError && (
            <Alert variant="error" title="Validation Error">
              {formError}
            </Alert>
          )}

          {/* Reward Action Selector */}
          <div className="space-y-1.5">
            <label className="block text-xs font-semibold text-slate-300">
              Reward Action <span className="text-rose-400">*</span>
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
              <button
                type="button"
                onClick={() => setFormData({ ...formData, reward_type: "DISCOUNT" })}
                className={`p-3 rounded-xl border text-left transition-all flex items-start gap-2.5 ${
                  formData.reward_type === "DISCOUNT"
                    ? "bg-emerald-500/10 border-emerald-500/40 text-emerald-300 ring-1 ring-emerald-500/30"
                    : "bg-slate-900/60 border-slate-800 text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <Tag className="w-4 h-4 mt-0.5 text-emerald-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold">Order Discount</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">Deduct percentage or fixed amount during checkout</div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setFormData({ ...formData, reward_type: "GIVEAWAY_CHANCE" })}
                className={`p-3 rounded-xl border text-left transition-all flex items-start gap-2.5 ${
                  formData.reward_type === "GIVEAWAY_CHANCE"
                    ? "bg-amber-500/10 border-amber-500/40 text-amber-300 ring-1 ring-amber-500/30"
                    : "bg-slate-900/60 border-slate-800 text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <Ticket className="w-4 h-4 mt-0.5 text-amber-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold">Giveaway Tickets</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">Direct redemption for giveaway chances</div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setFormData({ ...formData, reward_type: "PRODUCT" })}
                className={`p-3 rounded-xl border text-left transition-all flex items-start gap-2.5 ${
                  formData.reward_type === "PRODUCT"
                    ? "bg-sky-500/10 border-sky-500/40 text-sky-300 ring-1 ring-sky-500/30"
                    : "bg-slate-900/60 border-slate-800 text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <Package className="w-4 h-4 mt-0.5 text-sky-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold">Free Product</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">Instant 100% free product grant & delivery</div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setFormData({ ...formData, reward_type: "MESSAGE" })}
                className={`p-3 rounded-xl border text-left transition-all flex items-start gap-2.5 ${
                  formData.reward_type === "MESSAGE"
                    ? "bg-purple-500/10 border-purple-500/40 text-purple-300 ring-1 ring-purple-500/30"
                    : "bg-slate-900/60 border-slate-800 text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <MessageSquareText className="w-4 h-4 mt-0.5 text-purple-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold">Custom Message</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">Private text, secret key, or instructions</div>
                </div>
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {/* Code */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">
                Promo Code <span className="text-rose-400">*</span>
              </label>
              <input
                type="text"
                required
                placeholder="e.g. SAVE20, WELCOME50, FREECHANCE"
                value={formData.code}
                onChange={(e) =>
                  setFormData({ ...formData, code: e.target.value.toUpperCase().trim() })
                }
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono font-bold text-emerald-400 placeholder-slate-600 focus:outline-none focus:border-emerald-500"
              />
            </div>

            {formData.reward_type === "GIVEAWAY_CHANCE" && (
              <>
                {/* Target Giveaway Package */}
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-300">
                    Target Giveaway Package <span className="text-rose-400">*</span>
                  </label>
                  <select
                    value={formData.giveaway_id}
                    onChange={(e) => setFormData({ ...formData, giveaway_id: e.target.value })}
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-amber-500"
                  >
                    <option value="">🌐 Global Giveaway Package (Any Active Campaign)</option>
                    {availableGiveaways.map((gw) => (
                      <option key={gw.id} value={gw.id}>
                        🎁 #{gw.id} - {gw.name} ({gw.status})
                      </option>
                    ))}
                  </select>
                </div>

                {/* Free Chance Count */}
                <div className="space-y-1 sm:col-span-2">
                  <label className="block text-xs font-medium text-slate-300">
                    Free Tickets Granted <span className="text-rose-400">*</span>
                  </label>
                  <input
                    type="number"
                    min="1"
                    max="100"
                    required
                    value={formData.giveaway_chance_count}
                    onChange={(e) =>
                      setFormData({ ...formData, giveaway_chance_count: parseInt(e.target.value, 10) || 1 })
                    }
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-amber-500"
                  />
                </div>
              </>
            )}

            {formData.reward_type === "PRODUCT" && (
              <div className="space-y-1 sm:col-span-2">
                <label className="block text-xs font-medium text-slate-300">
                  Target Reward Product <span className="text-rose-400">*</span>
                </label>
                <select
                  value={formData.reward_product_id}
                  onChange={(e) => setFormData({ ...formData, reward_product_id: e.target.value })}
                  className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-sky-500"
                  required
                >
                  <option value="">Select a catalog product to grant for free...</option>
                  {availableProducts.map((p) => (
                    <option key={p.id} value={p.id}>
                      📦 #{p.id} - {p.name} ({Number(p.customer_price).toFixed(2)} EGP)
                    </option>
                  ))}
                </select>
                <p className="text-[11px] text-slate-400">
                  When a user redeems this promo code, a zero-cost order is generated and queued for automated fulfillment.
                </p>
              </div>
            )}

            {formData.reward_type === "DISCOUNT" && (
              <>
                {/* Discount Type */}
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-300">
                    Discount Type <span className="text-rose-400">*</span>
                  </label>
                  <select
                    value={formData.discount_type}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        discount_type: e.target.value as "PERCENTAGE" | "FIXED",
                      })
                    }
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-emerald-500"
                  >
                    <option value="PERCENTAGE">Percentage (%) Discount</option>
                    <option value="FIXED">Fixed Amount (EGP) Discount</option>
                  </select>
                </div>

                {/* Discount Value */}
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-300">
                    {formData.discount_type === "PERCENTAGE" ? "Discount Percentage (%)" : "Discount Amount (EGP)"}{" "}
                    <span className="text-rose-400">*</span>
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    max={formData.discount_type === "PERCENTAGE" ? "100" : "999999"}
                    required
                    value={formData.discount_value}
                    onChange={(e) =>
                      setFormData({ ...formData, discount_value: parseFloat(e.target.value) || 0 })
                    }
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
                  />
                </div>

                {/* Max Discount Cap (for Percentage) */}
                {formData.discount_type === "PERCENTAGE" && (
                  <div className="space-y-1">
                    <label className="block text-xs font-medium text-slate-300">
                      Max Cap Amount (EGP) <span className="text-slate-500">(Optional)</span>
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      min="0.01"
                      placeholder="e.g. 50.00 (No limit if empty)"
                      value={formData.max_discount_amount}
                      onChange={(e) =>
                        setFormData({ ...formData, max_discount_amount: e.target.value })
                      }
                      className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                )}

                {/* Min Order Spend */}
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-300">
                    Minimum Order Spend (EGP)
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    value={formData.min_order_amount}
                    onChange={(e) =>
                      setFormData({ ...formData, min_order_amount: parseFloat(e.target.value) || 0 })
                    }
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
                  />
                </div>
              </>
            )}
          </div>

          {/* Custom Message Field */}
          <div className="space-y-1">
            <label className="block text-xs font-medium text-slate-300">
              {formData.reward_type === "MESSAGE" ? (
                <>
                  Custom Message Text <span className="text-rose-400">*</span>
                </>
              ) : (
                <>
                  Accompanying Message / Delivery Note <span className="text-slate-500">(Optional)</span>
                </>
              )}
            </label>
            <textarea
              rows={3}
              required={formData.reward_type === "MESSAGE"}
              placeholder={
                formData.reward_type === "MESSAGE"
                  ? "Enter the custom message, secret voucher key, account access instructions, or private link to deliver to the customer..."
                  : "e.g. Enjoy your free gift from SubZone Market! Contact support if you need assistance."
              }
              value={formData.reward_message}
              onChange={(e) => setFormData({ ...formData, reward_message: e.target.value })}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-600 focus:outline-none focus:border-purple-500 resize-y"
            />
            <p className="text-[11px] text-slate-500">
              {formData.reward_type === "MESSAGE"
                ? "This exact message will be displayed directly to the customer in Telegram when they redeem the promo code."
                : "Optionally displayed to the customer alongside their reward grant upon redemption."}
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {/* Max Global Uses */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">
                Global Redemptions Cap <span className="text-slate-500">(Optional)</span>
              </label>
              <input
                type="number"
                min="1"
                placeholder="Unlimited if empty"
                value={formData.max_uses}
                onChange={(e) => setFormData({ ...formData, max_uses: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
              />
            </div>

            {/* Max Uses Per User */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">
                Max Uses Per Customer
              </label>
              <input
                type="number"
                min="1"
                required
                value={formData.max_uses_per_user}
                onChange={(e) =>
                  setFormData({
                    ...formData,
                    max_uses_per_user: parseInt(e.target.value, 10) || 1,
                  })
                }
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
              />
            </div>

            {/* Start Date */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">
                Valid From (UTC) <span className="text-slate-500">(Optional)</span>
              </label>
              <input
                type="datetime-local"
                value={formData.valid_from}
                onChange={(e) => setFormData({ ...formData, valid_from: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
              />
            </div>

            {/* End Date */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">
                Valid Until (UTC) <span className="text-slate-500">(Optional)</span>
              </label>
              <input
                type="datetime-local"
                value={formData.valid_until}
                onChange={(e) => setFormData({ ...formData, valid_until: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
              />
            </div>
          </div>

          {/* Description */}
          <div className="space-y-1">
            <label className="block text-xs font-medium text-slate-300">
              Description / Internal Note
            </label>
            <input
              type="text"
              placeholder="e.g. Summer Ramadan special discount campaign"
              value={formData.description}
              onChange={(e) => setFormData({ ...formData, description: e.target.value })}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
            />
          </div>

          {/* Custom Depleted Message */}
          <div className="space-y-1">
            <label className="block text-xs font-medium text-slate-300">
              Completely Used Message <span className="text-slate-500">(Optional)</span>
            </label>
            <textarea
              rows={2}
              placeholder="Custom message shown to customers if this code has reached its maximum global redemptions cap..."
              value={formData.exhausted_message}
              onChange={(e) => setFormData({ ...formData, exhausted_message: e.target.value })}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-600 focus:outline-none focus:border-amber-500 resize-y"
            />
            <p className="text-[11px] text-slate-500">
              Informs customers when this promo code's global limit is exhausted.
            </p>
          </div>

          {/* Profit Margin Guard Checkbox (Order Discount only) */}
          {formData.reward_type === "DISCOUNT" && (
            <div className="p-3 bg-slate-950/80 rounded-xl border border-slate-800 space-y-2">
              <div className="flex items-center gap-2.5">
                <input
                  type="checkbox"
                  id="allow_below_cost"
                  checked={formData.allow_below_cost}
                  onChange={(e) =>
                    setFormData({ ...formData, allow_below_cost: e.target.checked })
                  }
                  className="w-4 h-4 rounded text-emerald-600 bg-slate-900 border-slate-700 focus:ring-0 focus:ring-offset-0"
                />
                <label htmlFor="allow_below_cost" className="text-xs font-semibold text-slate-200 cursor-pointer">
                  Allow Discount Below Supplier Cost (Loss-Leader Campaign)
                </label>
              </div>
              <p className="text-[11px] text-slate-400 pl-6 leading-relaxed">
                When unchecked (default), SubZone Market automatically caps the discount so customer price
                never drops below wholesale cost, preventing accidental negative gross profit.
              </p>
            </div>
          )}

          {/* Active Status */}
          <div className="flex items-center gap-2.5">
            <input
              type="checkbox"
              id="is_active"
              checked={formData.is_active}
              onChange={(e) => setFormData({ ...formData, is_active: e.target.checked })}
              className="w-4 h-4 rounded text-emerald-600 bg-slate-900 border-slate-700 focus:ring-0 focus:ring-offset-0"
            />
            <label htmlFor="is_active" className="text-xs font-semibold text-slate-200 cursor-pointer">
              Enable Promo Code Immediately
            </label>
          </div>

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={createCodeMutation.isPending}
              onClick={() => setIsCreateOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={createCodeMutation.isPending}
              isLoading={createCodeMutation.isPending}
            >
              Create Promo Code
            </Button>
          </div>
        </form>
      </Dialog>

      {/* ===================================================================== */}
      {/* MODAL: EDIT PROMO CODE */}
      {/* ===================================================================== */}
      <Dialog
        isOpen={isEditCodeOpen}
        onClose={() => !updateCodeMutation.isPending && setIsEditCodeOpen(false)}
        title={`Edit Promo Code: ${editingCode?.code}`}
        description="Update discount settings, usage limits, and active status."
        size="lg"
      >
        <form onSubmit={handleSaveEditCode} className="space-y-4">
          {formError && (
            <Alert variant="error" title="Validation Error">
              {formError}
            </Alert>
          )}

          {/* Reward Action Selector in Edit */}
          <div className="space-y-1.5">
            <label className="block text-xs font-semibold text-slate-300">
              Reward Action
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
              <button
                type="button"
                onClick={() => setFormData({ ...formData, reward_type: "DISCOUNT" })}
                className={`p-3 rounded-xl border text-left transition-all flex items-start gap-2.5 ${
                  formData.reward_type === "DISCOUNT"
                    ? "bg-emerald-500/10 border-emerald-500/40 text-emerald-300 ring-1 ring-emerald-500/30"
                    : "bg-slate-900/60 border-slate-800 text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <Tag className="w-4 h-4 mt-0.5 text-emerald-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold">Order Discount</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">Deduct percentage or fixed amount on orders</div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setFormData({ ...formData, reward_type: "GIVEAWAY_CHANCE" })}
                className={`p-3 rounded-xl border text-left transition-all flex items-start gap-2.5 ${
                  formData.reward_type === "GIVEAWAY_CHANCE"
                    ? "bg-amber-500/10 border-amber-500/40 text-amber-300 ring-1 ring-amber-500/30"
                    : "bg-slate-900/60 border-slate-800 text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <Ticket className="w-4 h-4 mt-0.5 text-amber-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold">Giveaway Tickets</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">Direct attempts on giveaways</div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setFormData({ ...formData, reward_type: "PRODUCT" })}
                className={`p-3 rounded-xl border text-left transition-all flex items-start gap-2.5 ${
                  formData.reward_type === "PRODUCT"
                    ? "bg-sky-500/10 border-sky-500/40 text-sky-300 ring-1 ring-sky-500/30"
                    : "bg-slate-900/60 border-slate-800 text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <Package className="w-4 h-4 mt-0.5 text-sky-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold">Free Product</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">Free product grant & automated delivery</div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setFormData({ ...formData, reward_type: "MESSAGE" })}
                className={`p-3 rounded-xl border text-left transition-all flex items-start gap-2.5 ${
                  formData.reward_type === "MESSAGE"
                    ? "bg-purple-500/10 border-purple-500/40 text-purple-300 ring-1 ring-purple-500/30"
                    : "bg-slate-900/60 border-slate-800 text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                <MessageSquareText className="w-4 h-4 mt-0.5 text-purple-400 shrink-0" />
                <div>
                  <div className="text-xs font-bold">Custom Message</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">Deliver private text, secret key, or instructions</div>
                </div>
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {formData.reward_type === "GIVEAWAY_CHANCE" && (
              <>
                {/* Target Giveaway Package */}
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-300">Target Giveaway Package</label>
                  <select
                    value={formData.giveaway_id}
                    onChange={(e) => setFormData({ ...formData, giveaway_id: e.target.value })}
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-amber-500"
                  >
                    <option value="">🌐 Global Giveaway Package (Any Active Campaign)</option>
                    {availableGiveaways.map((gw) => (
                      <option key={gw.id} value={gw.id}>
                        🎁 #{gw.id} - {gw.name} ({gw.status})
                      </option>
                    ))}
                  </select>
                </div>

                {/* Free Chance Count */}
                <div className="space-y-1 sm:col-span-2">
                  <label className="block text-xs font-medium text-slate-300">Free Tickets Granted</label>
                  <input
                    type="number"
                    min="1"
                    max="100"
                    value={formData.giveaway_chance_count}
                    onChange={(e) =>
                      setFormData({ ...formData, giveaway_chance_count: parseInt(e.target.value, 10) || 1 })
                    }
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-amber-500"
                  />
                </div>
              </>
            )}

            {formData.reward_type === "PRODUCT" && (
              <div className="space-y-1 sm:col-span-2">
                <label className="block text-xs font-medium text-slate-300">Target Reward Product</label>
                <select
                  value={formData.reward_product_id}
                  onChange={(e) => setFormData({ ...formData, reward_product_id: e.target.value })}
                  className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-sky-500"
                >
                  <option value="">Select a catalog product to grant for free...</option>
                  {availableProducts.map((p) => (
                    <option key={p.id} value={p.id}>
                      📦 #{p.id} - {p.name} ({Number(p.customer_price).toFixed(2)} EGP)
                    </option>
                  ))}
                </select>
              </div>
            )}

            {formData.reward_type === "DISCOUNT" && (
              <>
                {/* Discount Type */}
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-300">Discount Type</label>
                  <select
                    value={formData.discount_type}
                    onChange={(e) =>
                      setFormData({
                        ...formData,
                        discount_type: e.target.value as "PERCENTAGE" | "FIXED",
                      })
                    }
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-emerald-500"
                  >
                    <option value="PERCENTAGE">Percentage (%) Discount</option>
                    <option value="FIXED">Fixed Amount (EGP) Discount</option>
                  </select>
                </div>

                {/* Discount Value */}
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-300">
                    {formData.discount_type === "PERCENTAGE" ? "Discount Percentage (%)" : "Discount Amount (EGP)"}
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    required
                    value={formData.discount_value}
                    onChange={(e) =>
                      setFormData({ ...formData, discount_value: parseFloat(e.target.value) || 0 })
                    }
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
                  />
                </div>

                {/* Max Cap (Percentage) */}
                {formData.discount_type === "PERCENTAGE" && (
                  <div className="space-y-1">
                    <label className="block text-xs font-medium text-slate-300">
                      Max Cap Amount (EGP)
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      min="0.01"
                      placeholder="Unlimited if empty"
                      value={formData.max_discount_amount}
                      onChange={(e) =>
                        setFormData({ ...formData, max_discount_amount: e.target.value })
                      }
                      className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
                    />
                  </div>
                )}

                {/* Min Order Spend */}
                <div className="space-y-1">
                  <label className="block text-xs font-medium text-slate-300">
                    Minimum Order Spend (EGP)
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    value={formData.min_order_amount}
                    onChange={(e) =>
                      setFormData({ ...formData, min_order_amount: parseFloat(e.target.value) || 0 })
                    }
                    className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
                  />
                </div>
              </>
            )}
          </div>

          {/* Custom Message Field */}
          <div className="space-y-1">
            <label className="block text-xs font-medium text-slate-300">
              {formData.reward_type === "MESSAGE" ? (
                <>
                  Custom Message Text <span className="text-rose-400">*</span>
                </>
              ) : (
                <>
                  Accompanying Message / Delivery Note <span className="text-slate-500">(Optional)</span>
                </>
              )}
            </label>
            <textarea
              rows={3}
              required={formData.reward_type === "MESSAGE"}
              placeholder={
                formData.reward_type === "MESSAGE"
                  ? "Enter the custom message, secret voucher key, or private link to deliver..."
                  : "e.g. Enjoy your free gift from SubZone Market! Contact support if you need assistance."
              }
              value={formData.reward_message}
              onChange={(e) => setFormData({ ...formData, reward_message: e.target.value })}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-600 focus:outline-none focus:border-purple-500 resize-y"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {/* Max Global Uses */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">
                Global Redemptions Cap
              </label>
              <input
                type="number"
                min="1"
                placeholder="Unlimited if empty"
                value={formData.max_uses}
                onChange={(e) => setFormData({ ...formData, max_uses: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
              />
            </div>

            {/* Max Uses Per User */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">
                Max Uses Per Customer
              </label>
              <input
                type="number"
                min="1"
                required
                value={formData.max_uses_per_user}
                onChange={(e) =>
                  setFormData({
                    ...formData,
                    max_uses_per_user: parseInt(e.target.value, 10) || 1,
                  })
                }
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm font-mono text-slate-200 focus:outline-none focus:border-emerald-500"
              />
            </div>

            {/* Start Date */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">Valid From (UTC)</label>
              <input
                type="datetime-local"
                value={formData.valid_from}
                onChange={(e) => setFormData({ ...formData, valid_from: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
              />
            </div>

            {/* End Date */}
            <div className="space-y-1">
              <label className="block text-xs font-medium text-slate-300">Valid Until (UTC)</label>
              <input
                type="datetime-local"
                value={formData.valid_until}
                onChange={(e) => setFormData({ ...formData, valid_until: e.target.value })}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
              />
            </div>
          </div>

          {/* Description */}
          <div className="space-y-1">
            <label className="block text-xs font-medium text-slate-300">
              Description / Internal Note
            </label>
            <input
              type="text"
              value={formData.description}
              onChange={(e) => setFormData({ ...formData, description: e.target.value })}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
            />
          </div>

          {/* Custom Depleted Message */}
          <div className="space-y-1">
            <label className="block text-xs font-medium text-slate-300">
              Completely Used Message <span className="text-slate-500">(Optional)</span>
            </label>
            <textarea
              rows={2}
              placeholder="Custom message shown to customers if this code has reached its maximum global redemptions cap..."
              value={formData.exhausted_message}
              onChange={(e) => setFormData({ ...formData, exhausted_message: e.target.value })}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-600 focus:outline-none focus:border-amber-500 resize-y"
            />
            <p className="text-[11px] text-slate-500">
              Informs customers when this promo code's global limit is exhausted.
            </p>
          </div>

          {/* Profit Margin Guard Checkbox (Order Discount only) */}
          {formData.reward_type === "DISCOUNT" && (
            <div className="p-3 bg-slate-950/80 rounded-xl border border-slate-800 space-y-2">
              <div className="flex items-center gap-2.5">
                <input
                  type="checkbox"
                  id="edit_allow_below_cost"
                  checked={formData.allow_below_cost}
                  onChange={(e) =>
                    setFormData({ ...formData, allow_below_cost: e.target.checked })
                  }
                  className="w-4 h-4 rounded text-emerald-600 bg-slate-900 border-slate-700 focus:ring-0 focus:ring-offset-0"
                />
                <label
                  htmlFor="edit_allow_below_cost"
                  className="text-xs font-semibold text-slate-200 cursor-pointer"
                >
                  Allow Discount Below Supplier Cost
                </label>
              </div>
            </div>
          )}

          {/* Active Status */}
          <div className="flex items-center gap-2.5">
            <input
              type="checkbox"
              id="edit_is_active"
              checked={formData.is_active}
              onChange={(e) => setFormData({ ...formData, is_active: e.target.checked })}
              className="w-4 h-4 rounded text-emerald-600 bg-slate-900 border-slate-700 focus:ring-0 focus:ring-offset-0"
            />
            <label
              htmlFor="edit_is_active"
              className="text-xs font-semibold text-slate-200 cursor-pointer"
            >
              Promo Code Active
            </label>
          </div>

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={updateCodeMutation.isPending}
              onClick={() => setIsEditCodeOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={updateCodeMutation.isPending}
              isLoading={updateCodeMutation.isPending}
            >
              Save Changes
            </Button>
          </div>
        </form>
      </Dialog>

      {/* ===================================================================== */}
      {/* MODAL: USAGES HISTORY LEDGER */}
      {/* ===================================================================== */}
      <Dialog
        isOpen={isUsagesOpen}
        onClose={() => setIsUsagesOpen(false)}
        title={`Redemption Ledger: ${viewingUsagesCode?.code}`}
        description="Audit trail of all customers and orders that redeemed this coupon code."
        size="lg"
      >
        <div className="space-y-4">
          <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-950/60">
            <table className="w-full text-left text-xs text-slate-300 border-collapse">
              <thead className="bg-slate-950/90 text-[10px] font-semibold text-slate-400 uppercase tracking-wider border-b border-slate-800">
                <tr>
                  <th className="py-2.5 px-3">Date (UTC)</th>
                  <th className="py-2.5 px-3">Customer</th>
                  <th className="py-2.5 px-3">Order ID</th>
                  <th className="py-2.5 px-3 text-right">Discount Applied</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-sans">
                {isLoadingUsages ? (
                  Array.from({ length: 3 }).map((_, idx) => (
                    <tr key={idx}>
                      <td colSpan={4} className="p-3">
                        <Skeleton className="h-5 w-full bg-slate-800/40" />
                      </td>
                    </tr>
                  ))
                ) : !usagesData?.items || usagesData.items.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="p-6 text-center text-slate-500">
                      No redemptions recorded yet for this promo code.
                    </td>
                  </tr>
                ) : (
                  usagesData.items.map((u) => (
                    <tr key={u.id} className="hover:bg-slate-800/20">
                      <td className="py-2.5 px-3 text-slate-400 font-mono text-[11px]">
                        {formatDate(u.used_at)}
                      </td>
                      <td className="py-2.5 px-3 font-mono">
                        {u.telegram_username ? (
                          <span className="text-emerald-400">@{u.telegram_username}</span>
                        ) : u.telegram_user_id ? (
                          <span>User #{u.telegram_user_id}</span>
                        ) : (
                          <span>ID {u.user_id}</span>
                        )}
                      </td>
                      <td className="py-2.5 px-3 font-mono text-slate-200">
                        {u.internal_order_id || (u.order_id ? `#${u.order_id}` : (u.reward_details ? "🎟 Direct Ticket Claim" : "Direct Claim"))}
                      </td>
                      <td className="py-2.5 px-3 text-right font-mono font-semibold text-emerald-400">
                        {u.discount_amount > 0 ? `-${u.discount_amount.toFixed(2)} EGP` : (u.reward_details ? `🎟 ${u.reward_details}` : "Free Reward")}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          {usagesData && usagesData.total > 10 && (
            <div className="flex items-center justify-between text-xs text-slate-400 pt-1">
              <span>Total Redemptions: {usagesData.total}</span>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={usagesPage <= 1}
                  onClick={() => setUsagesPage((p) => Math.max(1, p - 1))}
                >
                  Previous
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={usagesPage * 10 >= usagesData.total}
                  onClick={() => setUsagesPage((p) => p + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          )}

          <div className="flex justify-end pt-2">
            <Button variant="outline" size="sm" onClick={() => setIsUsagesOpen(false)}>
              Close
            </Button>
          </div>
        </div>
      </Dialog>

      {/* ===================================================================== */}
      {/* MODAL: DELETE CONFIRMATION */}
      {/* ===================================================================== */}
      <Dialog
        isOpen={isDeleteConfirmOpen}
        onClose={() => !deleteCodeMutation.isPending && setIsDeleteConfirmOpen(false)}
        title="Delete Promo Code"
        description={`Are you sure you want to remove promo code "${deletingCode?.code}"?`}
        size="sm"
      >
        <div className="space-y-4">
          {formError && (
            <Alert variant="error" title="Error">
              {formError}
            </Alert>
          )}

          <p className="text-xs text-slate-300 leading-relaxed">
            If this code has historical order redemptions, it will be safely disabled (deactivated) to
            preserve financial snapshots and audit integrity.
          </p>

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={deleteCodeMutation.isPending}
              onClick={() => setIsDeleteConfirmOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={deleteCodeMutation.isPending}
              isLoading={deleteCodeMutation.isPending}
              className="bg-rose-600 hover:bg-rose-500"
              onClick={() => deletingCode && deleteCodeMutation.mutate(deletingCode.id)}
            >
              Confirm Delete
            </Button>
          </div>
        </div>
      </Dialog>

      {/* ===================================================================== */}
      {/* MODAL: EDIT BANNER TEXT */}
      {/* ===================================================================== */}
      <Dialog
        isOpen={isEditBannerOpen}
        onClose={() => !updateBannerMutation.isPending && setIsEditBannerOpen(false)}
        title="Edit Promotion Announcement"
        description="Update the promotional text displayed to customers in the Telegram storefront."
        size="lg"
      >
        <form onSubmit={handleSaveEditBanner} className="space-y-4">
          {bannerFormError && (
            <Alert variant="error" title="Validation Error">
              {bannerFormError}
            </Alert>
          )}

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label htmlFor="promo-textarea" className="block text-xs font-medium text-slate-300">
                Announcement Text <span className="text-rose-400">*</span>
              </label>
              <span
                className={`text-[11px] font-mono ${
                  editBannerText.length > (promoBanner?.max_length || 4000)
                    ? "text-rose-400 font-bold"
                    : "text-slate-400"
                }`}
              >
                {editBannerText.length} / {promoBanner?.max_length || 4000}
              </span>
            </div>
            <textarea
              id="promo-textarea"
              rows={8}
              value={editBannerText}
              onChange={(e) => setEditBannerText(e.target.value)}
              disabled={updateBannerMutation.isPending}
              placeholder="Enter active promotion announcement..."
              className="w-full px-3.5 py-2.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors font-sans"
            />
          </div>

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={updateBannerMutation.isPending}
              onClick={() => setIsEditBannerOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={updateBannerMutation.isPending || !editBannerText.trim()}
              isLoading={updateBannerMutation.isPending}
            >
              Save & Broadcast
            </Button>
          </div>
        </form>
      </Dialog>

      {/* ===================================================================== */}
      {/* MODAL: RESET BANNER CONFIRMATION */}
      {/* ===================================================================== */}
      <Dialog
        isOpen={isResetBannerConfirmOpen}
        onClose={() => !resetBannerMutation.isPending && setIsResetBannerConfirmOpen(false)}
        title="Revert to Default Banner"
        description="Are you sure you want to reset the promotions announcement to the default system text?"
        size="sm"
      >
        <div className="space-y-4">
          {bannerFormError && (
            <Alert variant="error" title="Error">
              {bannerFormError}
            </Alert>
          )}

          <p className="text-xs text-slate-300">
            This will overwrite the current custom announcement and restore the canonical default
            promotion text across all customer Telegram sessions.
          </p>

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={resetBannerMutation.isPending}
              onClick={() => setIsResetBannerConfirmOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={resetBannerMutation.isPending}
              isLoading={resetBannerMutation.isPending}
              onClick={() => resetBannerMutation.mutate()}
            >
              Confirm Reset
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
