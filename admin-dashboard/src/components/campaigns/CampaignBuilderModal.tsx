"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { createCampaign, updateCampaign, CreateCampaignPayload, CampaignItem } from "@/lib/api/campaigns";
import { getProducts } from "@/lib/api/products";
import { ApiError } from "@/lib/api/client";
import { normalizeUploadUrl } from "@/lib/marketImages";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import {
  Trophy,
  Package,
  Gift,
  Plus,
  Trash2,
  AlertTriangle,
  Search,
  Check,
  Calendar,
  Sparkles,
  Users,
  ShoppingBag,
} from "lucide-react";

export interface CampaignBuilderModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: () => void;
  initialCampaign?: CampaignItem | null;
}

interface RuleFormState {
  rule_type: string;
  tickets_awarded: number;
  min_order_amount?: number | null;
  max_tickets_per_user?: number | null;
}

interface PrizeFormState {
  rank: number;
  prize_type: "PRODUCT" | "CUSTOM";
  product_id?: number | null;
  prize_title: string;
  prize_description?: string;
  prize_image_url?: string;
  winner_count: number;
}

export function CampaignBuilderModal({
  isOpen,
  onClose,
  onSuccess,
  initialCampaign,
}: CampaignBuilderModalProps) {
  const queryClient = useQueryClient();

  const [title, setTitle] = useState(initialCampaign?.title || "");
  const [description, setDescription] = useState(initialCampaign?.description || "");
  const [bannerImageUrl, setBannerImageUrl] = useState(initialCampaign?.banner_image_url || "");
  const [startsAt, setStartsAt] = useState(
    initialCampaign?.starts_at ? new Date(initialCampaign.starts_at).toISOString().slice(0, 16) : ""
  );
  const [endsAt, setEndsAt] = useState(
    initialCampaign?.ends_at ? new Date(initialCampaign.ends_at).toISOString().slice(0, 16) : ""
  );
  const [allowMultipleWins, setAllowMultipleWins] = useState(
    initialCampaign?.allow_multiple_wins_per_user ?? false
  );
  const [autoDrawOnEnd, setAutoDrawOnEnd] = useState(
    initialCampaign?.auto_draw_on_end ?? false
  );
  const [winnerBroadcastEnabled, setWinnerBroadcastEnabled] = useState(
    initialCampaign?.winner_broadcast_enabled ?? false
  );

  const [rules, setRules] = useState<RuleFormState[]>(
    initialCampaign?.rules?.map((r) => ({
      rule_type: r.rule_type,
      tickets_awarded: r.tickets_awarded,
      min_order_amount: r.min_order_amount,
      max_tickets_per_user: r.max_tickets_per_user,
    })) || [
      { rule_type: "ANY_PURCHASE", tickets_awarded: 1, min_order_amount: null, max_tickets_per_user: null },
    ]
  );

  const [prizes, setPrizes] = useState<PrizeFormState[]>(
    initialCampaign?.prizes?.map((p) => ({
      rank: p.rank,
      prize_type: p.prize_type,
      product_id: p.product_id,
      prize_title: p.prize_title,
      prize_description: p.prize_description || "",
      prize_image_url: p.prize_image_url || "",
      winner_count: p.winner_count,
    })) || [
      { rank: 1, prize_type: "CUSTOM", product_id: null, prize_title: "1000 EGP Cash Prize", prize_description: "", prize_image_url: "", winner_count: 1 },
    ]
  );

  const [productSearch, setProductSearch] = useState("");
  const [activePrizeIndexForProduct, setActivePrizeIndexForProduct] = useState<number | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  // Fetch products for product prize selection
  const { data: productsData } = useQuery({
    queryKey: ["products", "campaign-picker", productSearch],
    queryFn: () => getProducts({ search: productSearch || undefined, page_size: 15 }),
    enabled: isOpen && activePrizeIndexForProduct !== null,
  });
  const products = productsData?.items ?? [];

  const saveMutation = useMutation({
    mutationFn: async (payload: CreateCampaignPayload) => {
      if (initialCampaign?.id) {
        return updateCampaign(initialCampaign.id, payload);
      }
      return createCampaign(payload);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      onSuccess();
      onClose();
    },
    onError: (err: ApiError) => {
      setFormError(err.message || "Failed to save promotional campaign.");
    },
  });

  const addRule = () => {
    setRules((prev) => [
      ...prev,
      { rule_type: "MIN_SPEND", tickets_awarded: 3, min_order_amount: 500, max_tickets_per_user: null },
    ]);
  };

  const removeRule = (idx: number) => {
    if (rules.length <= 1) return;
    setRules((prev) => prev.filter((_, i) => i !== idx));
  };

  const updateRule = (idx: number, patch: Partial<RuleFormState>) => {
    setRules((prev) => prev.map((r, i) => (i === idx ? { ...r, ...patch } : r)));
  };

  const addPrize = () => {
    const nextRank = prizes.length + 1;
    setPrizes((prev) => [
      ...prev,
      { rank: nextRank, prize_type: "CUSTOM", product_id: null, prize_title: `Prize #${nextRank}`, winner_count: 1 },
    ]);
  };

  const removePrize = (idx: number) => {
    if (prizes.length <= 1) return;
    setPrizes((prev) => prev.filter((_, i) => i !== idx));
  };

  const updatePrize = (idx: number, patch: Partial<PrizeFormState>) => {
    setPrizes((prev) => prev.map((p, i) => (i === idx ? { ...p, ...patch } : p)));
  };

  const handleSelectProduct = (prizeIdx: number, product: any) => {
    updatePrize(prizeIdx, {
      product_id: product.id,
      prize_title: product.name,
      prize_image_url: product.image_url || "",
      prize_description: product.description ? product.description.slice(0, 150) : "",
    });
    setActivePrizeIndexForProduct(null);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    if (!title.trim()) {
      setFormError("Campaign title is required.");
      return;
    }

    if (!startsAt || !endsAt) {
      setFormError("Start and End dates are required.");
      return;
    }

    const startDate = new Date(startsAt);
    const endDate = new Date(endsAt);
    if (endDate <= startDate) {
      setFormError("End date must be strictly after Start date.");
      return;
    }

    if (rules.length === 0) {
      setFormError("At least one qualification rule is required.");
      return;
    }

    for (const r of rules) {
      if (r.tickets_awarded < 1) {
        setFormError("Tickets awarded must be at least 1.");
        return;
      }
      if (r.rule_type === "MIN_SPEND" && (!r.min_order_amount || r.min_order_amount <= 0)) {
        setFormError("Minimum spend amount must be greater than 0 for MIN_SPEND rules.");
        return;
      }
    }

    if (prizes.length === 0) {
      setFormError("At least one prize is required.");
      return;
    }

    for (const p of prizes) {
      if (!p.prize_title.trim()) {
        setFormError("Every prize must have a title.");
        return;
      }
      if (p.prize_type === "PRODUCT" && !p.product_id) {
        setFormError("Please select a store product for all store-product prizes.");
        return;
      }
      if (p.winner_count < 1) {
        setFormError("Winner count must be at least 1 per prize.");
        return;
      }
    }

    const payload: CreateCampaignPayload = {
      title: title.trim(),
      description: description.trim() || null,
      banner_image_url: bannerImageUrl.trim() || null,
      starts_at: startDate.toISOString(),
      ends_at: endDate.toISOString(),
      allow_multiple_wins_per_user: allowMultipleWins,
      auto_draw_on_end: autoDrawOnEnd,
      winner_broadcast_enabled: winnerBroadcastEnabled,
      rules: rules.map((r) => ({
        rule_type: r.rule_type,
        tickets_awarded: Number(r.tickets_awarded),
        min_order_amount: r.min_order_amount ? Number(r.min_order_amount) : null,
        max_tickets_per_user: r.max_tickets_per_user ? Number(r.max_tickets_per_user) : null,
      })),
      prizes: prizes.map((p) => ({
        rank: Number(p.rank),
        prize_type: p.prize_type,
        product_id: p.product_id ? Number(p.product_id) : null,
        prize_title: p.prize_title.trim(),
        prize_description: p.prize_description?.trim() || null,
        prize_image_url: p.prize_image_url?.trim() || null,
        winner_count: Number(p.winner_count),
      })),
    };

    saveMutation.mutate(payload);
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title={initialCampaign ? "Edit Promotional Campaign" : "Create Promotional Campaign & Raffle"}
      size="xl"
    >
      <form onSubmit={handleSubmit} className="space-y-6">
        {formError && <Alert variant="error">{formError}</Alert>}

        {/* Basic Information */}
        <div className="bg-slate-900/50 border border-slate-800/80 rounded-xl p-4 space-y-4">
          <div className="flex items-center gap-2 text-indigo-400 font-semibold text-sm border-b border-slate-800 pb-2">
            <Trophy className="w-4 h-4" />
            <span>Campaign Overview</span>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div className="md:col-span-2">
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Campaign Title *
              </label>
              <Input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g. Ramadan Super Draw 2026 🌙"
                required
              />
            </div>

            <div className="md:col-span-2">
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Description / Terms
              </label>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Describe how customers qualify, rules, and announcement details..."
                rows={2}
                className="w-full bg-slate-950 border border-slate-800 rounded-lg px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Starts At (UTC/Local) *
              </label>
              <Input
                type="datetime-local"
                value={startsAt}
                onChange={(e) => setStartsAt(e.target.value)}
                required
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Ends At (UTC/Local) *
              </label>
              <Input
                type="datetime-local"
                value={endsAt}
                onChange={(e) => setEndsAt(e.target.value)}
                required
              />
            </div>

            <div className="md:col-span-2">
              <label className="block text-xs font-medium text-slate-300 mb-1">
                Banner Image URL (Optional)
              </label>
              <Input
                value={bannerImageUrl}
                onChange={(e) => setBannerImageUrl(e.target.value)}
                placeholder="https://.../banner.jpg"
              />
            </div>

            <div className="flex items-center gap-2">
              <input
                type="checkbox"
                id="multipleWins"
                checked={allowMultipleWins}
                onChange={(e) => setAllowMultipleWins(e.target.checked)}
                className="rounded border-slate-700 bg-slate-950 text-indigo-600 focus:ring-indigo-500"
              />
              <label htmlFor="multipleWins" className="text-xs text-slate-300 select-none">
                Allow same user to win multiple prizes
              </label>
            </div>

            <div className="flex items-center gap-2">
              <input
                type="checkbox"
                id="autoDraw"
                checked={autoDrawOnEnd}
                onChange={(e) => setAutoDrawOnEnd(e.target.checked)}
                className="rounded border-slate-700 bg-slate-950 text-indigo-600 focus:ring-indigo-500"
              />
              <label htmlFor="autoDraw" className="text-xs text-slate-300 select-none">
                Automatically execute draw when campaign expires
              </label>
            </div>

            {/* Notification & Broadcast Settings */}
            <div className="pt-2 border-t border-slate-800/80 space-y-2">
              <div className="flex items-start gap-2 bg-slate-950/60 p-2.5 rounded-lg border border-slate-800">
                <span className="text-emerald-400 font-semibold text-xs mt-0.5">✓</span>
                <div>
                  <div className="text-xs font-medium text-slate-200">Winner Notification</div>
                  <div className="text-[11px] text-slate-400">Always sent directly to the winner(s) via private Telegram message.</div>
                </div>
              </div>

              <div className="flex items-start gap-2.5 bg-slate-950/60 p-2.5 rounded-lg border border-slate-800">
                <input
                  type="checkbox"
                  id="winnerBroadcast"
                  checked={winnerBroadcastEnabled}
                  onChange={(e) => setWinnerBroadcastEnabled(e.target.checked)}
                  className="rounded border-slate-700 bg-slate-950 text-indigo-600 focus:ring-indigo-500 mt-0.5"
                />
                <div>
                  <label htmlFor="winnerBroadcast" className="text-xs font-medium text-slate-200 cursor-pointer select-none">
                    Global Winner Announcement
                  </label>
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    When enabled, the bot will announce the campaign winner to all eligible bot users after the draw is completed.
                  </p>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Qualification Rules (Additive) */}
        <div className="bg-slate-900/50 border border-slate-800/80 rounded-xl p-4 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800 pb-2">
            <div className="flex items-center gap-2 text-indigo-400 font-semibold text-sm">
              <Sparkles className="w-4 h-4" />
              <span>Qualification Rules (Additive Tickets)</span>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={addRule}
              className="text-xs flex items-center gap-1"
            >
              <Plus className="w-3.5 h-3.5" />
              Add Rule
            </Button>
          </div>

          <div className="space-y-3">
            {rules.map((rule, idx) => (
              <div
                key={idx}
                className="bg-slate-950/70 border border-slate-800 p-3 rounded-lg flex flex-col md:flex-row gap-3 items-start md:items-center justify-between"
              >
                <div className="grid grid-cols-1 md:grid-cols-4 gap-3 flex-1 w-full">
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">Rule Type</label>
                    <select
                      value={rule.rule_type}
                      onChange={(e) => updateRule(idx, { rule_type: e.target.value })}
                      className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-indigo-500"
                    >
                      <option value="ANY_PURCHASE">Any Completed Purchase</option>
                      <option value="MIN_SPEND">Single Order Min Spend</option>
                      <option value="REFERRAL_JOIN">Friend Joins via Link</option>
                      <option value="REFERRAL_PURCHASE">Friend Makes 1st Purchase</option>
                    </select>
                  </div>

                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">Tickets Awarded</label>
                    <Input
                      type="number"
                      min={1}
                      value={rule.tickets_awarded}
                      onChange={(e) => updateRule(idx, { tickets_awarded: Math.max(1, parseInt(e.target.value) || 1) })}
                    />
                  </div>

                  {rule.rule_type === "MIN_SPEND" ? (
                    <div>
                      <label className="block text-[11px] text-slate-400 mb-1">Min Spend (EGP)</label>
                      <Input
                        type="number"
                        min={1}
                        value={rule.min_order_amount ?? ""}
                        onChange={(e) => updateRule(idx, { min_order_amount: parseFloat(e.target.value) || null })}
                        placeholder="e.g. 500"
                      />
                    </div>
                  ) : (
                    <div>
                      <label className="block text-[11px] text-slate-400 mb-1">Max Cap / User</label>
                      <Input
                        type="number"
                        min={1}
                        value={rule.max_tickets_per_user ?? ""}
                        onChange={(e) => updateRule(idx, { max_tickets_per_user: parseInt(e.target.value) || null })}
                        placeholder="Unlimited"
                      />
                    </div>
                  )}

                  <div className="flex items-center text-[11px] text-slate-400 pt-5">
                    {rule.rule_type === "ANY_PURCHASE" && "Awards tickets on every paid order"}
                    {rule.rule_type === "MIN_SPEND" && `Threshold: ≥ ${rule.min_order_amount || 0} EGP`}
                    {rule.rule_type === "REFERRAL_JOIN" && "Awarded to inviter when friend registers"}
                    {rule.rule_type === "REFERRAL_PURCHASE" && "Awarded to inviter on friend's purchase"}
                  </div>
                </div>

                {rules.length > 1 && (
                  <button
                    type="button"
                    onClick={() => removeRule(idx)}
                    className="p-1.5 text-slate-500 hover:text-red-400 transition-colors"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>

        {/* Prizes Section (Store Product vs Custom) */}
        <div className="bg-slate-900/50 border border-slate-800/80 rounded-xl p-4 space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800 pb-2">
            <div className="flex items-center gap-2 text-indigo-400 font-semibold text-sm">
              <Gift className="w-4 h-4" />
              <span>Prizes & Winners Allocation</span>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={addPrize}
              className="text-xs flex items-center gap-1"
            >
              <Plus className="w-3.5 h-3.5" />
              Add Prize
            </Button>
          </div>

          <div className="space-y-4">
            {prizes.map((prize, idx) => (
              <div
                key={idx}
                className="bg-slate-950/70 border border-slate-800 p-3.5 rounded-lg space-y-3"
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className="bg-indigo-600/20 text-indigo-400 border border-indigo-500/30 px-2 py-0.5 rounded text-[11px] font-bold">
                      Rank #{prize.rank}
                    </span>
                    <div className="flex gap-2">
                      <label className="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                        <input
                          type="radio"
                          name={`prize_type_${idx}`}
                          checked={prize.prize_type === "PRODUCT"}
                          onChange={() => updatePrize(idx, { prize_type: "PRODUCT" })}
                        />
                        <span>Store Product</span>
                      </label>
                      <label className="flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                        <input
                          type="radio"
                          name={`prize_type_${idx}`}
                          checked={prize.prize_type === "CUSTOM"}
                          onChange={() => updatePrize(idx, { prize_type: "CUSTOM", product_id: null })}
                        />
                        <span>Custom Prize</span>
                      </label>
                    </div>
                  </div>

                  {prizes.length > 1 && (
                    <button
                      type="button"
                      onClick={() => removePrize(idx)}
                      className="p-1 text-slate-500 hover:text-red-400 transition-colors"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  )}
                </div>

                {prize.prize_type === "PRODUCT" ? (
                  <div className="space-y-2 bg-slate-900/60 p-3 rounded-lg border border-slate-800">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-3">
                        {prize.prize_image_url ? (
                          <img
                            src={prize.prize_image_url}
                            alt={prize.prize_title}
                            className="w-12 h-12 rounded-lg object-cover border border-slate-700"
                          />
                        ) : (
                          <div className="w-12 h-12 rounded-lg bg-slate-800 flex items-center justify-center text-slate-500">
                            <Package className="w-6 h-6" />
                          </div>
                        )}
                        <div>
                          <div className="text-xs font-semibold text-white">
                            {prize.prize_title || "No product selected"}
                          </div>
                          {prize.product_id && (
                            <div className="text-[10px] text-indigo-400 font-mono">
                              Product ID: {prize.product_id}
                            </div>
                          )}
                        </div>
                      </div>

                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        onClick={() => setActivePrizeIndexForProduct(idx)}
                        className="text-xs"
                      >
                        {prize.product_id ? "Change Product" : "Select Product"}
                      </Button>
                    </div>

                    {/* Product Selector Dropdown / Search Modal inside */}
                    {activePrizeIndexForProduct === idx && (
                      <div className="mt-3 p-3 bg-slate-950 border border-indigo-500/40 rounded-xl space-y-2">
                        <div className="flex items-center gap-2">
                          <Search className="w-4 h-4 text-slate-400" />
                          <input
                            type="text"
                            value={productSearch}
                            onChange={(e) => setProductSearch(e.target.value)}
                            placeholder="Search store products by name..."
                            className="w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-1.5 text-xs text-white focus:outline-none"
                            autoFocus
                          />
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            onClick={() => setActivePrizeIndexForProduct(null)}
                          >
                            Cancel
                          </Button>
                        </div>

                        <div className="max-h-48 overflow-y-auto space-y-1 divide-y divide-slate-800/60">
                          {products.length === 0 ? (
                            <div className="p-3 text-center text-xs text-slate-500">No products found.</div>
                          ) : (
                            products.map((prod) => (
                              <div
                                key={prod.id}
                                className="flex items-center justify-between p-2 hover:bg-slate-900 rounded cursor-pointer transition-colors"
                                onClick={() => handleSelectProduct(idx, prod)}
                              >
                                <div className="flex items-center gap-2">
                                  {(prod.broadcast_image_url || (prod as any).image_url) ? (
                                    <img
                                      src={normalizeUploadUrl(prod.broadcast_image_url || (prod as any).image_url)}
                                      alt={prod.name}
                                      className="w-8 h-8 rounded object-cover"
                                    />
                                  ) : (
                                    <Package className="w-5 h-5 text-slate-500" />
                                  )}
                                  <div>
                                    <div className="text-xs font-medium text-white">{prod.name}</div>
                                    <div className="text-[10px] text-slate-400">
                                      ID: {prod.id} • {prod.customer_price} EGP
                                      {!prod.is_active && (
                                        <span className="text-amber-400 ml-2 font-semibold">⚠️ Inactive</span>
                                      )}
                                    </div>
                                  </div>
                                </div>
                                <Button size="sm" variant="primary" className="text-xs">
                                  Select
                                </Button>
                              </div>
                            ))
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-[11px] text-slate-400 mb-1">Custom Prize Title *</label>
                      <Input
                        value={prize.prize_title}
                        onChange={(e) => updatePrize(idx, { prize_title: e.target.value })}
                        placeholder="e.g. 1000 EGP Cash / Free Subscription"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] text-slate-400 mb-1">Prize Image URL (Optional)</label>
                      <Input
                        value={prize.prize_image_url}
                        onChange={(e) => updatePrize(idx, { prize_image_url: e.target.value })}
                        placeholder="https://.../prize.png"
                      />
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">Winner Count (How many users win this prize)</label>
                    <Input
                      type="number"
                      min={1}
                      value={prize.winner_count}
                      onChange={(e) => updatePrize(idx, { winner_count: Math.max(1, parseInt(e.target.value) || 1) })}
                    />
                  </div>
                  <div className="md:col-span-2">
                    <label className="block text-[11px] text-slate-400 mb-1">Prize Notes / Instructions (Optional)</label>
                    <Input
                      value={prize.prize_description}
                      onChange={(e) => updatePrize(idx, { prize_description: e.target.value })}
                      placeholder="e.g. Winner must claim within 7 days via support"
                    />
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Action Buttons */}
        <div className="flex items-center justify-end gap-3 pt-4 border-t border-slate-800">
          <Button type="button" variant="secondary" onClick={onClose} disabled={saveMutation.isPending}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" disabled={saveMutation.isPending} className="flex items-center gap-2">
            <Trophy className="w-4 h-4" />
            <span>{saveMutation.isPending ? "Saving..." : initialCampaign ? "Save Changes" : "Create Campaign"}</span>
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
