"use client";

import React, { useState, useEffect } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getReferralSettings,
  updateReferralSettings,
  getReferralStats,
  listReferrals,
  listReferralCompetitions,
  getCurrentReferralCompetition,
  createReferralCompetition,
  getReferralCompetitionLive,
  cancelReferralCompetition,
  retryReferralCompetitionReward,
} from "@/lib/api/referrals";
import { getProducts } from "@/lib/api/products";
import { getGiveaways } from "@/lib/api/giveaways";
import {
  ReferralSettingsResponse,
  ReferralStatsResponse,
  ReferralListResponse,
  AdminProductListItem,
  AdminGiveawayListItem,
  ReferralCompetition,
  ReferralCompetitionLiveResponse,
  CreateReferralCompetitionRequest,
} from "@/types/models";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import { Dialog } from "@/components/ui/Dialog";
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
  Flame,
  Timer,
  Plus,
  AlertTriangle,
  Crown,
  Medal,
  Radio,
  Send,
  Check,
} from "lucide-react";

function CompetitionCountdown({
  endsAt,
  startsAt,
  status,
}: {
  endsAt: string | null;
  startsAt: string | null;
  status: string;
}) {
  const [timeLeft, setTimeLeft] = useState<string>("");

  useEffect(() => {
    if (!endsAt || !startsAt) {
      setTimeLeft("—");
      return;
    }

    const calculateTime = () => {
      const now = Date.now();
      const start = new Date(startsAt).getTime();
      const end = new Date(endsAt).getTime();

      if (status === "SCHEDULED" && now < start) {
        const diff = Math.max(0, start - now);
        const hours = Math.floor(diff / (1000 * 60 * 60));
        const minutes = Math.floor((diff % (1000 * 60 * 60)) / (1000 * 60));
        const seconds = Math.floor((diff % (1000 * 60)) / 1000);
        setTimeLeft(
          `Starts in ${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
        );
        return;
      }

      if (status === "ACTIVE") {
        const diff = Math.max(0, end - now);
        if (diff <= 0) {
          setTimeLeft("00:00:00");
          return;
        }
        const hours = Math.floor(diff / (1000 * 60 * 60));
        const minutes = Math.floor((diff % (1000 * 60 * 60)) / (1000 * 60));
        const seconds = Math.floor((diff % (1000 * 60)) / 1000);
        setTimeLeft(
          `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
        );
        return;
      }

      setTimeLeft("Ended");
    };

    calculateTime();
    const interval = setInterval(calculateTime, 1000);
    return () => clearInterval(interval);
  }, [endsAt, startsAt, status]);

  return <span className="font-mono text-xl sm:text-2xl font-bold tracking-wider">{timeLeft}</span>;
}

function LastUpdatedBadge({ dataUpdatedAt }: { dataUpdatedAt: number }) {
  const [secondsAgo, setSecondsAgo] = useState<number>(0);

  useEffect(() => {
    const update = () => {
      if (!dataUpdatedAt) return;
      const sec = Math.max(0, Math.floor((Date.now() - dataUpdatedAt) / 1000));
      setSecondsAgo(sec);
    };
    update();
    const interval = setInterval(update, 1000);
    return () => clearInterval(interval);
  }, [dataUpdatedAt]);

  if (!dataUpdatedAt) return null;
  return (
    <span className="text-[11px] text-slate-400 font-mono">
      Last updated: {secondsAgo === 0 ? "just now" : `${secondsAgo}s ago`}
    </span>
  );
}

