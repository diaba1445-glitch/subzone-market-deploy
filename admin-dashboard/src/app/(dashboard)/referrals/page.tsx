"use client";

import React, { useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getReferralSettings,
  updateReferralSettings,
  getReferralStats,
  listReferrals,
} from "@/lib/api/referrals";
import { getProducts } from "@/lib/api/products";
import { getGiveaways } from "@/lib/api/giveaways";
import {
  ReferralSettingsResponse,
  ReferralStatsResponse,
  ReferralListResponse,
  AdminProductListItem,
  AdminGiveawayListItem,
} from "@/types/models";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import { formatDate } from "@/lib/utils";
import {
  Share2,
  Gift,
  Trophy,
  ShieldCheck,
  Users,
  CheckCircle2,
  Clock,
  XCircle,
  Save,
  RefreshCw,
  Sparkles,
  ShoppingBag,
  Percent,
  Sliders,
  Globe,
  Wallet,
} from "lucide-react";

export default function ReferralsPage() {
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<"settings" | "ledger">("settings");
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState<string>("");

  // Form State
  const [formData, setFormData] = useState<Partial<ReferralSettingsResponse>>({});
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  // Queries
  const { data: settings, isLoading: isSettingsLoading, refetch: refetchSettings } =
    useQuery<ReferralSettingsResponse>({
      queryKey: ["referralSettings"],
      queryFn: getReferralSettings,
    });

  const { data: stats, isLoading: isStatsLoading, refetch: refetchStats } =
    useQuery<ReferralStatsResponse>({
      queryKey: ["referralStats"],
      queryFn: getReferralStats,
      refetchInterval: 30000,
    });

  const { data: referrals, isLoading: isReferralsLoading, refetch: refetchReferrals } =
    useQuery<ReferralListResponse>({
      queryKey: ["referralsList", page, statusFilter],
      queryFn: () => listReferrals(page, 20, statusFilter || undefined),
    });

  const { data: productsData } = useQuery<{ items: AdminProductListItem[] }>({
    queryKey: ["adminProductsForReferral"],
    queryFn: () => getProducts({ page: 1, page_size: 100 }),
  });

  const { data: giveawaysData } = useQuery<{ items: AdminGiveawayListItem[] }>({
    queryKey: ["adminGiveawaysForReferral"],
    queryFn: () => getGiveaways({ page: 1, page_size: 100 }),
  });
  const giveawaysList = giveawaysData?.items ?? [];

  // Sync loaded settings to form state
  useEffect(() => {
    if (settings) {
      setFormData(settings);
    }
  }, [settings]);

  // Mutation
  const updateMutation = useMutation({
    mutationFn: updateReferralSettings,
    onSuccess: (updated) => {
      queryClient.setQueryData(["referralSettings"], updated);
      setFormData(updated);
      setSaveSuccess(true);
      setSaveError(null);
      setTimeout(() => setSaveSuccess(false), 4000);
    },
    onError: (err: any) => {
      setSaveError(err.message || "Failed to update settings.");
    },
  });

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    setSaveError(null);

    if (formData.tier1_reward_mode === "WALLET") {
      if (!formData.tier1_wallet_amount || Number(formData.tier1_wallet_amount) <= 0) {
        setSaveError("In WALLET mode, Inviter Reward Amount must be greater than 0 EGP.");
        return;
      }
      if (formData.tier1_reward_friend && (!formData.tier1_wallet_friend_amount || Number(formData.tier1_wallet_friend_amount) <= 0)) {
        setSaveError("In WALLET mode with friend reward enabled, Friend Welcome Amount must be greater than 0 EGP.");
        return;
      }
    }

    updateMutation.mutate({
      is_enabled: formData.is_enabled,
      anti_fraud_same_phone: formData.anti_fraud_same_phone,
      tier1_enabled: formData.tier1_enabled,
      tier1_reward_mode: formData.tier1_reward_mode ?? "GIVEAWAY",
      tier1_giveaway_id: formData.tier1_giveaway_id ? Number(formData.tier1_giveaway_id) : null,
      tier1_reward_friend: formData.tier1_reward_friend ?? true,
      tier1_wallet_amount: Number(formData.tier1_wallet_amount ?? 0),
      tier1_wallet_friend_amount: Number(formData.tier1_wallet_friend_amount ?? 0),
      tier1_win_rate_percent: Number(formData.tier1_win_rate_percent),
      tier1_daily_cap: Number(formData.tier1_daily_cap),
      tier1_prize_text: formData.tier1_prize_text,
      tier2_enabled: formData.tier2_enabled,
      tier2_min_order_amount: Number(formData.tier2_min_order_amount),
      tier2_win_rate_percent: Number(formData.tier2_win_rate_percent),
      tier2_product_id: formData.tier2_product_id ? Number(formData.tier2_product_id) : null,
      tier2_reward_friend: formData.tier2_reward_friend,
    });
  };

  const handleRefreshAll = () => {
    refetchSettings();
    refetchStats();
    refetchReferrals();
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-bold tracking-tight text-white flex items-center gap-2">
              <Share2 className="w-6 h-6 text-indigo-400" />
              Referrals & Instant Lucky Draw
            </h1>
            {settings && (
              <Badge variant={settings.is_enabled ? "success" : "neutral"}>
                {settings.is_enabled ? "Program Active" : "Disabled"}
              </Badge>
            )}
          </div>
          <p className="text-sm text-slate-400 mt-1">
            Configure two-tier viral referral loops, instant lucky box chances, and track customer conversions.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <Button variant="secondary" size="sm" onClick={handleRefreshAll} className="gap-2">
            <RefreshCw className="w-4 h-4" />
            Refresh
          </Button>
          {activeTab === "settings" && (
            <Button
              size="sm"
              onClick={handleSave}
              disabled={updateMutation.isPending}
              className="gap-2 bg-gradient-to-r from-indigo-600 to-purple-600 text-white hover:from-indigo-500 hover:to-purple-500 shadow-md shadow-indigo-950/50"
            >
              <Save className="w-4 h-4" />
              {updateMutation.isPending ? "Saving..." : "Save Settings"}
            </Button>
          )}
        </div>
      </div>

      {/* Notifications */}
      {saveSuccess && (
        <Alert variant="success" className="animate-in fade-in duration-200">
          <CheckCircle2 className="w-4 h-4" />
          Referral program parameters updated and applied immediately!
        </Alert>
      )}
      {saveError && (
        <Alert variant="error" className="animate-in fade-in duration-200">
          <XCircle className="w-4 h-4" />
          {saveError}
        </Alert>
      )}

      {/* Metric Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="bg-slate-900/60 border-slate-800/80">
          <CardContent className="p-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
                Total Referrals
              </span>
              <div className="w-8 h-8 rounded-lg bg-indigo-500/15 text-indigo-400 flex items-center justify-center">
                <Users className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2 flex items-baseline gap-2">
              <span className="text-2xl font-bold text-white">
                {isStatsLoading ? <Skeleton className="w-12 h-8 inline-block" /> : stats?.total_referrals ?? 0}
              </span>
              <span className="text-xs text-slate-400">invites tracked</span>
            </div>
          </CardContent>
        </Card>

        <Card className="bg-slate-900/60 border-slate-800/80">
          <CardContent className="p-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
                Purchased (Converted)
              </span>
              <div className="w-8 h-8 rounded-lg bg-emerald-500/15 text-emerald-400 flex items-center justify-center">
                <ShoppingBag className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2 flex items-baseline gap-2">
              <span className="text-2xl font-bold text-emerald-400">
                {isStatsLoading ? <Skeleton className="w-12 h-8 inline-block" /> : stats?.converted_referrals ?? 0}
              </span>
              <Badge variant="success" className="text-[10px] px-1.5 py-0.5">
                {stats?.conversion_rate_percent ?? 0}% conv.
              </Badge>
            </div>
          </CardContent>
        </Card>

        <Card className="bg-slate-900/60 border-slate-800/80">
          <CardContent className="p-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
                Lucky Boxes Claimed
              </span>
              <div className="w-8 h-8 rounded-lg bg-purple-500/15 text-purple-400 flex items-center justify-center">
                <Gift className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2 flex items-baseline gap-2">
              <span className="text-2xl font-bold text-purple-300">
                {isStatsLoading ? <Skeleton className="w-12 h-8 inline-block" /> : stats?.total_chances_claimed ?? 0}
              </span>
              <span className="text-xs text-slate-400">/ {stats?.total_chances_issued ?? 0} issued</span>
            </div>
          </CardContent>
        </Card>

        <Card className="bg-slate-900/60 border-slate-800/80">
          <CardContent className="p-5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
                Prizes Won
              </span>
              <div className="w-8 h-8 rounded-lg bg-amber-500/15 text-amber-400 flex items-center justify-center">
                <Trophy className="w-4 h-4" />
              </div>
            </div>
            <div className="mt-2 flex items-baseline gap-2">
              <span className="text-2xl font-bold text-amber-300">
                {isStatsLoading ? <Skeleton className="w-12 h-8 inline-block" /> : stats?.total_wins ?? 0}
              </span>
              <span className="text-xs text-slate-400">winning draws</span>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Tabs */}
      <div className="flex border-b border-slate-800 gap-6">
        <button
          onClick={() => setActiveTab("settings")}
          className={`pb-3 text-sm font-medium transition-all flex items-center gap-2 border-b-2 ${
            activeTab === "settings"
              ? "border-indigo-500 text-indigo-400 font-semibold"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <Sliders className="w-4 h-4" />
          Program Rules & Prizes
        </button>
        <button
          onClick={() => setActiveTab("ledger")}
          className={`pb-3 text-sm font-medium transition-all flex items-center gap-2 border-b-2 ${
            activeTab === "ledger"
              ? "border-indigo-500 text-indigo-400 font-semibold"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <Users className="w-4 h-4" />
          Referral Invites Ledger ({referrals?.total ?? 0})
        </button>
      </div>

      {/* TAB 1: SETTINGS */}
      {activeTab === "settings" && (
        <form onSubmit={handleSave} className="space-y-6">
          {/* Master Control Card */}
          <Card className="bg-slate-900/60 border-slate-800/80">
            <CardHeader className="pb-4">
              <CardTitle className="text-base text-white flex items-center gap-2">
                <ShieldCheck className="w-5 h-5 text-indigo-400" />
                Global Controls & Anti-Fraud Invariants
              </CardTitle>
              <CardDescription>
                Governance settings applied across all referral tiers and deep links.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex items-center justify-between p-3.5 rounded-xl bg-slate-950/60 border border-slate-800/80">
                <div>
                  <label className="text-sm font-medium text-white block">
                    Referral System Master Switch
                  </label>
                  <span className="text-xs text-slate-400">
                    When disabled, existing referral links are ignored and the /referral command is deactivated.
                  </span>
                </div>
                <input
                  type="checkbox"
                  checked={formData.is_enabled ?? true}
                  onChange={(e) => setFormData({ ...formData, is_enabled: e.target.checked })}
                  className="w-5 h-5 accent-indigo-600 rounded cursor-pointer"
                />
              </div>

              <div className="flex items-center justify-between p-3.5 rounded-xl bg-slate-950/60 border border-slate-800/80">
                <div>
                  <label className="text-sm font-medium text-white block">
                    Payment Phone Deduplication Guard (Anti-Fraud)
                  </label>
                  <span className="text-xs text-slate-400">
                    Automatically rejects referral qualification if referee pays using the same Vodafone/Orange/Etisalat Cash number as the inviter.
                  </span>
                </div>
                <input
                  type="checkbox"
                  checked={formData.anti_fraud_same_phone ?? true}
                  onChange={(e) => setFormData({ ...formData, anti_fraud_same_phone: e.target.checked })}
                  className="w-5 h-5 accent-indigo-600 rounded cursor-pointer"
                />
              </div>
            </CardContent>
          </Card>

          {/* Tier 1 & Tier 2 Grid */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            {/* Tier 1: Friend Join Reward */}
            <Card className="bg-slate-900/60 border-slate-800/80 flex flex-col">
              <CardHeader className="pb-4 border-b border-slate-800/80">
                <div className="flex items-center justify-between">
                  <CardTitle className="text-base text-slate-200 flex items-center gap-2">
                    <span className="text-xl">🎁</span>
                    Tier 1: Friend Registration Reward
                  </CardTitle>
                  <input
                    type="checkbox"
                    checked={formData.tier1_enabled ?? true}
                    onChange={(e) => setFormData({ ...formData, tier1_enabled: e.target.checked })}
                    className="w-4 h-4 accent-indigo-600 rounded cursor-pointer"
                  />
                </div>
                <CardDescription>
                  Reward granted when a friend joins the bot via a personal referral link.
                </CardDescription>
              </CardHeader>

              <CardContent className="p-5 space-y-4 flex-1">
                {/* Reward Mode Selector */}
                <div>
                  <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-2">
                    Reward Mechanism
                  </label>
                  <div className="grid grid-cols-3 gap-2">
                    <button
                      type="button"
                      onClick={() => setFormData({ ...formData, tier1_reward_mode: "GIVEAWAY" })}
                      className={`p-2.5 rounded-xl border text-left transition-all ${
                        (formData.tier1_reward_mode ?? "GIVEAWAY") === "GIVEAWAY"
                          ? "bg-indigo-600/20 border-indigo-500/80 text-white shadow-sm"
                          : "bg-slate-950/60 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      <div className="flex items-center gap-1.5 font-semibold text-xs text-indigo-300">
                        <Gift className="w-3.5 h-3.5" />
                        <span>Giveaway</span>
                      </div>
                      <p className="text-[11px] text-slate-400 mt-1 leading-tight">
                        Link active campaign
                      </p>
                    </button>

                    <button
                      type="button"
                      onClick={() => setFormData({ ...formData, tier1_reward_mode: "LUCKY_BOX" })}
                      className={`p-2.5 rounded-xl border text-left transition-all ${
                        formData.tier1_reward_mode === "LUCKY_BOX"
                          ? "bg-indigo-600/20 border-indigo-500/80 text-white shadow-sm"
                          : "bg-slate-950/60 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      <div className="flex items-center gap-1.5 font-semibold text-xs text-indigo-300">
                        <span className="text-xs">🥈</span>
                        <span>Lucky Box</span>
                      </div>
                      <p className="text-[11px] text-slate-400 mt-1 leading-tight">
                        Win % & promo code
                      </p>
                    </button>

                    <button
                      type="button"
                      onClick={() => setFormData({ ...formData, tier1_reward_mode: "WALLET" })}
                      className={`p-2.5 rounded-xl border text-left transition-all ${
                        formData.tier1_reward_mode === "WALLET"
                          ? "bg-indigo-600/20 border-indigo-500/80 text-white shadow-sm"
                          : "bg-slate-950/60 border-slate-800 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      <div className="flex items-center gap-1.5 font-semibold text-xs text-indigo-300">
                        <Wallet className="w-3.5 h-3.5" />
                        <span>Wallet Deposit</span>
                      </div>
                      <p className="text-[11px] text-slate-400 mt-1 leading-tight">
                        Direct money deposit
                      </p>
                    </button>
                  </div>
                </div>

                {/* Mode: WALLET */}
                {formData.tier1_reward_mode === "WALLET" ? (
                  <div className="space-y-4 pt-1">
                    {/* Inviter Reward Amount */}
                    <div>
                      <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1.5">
                        Inviter Reward Amount (EGP) *
                      </label>
                      <div className="relative">
                        <input
                          type="number"
                          step="0.01"
                          min="0.01"
                          value={formData.tier1_wallet_amount ?? ""}
                          onChange={(e) => setFormData({ ...formData, tier1_wallet_amount: Number(e.target.value) })}
                          placeholder="e.g. 5.00"
                          className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm text-white focus:outline-none focus:border-indigo-500"
                        />
                        <span className="absolute right-3 top-2 text-xs font-semibold text-slate-400">EGP</span>
                      </div>
                      <span className="text-[11px] text-slate-500 mt-1 block">
                        Directly credited to inviter's wallet balance upon each successful referral.
                      </span>
                    </div>

                    {/* Both Get Balance Toggle */}
                    <div className="p-3 rounded-xl bg-indigo-950/30 border border-indigo-500/40 space-y-3">
                      <div className="flex items-center justify-between">
                        <label className="text-xs font-semibold text-indigo-200 flex items-center gap-1.5 cursor-pointer">
                          <Sparkles className="w-3.5 h-3.5 text-indigo-400" />
                          Reward Friend Too (Welcome Balance)
                        </label>
                        <input
                          type="checkbox"
                          checked={formData.tier1_reward_friend ?? true}
                          onChange={(e) => setFormData({ ...formData, tier1_reward_friend: e.target.checked })}
                          className="w-4 h-4 accent-indigo-600 rounded cursor-pointer"
                        />
                      </div>
                      <p className="text-[11px] text-slate-400 leading-relaxed">
                        When enabled, the registering friend also receives a welcome money deposit into their wallet.
                      </p>

                      {/* Friend Welcome Amount (Only when enabled) */}
                      {(formData.tier1_reward_friend ?? true) && (
                        <div className="pt-2 border-t border-indigo-500/20">
                          <label className="text-xs font-semibold text-indigo-200 uppercase tracking-wider block mb-1.5">
                            Friend Welcome Amount (EGP) *
                          </label>
                          <div className="relative">
                            <input
                              type="number"
                              step="0.01"
                              min="0.01"
                              value={formData.tier1_wallet_friend_amount ?? ""}
                              onChange={(e) => setFormData({ ...formData, tier1_wallet_friend_amount: Number(e.target.value) })}
                              placeholder="e.g. 2.00"
                              className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm text-white focus:outline-none focus:border-indigo-500"
                            />
                            <span className="absolute right-3 top-2 text-xs font-semibold text-slate-400">EGP</span>
                          </div>
                          <span className="text-[11px] text-indigo-300/80 mt-1 block">
                            Credited to the newly joined friend as a sign-up welcome bonus.
                          </span>
                        </div>
                      )}
                    </div>

                    {/* Info Note */}
                    <div className="p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-500/25 text-xs text-emerald-300 flex items-start gap-2">
                      <Wallet className="w-4 h-4 shrink-0 text-emerald-400 mt-0.5" />
                      <div>
                        <span className="font-semibold text-emerald-200">Direct Wallet Deposit Active:</span>
                        <span className="text-slate-300 block mt-0.5 leading-relaxed">
                          Funds are credited immediately upon registration and are spendable across store products and services. Protected by transaction idempotency and daily caps.
                        </span>
                      </div>
                    </div>
                  </div>
                ) : (formData.tier1_reward_mode ?? "GIVEAWAY") === "GIVEAWAY" ? (
                  <div className="space-y-4 pt-1">
                    {/* Select Giveaway Dropdown */}
                    <div>
                      <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1.5">
                        Select Giveaway Campaign (from Giveaway System) *
                      </label>
                      <select
                        value={formData.tier1_giveaway_id ?? ""}
                        onChange={(e) =>
                          setFormData({
                            ...formData,
                            tier1_giveaway_id: e.target.value ? Number(e.target.value) : null,
                          })
                        }
                        className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm text-white focus:outline-none focus:border-indigo-500"
                      >
                        <option value="">🌐 Global (Any Active Giveaway) — Recommended</option>
                        {giveawaysList.map((gw) => (
                          <option key={gw.id} value={gw.id}>
                            🎁 {gw.name} ({gw.ticket_count} tickets, {gw.winner_count} {gw.winner_count === 1 ? "winner" : "winners"}) — {gw.status}
                          </option>
                        ))}
                      </select>
                      {!formData.tier1_giveaway_id ? (
                        <div className="mt-2.5 p-2.5 rounded-lg bg-indigo-500/10 border border-indigo-500/25 text-xs text-indigo-300 flex items-start gap-2">
                          <Globe className="w-4 h-4 shrink-0 text-indigo-400 mt-0.5" />
                          <div>
                            <span className="font-semibold text-indigo-200">Global Giveaway System Active:</span>
                            <span className="text-slate-300 block mt-0.5 leading-relaxed">
                              Tickets awarded are universal. Customers can spend their free chance on <b>any active giveaway</b> (current or future), without you having to reconfigure this setting when a campaign ends.
                            </span>
                          </div>
                        </div>
                      ) : (
                        <span className="text-[11px] text-slate-500 mt-1 block">
                          Tickets will be locked strictly to the selected campaign.
                        </span>
                      )}
                    </div>

                    {/* Both Get A Chance Toggle */}
                    <div className="p-3 rounded-xl bg-indigo-950/30 border border-indigo-500/40 space-y-1.5">
                      <div className="flex items-center justify-between">
                        <label className="text-xs font-semibold text-indigo-200 flex items-center gap-1.5 cursor-pointer">
                          <Sparkles className="w-3.5 h-3.5 text-indigo-400" />
                          Reward Friend Too (Both Get A Chance)
                        </label>
                        <input
                          type="checkbox"
                          checked={formData.tier1_reward_friend ?? true}
                          onChange={(e) => setFormData({ ...formData, tier1_reward_friend: e.target.checked })}
                          className="w-4 h-4 accent-indigo-600 rounded cursor-pointer"
                        />
                      </div>
                      <p className="text-[11px] text-slate-400 leading-relaxed">
                        When enabled, the one who sends his link gets a chance, and the one who registers through the link gets a chance, too!
                      </p>
                    </div>
                  </div>
                ) : (
                  /* Mode: LUCKY_BOX */
                  <div className="space-y-4 pt-1">
                    <div>
                      <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1.5">
                        Win Probability (%)
                      </label>
                      <div className="flex items-center gap-3">
                        <input
                          type="range"
                          min="0"
                          max="100"
                          step="1"
                          value={formData.tier1_win_rate_percent ?? 15}
                          onChange={(e) => setFormData({ ...formData, tier1_win_rate_percent: Number(e.target.value) })}
                          className="flex-1 accent-indigo-500"
                        />
                        <span className="text-sm font-bold text-indigo-300 w-12 text-right">
                          {formData.tier1_win_rate_percent ?? 15}%
                        </span>
                      </div>
                    </div>

                    <div>
                      <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1.5">
                        Winning Prize Description / Promo Code
                      </label>
                      <input
                        type="text"
                        value={formData.tier1_prize_text ?? ""}
                        onChange={(e) => setFormData({ ...formData, tier1_prize_text: e.target.value })}
                        placeholder="e.g. 5% Discount Code: WELCOME5"
                        className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm text-white focus:outline-none focus:border-indigo-500"
                      />
                      <span className="text-[11px] text-slate-500 mt-1 block">
                        Message revealed to customer when they pick a winning Silver box.
                      </span>
                    </div>
                  </div>
                )}

                {/* Daily Cap */}
                <div>
                  <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1.5">
                    Daily Cap per Referrer (Max rewards/day)
                  </label>
                  <input
                    type="number"
                    min="1"
                    max="100"
                    value={formData.tier1_daily_cap ?? 3}
                    onChange={(e) => setFormData({ ...formData, tier1_daily_cap: Number(e.target.value) })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm text-white focus:outline-none focus:border-indigo-500"
                  />
                  <span className="text-[11px] text-slate-500 mt-1 block">
                    Limits the maximum number of rewarded Tier-1 referrals per referrer per Cairo calendar day to prevent bot join farming.
                  </span>
                </div>
              </CardContent>
            </Card>

            {/* Tier 2: Gold (On First Purchase) */}
            <Card className="bg-slate-900/60 border-slate-800/80 flex flex-col">
              <CardHeader className="pb-4 border-b border-slate-800/80">
                <div className="flex items-center justify-between">
                  <CardTitle className="text-base text-amber-300 flex items-center gap-2">
                    <span className="text-xl">🥇</span>
                    Tier 2: Gold Lucky Box (On Purchase)
                  </CardTitle>
                  <input
                    type="checkbox"
                    checked={formData.tier2_enabled ?? true}
                    onChange={(e) => setFormData({ ...formData, tier2_enabled: e.target.checked })}
                    className="w-4 h-4 accent-amber-500 rounded cursor-pointer"
                  />
                </div>
                <CardDescription>
                  High-value revenue-backed reward granted when the referred friend completes a paid order.
                </CardDescription>
              </CardHeader>

              <CardContent className="p-5 space-y-4 flex-1">
                <div>
                  <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1.5">
                    Qualifying Minimum Order Amount (EGP)
                  </label>
                  <input
                    type="number"
                    step="0.5"
                    min="0"
                    value={formData.tier2_min_order_amount ?? 50}
                    onChange={(e) => setFormData({ ...formData, tier2_min_order_amount: Number(e.target.value) })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm text-white focus:outline-none focus:border-indigo-500"
                  />
                  <span className="text-[11px] text-slate-500 mt-1 block">
                    Friend must complete an order equal to or higher than this amount.
                  </span>
                </div>

                <div>
                  <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1.5">
                    Gold Win Probability (%)
                  </label>
                  <div className="flex items-center gap-3">
                    <input
                      type="range"
                      min="0"
                      max="100"
                      step="1"
                      value={formData.tier2_win_rate_percent ?? 100}
                      onChange={(e) => setFormData({ ...formData, tier2_win_rate_percent: Number(e.target.value) })}
                      className="flex-1 accent-amber-500"
                    />
                    <span className="text-sm font-bold text-amber-300 w-12 text-right">
                      {formData.tier2_win_rate_percent ?? 100}%
                    </span>
                  </div>
                  <span className="text-[11px] text-slate-500 mt-1 block">
                    The chance a customer wins when picking their Gold Lucky Box. At <b>100%</b>, every referral purchase reward is a guaranteed win! At 50%, there is a 50/50 chance of winning the product vs an empty box.
                  </span>
                </div>

                <div>
                  <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider block mb-1.5">
                    Store Catalog Product Prize (Auto-Fulfilled)
                  </label>
                  <select
                    value={formData.tier2_product_id ?? ""}
                    onChange={(e) => setFormData({ ...formData, tier2_product_id: e.target.value ? Number(e.target.value) : null })}
                    className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm text-white focus:outline-none focus:border-indigo-500"
                  >
                    <option value="">-- Custom Text / No Auto-Product --</option>
                    {productsData?.items?.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({p.customer_price} EGP)
                      </option>
                    ))}
                  </select>
                  <span className="text-[11px] text-slate-500 mt-1 block">
                    When won, SubZone automatically creates a zero-cost grant order and fulfills the key/credentials directly to the customer in Telegram.
                  </span>
                </div>

                <div className="flex items-center justify-between p-3 rounded-lg bg-slate-950/40 border border-slate-800/50">
                  <div>
                    <label className="text-xs font-medium text-white block">
                      Reward Friend Too
                    </label>
                    <span className="text-[11px] text-slate-400">
                      Also award 1 Gold Chance to the new friend on their first purchase as a welcome bonus.
                    </span>
                  </div>
                  <input
                    type="checkbox"
                    checked={formData.tier2_reward_friend ?? true}
                    onChange={(e) => setFormData({ ...formData, tier2_reward_friend: e.target.checked })}
                    className="w-4 h-4 accent-amber-500 rounded cursor-pointer"
                  />
                </div>
              </CardContent>
            </Card>
          </div>

          <div className="flex justify-end pt-2">
            <Button
              type="submit"
              disabled={updateMutation.isPending}
              className="gap-2 bg-indigo-600 hover:bg-indigo-500 text-white"
            >
              <Save className="w-4 h-4" />
              {updateMutation.isPending ? "Saving Parameters..." : "Save All Referral Parameters"}
            </Button>
          </div>
        </form>
      )}

      {/* TAB 2: REFERRALS LEDGER */}
      {activeTab === "ledger" && (
        <Card className="bg-slate-900/60 border-slate-800/80">
          <CardHeader className="pb-4 border-b border-slate-800/80 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div>
              <CardTitle className="text-base text-white">Recent Referral Invites</CardTitle>
              <CardDescription>Live audit log of inviters and new customer registrations.</CardDescription>
            </div>
            <div className="flex items-center gap-2">
              <select
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setPage(1);
                }}
                className="px-3 py-1.5 bg-slate-950 border border-slate-800 rounded-lg text-xs text-slate-300 focus:outline-none"
              >
                <option value="">All Statuses</option>
                <option value="PENDING">Pending (Joined Only)</option>
                <option value="CONVERTED">Converted (Purchased)</option>
                <option value="REJECTED">Rejected (Anti-Fraud)</option>
              </select>
            </div>
          </CardHeader>

          <CardContent className="p-0 overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-300">
              <thead className="bg-slate-950/80 border-b border-slate-800/80 text-slate-400 uppercase font-semibold">
                <tr>
                  <th className="py-3 px-4">ID</th>
                  <th className="py-3 px-4">Inviter (Referrer)</th>
                  <th className="py-3 px-4">Friend (Referee)</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-4">Qualifying Order</th>
                  <th className="py-3 px-4">Joined Date</th>
                  <th className="py-3 px-4">Converted Date</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {isReferralsLoading ? (
                  <tr>
                    <td colSpan={7} className="py-8 text-center text-slate-500">
                      Loading referral records...
                    </td>
                  </tr>
                ) : referrals?.items?.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-8 text-center text-slate-500">
                      No referral records found.
                    </td>
                  </tr>
                ) : (
                  referrals?.items?.map((r) => (
                    <tr key={r.id} className="hover:bg-slate-850/40 transition-colors">
                      <td className="py-3 px-4 text-slate-400 font-mono">#{r.id}</td>
                      <td className="py-3 px-4">
                        <span className="font-medium text-white block">
                          {r.referrer_name || "User"}
                        </span>
                        <span className="text-[10px] text-slate-500 font-mono">
                          ID: {r.referrer_telegram_id || r.referrer_id}
                        </span>
                      </td>
                      <td className="py-3 px-4">
                        <span className="font-medium text-white block">
                          {r.referee_name || "New Friend"}
                        </span>
                        <span className="text-[10px] text-slate-500 font-mono">
                          ID: {r.referee_telegram_id || r.referee_id}
                        </span>
                      </td>
                      <td className="py-3 px-4">
                        {r.status === "CONVERTED" && (
                          <Badge variant="success" className="gap-1">
                            <CheckCircle2 className="w-3 h-3" />
                            Converted
                          </Badge>
                        )}
                        {r.status === "PENDING" && (
                          <Badge variant="warning" className="gap-1">
                            <Clock className="w-3 h-3" />
                            Pending
                          </Badge>
                        )}
                        {r.status === "REJECTED" && (
                          <Badge variant="danger" className="gap-1">
                            <XCircle className="w-3 h-3" />
                            Rejected
                          </Badge>
                        )}
                      </td>
                      <td className="py-3 px-4 font-mono text-indigo-400">
                        {r.qualifying_order_id ? `#${r.qualifying_order_id}` : "—"}
                      </td>
                      <td className="py-3 px-4 text-slate-400">{formatDate(r.created_at)}</td>
                      <td className="py-3 px-4 text-slate-400">
                        {r.converted_at ? formatDate(r.converted_at) : "—"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>

            {/* Pagination */}
            {referrals && referrals.total_pages > 1 && (
              <div className="p-4 border-t border-slate-800 flex items-center justify-between">
                <span className="text-xs text-slate-500">
                  Page {referrals.page} of {referrals.total_pages} ({referrals.total} total)
                </span>
                <div className="flex gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={page <= 1}
                    onClick={() => setPage(page - 1)}
                  >
                    Previous
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={page >= referrals.total_pages}
                    onClick={() => setPage(page + 1)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
