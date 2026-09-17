"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import {
  getLuckEvent,
  getLuckEventStatistics,
} from "@/lib/api/luckEvents";
import { LuckEventLifecycleActions } from "@/components/luck-events/LuckEventLifecycleActions";
import { LuckEventForm } from "@/components/luck-events/LuckEventForm";
import { LuckEventAttemptsTable } from "@/components/luck-events/LuckEventAttemptsTable";
import { LuckEventStatsCards } from "@/components/luck-events/LuckEventStatsCards";
import { LuckEventReconciliation } from "@/components/luck-events/LuckEventReconciliation";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { Alert } from "@/components/ui/Alert";
import { formatDate } from "@/lib/utils";
import {
  ArrowLeft,
  Edit,
  RotateCw,
  Coins,
  Calendar,
  Layers,
  History,
  BarChart3,
  ShieldCheck,
  Lock,
} from "lucide-react";

type TabKey = "overview" | "attempts" | "statistics" | "reconciliation";

export default function LuckEventDetailPage() {
  const params = useParams();
  const eventId = Number(params?.id);

  const [activeTab, setActiveTab] = useState<TabKey>("overview");
  const [isEditOpen, setIsEditOpen] = useState(false);

  // Queries
  const {
    data: event,
    isLoading: isEventLoading,
    isError: isEventError,
    refetch: refetchEvent,
    isFetching: isEventFetching,
  } = useQuery({
    queryKey: ["luckEventDetail", eventId],
    queryFn: () => getLuckEvent(eventId),
    enabled: !isNaN(eventId),
  });

  const {
    data: stats,
    isLoading: isStatsLoading,
    refetch: refetchStats,
  } = useQuery({
    queryKey: ["luckEventStatistics", eventId],
    queryFn: () => getLuckEventStatistics(eventId),
    enabled: !isNaN(eventId),
  });

  const handleRefreshAll = () => {
    refetchEvent();
    refetchStats();
  };

  if (isEventLoading) {
    return (
      <div className="p-6 max-w-7xl mx-auto space-y-6">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-32 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (isEventError || !event) {
    return (
      <div className="p-6 max-w-7xl mx-auto space-y-4">
        <Link
          href="/luck-events"
          className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-white transition-colors"
        >
          <ArrowLeft className="w-4 h-4" />
          Back to Luck Events
        </Link>
        <Alert variant="error">
          Luck event with ID #{eventId} could not be found or failed to load.
        </Alert>
      </div>
    );
  }

  const getStatusBadgeVariant = (status: string) => {
    switch (status) {
      case "ACTIVE":
        return "success";
      case "PAUSED":
        return "warning";
      case "DRAFT":
        return "neutral";
      case "EXHAUSTED":
        return "info";
      case "COMPLETED":
        return "default";
      case "ARCHIVED":
        return "danger";
      default:
        return "neutral";
    }
  };

  const isTerminal = ["COMPLETED", "ARCHIVED"].includes(event.status);

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-6">
      {/* Top Navigation / Breadcrumbs */}
      <div className="flex items-center justify-between">
        <Link
          href="/luck-events"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 hover:text-white transition-colors"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          Back to Luck Events
        </Link>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={handleRefreshAll}
            disabled={isEventFetching}
            className="gap-1.5"
          >
            <RotateCw className={`w-3.5 h-3.5 ${isEventFetching ? "animate-spin" : ""}`} />
            Refresh
          </Button>

          {!isTerminal && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsEditOpen(true)}
              className="gap-1.5 text-slate-200 hover:text-white"
            >
              <Edit className="w-3.5 h-3.5" />
              Edit Configuration
            </Button>
          )}
        </div>
      </div>

      {/* Main Header Card */}
      <div className="rounded-2xl border border-slate-800/80 bg-slate-900/80 p-6 shadow-xl backdrop-blur-xl">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex items-center gap-2.5 flex-wrap">
              <h1 className="text-xl font-bold text-white tracking-tight">
                {event.name}
              </h1>
              <span className="text-xs font-mono text-slate-500 bg-slate-800/80 px-2 py-0.5 rounded-md">
                ID: #{event.id}
              </span>
              <Badge variant={getStatusBadgeVariant(event.status)} className="font-semibold">
                {event.status}
              </Badge>
              {event.has_attempts && (
                <span className="text-[11px] text-amber-400 bg-amber-950/40 border border-amber-800/50 px-2 py-0.5 rounded-md flex items-center gap-1">
                  <Lock className="w-3 h-3" /> Has Plays
                </span>
              )}
            </div>

            {event.description && (
              <p className="text-xs text-slate-300 max-w-3xl leading-relaxed">
                {event.description}
              </p>
            )}
          </div>

          {/* Lifecycle Action Buttons */}
          <div className="shrink-0">
            <LuckEventLifecycleActions event={event} onSuccess={handleRefreshAll} />
          </div>
        </div>

        {/* Tab Navigation */}
        <div className="flex items-center gap-2 border-t border-slate-800/80 mt-6 pt-4 overflow-x-auto">
          <button
            onClick={() => setActiveTab("overview")}
            className={`flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-semibold transition-all ${
              activeTab === "overview"
                ? "bg-indigo-600/20 text-indigo-300 border border-indigo-500/40 shadow-sm"
                : "text-slate-400 hover:text-slate-200 hover:bg-slate-800/50"
            }`}
          >
            <Layers className="w-4 h-4" />
            Overview
          </button>

          <button
            onClick={() => setActiveTab("attempts")}
            className={`flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-semibold transition-all ${
              activeTab === "attempts"
                ? "bg-indigo-600/20 text-indigo-300 border border-indigo-500/40 shadow-sm"
                : "text-slate-400 hover:text-slate-200 hover:bg-slate-800/50"
            }`}
          >
            <History className="w-4 h-4" />
            Attempts History
          </button>

          <button
            onClick={() => setActiveTab("statistics")}
            className={`flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-semibold transition-all ${
              activeTab === "statistics"
                ? "bg-indigo-600/20 text-indigo-300 border border-indigo-500/40 shadow-sm"
                : "text-slate-400 hover:text-slate-200 hover:bg-slate-800/50"
            }`}
          >
            <BarChart3 className="w-4 h-4" />
            Statistics
          </button>

          <button
            onClick={() => setActiveTab("reconciliation")}
            className={`flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-semibold transition-all ${
              activeTab === "reconciliation"
                ? "bg-indigo-600/20 text-indigo-300 border border-indigo-500/40 shadow-sm"
                : "text-slate-400 hover:text-slate-200 hover:bg-slate-800/50"
            }`}
          >
            <ShieldCheck className="w-4 h-4" />
            Reconciliation
          </button>
        </div>
      </div>

      {/* Tab 1: Overview */}
      {activeTab === "overview" && (
        <div className="space-y-6">
          <LuckEventStatsCards stats={stats} isLoading={isStatsLoading} />

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Financial & Economy Configuration */}
            <Card className="bg-slate-900/70 border-slate-800/80 shadow-md">
              <CardHeader className="pb-3">
                <CardTitle className="text-sm font-semibold text-white flex items-center gap-2">
                  <Coins className="w-4 h-4 text-amber-400" />
                  Financial & Probability Configuration
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3.5 text-xs">
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Currency</span>
                  <span className="font-semibold text-white">{event.currency}</span>
                </div>
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Ticket Cost per Attempt</span>
                  <span className="font-bold text-amber-400">{event.ticket_cost} Tickets</span>
                </div>
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Prize Amount</span>
                  <span className="font-bold text-emerald-400">
                    {Number(event.prize_amount).toLocaleString()} {event.currency}
                  </span>
                </div>
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Win Probability</span>
                  <span className="font-mono text-indigo-300">
                    {(event.win_probability_basis_points / 100).toFixed(2)}% ({event.win_probability_basis_points} bps)
                  </span>
                </div>
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Budget Cap</span>
                  <span className="font-semibold text-white">
                    {Number(event.budget_cap).toLocaleString()} {event.currency}
                  </span>
                </div>
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Distributed / Remaining Budget</span>
                  <span className="font-semibold text-slate-300">
                    {Number(event.distributed_budget).toLocaleString()} / {Number(event.remaining_budget).toLocaleString()} {event.currency}
                  </span>
                </div>
                <div className="flex justify-between py-1.5">
                  <span className="text-slate-400">Max Winners / Winners Count</span>
                  <span className="font-semibold text-slate-300">
                    {event.winners_count} / {event.max_winners !== null ? event.max_winners : "Unlimited"}
                  </span>
                </div>
              </CardContent>
            </Card>

            {/* Time Schedule & Concurrency Metadata */}
            <Card className="bg-slate-900/70 border-slate-800/80 shadow-md">
              <CardHeader className="pb-3">
                <CardTitle className="text-sm font-semibold text-white flex items-center gap-2">
                  <Calendar className="w-4 h-4 text-indigo-400" />
                  Time Window & Governance Metadata
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3.5 text-xs">
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Starts At</span>
                  <span className="font-medium text-slate-200">
                    {event.starts_at ? formatDate(event.starts_at) : "Immediate (No start boundary)"}
                  </span>
                </div>
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Ends At</span>
                  <span className="font-medium text-slate-200">
                    {event.ends_at ? formatDate(event.ends_at) : "Indefinite (No end boundary)"}
                  </span>
                </div>
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Has Plays Recorded</span>
                  <span className="font-semibold text-white">
                    {event.has_attempts ? "Yes (Financial fields locked)" : "No"}
                  </span>
                </div>
                <div className="flex justify-between py-1.5 border-b border-slate-800/60">
                  <span className="text-slate-400">Created At</span>
                  <span className="font-medium text-slate-400">{formatDate(event.created_at)}</span>
                </div>
                <div className="flex justify-between py-1.5">
                  <span className="text-slate-400">Optimistic Concurrency Token</span>
                  <span className="font-mono text-[11px] text-indigo-400 truncate max-w-[200px]" title={event.updated_at}>
                    {event.updated_at}
                  </span>
                </div>
              </CardContent>
            </Card>
          </div>
        </div>
      )}

      {/* Tab 2: Attempts */}
      {activeTab === "attempts" && <LuckEventAttemptsTable eventId={event.id} />}

      {/* Tab 3: Statistics */}
      {activeTab === "statistics" && (
        <div className="space-y-6">
          <LuckEventStatsCards stats={stats} isLoading={isStatsLoading} />
        </div>
      )}

      {/* Tab 4: Reconciliation */}
      {activeTab === "reconciliation" && <LuckEventReconciliation eventId={event.id} />}

      {/* Edit Dialog */}
      <LuckEventForm
        isOpen={isEditOpen}
        onClose={() => setIsEditOpen(false)}
        initialData={event}
        onSuccess={() => {
          handleRefreshAll();
        }}
      />
    </div>
  );
}
