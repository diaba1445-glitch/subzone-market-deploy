"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getCampaigns,
  activateCampaign,
  cancelCampaign,
  CampaignItem,
} from "@/lib/api/campaigns";
import { formatDate } from "@/lib/utils";
import { CampaignBuilderModal } from "@/components/campaigns/CampaignBuilderModal";
import { RaffleDrawModal } from "@/components/campaigns/RaffleDrawModal";
import { CampaignWinnersModal } from "@/components/campaigns/CampaignWinnersModal";
import { CampaignParticipantsModal } from "@/components/campaigns/CampaignParticipantsModal";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  Trophy,
  Plus,
  RefreshCw,
  Gift,
  Ticket,
  Users,
  Calendar,
  Sparkles,
  Play,
  CheckCircle2,
  Clock,
  XCircle,
  Package,
  ShieldCheck,
  ChevronRight,
  Edit,
  Eye,
} from "lucide-react";

export function getCampaignStatusBadge(status: string) {
  switch (status?.toUpperCase()) {
    case "ACTIVE":
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-500/10 text-emerald-300 border border-emerald-500/30">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
          Active
        </span>
      );
    case "DRAWN":
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-purple-500/10 text-purple-300 border border-purple-500/30">
          <Trophy className="w-3.5 h-3.5" />
          Drawn (Winners Selected)
        </span>
      );
    case "DRAWING":
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-indigo-500/10 text-indigo-300 border border-indigo-500/30 animate-pulse">
          <Sparkles className="w-3.5 h-3.5" />
          Drawing in Progress...
        </span>
      );
    case "ENDED":
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-500/10 text-amber-300 border border-amber-500/30">
          <Clock className="w-3.5 h-3.5" />
          Ended (Ready for Draw)
        </span>
      );
    case "SCHEDULED":
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-blue-500/10 text-blue-300 border border-blue-500/30">
          <Calendar className="w-3.5 h-3.5" />
          Scheduled
        </span>
      );
    case "CANCELLED":
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-red-500/10 text-red-300 border border-red-500/30">
          <XCircle className="w-3.5 h-3.5" />
          Cancelled
        </span>
      );
    case "DRAFT":
    default:
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-slate-500/10 text-slate-300 border border-slate-500/30">
          Draft
        </span>
      );
  }
}