export default function ReferralsPage() {
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<"settings" | "competitions" | "ledger">("settings");
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState<string>("");

  // Competition States
  const [selectedCompetitionId, setSelectedCompetitionId] = useState<number | null>(null);
  const [isCreateModalOpen, setIsCreateModalOpen] = useState(false);
  const [competitionToCancel, setCompetitionToCancel] = useState<number | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);

  // Default dates for create form
  const getNowPlusMinutes = (mins: number) => {
    const d = new Date(Date.now() + mins * 60 * 1000);
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  };

  const [createFormData, setCreateFormData] = useState({
    name: "Referral Sprint Race",
    description: "First user to reach the referral target wins the reward!",
    target_referrals: 10,
    starts_at: getNowPlusMinutes(2),
    ends_at: getNowPlusMinutes(24 * 60),
    reward_type: "WALLET" as "WALLET" | "GIVEAWAY" | "LUCKY_BOX",
    reward_wallet_amount: 150,
    reward_giveaway_id: "" as string | number,
    reward_giveaway_tickets: 3,
    reward_promo_code: "SPRINT150",
    announcement_mode: "MANUAL_DRAFT" as "OFF" | "MANUAL_DRAFT" | "AUTO_BROADCAST",
  });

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

  // Competitions Queries
  const { data: competitions, isLoading: isCompetitionsLoading, refetch: refetchCompetitions } =
    useQuery<ReferralCompetition[]>({
      queryKey: ["referralCompetitions"],
      queryFn: listReferralCompetitions,
    });

  const { data: currentComp, refetch: refetchCurrentComp } =
    useQuery<ReferralCompetition | null>({
      queryKey: ["currentReferralCompetition"],
      queryFn: getCurrentReferralCompetition,
      refetchInterval: 10000,
    });

  const activeCompId =
    selectedCompetitionId ??
    currentComp?.id ??
    (competitions && competitions.length > 0 ? competitions[0].id : null);

  const { data: liveData, isLoading: isLiveLoading, refetch: refetchLive, dataUpdatedAt } =
    useQuery<ReferralCompetitionLiveResponse>({
      queryKey: ["referralCompetitionLive", activeCompId],
      queryFn: () => getReferralCompetitionLive(activeCompId!),
      enabled: !!activeCompId,
      refetchInterval: (query) => {
        const data = query.state.data;
        return data?.status === "ACTIVE" ? 5000 : 15000;
      },
    });

  // Competitions Mutations
  const createMutation = useMutation({
    mutationFn: createReferralCompetition,
    onSuccess: (newComp) => {
      queryClient.invalidateQueries({ queryKey: ["referralCompetitions"] });
      queryClient.invalidateQueries({ queryKey: ["currentReferralCompetition"] });
      setSelectedCompetitionId(newComp.id);
      setIsCreateModalOpen(false);
      setCreateError(null);
    },
    onError: (err: any) => {
      setCreateError(err.message || "Failed to create competition.");
    },
  });

  const cancelMutation = useMutation({
    mutationFn: cancelReferralCompetition,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["referralCompetitions"] });
      queryClient.invalidateQueries({ queryKey: ["currentReferralCompetition"] });
      queryClient.invalidateQueries({ queryKey: ["referralCompetitionLive"] });
      setCompetitionToCancel(null);
    },
  });

  const retryRewardMutation = useMutation({
    mutationFn: retryReferralCompetitionReward,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["referralCompetitions"] });
      queryClient.invalidateQueries({ queryKey: ["currentReferralCompetition"] });
      queryClient.invalidateQueries({ queryKey: ["referralCompetitionLive"] });
    },
  });

  const handleCreateSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setCreateError(null);

    const startsAtIso = new Date(createFormData.starts_at).toISOString();
    const endsAtIso = new Date(createFormData.ends_at).toISOString();

    if (new Date(endsAtIso) <= new Date(startsAtIso)) {
      setCreateError("End time must be after start time.");
      return;
    }

    if (Number(createFormData.target_referrals) <= 0) {
      setCreateError("Target referrals must be at least 1.");
      return;
    }

    let reward_config: Record<string, any> = {};
    if (createFormData.reward_type === "WALLET") {
      reward_config = {
        amount: Number(createFormData.reward_wallet_amount),
        currency: "EGP",
      };
    } else if (createFormData.reward_type === "GIVEAWAY") {
      if (!createFormData.reward_giveaway_id) {
        setCreateError("Please select a giveaway.");
        return;
      }
      reward_config = {
        giveaway_id: Number(createFormData.reward_giveaway_id),
        tickets: Number(createFormData.reward_giveaway_tickets || 1),
      };
    } else if (createFormData.reward_type === "LUCKY_BOX") {
      if (!createFormData.reward_promo_code) {
        setCreateError("Please enter a promo code.");
        return;
      }
      reward_config = {
        promo_code: createFormData.reward_promo_code.trim(),
      };
    }

    createMutation.mutate({
      name: createFormData.name.trim(),
      description: createFormData.description.trim() || undefined,
      starts_at: startsAtIso,
      ends_at: endsAtIso,
      target_referrals: Number(createFormData.target_referrals),
      reward_type: createFormData.reward_type,
      reward_config,
      announcement_mode: createFormData.announcement_mode,
    });
  };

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
    refetchCompetitions();
    refetchCurrentComp();
    if (activeCompId) refetchLive();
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
          onClick={() => setActiveTab("competitions")}
          className={`pb-3 text-sm font-medium transition-all flex items-center gap-2 border-b-2 ${
            activeTab === "competitions"
              ? "border-indigo-500 text-indigo-400 font-semibold"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <Trophy className="w-4 h-4" />
          <span>Sprint Competitions</span>
          {currentComp?.status === "ACTIVE" && (
            <span className="relative flex h-2 w-2 ml-0.5">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
              <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500"></span>
            </span>
          )}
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

      {/* TAB 2: SPRINT COMPETITIONS */}
      {activeTab === "competitions" && (
        <div className="space-y-6">
          {/* Top Bar for Competitions */}
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 p-4 rounded-xl bg-slate-900/60 border border-slate-800">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-xl bg-gradient-to-tr from-amber-500/20 to-indigo-500/20 border border-amber-500/30 flex items-center justify-center text-amber-400">
                <Trophy className="w-5 h-5" />
              </div>
              <div>
                <h3 className="text-base font-semibold text-white flex items-center gap-2">
                  Referral Sprint Races
                  {competitions && competitions.length > 0 && (
                    <span className="text-xs font-normal text-slate-400 font-mono">
                      ({competitions.length} total)
                    </span>
                  )}
                </h3>
                <p className="text-xs text-slate-400">
                  First participant to reach the target of valid referrals wins the configured reward.
                </p>
              </div>
            </div>

            <div className="flex items-center gap-3">
              {competitions && competitions.length > 1 && (
                <select
                  value={activeCompId ?? ""}
                  onChange={(e) => setSelectedCompetitionId(Number(e.target.value))}
                  className="px-3 py-1.5 bg-slate-950 border border-slate-800 rounded-lg text-xs text-slate-300 focus:outline-none focus:ring-1 focus:ring-indigo-500"
                >
                  {competitions.map((c) => (
                    <option key={c.id} value={c.id}>
                      #{c.id} - {c.name} ({c.status})
                    </option>
                  ))}
                </select>
              )}
              <Button
                size="sm"
                onClick={() => {
                  setCreateError(null);
                  setIsCreateModalOpen(true);
                }}
                className="gap-2 bg-gradient-to-r from-amber-500 to-indigo-600 hover:from-amber-600 hover:to-indigo-700 text-white shadow-lg shadow-indigo-950/40"
              >
                <Plus className="w-4 h-4" />
                New Competition
              </Button>
            </div>
          </div>

          {/* If no competitions exist */}
          {competitions && competitions.length === 0 ? (
            <Card className="bg-slate-900/40 border-slate-800/80 p-12 text-center">
              <div className="w-16 h-16 rounded-2xl bg-amber-500/10 text-amber-400 flex items-center justify-center mx-auto mb-4">
                <Trophy className="w-8 h-8" />
              </div>
              <h3 className="text-lg font-bold text-white mb-2">No Referral Sprint Competitions</h3>
              <p className="text-sm text-slate-400 max-w-md mx-auto mb-6">
                Create your first referral race. Set a target (e.g. 10 referrals), a time window, and a reward. The first user to reach it will automatically win!
              </p>
              <Button
                onClick={() => setIsCreateModalOpen(true)}
                className="bg-indigo-600 hover:bg-indigo-500 text-white gap-2"
              >
                <Plus className="w-4 h-4" />
                Launch First Competition
              </Button>
            </Card>
          ) : isLiveLoading && !liveData ? (
            <Card className="bg-slate-900/60 border-slate-800 p-8 text-center text-slate-400">
              Loading live competition dashboard...
            </Card>
          ) : liveData ? (
            <>
              {/* LIVE / ACTIVE DASHBOARD CARD */}
              <Card
                className={`overflow-hidden border transition-all ${
                  liveData.status === "ACTIVE"
                    ? "bg-gradient-to-b from-slate-900/90 via-slate-900/70 to-indigo-950/20 border-emerald-500/40 shadow-xl shadow-emerald-950/20"
                    : liveData.status === "COMPLETED"
                    ? "bg-gradient-to-b from-slate-900/90 via-slate-900/70 to-amber-950/20 border-amber-500/40 shadow-xl shadow-amber-950/20"
                    : "bg-slate-900/60 border-slate-800/80"
                }`}
              >
                <CardHeader className="pb-4 border-b border-slate-800/80">
                  <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
                    <div className="space-y-1">
                      <div className="flex items-center gap-3">
                        <span className="text-xs font-mono font-semibold text-slate-400">
                          #{liveData.id}
                        </span>
                        {liveData.status === "ACTIVE" && (
                          <Badge variant="success" className="gap-1.5 px-3 py-1 font-semibold text-xs tracking-wide">
                            <span className="relative flex h-2 w-2">
                              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
                              <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500"></span>
                            </span>
                            LIVE SPRINT
                          </Badge>
                        )}
                        {liveData.status === "COMPLETED" && (
                          <Badge variant="warning" className="gap-1.5 px-3 py-1 font-semibold text-xs text-amber-300 border-amber-500/40 bg-amber-500/10">
                            <Trophy className="w-3.5 h-3.5" />
                            COMPLETED
                          </Badge>
                        )}
                        {liveData.status === "EXPIRED" && (
                          <Badge variant="neutral" className="gap-1.5 px-3 py-1 font-semibold text-xs">
                            <Clock className="w-3.5 h-3.5" />
                            EXPIRED
                          </Badge>
                        )}
                        {liveData.status === "SCHEDULED" && (
                          <Badge variant="info" className="gap-1.5 px-3 py-1 font-semibold text-xs">
                            <Timer className="w-3.5 h-3.5" />
                            SCHEDULED
                          </Badge>
                        )}
                        {liveData.status === "CANCELLED" && (
                          <Badge variant="danger" className="gap-1.5 px-3 py-1 font-semibold text-xs">
                            <XCircle className="w-3.5 h-3.5" />
                            CANCELLED
                          </Badge>
                        )}
                        <h2 className="text-lg font-bold text-white tracking-tight">
                          {liveData.name}
                        </h2>
                      </div>
                      {liveData.description && (
                        <p className="text-xs text-slate-400 max-w-2xl">
                          {liveData.description}
                        </p>
                      )}
                    </div>

                    <div className="flex items-center gap-4">
                      {/* Live Countdown Clock */}
                      <div className="flex items-center gap-3 px-4 py-2 rounded-xl bg-slate-950/80 border border-slate-800">
                        <Timer className={`w-5 h-5 ${liveData.status === "ACTIVE" ? "text-emerald-400 animate-pulse" : "text-slate-400"}`} />
                        <div>
                          <div className="text-[10px] uppercase font-bold text-slate-500 tracking-wider">
                            {liveData.status === "ACTIVE" ? "Time Remaining" : liveData.status === "SCHEDULED" ? "Starts In" : "Race Status"}
                          </div>
                          <CompetitionCountdown
                            endsAt={liveData.ends_at}
                            startsAt={liveData.starts_at}
                            status={liveData.status}
                          />
                        </div>
                      </div>

                      {(liveData.status === "ACTIVE" || liveData.status === "SCHEDULED") && (
                        <Button
                          variant="danger"
                          size="sm"
                          onClick={() => setCompetitionToCancel(liveData.id)}
                          className="text-xs"
                        >
                          Cancel Race
                        </Button>
                      )}
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="p-6 space-y-6">
                  {/* KPI Row */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                    <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800/80 flex items-center gap-4">
                      <div className="w-10 h-10 rounded-lg bg-indigo-500/15 text-indigo-400 flex items-center justify-center shrink-0">
                        <Trophy className="w-5 h-5" />
                      </div>
                      <div>
                        <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider block">
                          Target Referrals
                        </span>
                        <div className="text-xl font-bold text-white mt-0.5">
                          {liveData.target_referrals} <span className="text-xs font-normal text-slate-400">valid invites</span>
                        </div>
                      </div>
                    </div>

                    <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800/80 flex items-center gap-4">
                      <div className="w-10 h-10 rounded-lg bg-emerald-500/15 text-emerald-400 flex items-center justify-center shrink-0">
                        <Users className="w-5 h-5" />
                      </div>
                      <div>
                        <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider block">
                          Total Race Invites
                        </span>
                        <div className="text-xl font-bold text-emerald-400 mt-0.5">
                          {liveData.total_valid_referrals} <span className="text-xs font-normal text-slate-400">in window</span>
                        </div>
                      </div>
                    </div>

                    <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800/80 flex items-center gap-4">
                      <div className="w-10 h-10 rounded-lg bg-amber-500/15 text-amber-400 flex items-center justify-center shrink-0">
                        <Crown className="w-5 h-5" />
                      </div>
                      <div>
                        <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider block">
                          {liveData.status === "COMPLETED" ? "Winner" : "Current Leader"}
                        </span>
                        <div className="text-sm font-bold text-amber-300 mt-0.5 truncate max-w-[150px]">
                          {liveData.winner ? (
                            <span>{liveData.winner.display_name}</span>
                          ) : liveData.leader ? (
                            <span>{liveData.leader.display_name}</span>
                          ) : (
                            <span className="text-slate-500 font-normal">None yet</span>
                          )}
                        </div>
                      </div>
                    </div>

                    <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800/80 flex items-center gap-4">
                      <div className="w-10 h-10 rounded-lg bg-purple-500/15 text-purple-400 flex items-center justify-center shrink-0">
                        <Flame className="w-5 h-5" />
                      </div>
                      <div>
                        <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider block">
                          Leader Progress
                        </span>
                        <div className="text-xl font-bold text-purple-300 mt-0.5">
                          {liveData.leader
                            ? `${liveData.leader.referral_count} / ${liveData.target_referrals}`
                            : `0 / ${liveData.target_referrals}`}
                          <span className="text-xs font-normal text-slate-400 ml-1.5">
                            ({liveData.leader ? liveData.leader.progress_percent : 0}%)
                          </span>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Leader Progress Bar */}
                  <div className="space-y-1.5 bg-slate-950/60 p-4 rounded-xl border border-slate-800/80">
                    <div className="flex items-center justify-between text-xs">
                      <span className="text-slate-300 font-medium flex items-center gap-1.5">
                        <Crown className="w-3.5 h-3.5 text-amber-400" />
                        Sprint Leader Pace:{" "}
                        <strong className="text-white">
                          {liveData.leader ? liveData.leader.display_name : "No leader"}
                        </strong>
                      </span>
                      <span className="text-slate-400 font-mono">
                        {liveData.leader ? `${liveData.leader.referral_count} of ${liveData.target_referrals} valid invites` : "Waiting for first invite"}
                      </span>
                    </div>
                    <div className="w-full h-3 bg-slate-800 rounded-full overflow-hidden">
                      <div
                        className="h-full bg-gradient-to-r from-indigo-500 via-purple-500 to-amber-400 rounded-full transition-all duration-500"
                        style={{
                          width: `${Math.min(100, liveData.leader ? liveData.leader.progress_percent : 0)}%`,
                        }}
                      />
                    </div>
                  </div>

                  {/* WINNER SHOWCASE CARD (When COMPLETED) */}
                  {liveData.status === "COMPLETED" && (
                    <div className="p-5 rounded-2xl bg-gradient-to-r from-amber-500/10 via-amber-500/5 to-transparent border border-amber-500/30 space-y-4">
                      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                        <div className="flex items-center gap-3">
                          <div className="w-12 h-12 rounded-xl bg-amber-500/20 text-amber-300 flex items-center justify-center shadow-lg shadow-amber-950/50">
                            <Trophy className="w-6 h-6" />
                          </div>
                          <div>
                            <div className="text-xs uppercase font-bold text-amber-400 tracking-wider">
                              First-Past-The-Post Champion!
                            </div>
                            <div className="text-lg font-bold text-white flex items-center gap-2">
                              {liveData.winner ? (
                                <>
                                  <span>{liveData.winner.display_name}</span>
                                  {liveData.winner.username && (
                                    <span className="text-sm font-normal text-amber-400">
                                      @{liveData.winner.username}
                                    </span>
                                  )}
                                  <span className="text-xs font-mono text-slate-400">
                                    (ID: {liveData.winner.telegram_user_id || liveData.winner.user_id})
                                  </span>
                                </>
                              ) : (
                                <span>Winner Crowned</span>
                              )}
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center gap-3">
                          <div className="px-3 py-1.5 rounded-lg bg-slate-950/80 border border-slate-800 text-right">
                            <div className="text-[10px] text-slate-400 uppercase font-semibold">Won At</div>
                            <div className="text-xs font-mono text-white">
                              {liveData.winner?.won_at ? formatDate(liveData.winner.won_at) : "N/A"}
                            </div>
                          </div>
                          <div className="px-3 py-1.5 rounded-lg bg-slate-950/80 border border-slate-800 text-right">
                            <div className="text-[10px] text-slate-400 uppercase font-semibold">Final Score</div>
                            <div className="text-xs font-bold font-mono text-amber-300">
                              {liveData.target_referrals} / {liveData.target_referrals}
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* Reward & Broadcast Status Grid */}
                      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-2 border-t border-amber-500/20">
                        <div className="p-3 rounded-lg bg-slate-950/60 border border-slate-800 text-xs">
                          <span className="text-slate-400 block text-[11px] mb-1">Configured Reward</span>
                          <span className="font-bold text-white flex items-center gap-1.5">
                            <Wallet className="w-3.5 h-3.5 text-indigo-400" />
                            {liveData.reward_type === "WALLET"
                              ? `${liveData.reward_config?.amount ?? 0} ${liveData.reward_config?.currency ?? "EGP"} Wallet Credit`
                              : liveData.reward_type === "GIVEAWAY"
                              ? `${liveData.reward_config?.tickets ?? 1}x Giveaway Ticket(s)`
                              : `Promo: ${liveData.reward_config?.promo_code}`}
                          </span>
                        </div>

                        <div className="p-3 rounded-lg bg-slate-950/60 border border-slate-800 text-xs">
                          <span className="text-slate-400 block text-[11px] mb-1">Reward Distribution</span>
                          {liveData.reward_status === "GRANTED" ? (
                            <Badge variant="success" className="gap-1">
                              <CheckCircle2 className="w-3 h-3" />
                              Granted to Winner
                            </Badge>
                          ) : liveData.reward_status === "FAILED" ? (
                            <div className="flex items-center gap-2">
                              <Badge variant="danger" className="gap-1">
                                <AlertTriangle className="w-3 h-3" />
                                Failed
                              </Badge>
                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() => retryRewardMutation.mutate(liveData.id)}
                                disabled={retryRewardMutation.isPending}
                                className="h-6 px-2 text-[10px] bg-red-950/60 hover:bg-red-900 border border-red-500/30 text-red-200"
                              >
                                {retryRewardMutation.isPending ? "Retrying..." : "Retry Reward"}
                              </Button>
                            </div>
                          ) : (
                            <Badge variant="warning" className="gap-1">
                              <Clock className="w-3 h-3" />
                              Processing
                            </Badge>
                          )}
                          {liveData.reward_reference && (
                            <span className="text-[10px] text-slate-500 font-mono block mt-0.5 truncate max-w-[200px]" title={JSON.stringify(liveData.reward_reference)}>
                              Ref: {typeof liveData.reward_reference === "object" ? (liveData.reward_reference.transaction_id || liveData.reward_reference.chance_id || JSON.stringify(liveData.reward_reference)) : String(liveData.reward_reference)}
                            </span>
                          )}
                        </div>

                        <div className="p-3 rounded-lg bg-slate-950/60 border border-slate-800 text-xs">
                          <span className="text-slate-400 block text-[11px] mb-1">Announcement ({liveData.announcement_mode})</span>
                          {liveData.announcement_status === "BROADCAST_SENT" ? (
                            <Badge variant="success" className="gap-1">
                              <Send className="w-3 h-3" />
                              Broadcast Dispatched
                            </Badge>
                          ) : liveData.announcement_status === "DRAFT_CREATED" ? (
                            <Badge variant="info" className="gap-1">
                              <Radio className="w-3 h-3" />
                              Draft Created in Queue
                            </Badge>
                          ) : liveData.announcement_status === "FAILED" ? (
                            <Badge variant="danger" className="gap-1">
                              <AlertTriangle className="w-3 h-3" />
                              Broadcast Failed
                            </Badge>
                          ) : (
                            <Badge variant="neutral">None (OFF)</Badge>
                          )}
                        </div>
                      </div>
                    </div>
                  )}

                  {/* EXPIRED BANNER (When EXPIRED) */}
                  {liveData.status === "EXPIRED" && (
                    <div className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/30 flex items-center gap-3 text-amber-300 text-xs">
                      <Clock className="w-5 h-5 shrink-0" />
                      <div>
                        <strong>Race Expired:</strong> The competition time window has concluded.
                        No participant reached the target of {liveData.target_referrals} valid referrals. No reward was granted.
                      </div>
                    </div>
                  )}

                  {/* LIVE LEADERBOARD TABLE */}
                  <div className="space-y-3 pt-2">
                    <div className="flex items-center justify-between">
                      <div>
                        <h4 className="text-sm font-semibold text-white flex items-center gap-2">
                          <Medal className="w-4 h-4 text-indigo-400" />
                          Live Leaderboard
                          <span className="text-xs text-slate-400 font-normal">
                            ({liveData.leaderboard.length} competitors)
                          </span>
                        </h4>
                        <p className="text-xs text-slate-500">
                          Ranked by valid referrals completed within the competition window.
                        </p>
                      </div>

                      <div className="flex items-center gap-2">
                        {liveData.status === "ACTIVE" && (
                          <span className="text-[11px] text-emerald-400 flex items-center gap-1.5 font-medium">
                            <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-ping" />
                            Live updates every 5s
                          </span>
                        )}
                        <LastUpdatedBadge dataUpdatedAt={dataUpdatedAt} />
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => refetchLive()}
                          className="h-7 text-xs gap-1"
                        >
                          <RefreshCw className="w-3 h-3" />
                          Refresh
                        </Button>
                      </div>
                    </div>

                    <div className="rounded-xl border border-slate-800/80 bg-slate-950/60 overflow-hidden">
                      <table className="w-full text-left text-xs text-slate-300">
                        <thead className="bg-slate-950 border-b border-slate-800/80 text-slate-400 uppercase font-semibold">
                          <tr>
                            <th className="py-2.5 px-4 w-16">Rank</th>
                            <th className="py-2.5 px-4">Participant</th>
                            <th className="py-2.5 px-4">Referrals</th>
                            <th className="py-2.5 px-4 w-44">Progress</th>
                            <th className="py-2.5 px-4">To Win</th>
                            <th className="py-2.5 px-4">Last Referral</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/60">
                          {liveData.leaderboard.length === 0 ? (
                            <tr>
                              <td colSpan={6} className="py-8 text-center text-slate-500">
                                No qualifying referrals recorded in this competition window yet.
                              </td>
                            </tr>
                          ) : (
                            liveData.leaderboard.map((entry) => {
                              const isWinner =
                                (liveData.winner && liveData.winner.user_id === entry.user_id) ||
                                entry.referral_count >= liveData.target_referrals;

                              return (
                                <tr
                                  key={entry.user_id}
                                  className={`hover:bg-slate-850/40 transition-colors ${
                                    isWinner ? "bg-amber-500/5 font-medium" : ""
                                  }`}
                                >
                                  <td className="py-3 px-4">
                                    {entry.rank === 1 ? (
                                      <span className="inline-flex items-center gap-1 text-amber-300 font-bold">
                                        <Crown className="w-3.5 h-3.5" /> #1
                                      </span>
                                    ) : entry.rank === 2 ? (
                                      <span className="inline-flex items-center gap-1 text-slate-300 font-semibold">
                                        🥈 #2
                                      </span>
                                    ) : entry.rank === 3 ? (
                                      <span className="inline-flex items-center gap-1 text-amber-600 font-semibold">
                                        🥉 #3
                                      </span>
                                    ) : (
                                      <span className="text-slate-400 font-mono">#{entry.rank}</span>
                                    )}
                                  </td>
                                  <td className="py-3 px-4">
                                    <div>
                                      <span className="text-white font-medium block">
                                        {entry.display_name}
                                      </span>
                                      <span className="text-[10px] text-slate-400 font-mono">
                                        {entry.username ? `@${entry.username} • ` : ""}
                                        ID: {entry.telegram_user_id || entry.user_id}
                                      </span>
                                    </div>
                                  </td>
                                  <td className="py-3 px-4">
                                    <span className="font-bold text-white text-sm">
                                      {entry.referral_count}
                                    </span>
                                    <span className="text-slate-400 text-xs">
                                      {" "}
                                      / {liveData.target_referrals}
                                    </span>
                                  </td>
                                  <td className="py-3 px-4">
                                    <div className="flex items-center gap-2">
                                      <div className="flex-1 h-2 bg-slate-800 rounded-full overflow-hidden">
                                        <div
                                          className={`h-full rounded-full transition-all ${
                                            isWinner
                                              ? "bg-amber-400"
                                              : "bg-indigo-500"
                                          }`}
                                          style={{
                                            width: `${Math.min(100, entry.progress_percent)}%`,
                                          }}
                                        />
                                      </div>
                                      <span className="text-[11px] font-mono text-slate-400 w-9 text-right">
                                        {entry.progress_percent}%
                                      </span>
                                    </div>
                                  </td>
                                  <td className="py-3 px-4">
                                    {isWinner ? (
                                      <Badge variant="warning" className="text-[10px] px-1.5 py-0.5">
                                        🏆 Target Met
                                      </Badge>
                                    ) : (
                                      <span className="text-xs text-slate-400 font-mono">
                                        {entry.distance_to_target} left
                                      </span>
                                    )}
                                  </td>
                                  <td className="py-3 px-4 text-slate-400 text-xs font-mono">
                                    {entry.last_referral_at
                                      ? formatDate(entry.last_referral_at)
                                      : "—"}
                                  </td>
                                </tr>
                              );
                            })
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </CardContent>
              </Card>

              {/* PAST & ALL COMPETITIONS TABLE */}
              {competitions && competitions.length > 0 && (
                <Card className="bg-slate-900/60 border-slate-800/80">
                  <CardHeader className="pb-3 border-b border-slate-800/80">
                    <CardTitle className="text-sm font-semibold text-white">
                      All Referral Competitions
                    </CardTitle>
                    <CardDescription className="text-xs">
                      Historical log of scheduled, active, and past sprint events.
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="p-0 overflow-x-auto">
                    <table className="w-full text-left text-xs text-slate-300">
                      <thead className="bg-slate-950 border-b border-slate-800/80 text-slate-400 uppercase font-semibold">
                        <tr>
                          <th className="py-2.5 px-4">ID</th>
                          <th className="py-2.5 px-4">Name</th>
                          <th className="py-2.5 px-4">Status</th>
                          <th className="py-2.5 px-4">Target</th>
                          <th className="py-2.5 px-4">Window</th>
                          <th className="py-2.5 px-4">Reward</th>
                          <th className="py-2.5 px-4">Winner</th>
                          <th className="py-2.5 px-4 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {competitions.map((comp) => (
                          <tr
                            key={comp.id}
                            className={`hover:bg-slate-850/40 transition-colors ${
                              activeCompId === comp.id ? "bg-indigo-950/20" : ""
                            }`}
                          >
                            <td className="py-3 px-4 font-mono text-slate-400">#{comp.id}</td>
                            <td className="py-3 px-4 font-medium text-white">{comp.name}</td>
                            <td className="py-3 px-4">
                              <Badge
                                variant={
                                  comp.status === "ACTIVE"
                                    ? "success"
                                    : comp.status === "COMPLETED"
                                    ? "warning"
                                    : comp.status === "SCHEDULED"
                                    ? "info"
                                    : comp.status === "EXPIRED"
                                    ? "neutral"
                                    : "danger"
                                }
                              >
                                {comp.status}
                              </Badge>
                            </td>
                            <td className="py-3 px-4 font-mono text-white">
                              {comp.target_referrals} invites
                            </td>
                            <td className="py-3 px-4 text-slate-400 text-[11px]">
                              <div>{formatDate(comp.starts_at)}</div>
                              <div className="text-slate-500">to {formatDate(comp.ends_at)}</div>
                            </td>
                            <td className="py-3 px-4 text-slate-300">
                              {comp.reward_type === "WALLET"
                                ? `${comp.reward_config?.amount ?? 0} EGP`
                                : comp.reward_type === "GIVEAWAY"
                                ? `${comp.reward_config?.tickets ?? 1}x Tickets`
                                : `Promo`}
                            </td>
                            <td className="py-3 px-4">
                              {comp.winner_display_name ? (
                                <span className="font-semibold text-amber-300">
                                  {comp.winner_display_name}
                                </span>
                              ) : (
                                <span className="text-slate-500">—</span>
                              )}
                            </td>
                            <td className="py-3 px-4 text-right">
                              <div className="flex items-center justify-end gap-2">
                                {activeCompId !== comp.id && (
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    onClick={() => setSelectedCompetitionId(comp.id)}
                                    className="h-7 text-xs"
                                  >
                                    View
                                  </Button>
                                )}
                                {(comp.status === "ACTIVE" || comp.status === "SCHEDULED") && (
                                  <Button
                                    size="sm"
                                    variant="danger"
                                    onClick={() => setCompetitionToCancel(comp.id)}
                                    className="h-7 text-xs"
                                  >
                                    Cancel
                                  </Button>
                                )}
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </CardContent>
                </Card>
              )}
            </>
          ) : null}
        </div>
      )}

      {/* TAB 3: REFERRALS LEDGER */}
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

      {/* CREATE COMPETITION MODAL */}
      <Dialog
        isOpen={isCreateModalOpen}
        onClose={() => setIsCreateModalOpen(false)}
        title="Launch Referral Sprint Competition"
        description="Configure a first-past-the-post race where the first participant to reach the target within the window wins."
        size="lg"
      >
        <form onSubmit={handleCreateSubmit} className="space-y-4">
          {createError && (
            <Alert variant="error" className="text-xs">
              <AlertTriangle className="w-4 h-4" />
              {createError}
            </Alert>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="sm:col-span-2">
              <label className="text-xs font-semibold text-slate-300 block mb-1">
                Competition Title *
              </label>
              <input
                type="text"
                required
                value={createFormData.name}
                onChange={(e) =>
                  setCreateFormData({ ...createFormData, name: e.target.value })
                }
                placeholder="e.g. Flash Referral Sprint 150 EGP"
                className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
            </div>

            <div className="sm:col-span-2">
              <label className="text-xs font-semibold text-slate-300 block mb-1">
                Description (Optional)
              </label>
              <textarea
                rows={2}
                value={createFormData.description}
                onChange={(e) =>
                  setCreateFormData({ ...createFormData, description: e.target.value })
                }
                placeholder="Details or public copy for participants..."
                className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
            </div>

            <div>
              <label className="text-xs font-semibold text-slate-300 block mb-1">
                Target Valid Referrals *
              </label>
              <input
                type="number"
                min={1}
                required
                value={createFormData.target_referrals}
                onChange={(e) =>
                  setCreateFormData({
                    ...createFormData,
                    target_referrals: Math.max(1, parseInt(e.target.value) || 1),
                  })
                }
                className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
              <span className="text-[11px] text-slate-500 mt-0.5 block">
                First user to reach this number of valid referrals wins.
              </span>
            </div>

            <div>
              <label className="text-xs font-semibold text-slate-300 block mb-1">
                Public Announcement Mode *
              </label>
              <select
                value={createFormData.announcement_mode}
                onChange={(e) =>
                  setCreateFormData({
                    ...createFormData,
                    announcement_mode: e.target.value as any,
                  })
                }
                className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
              >
                <option value="MANUAL_DRAFT">MANUAL DRAFT (Create Pending Draft)</option>
                <option value="AUTO_BROADCAST">AUTO BROADCAST (Dispatch Immediately)</option>
                <option value="OFF">OFF (No Public Announcement)</option>
              </select>
              <span className="text-[11px] text-slate-500 mt-0.5 block">
                Controls broadcast creation when the winner is crowned.
              </span>
            </div>

            <div>
              <label className="text-xs font-semibold text-slate-300 block mb-1">
                Start Window (Local Time) *
              </label>
              <input
                type="datetime-local"
                required
                value={createFormData.starts_at}
                onChange={(e) =>
                  setCreateFormData({ ...createFormData, starts_at: e.target.value })
                }
                className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
            </div>

            <div>
              <label className="text-xs font-semibold text-slate-300 block mb-1">
                End Window (Local Time) *
              </label>
              <input
                type="datetime-local"
                required
                value={createFormData.ends_at}
                onChange={(e) =>
                  setCreateFormData({ ...createFormData, ends_at: e.target.value })
                }
                className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
              />
            </div>
          </div>

          {/* Reward Section */}
          <div className="p-4 rounded-xl bg-slate-950/80 border border-slate-800 space-y-3">
            <label className="text-xs font-semibold text-white block">
              Winner Reward Configuration
            </label>

            <div className="grid grid-cols-3 gap-2">
              <button
                type="button"
                onClick={() =>
                  setCreateFormData({ ...createFormData, reward_type: "WALLET" })
                }
                className={`py-2 px-3 text-xs font-medium rounded-lg border text-center transition-all ${
                  createFormData.reward_type === "WALLET"
                    ? "bg-indigo-600/20 border-indigo-500 text-indigo-300 font-semibold"
                    : "bg-slate-900 border-slate-800 text-slate-400 hover:text-white"
                }`}
              >
                Wallet Credit
              </button>
              <button
                type="button"
                onClick={() =>
                  setCreateFormData({ ...createFormData, reward_type: "GIVEAWAY" })
                }
                className={`py-2 px-3 text-xs font-medium rounded-lg border text-center transition-all ${
                  createFormData.reward_type === "GIVEAWAY"
                    ? "bg-indigo-600/20 border-indigo-500 text-indigo-300 font-semibold"
                    : "bg-slate-900 border-slate-800 text-slate-400 hover:text-white"
                }`}
              >
                Giveaway Tickets
              </button>
              <button
                type="button"
                onClick={() =>
                  setCreateFormData({ ...createFormData, reward_type: "LUCKY_BOX" })
                }
                className={`py-2 px-3 text-xs font-medium rounded-lg border text-center transition-all ${
                  createFormData.reward_type === "LUCKY_BOX"
                    ? "bg-indigo-600/20 border-indigo-500 text-indigo-300 font-semibold"
                    : "bg-slate-900 border-slate-800 text-slate-400 hover:text-white"
                }`}
              >
                Promo Code
              </button>
            </div>

            {createFormData.reward_type === "WALLET" && (
              <div>
                <label className="text-xs text-slate-400 block mb-1">
                  Wallet Credit Amount (EGP) *
                </label>
                <div className="relative">
                  <input
                    type="number"
                    min={1}
                    required
                    value={createFormData.reward_wallet_amount}
                    onChange={(e) =>
                      setCreateFormData({
                        ...createFormData,
                        reward_wallet_amount: Math.max(1, parseFloat(e.target.value) || 1),
                      })
                    }
                    className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
                  />
                  <span className="absolute right-3 top-2 text-xs text-slate-500">EGP</span>
                </div>
              </div>
            )}

            {createFormData.reward_type === "GIVEAWAY" && (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="text-xs text-slate-400 block mb-1">
                    Select Target Giveaway *
                  </label>
                  <select
                    required
                    value={createFormData.reward_giveaway_id}
                    onChange={(e) =>
                      setCreateFormData({
                        ...createFormData,
                        reward_giveaway_id: e.target.value,
                      })
                    }
                    className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
                  >
                    <option value="">-- Choose active giveaway --</option>
                    {giveawaysList.map((g) => (
                      <option key={g.id} value={g.id}>
                        #{g.id} - {g.name} ({g.status})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="text-xs text-slate-400 block mb-1">
                    Bonus Tickets Count *
                  </label>
                  <input
                    type="number"
                    min={1}
                    required
                    value={createFormData.reward_giveaway_tickets}
                    onChange={(e) =>
                      setCreateFormData({
                        ...createFormData,
                        reward_giveaway_tickets: Math.max(1, parseInt(e.target.value) || 1),
                      })
                    }
                    className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500"
                  />
                </div>
              </div>
            )}

            {createFormData.reward_type === "LUCKY_BOX" && (
              <div>
                <label className="text-xs text-slate-400 block mb-1">
                  Promo / Coupon Code *
                </label>
                <input
                  type="text"
                  required
                  value={createFormData.reward_promo_code}
                  onChange={(e) =>
                    setCreateFormData({
                      ...createFormData,
                      reward_promo_code: e.target.value,
                    })
                  }
                  placeholder="e.g. SPRINT100WIN"
                  className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-lg text-xs text-white focus:outline-none focus:ring-1 focus:ring-indigo-500 uppercase font-mono"
                />
              </div>
            )}
          </div>

          <div className="flex items-center justify-end gap-3 pt-4 border-t border-slate-800">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => setIsCreateModalOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              size="sm"
              disabled={createMutation.isPending}
              className="bg-indigo-600 hover:bg-indigo-500 text-white gap-1.5"
            >
              {createMutation.isPending ? "Creating..." : "Launch Race"}
            </Button>
          </div>
        </form>
      </Dialog>

      {/* CANCEL COMPETITION CONFIRMATION MODAL */}
      <Dialog
        isOpen={!!competitionToCancel}
        onClose={() => setCompetitionToCancel(null)}
        title="Cancel Referral Competition"
        description="Are you sure you want to cancel this competition?"
        size="sm"
      >
        <div className="space-y-4">
          <p className="text-xs text-slate-300">
            Cancelling this competition will immediately halt the race. No new referrals will be counted toward it and no winner reward will be granted.
          </p>

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setCompetitionToCancel(null)}
            >
              Keep Active
            </Button>
            <Button
              variant="danger"
              size="sm"
              disabled={cancelMutation.isPending}
              onClick={() => {
                if (competitionToCancel) {
                  cancelMutation.mutate(competitionToCancel);
                }
              }}
            >
              {cancelMutation.isPending ? "Cancelling..." : "Yes, Cancel Race"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
