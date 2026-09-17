"use client";

import React, { useState, useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Alert } from "@/components/ui/Alert";
import {
  Percent,
  DollarSign,
  AlertTriangle,
  TrendingUp,
  Sparkles,
} from "lucide-react";
import { formatMoney } from "@/lib/utils";
import { getCategories } from "@/lib/api/categories";
import { approveCatalogChange, ApproveCatalogChangePayload } from "@/lib/api/approvals";
import { CatalogChange, Category } from "@/types/models";
import { ApiError } from "@/lib/api/client";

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

export interface ConditionedApprovalModalProps {
  isOpen: boolean;
  onClose: () => void;
  change: CatalogChange | null;
  categories?: Category[];
  onSuccess?: (approvedChange: CatalogChange) => void;
}

export function ConditionedApprovalModal({
  isOpen,
  onClose,
  change,
  categories: externalCategories,
  onSuccess,
}: ConditionedApprovalModalProps) {
  const queryClient = useQueryClient();

  // Fetch categories if not provided externally
  const { data: fetchedCategories = [] } = useQuery({
    queryKey: ["categories"],
    queryFn: getCategories,
    enabled: isOpen && (!externalCategories || externalCategories.length === 0),
  });

  const categories = externalCategories && externalCategories.length > 0 ? externalCategories : fetchedCategories;

  // Form State
  const [price, setPrice] = useState<string>("");
  const [customName, setCustomName] = useState<string>("");
  const [categoryId, setCategoryId] = useState<number | undefined>(undefined);
  const [storeVisible, setStoreVisible] = useState<boolean>(true);
  const [description, setDescription] = useState<string>("");
  const [duration, setDuration] = useState<string>("");
  const [deliveryType, setDeliveryType] = useState<string>("Instant");
  const [note, setNote] = useState<string>("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Sync state whenever change opens or changes
  useEffect(() => {
    if (!change || !isOpen) return;

    const prop = change.proposed_data || {};
    const curr = change.current_data || {};
    const defaultPrice = prop.customer_price ?? prop.suggested_price ?? curr.customer_price ?? "";
    setPrice(defaultPrice !== "" ? String(defaultPrice) : "");
    setCustomName(prop.name || change.product_name || "");

    const catName = String(prop.category_name || "Digital Products").toLowerCase();
    const matchedCat = categories.find(
      (c) => c.name.toLowerCase() === catName || c.slug.toLowerCase() === catName
    );
    setCategoryId(matchedCat ? matchedCat.id : (categories[0]?.id || undefined));

    const isInvite = Boolean(prop.hidden_from_store) || String(prop.product_type || "").toLowerCase() === "team_invite";
    setStoreVisible(!isInvite);
    setDescription(cleanTelegramHtml(prop.description || curr.description || ""));
    setDuration(prop.duration || curr.duration || "");
    setDeliveryType(prop.delivery_type || curr.delivery_type || "Instant");
    setNote("");
    setErrorMessage(null);
  }, [change, isOpen, categories]);

  const approveMutation = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: ApproveCatalogChangePayload }) =>
      approveCatalogChange(id, payload),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["catalogChanges"] });
      queryClient.invalidateQueries({ queryKey: ["approvalsCount"] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      queryClient.invalidateQueries({ queryKey: ["product"] });
      if (onSuccess) {
        onSuccess(data);
      }
      onClose();
    },
    onError: (err: ApiError) => {
      setErrorMessage(err.message || "Failed to approve catalog change.");
    },
  });

  if (!change) return null;

  const supplierCost = parseFloat(
    String(change.proposed_data?.supplier_cost ?? change.current_data?.supplier_cost ?? 0)
  ) || 0;
  const priceNum = parseFloat(price) || 0;
  const profit = priceNum - supplierCost;
  const marginPct = priceNum > 0 ? (profit / priceNum) * 100 : 0;
  const isBelowCost = priceNum > 0 && priceNum < supplierCost;
  const isZero = !price || priceNum <= 0;
  const isTightMargin = !isBelowCost && priceNum > 0 && marginPct < 15;

  const handleConfirm = () => {
    if (isNaN(priceNum) || priceNum <= 0) {
      setErrorMessage("Please enter a valid customer price greater than 0.");
      return;
    }
    if (priceNum < supplierCost) {
      setErrorMessage(
        `Customer price (${formatMoney(priceNum, "EGP")}) cannot be lower than supplier procurement cost (${formatMoney(supplierCost, "EGP")}).`
      );
      return;
    }

    const payload: ApproveCatalogChangePayload = {
      customer_price: priceNum,
      custom_name: customName.trim() || undefined,
      category_id: categoryId,
      store_visible: storeVisible,
      description: description.trim() || undefined,
      duration: duration.trim() || undefined,
      delivery_type: deliveryType.trim() || undefined,
      note: note.trim() || undefined,
    };

    approveMutation.mutate({ id: change.id, payload });
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title="Conditioned Catalog Approval"
      description={`Review and customize storefront presentation for "${change.product_name || change.supplier_product_id}".`}
      footer={
        <>
          <Button
            variant="outline"
            onClick={onClose}
            disabled={approveMutation.isPending}
            className="border-slate-800 bg-[#0d111a]"
          >
            Cancel
          </Button>
          <Button
            onClick={handleConfirm}
            loading={approveMutation.isPending}
            disabled={isBelowCost || isZero || approveMutation.isPending}
            className="bg-gradient-to-r from-indigo-600 to-violet-600 hover:from-indigo-500 hover:to-violet-500 text-white shadow-md shadow-indigo-950/50 disabled:opacity-50"
          >
            Confirm & Publish to Store
          </Button>
        </>
      }
    >
      <div className="space-y-4 max-h-[70vh] overflow-y-auto pr-1">
        {errorMessage && (
          <Alert variant="error" className="bg-red-950/40 border-red-800/80 text-xs">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
              <span>{errorMessage}</span>
            </div>
          </Alert>
        )}

        {/* Financial Section: Procurement Cost & Selling Price */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {/* Read-Only Supplier Cost */}
          <div className="p-3 rounded-xl bg-[#090d16] border border-slate-800/80 space-y-1">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500 flex items-center gap-1.5">
              <Percent className="w-3.5 h-3.5 text-slate-400" />
              <span>Supplier Procurement Cost</span>
            </span>
            <div className="text-base font-bold font-mono text-slate-200">
              {formatMoney(supplierCost, change.proposed_data?.currency || "EGP")}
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
              value={price}
              onChange={(e) => {
                setPrice(e.target.value);
                setErrorMessage(null);
              }}
              placeholder="e.g., 85.00"
              className="w-full px-2.5 py-1 bg-[#050811] border border-indigo-800/80 rounded-lg text-sm font-bold font-mono text-white focus:outline-none focus:border-indigo-400"
            />
            <span className="text-[11px] text-slate-400 block">
              Sets customer-facing storefront price
            </span>
          </div>
        </div>

        {/* Live Profit Margin Feedback Card */}
        {isBelowCost ? (
          <div className="p-3 rounded-xl bg-red-950/40 border border-red-800/80 flex items-start gap-2.5 text-xs text-red-200 animate-in fade-in duration-150">
            <AlertTriangle className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
            <div>
              <span className="font-bold text-red-300 block">Below Procurement Cost!</span>
              <span>
                Customer price ({formatMoney(priceNum, "EGP")}) is below supplier cost ({formatMoney(supplierCost, "EGP")}).
                Net Loss: <span className="font-mono font-bold text-red-300">{formatMoney(profit, "EGP")}</span> ({marginPct.toFixed(1)}%).
                Publishing is disabled until price is profitable.
              </span>
            </div>
          </div>
        ) : isTightMargin ? (
          <div className="p-3 rounded-xl bg-amber-950/30 border border-amber-800/70 flex items-start gap-2.5 text-xs text-amber-200 animate-in fade-in duration-150">
            <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
            <div>
              <span className="font-bold text-amber-300 block">Tight Margin Alert</span>
              <span>
                Unit Profit: <span className="font-mono font-bold text-amber-300">+{formatMoney(profit, "EGP")}</span> ({marginPct.toFixed(1)}% margin).
                Ensure this covers payment gateway processing fees.
              </span>
            </div>
          </div>
        ) : priceNum > 0 ? (
          <div className="p-3 rounded-xl bg-emerald-950/20 border border-emerald-800/60 flex items-center justify-between text-xs text-emerald-200 animate-in fade-in duration-150">
            <div className="flex items-center gap-2">
              <TrendingUp className="w-4 h-4 text-emerald-400" />
              <div>
                <span className="font-bold text-emerald-300 block">Profitable Pricing Structure</span>
                <span className="text-[11px] text-emerald-400/80">Est. Unit Profit: +{formatMoney(profit, "EGP")}</span>
              </div>
            </div>
            <Badge variant="success" className="bg-emerald-900/60 text-emerald-300 border-emerald-700/60 font-mono text-xs">
              +{marginPct.toFixed(1)}% Margin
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
            value={customName}
            onChange={(e) => setCustomName(e.target.value)}
            className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
          />
          <span className="text-[11px] text-slate-500 mt-1 block">
            Customer-facing presentation name (overrides supplier default name in store).
          </span>
        </div>

        {/* Category Selection */}
        <div>
          <label className="block text-xs font-medium text-slate-300 mb-1">
            Store Category
          </label>
          <select
            value={categoryId ?? ""}
            onChange={(e) => setCategoryId(e.target.value ? Number(e.target.value) : undefined)}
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
            checked={storeVisible}
            onChange={(e) => setStoreVisible(e.target.checked)}
            className="rounded border-slate-700 text-indigo-600 focus:ring-indigo-500 w-4 h-4 cursor-pointer"
          />
          <div className="text-xs">
            <span className="font-semibold text-slate-200 block">
              {storeVisible ? "Visible in Storefront (Published)" : "Hidden Draft / Staging"}
            </span>
            <span className="text-[11px] text-slate-500">
              {storeVisible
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
              value={duration}
              onChange={(e) => setDuration(e.target.value)}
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
              value={deliveryType}
              onChange={(e) => setDeliveryType(e.target.value)}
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
            value={description}
            onChange={(e) => setDescription(e.target.value)}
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
            value={note}
            onChange={(e) => setNote(e.target.value)}
            className="w-full px-3 py-2 bg-[#090d16] border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
          />
        </div>
      </div>
    </Dialog>
  );
}