export default function CampaignsPage() {
  const queryClient = useQueryClient();

  const [statusFilter, setStatusFilter] = useState<string>("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // Modals state
  const [isBuilderOpen, setIsBuilderOpen] = useState(false);
  const [editingCampaign, setEditingCampaign] = useState<CampaignItem | null>(null);

  const [drawArenaCampaign, setDrawArenaCampaign] = useState<CampaignItem | null>(null);
  const [winnersModalCampaign, setWinnersModalCampaign] = useState<CampaignItem | null>(null);
  const [participantsModalCampaign, setParticipantsModalCampaign] = useState<CampaignItem | null>(null);

  const [feedbackNotice, setFeedbackNotice] = useState<string | null>(null);

  const {
    data: campaignsData,
    isLoading,
    isFetching,
    refetch,
  } = useQuery({
    queryKey: ["campaigns", page, pageSize, statusFilter],
    queryFn: () =>
      getCampaigns({
        page,
        page_size: pageSize,
        status: statusFilter || undefined,
      }),
  });

  const campaigns = campaignsData?.items ?? [];
  const totalCampaigns = campaignsData?.total ?? 0;

  // Activation mutation
  const activateMutation = useMutation({
    mutationFn: (id: number) => activateCampaign(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      setFeedbackNotice("Campaign activated successfully!");
    },
  });

  // Cancel mutation
  const cancelMutation = useMutation({
    mutationFn: (id: number) => cancelCampaign(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      setFeedbackNotice("Campaign has been cancelled.");
    },
  });

  // Calculate top summary KPIs
  const activeCount = campaigns.filter((c) => c.status === "ACTIVE").length;
  const totalTicketsInCirculation = campaigns.reduce(
    (acc, c) => acc + (c.stats?.total_tickets || 0),
    0
  );
  const totalWinnersAwarded = campaigns.reduce(
    (acc, c) => acc + (c.stats?.winners_count || 0),
    0
  );
  const pendingClaimsTotal = campaigns.reduce(
    (acc, c) => acc + (c.stats?.pending_claims_count || 0),
    0
  );

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-bold text-white tracking-tight flex items-center gap-2">
              <Trophy className="w-6 h-6 text-indigo-400" />
              <span>Promotional Campaigns & Weighted Raffle Engine</span>
            </h1>
            <Badge variant="neutral" className="text-xs">
              {totalCampaigns} Campaigns
            </Badge>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Automated ticket accumulation, auditable CSPRNG draws, store product snapshot prizes, and manual support claims.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            className="h-9 px-3 text-slate-300 hover:text-white"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isFetching ? "animate-spin" : ""}`} />
            Refresh
          </Button>

          <Button
            variant="primary"
            size="sm"
            onClick={() => {
              setEditingCampaign(null);
              setIsBuilderOpen(true);
            }}
            className="h-9 px-4 bg-gradient-to-r from-indigo-600 via-purple-600 to-indigo-500 hover:from-indigo-500 hover:to-purple-500 text-white font-medium shadow-md shadow-indigo-600/20"
          >
            <Plus className="w-4 h-4 mr-1.5" />
            New Campaign
          </Button>
        </div>
      </div>

      {feedbackNotice && (
        <Alert variant="success">
          {feedbackNotice}
        </Alert>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <Card className="p-4 bg-slate-900/60 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400">Active Campaigns</span>
            <div className="w-8 h-8 rounded-lg bg-emerald-500/10 text-emerald-400 flex items-center justify-center">
              <Sparkles className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-bold text-white mt-2">{activeCount}</div>
          <div className="text-[11px] text-emerald-400/80 mt-0.5">Live & Earning Tickets</div>
        </Card>

        <Card className="p-4 bg-slate-900/60 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400">Tickets in Circulation</span>
            <div className="w-8 h-8 rounded-lg bg-indigo-500/10 text-indigo-400 flex items-center justify-center">
              <Ticket className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-bold text-white mt-2">{totalTicketsInCirculation}</div>
          <div className="text-[11px] text-indigo-400/80 mt-0.5">Cumulative Tickets Awarded</div>
        </Card>

        <Card className="p-4 bg-slate-900/60 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400">Total Winners</span>
            <div className="w-8 h-8 rounded-lg bg-purple-500/10 text-purple-400 flex items-center justify-center">
              <Trophy className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-bold text-white mt-2">{totalWinnersAwarded}</div>
          <div className="text-[11px] text-purple-400/80 mt-0.5">Selected via CSPRNG Draw</div>
        </Card>

        <Card className="p-4 bg-slate-900/60 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400">Pending Support Claims</span>
            <div className="w-8 h-8 rounded-lg bg-amber-500/10 text-amber-400 flex items-center justify-center">
              <Clock className="w-4 h-4" />
            </div>
          </div>
          <div className="text-2xl font-bold text-white mt-2">{pendingClaimsTotal}</div>
          <div className="text-[11px] text-amber-400/80 mt-0.5">Awaiting Winner Contact</div>
        </Card>
      </div>

      {/* Filter Tabs */}
      <div className="flex items-center gap-2 overflow-x-auto pb-1 text-xs">
        {["", "ACTIVE", "SCHEDULED", "ENDED", "DRAWN", "DRAFT", "CANCELLED"].map((st) => (
          <button
            key={st}
            type="button"
            onClick={() => {
              setStatusFilter(st);
              setPage(1);
            }}
            className={`px-3 py-1.5 rounded-lg font-medium transition-colors whitespace-nowrap ${
              statusFilter === st
                ? "bg-indigo-600 text-white"
                : "bg-slate-900/80 text-slate-400 hover:text-white border border-slate-800"
            }`}
          >
            {st === "" ? "All Campaigns" : st}
          </button>
        ))}
      </div>

      {/* Campaigns List */}
      {isLoading ? (
        <div className="p-12 text-center text-xs text-slate-400 bg-slate-900/40 rounded-xl border border-slate-800">
          Loading campaigns...
        </div>
      ) : campaigns.length === 0 ? (
        <EmptyState
          icon={<Trophy className="w-10 h-10 text-slate-500" />}
          title="No Campaigns Found"
          description="Create your first promotional campaign to award raffle tickets on orders and referrals."
          action={
            <Button
              variant="primary"
              size="sm"
              onClick={() => setIsBuilderOpen(true)}
            >
              Create Campaign
            </Button>
          }
        />
      ) : (
        <div className="space-y-4">
          {campaigns.map((camp) => (
            <Card
              key={camp.id}
              className="p-5 bg-slate-900/60 border-slate-800/80 hover:border-slate-700/80 transition-all space-y-4"
            >
              <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
                <div className="space-y-1.5 flex-1">
                  <div className="flex items-center gap-2.5 flex-wrap">
                    <h3 className="text-base font-bold text-white tracking-wide">
                      {camp.title}
                    </h3>
                    {getCampaignStatusBadge(camp.status)}
                    {camp.allow_multiple_wins_per_user && (
                      <span className="text-[10px] bg-slate-800 text-slate-300 px-2 py-0.5 rounded">
                        Multiple Wins Allowed
                      </span>
                    )}
                    {camp.auto_draw_on_end && (
                      <span className="text-[10px] bg-indigo-950 text-indigo-300 border border-indigo-500/30 px-2 py-0.5 rounded">
                        Auto Draw Enabled
                      </span>
                    )}
                  </div>

                  {camp.description && (
                    <p className="text-xs text-slate-400 line-clamp-2">
                      {camp.description}
                    </p>
                  )}

                  <div className="flex items-center gap-4 text-[11px] text-slate-400 pt-1">
                    <span className="flex items-center gap-1">
                      <Calendar className="w-3.5 h-3.5 text-slate-500" />
                      <span>{formatDate(camp.starts_at)} → {formatDate(camp.ends_at)}</span>
                    </span>
                    <span>Prizes: <b>{camp.prizes_count ?? 0}</b></span>
                    <span>Rules: <b>{camp.rules_count ?? 0}</b></span>
                  </div>
                </div>

                {/* Right side live KPI stats */}
                <div className="flex items-center gap-3 bg-slate-950/70 border border-slate-800 px-4 py-2.5 rounded-xl text-xs">
                  <div className="text-center pr-3 border-r border-slate-800">
                    <div className="text-slate-400 text-[10px] uppercase font-medium">Tickets</div>
                    <div className="text-sm font-bold text-indigo-400 flex items-center gap-1 justify-center">
                      <Ticket className="w-3.5 h-3.5" />
                      <span>{camp.stats?.total_tickets ?? 0}</span>
                    </div>
                  </div>

                  <div className="text-center pr-3 border-r border-slate-800">
                    <div className="text-slate-400 text-[10px] uppercase font-medium">Users</div>
                    <div className="text-sm font-bold text-white flex items-center gap-1 justify-center">
                      <Users className="w-3.5 h-3.5" />
                      <span>{camp.stats?.participants_count ?? 0}</span>
                    </div>
                  </div>

                  <div className="text-center">
                    <div className="text-slate-400 text-[10px] uppercase font-medium">Winners</div>
                    <div className="text-sm font-bold text-purple-400 flex items-center gap-1 justify-center">
                      <Trophy className="w-3.5 h-3.5" />
                      <span>{camp.stats?.winners_count ?? 0}</span>
                    </div>
                  </div>
                </div>
              </div>

              {/* Action Buttons Bar */}
              <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 pt-3 border-t border-slate-800/80">
                <div className="flex items-center gap-2 flex-wrap">
                  {/* Participants & Ledger */}
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setParticipantsModalCampaign(camp)}
                    className="text-xs text-slate-300 hover:text-white"
                  >
                    <Users className="w-3.5 h-3.5 mr-1.5" />
                    Participants ({camp.stats?.participants_count ?? 0})
                  </Button>

                  {/* Draw Arena Button */}
                  {(camp.status === "ACTIVE" || camp.status === "ENDED") && (
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => setDrawArenaCampaign(camp)}
                      className="text-xs bg-gradient-to-r from-purple-600 to-indigo-600 text-white font-medium hover:from-purple-500 hover:to-indigo-500 shadow-sm"
                    >
                      <Sparkles className="w-3.5 h-3.5 mr-1.5" />
                      Launch Draw Arena
                    </Button>
                  )}

                  {/* Winners & Support Claims Button */}
                  {camp.status === "DRAWN" && (
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => setWinnersModalCampaign(camp)}
                      className="text-xs bg-emerald-600 hover:bg-emerald-500 text-white font-medium"
                    >
                      <Trophy className="w-3.5 h-3.5 mr-1.5" />
                      Winners & Claims ({camp.stats?.winners_count ?? 0})
                    </Button>
                  )}
                </div>

                <div className="flex items-center gap-2 self-end sm:self-auto">
                  {/* Activate */}
                  {(camp.status === "DRAFT" || camp.status === "SCHEDULED") && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => activateMutation.mutate(camp.id)}
                      disabled={activateMutation.isPending}
                      className="text-xs bg-emerald-950/40 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-900/40"
                    >
                      <Play className="w-3 h-3 mr-1" />
                      Activate
                    </Button>
                  )}

                  {/* Cancel */}
                  {(camp.status === "ACTIVE" || camp.status === "SCHEDULED") && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => {
                        if (confirm(`Are you sure you want to cancel "${camp.title}"?`)) {
                          cancelMutation.mutate(camp.id);
                        }
                      }}
                      disabled={cancelMutation.isPending}
                      className="text-xs text-red-400 hover:text-red-300"
                    >
                      Cancel
                    </Button>
                  )}

                  {/* Edit */}
                  {(camp.status === "DRAFT" || camp.status === "SCHEDULED") && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setEditingCampaign(camp);
                        setIsBuilderOpen(true);
                      }}
                      className="text-xs text-slate-400 hover:text-white"
                    >
                      <Edit className="w-3 h-3 mr-1" />
                      Edit
                    </Button>
                  )}
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* Modals */}
      {isBuilderOpen && (
        <CampaignBuilderModal
          isOpen={isBuilderOpen}
          onClose={() => setIsBuilderOpen(false)}
          onSuccess={() => {
            refetch();
            setFeedbackNotice("Campaign saved successfully!");
          }}
          initialCampaign={editingCampaign}
        />
      )}

      {drawArenaCampaign && (
        <RaffleDrawModal
          isOpen={!!drawArenaCampaign}
          onClose={() => setDrawArenaCampaign(null)}
          campaign={drawArenaCampaign}
          onSuccess={() => {
            refetch();
            setFeedbackNotice("Draw completed! Winners selected and notifications queued.");
          }}
        />
      )}

      {winnersModalCampaign && (
        <CampaignWinnersModal
          isOpen={!!winnersModalCampaign}
          onClose={() => setWinnersModalCampaign(null)}
          campaign={winnersModalCampaign}
        />
      )}

      {participantsModalCampaign && (
        <CampaignParticipantsModal
          isOpen={!!participantsModalCampaign}
          onClose={() => setParticipantsModalCampaign(null)}
          campaign={participantsModalCampaign}
        />
      )}
    </div>
  );
}
