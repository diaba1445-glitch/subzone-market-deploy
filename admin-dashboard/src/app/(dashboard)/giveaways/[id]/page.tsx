"use client";

import React, { useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getGiveaway, getGiveawayWinners, getGiveawayTickets } from "@/lib/api/giveaways";
import {
  AdminGiveawayDetail,
  AdminGiveawayWinnerItem,
  AdminGiveawayTicketItem,
  AdminGiveawayTicketsResponse,
} from "@/types/models";
import { formatDate } from "@/lib/utils";
import { getGiveawayStatusBadgeVariant } from "../page";
import { GiveawayActionDialog, GiveawayActionType } from "@/components/giveaways/GiveawayActionDialog";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  Gift,
  ArrowLeft,
  RefreshCw,
  Trophy,
  Ticket,
  Users,
  Percent,
  Calendar,
  Package,
  Play,
  Pause,
  XCircle,
  CheckCircle2,
  ChevronRight,
  ExternalLink,
  AlertTriangle,
  MessageSquareText,
  Sparkles,
  LayoutGrid,
  List,
  Lock,
  Check,
  Clock,
  Zap,
  Sliders,
} from "lucide-react";
import { EditCooldownsDialog } from "@/components/giveaways/EditCooldownsDialog";

export default function GiveawayDetailPage() {
  const params = useParams();
  const giveawayId = Number(params?.id);
  const queryClient = useQueryClient();

  // Action dialog state
  const [activeAction, setActiveAction] = useState<GiveawayActionType | null>(null);
  const [isEditCooldownsOpen, setIsEditCooldownsOpen] = useState<boolean>(false);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);

  // Ticket Pool Filters & View Modes
  const [ticketFilter, setTicketFilter] = useState<"ALL" | "WINNERS" | "CLAIMED" | "AVAILABLE">("ALL");
  const [viewMode, setViewMode] = useState<"GRID" | "TABLE">("GRID");
  const [selectedTicket, setSelectedTicket] = useState<AdminGiveawayTicketItem | null>(null);

  // 1. Fetch Giveaway Detail with statistics & allowed transitions
  const {
    data: giveaway,
    isLoading: isGwLoading,
    isFetching: isGwFetching,
    isError: isGwError,
    error: gwError,
    refetch: refetchGw,
  } = useQuery<AdminGiveawayDetail>({
    queryKey: ["giveaway", giveawayId],
    queryFn: () => getGiveaway(giveawayId),
    enabled: !isNaN(giveawayId) && giveawayId > 0,
  });

  // 2. Fetch Giveaway Winners
  const {
    data: winnersData,
    isLoading: isWinnersLoading,
    refetch: refetchWinners,
  } = useQuery<{ giveaway_id: number; winners: AdminGiveawayWinnerItem[]; total: number }>({
    queryKey: ["giveaway", giveawayId, "winners"],
    queryFn: () => getGiveawayWinners(giveawayId),
    enabled: !isNaN(giveawayId) && giveawayId > 0,
  });

  // 3. Fetch Full Ticket Pool Inventory
  const {
    data: ticketsData,
    isLoading: isTicketsLoading,
    refetch: refetchTickets,
  } = useQuery<AdminGiveawayTicketsResponse>({
    queryKey: ["giveaway", giveawayId, "tickets"],
    queryFn: () => getGiveawayTickets(giveawayId),
    enabled: !isNaN(giveawayId) && giveawayId > 0,
  });

  const winners = winnersData?.winners ?? [];
  const tickets = ticketsData?.tickets ?? [];
  const winningNumbers = giveaway?.winning_ticket_numbers ?? ticketsData?.winning_ticket_numbers ?? [];

  const handleActionSuccess = () => {
    queryClient.invalidateQueries({ queryKey: ["giveaway", giveawayId] });
    queryClient.invalidateQueries({ queryKey: ["giveaway", giveawayId, "winners"] });
    queryClient.invalidateQueries({ queryKey: ["giveaway", giveawayId, "tickets"] });
    queryClient.invalidateQueries({ queryKey: ["giveaways"] });
    setSuccessNotice("Giveaway lifecycle state updated successfully.");
    setTimeout(() => setSuccessNotice(null), 5000);
  };

  if (isGwLoading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-8 w-44 rounded-xl" />
        <Card className="p-6 space-y-4 bg-slate-900 border-slate-800">
          <Skeleton className="h-10 w-64 rounded-xl" />
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-24 rounded-xl" />
          </div>
        </Card>
      </div>
    );
  }

  if (isGwError || !giveaway) {
    return (
      <div className="space-y-6">
        <Link
          href="/giveaways"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Giveaways</span>
        </Link>
        <Card className="border-rose-900/40 bg-rose-950/20 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <AlertTriangle className="w-6 h-6 text-rose-400 shrink-0" />
              <div>
                <h3 className="text-sm font-semibold text-rose-200">Giveaway Campaign Not Found</h3>
                <p className="text-xs text-rose-300/80">
                  {(gwError as Error)?.message || "The requested giveaway record does not exist or has been removed."}
                </p>
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => refetchGw()}>
              <RefreshCw className="w-3.5 h-3.5 mr-1" /> Retry
            </Button>
          </div>
        </Card>
      </div>
    );
  }

  const statusVariant = getGiveawayStatusBadgeVariant(giveaway.status);
  const stats = giveaway.statistics;

  return (
    <div className="space-y-6">
      {/* Top Breadcrumb & Actions */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <Link
          href="/giveaways"
          className="inline-flex items-center text-xs font-medium text-slate-400 hover:text-white transition-colors gap-1.5"
        >
          <ArrowLeft className="w-4 h-4" />
          <span>Back to Giveaway Campaigns</span>
        </Link>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              refetchGw();
              refetchWinners();
              refetchTickets();
            }}
            disabled={isGwFetching}
            className="h-8 px-2.5 text-slate-300 hover:text-white text-xs"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isGwFetching ? "animate-spin text-emerald-400" : ""}`} />
            <span>Refresh</span>
          </Button>
        </div>
      </div>

      {/* Success Notification */}
      {successNotice && (
        <Alert variant="success" title="Campaign Updated">
          {successNotice}
        </Alert>
      )}

      {/* Campaign Header Card */}
      <Card className="p-6 bg-slate-900/90 border-slate-800">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="flex items-start gap-4">
            <div className="p-3.5 rounded-2xl bg-slate-800 border border-slate-700 text-amber-400 shrink-0">
              <Gift className="w-6 h-6" />
            </div>
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="text-xl font-bold text-white tracking-tight">{giveaway.name}</h1>
                <Badge variant={statusVariant} className="font-mono text-xs px-2.5 py-0.5">
                  {giveaway.status}
                </Badge>
              </div>
              <div className="flex flex-wrap items-center gap-4 text-xs text-slate-400 pt-1">
                <span className="inline-flex items-center gap-1">
                  <Calendar className="w-3.5 h-3.5 text-slate-500" />
                  Created: {formatDate(giveaway.created_at)}
                </span>
                <span>•</span>
                <span>Updated: {formatDate(giveaway.updated_at)}</span>
                {giveaway.ended_at && (
                  <>
                    <span>•</span>
                    <span className="text-rose-400/90">Ended: {formatDate(giveaway.ended_at)}</span>
                  </>
                )}
                <span>•</span>
                <span className={giveaway.auto_broadcast_winners !== false ? "text-emerald-400 font-medium" : "text-slate-400"}>
                  📢 Mass DM: {giveaway.auto_broadcast_winners !== false ? "Active" : "Disabled"}
                </span>
              </div>
            </div>
          </div>

          <div className="text-right self-start md:self-auto">
            <span className="text-[11px] text-slate-500 font-mono">Campaign ID #{giveaway.id}</span>
          </div>
        </div>

        {/* Cryptographic Pre-selection Notice */}
        <div className="mt-5">
          <Alert variant="info" title="Pre-Selected Winner Security Architecture">
            Winners for this campaign were pre-selected cryptographically upon campaign generation using secure random distribution.
            No manual winner draw or reroll operations are supported by domain design.
          </Alert>
        </div>
      </Card>

      {/* Lifecycle Actions Card */}
      <Card className="border-slate-800 bg-slate-900/80">
        <CardHeader className="border-b border-slate-800/80">
          <div className="flex items-center justify-between">
            <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
              <Play className="w-4 h-4 text-emerald-400" />
              <span>Lifecycle Actions</span>
            </CardTitle>
            <span className="text-xs text-slate-400 font-mono">
              Status: <strong className="text-white">{giveaway.status}</strong>
            </span>
          </div>
          <CardDescription className="text-xs text-slate-400">
            Execute authorized state transitions. Operations are validated strictly by the backend state machine.
          </CardDescription>
        </CardHeader>
        <CardContent className="p-5">
          {giveaway.status === "ENDED" || giveaway.status === "CANCELLED" ? (
            <div className="p-3.5 rounded-xl bg-slate-950/60 border border-slate-800 text-xs text-slate-400">
              <span className="font-medium text-slate-300">Terminal Campaign State:</span> This giveaway is in status{" "}
              <strong className="text-white font-mono">{giveaway.status}</strong>. No further state transitions are permitted.
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-3">
              {giveaway.status === "DRAFT" && (
                <>
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => setActiveAction("activate")}
                    className="text-xs"
                  >
                    <Play className="w-3.5 h-3.5 mr-1.5" />
                    <span>Activate Now</span>
                  </Button>

                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setActiveAction("schedule")}
                    className="text-xs"
                  >
                    <Calendar className="w-3.5 h-3.5 mr-1.5" />
                    <span>Schedule Start</span>
                  </Button>

                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => setActiveAction("cancel")}
                    className="text-xs"
                  >
                    <XCircle className="w-3.5 h-3.5 mr-1.5" />
                    <span>Cancel Campaign</span>
                  </Button>
                </>
              )}

              {giveaway.status === "SCHEDULED" && (
                <>
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => setActiveAction("activate")}
                    className="text-xs"
                  >
                    <Play className="w-3.5 h-3.5 mr-1.5" />
                    <span>Activate Now</span>
                  </Button>

                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => setActiveAction("cancel")}
                    className="text-xs"
                  >
                    <XCircle className="w-3.5 h-3.5 mr-1.5" />
                    <span>Cancel Campaign</span>
                  </Button>
                </>
              )}

              {giveaway.status === "ACTIVE" && (
                <>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setActiveAction("pause")}
                    className="text-xs text-amber-400 hover:text-amber-300 hover:bg-amber-950/20 border-amber-900/40"
                  >
                    <Pause className="w-3.5 h-3.5 mr-1.5" />
                    <span>Pause Campaign</span>
                  </Button>

                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setActiveAction("end")}
                    className="text-xs text-rose-400 hover:text-rose-300 hover:bg-rose-950/20 border-rose-900/40"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5 mr-1.5" />
                    <span>End Campaign</span>
                  </Button>

                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => setActiveAction("cancel")}
                    className="text-xs"
                  >
                    <XCircle className="w-3.5 h-3.5 mr-1.5" />
                    <span>Cancel Campaign</span>
                  </Button>
                </>
              )}

              {giveaway.status === "PAUSED" && (
                <>
                  <Button
                    variant="primary"
                    size="sm"
                    onClick={() => setActiveAction("resume")}
                    className="text-xs"
                  >
                    <Play className="w-3.5 h-3.5 mr-1.5" />
                    <span>Resume Campaign</span>
                  </Button>

                  <Button
                    variant="danger"
                    size="sm"
                    onClick={() => setActiveAction("cancel")}
                    className="text-xs"
                  >
                    <XCircle className="w-3.5 h-3.5 mr-1.5" />
                    <span>Cancel Campaign</span>
                  </Button>
                </>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Cooldown Settings & Pacing Card */}
      <Card className="border-slate-800 bg-slate-900/80">
        <CardHeader className="border-b border-slate-800/80">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <Clock className="w-4 h-4 text-amber-400" />
                <span>Cooldown Settings & Player Pacing</span>
              </CardTitle>
              <CardDescription className="text-xs text-slate-400 mt-0.5">
                Independent cooldown controls for free scheduled turns vs. bonus referral ticket picks.
              </CardDescription>
            </div>
            {giveaway.status !== "ENDED" && giveaway.status !== "CANCELLED" && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => setIsEditCooldownsOpen(true)}
                className="text-xs shrink-0 border-amber-500/30 text-amber-300 hover:bg-amber-500/10"
              >
                <Sliders className="w-3.5 h-3.5 mr-1.5" />
                <span>Edit Cooldowns</span>
              </Button>
            )}
          </div>
        </CardHeader>
        <CardContent className="p-5">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {/* Free Turn Cooldown Display */}
            <div className="p-4 rounded-2xl bg-slate-950/60 border border-slate-800/80 flex items-start justify-between gap-4">
              <div className="space-y-1 min-w-0">
                <div className="flex items-center gap-2 text-xs font-bold text-slate-200">
                  <Clock className="w-3.5 h-3.5 text-amber-400" />
                  <span>Free Turn Cooldown</span>
                </div>
                <p className="text-xs text-slate-400 leading-relaxed">
                  Waiting period required after using a free daily turn before the next scheduled turn unlocks.
                </p>
                <div className="pt-2 flex items-baseline gap-2">
                  <span className="text-xl font-mono font-black text-amber-300">
                    {Math.round((giveaway.cooldown_seconds || 3600) / 60)} min
                  </span>
                  <span className="text-[11px] font-mono text-slate-500">
                    ({(giveaway.cooldown_seconds || 3600).toLocaleString()} seconds)
                  </span>
                </div>
              </div>
            </div>

            {/* Bonus Ticket Cooldown Display */}
            <div className="p-4 rounded-2xl bg-slate-950/60 border border-slate-800/80 flex items-start justify-between gap-4">
              <div className="space-y-1 min-w-0">
                <div className="flex items-center gap-2 text-xs font-bold text-slate-200">
                  <Zap className="w-3.5 h-3.5 text-indigo-400" />
                  <span>Bonus Ticket Cooldown</span>
                </div>
                <p className="text-xs text-slate-400 leading-relaxed">
                  Pacing delay between consecutive bonus ticket uses to prevent rapid-fire board sweeping.
                </p>
                <div className="pt-2 flex items-baseline gap-2">
                  <span className="text-xl font-mono font-black text-indigo-300">
                    {giveaway.bonus_cooldown_seconds === 0
                      ? "Instant (0 min)"
                      : `${Math.round((giveaway.bonus_cooldown_seconds || 300) / 60)} min`}
                  </span>
                  <span className="text-[11px] font-mono text-slate-500">
                    ({(giveaway.bonus_cooldown_seconds ?? 300).toLocaleString()} seconds)
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div className="mt-4 p-3 rounded-xl bg-slate-950/40 border border-slate-800/50 flex items-center gap-2 text-xs text-slate-400">
            <span className="inline-block w-2 h-2 rounded-full bg-emerald-400 shrink-0" />
            <span>
              <strong>Guaranteed Independence:</strong> Players using bonus tickets will <em>never</em> delay or reset their scheduled free turn countdown.
            </span>
          </div>
        </CardContent>
      </Card>

      {/* Campaign Statistics Grid */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
        <Card className="p-4 bg-slate-900/80 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Total Tickets</span>
            <Ticket className="w-4 h-4 text-emerald-400" />
          </div>
          <div className="mt-2">
            <span className="text-xl font-bold text-white tracking-tight font-mono">
              {stats.total_tickets.toLocaleString()}
            </span>
            <p className="text-[11px] text-slate-500 mt-0.5">Total tickets in pool</p>
          </div>
        </Card>

        <Card className="p-4 bg-slate-900/80 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Winning Tickets</span>
            <Trophy className="w-4 h-4 text-amber-400" />
          </div>
          <div className="mt-2">
            <span className="text-xl font-bold text-amber-300 tracking-tight font-mono">
              {stats.claimed_winners} / {stats.winner_count}
            </span>
            <p className="text-[11px] text-slate-500 mt-0.5">Claimed / Total Prizes</p>
          </div>
        </Card>

        <Card className="p-4 bg-slate-900/80 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Unique Participants</span>
            <Users className="w-4 h-4 text-cyan-400" />
          </div>
          <div className="mt-2">
            <span className="text-xl font-bold text-white tracking-tight font-mono">
              {stats.unique_participants.toLocaleString()}
            </span>
            <p className="text-[11px] text-slate-500 mt-0.5">{stats.total_attempts} total attempts</p>
          </div>
        </Card>

        <Card className="p-4 bg-slate-900/80 border-slate-800">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Win Probability</span>
            <Percent className="w-4 h-4 text-indigo-400" />
          </div>
          <div className="mt-2">
            <span className="text-xl font-bold text-white tracking-tight font-mono">
              {stats.win_probability_percent.toFixed(2)}%
            </span>
            <p className="text-[11px] text-slate-500 mt-0.5">{stats.remaining_prizes} prizes remaining</p>
          </div>
        </Card>
      </div>

      {/* Pre-Selected Winning Numbers Spotlight Card */}
      <Card className="border-amber-500/30 bg-gradient-to-br from-amber-950/20 via-slate-900 to-slate-900/90 shadow-xl shadow-amber-950/20 overflow-hidden">
        <CardHeader className="border-b border-amber-500/20 bg-amber-500/5">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div>
              <CardTitle className="text-sm font-bold text-amber-300 flex items-center gap-2">
                <Trophy className="w-4 h-4 text-amber-400" />
                <span>Pre-Selected Winning Ticket Numbers</span>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30">
                  {winningNumbers.length} Winner(s) in Pool
                </span>
              </CardTitle>
              <CardDescription className="text-xs text-slate-400 mt-0.5">
                These ticket numbers were cryptographically designated upon giveaway generation. Any participant who taps these numbers wins the prize instantly.
              </CardDescription>
            </div>
            <div className="flex items-center gap-2 self-start sm:self-auto">
              <Badge variant={stats.claimed_winners === stats.winner_count ? "success" : "neutral"} className="text-xs font-mono">
                {stats.claimed_winners} / {stats.winner_count} Claimed
              </Badge>
            </div>
          </div>
        </CardHeader>
        <CardContent className="p-5">
          {isTicketsLoading && winningNumbers.length === 0 ? (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              {Array.from({ length: giveaway.winner_count || 3 }).map((_, i) => (
                <Skeleton key={i} className="h-24 rounded-2xl" />
              ))}
            </div>
          ) : winningNumbers.length === 0 ? (
            <div className="text-center py-6 text-slate-500 text-xs">
              No winning ticket numbers designated.
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3.5">
              {winningNumbers.map((num) => {
                const ticket = tickets.find((t) => t.number === num);
                const winner = winners.find((w) => w.ticket_id === num);
                const isClaimed = ticket?.is_claimed || !!winner;
                const winnerName = winner?.username
                  ? `@${winner.username}`
                  : winner?.telegram_user_id
                  ? `TG: ${winner.telegram_user_id}`
                  : ticket?.claimed_by_username
                  ? `@${ticket.claimed_by_username}`
                  : ticket?.claimed_by_telegram_id
                  ? `TG: ${ticket.claimed_by_telegram_id}`
                  : null;

                return (
                  <div
                    key={num}
                    className={`relative overflow-hidden rounded-2xl p-4 border transition-all ${
                      isClaimed
                        ? "bg-emerald-950/20 border-emerald-500/40 shadow-sm shadow-emerald-950/20"
                        : "bg-gradient-to-br from-amber-500/10 via-slate-900 to-slate-950 border-amber-500/40 shadow-md shadow-amber-500/10"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-2.5">
                        <div
                          className={`w-11 h-11 rounded-xl flex items-center justify-center font-mono font-black text-base shadow-inner ${
                            isClaimed
                              ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                              : "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                          }`}
                        >
                          #{num.toString().padStart(2, "0")}
                        </div>
                        <div>
                          <span className="text-xs font-bold text-slate-200 flex items-center gap-1">
                            <Trophy className="w-3.5 h-3.5 text-amber-400" />
                            Winning Ticket
                          </span>
                          <p className="text-[11px] text-slate-400 truncate max-w-[160px]">
                            {giveaway.product_name || giveaway.name}
                          </p>
                        </div>
                      </div>

                      <span
                        className={`text-[10px] font-mono font-bold px-2.5 py-0.5 rounded-full border ${
                          isClaimed
                            ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
                            : "bg-amber-500/15 text-amber-300 border-amber-500/30 animate-pulse"
                        }`}
                      >
                        {isClaimed ? "CLAIMED" : "UNCLAIMED"}
                      </span>
                    </div>

                    <div className="mt-3 pt-2.5 border-t border-white/5 text-[11px]">
                      {isClaimed ? (
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Winner:</span>
                          {winner?.user_id || ticket?.claimed_by_user_id ? (
                            <Link
                              href={`/customers/${winner?.user_id || ticket?.claimed_by_user_id}`}
                              className="text-emerald-400 hover:text-emerald-300 hover:underline font-medium inline-flex items-center gap-1"
                            >
                              <span>{winnerName || `Customer #${winner?.user_id || ticket?.claimed_by_user_id}`}</span>
                              <ChevronRight className="w-3 h-3" />
                            </Link>
                          ) : (
                            <span className="text-emerald-300 font-medium">{winnerName || "Claimed"}</span>
                          )}
                        </div>
                      ) : (
                        <div className="flex items-center justify-between text-slate-400">
                          <span>Status:</span>
                          <span className="text-amber-300/90 font-medium flex items-center gap-1">
                            <Sparkles className="w-3 h-3 text-amber-400" />
                            <span>In Pool • Waiting for Player</span>
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Prize Product & Campaign Attributes */}
      <Card className="border-slate-800 bg-slate-900/80">
        <CardHeader className="border-b border-slate-800/80">
          <div className="flex items-center justify-between">
            <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
              {giveaway.product_id ? (
                <>
                  <Package className="w-4 h-4 text-emerald-400" />
                  <span>Prize Product & Configuration</span>
                </>
              ) : (
                <>
                  <MessageSquareText className="w-4 h-4 text-amber-400" />
                  <span>Prize: Custom Winner Message</span>
                </>
              )}
            </CardTitle>
            {giveaway.product_id && (
              <Link
                href={`/products/${giveaway.product_id}`}
                className="text-xs text-emerald-400 hover:text-emerald-300 hover:underline inline-flex items-center gap-1"
              >
                <span>View Catalog Product</span>
                <ExternalLink className="w-3 h-3" />
              </Link>
            )}
          </div>
        </CardHeader>
        <CardContent className="p-5 text-xs">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                {giveaway.product_id ? "Prize Product" : "Prize Type"}
              </span>
              <span className="text-white font-semibold">
                {giveaway.product_id ? (giveaway.product_name || `Product #${giveaway.product_id}`) : "Custom Winner Message"}
              </span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">
                {giveaway.product_id ? "Product ID" : "Fulfillment Mode"}
              </span>
              <span className="font-mono text-slate-300">
                {giveaway.product_id ? `#${giveaway.product_id}` : "Direct in Telegram"}
              </span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Scheduled Start</span>
              <span className="text-slate-300">{giveaway.starts_at ? formatDate(giveaway.starts_at) : "Immediate"}</span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Scheduled End</span>
              <span className="text-slate-300">{giveaway.ends_at ? formatDate(giveaway.ends_at) : "Open-ended"}</span>
            </div>

            <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Mass DM Broadcast</span>
              <span className={`font-semibold flex items-center gap-1 ${giveaway.auto_broadcast_winners !== false ? "text-emerald-400" : "text-slate-400"}`}>
                <span>📢</span>
                <span>{giveaway.auto_broadcast_winners !== false ? "Enabled" : "Disabled"}</span>
              </span>
            </div>
          </div>

          {giveaway.winner_message && !giveaway.product_id && (
            <div className="mt-3 p-3 bg-amber-950/20 rounded-xl border border-amber-500/20">
              <span className="text-[10px] text-amber-400 uppercase font-medium block mb-1">
                Winner Message & Claim Instructions (Delivered on Win)
              </span>
              <p className="text-slate-200 whitespace-pre-wrap font-mono text-xs">{giveaway.winner_message}</p>
            </div>
          )}

          {giveaway.description && (
            <div className="mt-3 p-3 bg-slate-950/60 rounded-xl border border-slate-800">
              <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Description & Rules</span>
              <p className="text-slate-300 whitespace-pre-wrap">{giveaway.description}</p>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Ticket Pool Inventory Explorer (Matrix & List) */}
      <Card className="border-slate-800 bg-slate-900/80 overflow-hidden">
        <CardHeader className="border-b border-slate-800 bg-slate-950/30">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
            <div>
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <Ticket className="w-4 h-4 text-emerald-400" />
                <span>Ticket Pool Inventory & Matrix</span>
                <Badge variant="neutral" className="text-xs font-mono">
                  {tickets.length || giveaway.ticket_count} Total
                </Badge>
              </CardTitle>
              <CardDescription className="text-xs text-slate-400">
                Full inventory of all ticket numbers in this campaign pool with winner status and participant claims.
              </CardDescription>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {/* Filter Pills */}
              <div className="flex items-center bg-slate-950/80 p-1 rounded-xl border border-slate-800 text-xs">
                <button
                  type="button"
                  onClick={() => setTicketFilter("ALL")}
                  className={`px-2.5 py-1 rounded-lg font-medium transition ${
                    ticketFilter === "ALL"
                      ? "bg-slate-800 text-white shadow-sm"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  All ({tickets.length || giveaway.ticket_count})
                </button>
                <button
                  type="button"
                  onClick={() => setTicketFilter("WINNERS")}
                  className={`px-2.5 py-1 rounded-lg font-medium transition flex items-center gap-1 ${
                    ticketFilter === "WINNERS"
                      ? "bg-amber-500/20 text-amber-300 shadow-sm border border-amber-500/30"
                      : "text-amber-400/80 hover:text-amber-300"
                  }`}
                >
                  <Trophy className="w-3 h-3" />
                  <span>Winning ({winningNumbers.length || giveaway.winner_count})</span>
                </button>
                <button
                  type="button"
                  onClick={() => setTicketFilter("CLAIMED")}
                  className={`px-2.5 py-1 rounded-lg font-medium transition ${
                    ticketFilter === "CLAIMED"
                      ? "bg-slate-800 text-white shadow-sm"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Claimed ({tickets.filter((t) => t.is_claimed).length})
                </button>
                <button
                  type="button"
                  onClick={() => setTicketFilter("AVAILABLE")}
                  className={`px-2.5 py-1 rounded-lg font-medium transition ${
                    ticketFilter === "AVAILABLE"
                      ? "bg-slate-800 text-white shadow-sm"
                      : "text-slate-400 hover:text-slate-200"
                  }`}
                >
                  Open ({tickets.filter((t) => !t.is_claimed).length})
                </button>
              </div>

              {/* View Mode Switcher */}
              <div className="flex items-center bg-slate-950/80 p-1 rounded-xl border border-slate-800 text-xs">
                <button
                  type="button"
                  onClick={() => setViewMode("GRID")}
                  className={`p-1.5 rounded-lg transition ${
                    viewMode === "GRID" ? "bg-slate-800 text-white" : "text-slate-400 hover:text-slate-200"
                  }`}
                  title="Grid Matrix View"
                  aria-label="Grid Matrix View"
                >
                  <LayoutGrid className="w-3.5 h-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => setViewMode("TABLE")}
                  className={`p-1.5 rounded-lg transition ${
                    viewMode === "TABLE" ? "bg-slate-800 text-white" : "text-slate-400 hover:text-slate-200"
                  }`}
                  title="Table List View"
                  aria-label="Table List View"
                >
                  <List className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </div>
        </CardHeader>

        <CardContent className="p-5">
          {isTicketsLoading ? (
            <div className="grid grid-cols-4 sm:grid-cols-6 md:grid-cols-10 gap-2">
              {Array.from({ length: 20 }).map((_, i) => (
                <Skeleton key={i} className="h-16 rounded-xl" />
              ))}
            </div>
          ) : viewMode === "GRID" ? (
            <div className="space-y-4">
              <div className="grid grid-cols-4 sm:grid-cols-5 md:grid-cols-10 gap-2.5">
                {tickets
                  .filter((t) => {
                    if (ticketFilter === "WINNERS") return t.is_winner;
                    if (ticketFilter === "CLAIMED") return t.is_claimed;
                    if (ticketFilter === "AVAILABLE") return !t.is_claimed;
                    return true;
                  })
                  .map((ticket) => {
                    const isWinner = ticket.is_winner;
                    const isClaimed = ticket.is_claimed;
                    const isSelected = selectedTicket?.id === ticket.id;

                    return (
                      <button
                        key={ticket.id}
                        type="button"
                        onClick={() => setSelectedTicket(isSelected ? null : ticket)}
                        className={`relative rounded-xl p-3 flex flex-col items-center justify-center transition-all cursor-pointer ${
                          isSelected
                            ? "ring-2 ring-emerald-400 ring-offset-2 ring-offset-slate-950 scale-105 z-10"
                            : "hover:scale-[1.03]"
                        } ${
                          isWinner && isClaimed
                            ? "bg-emerald-950/40 border-2 border-emerald-500/70 text-emerald-300 shadow-md shadow-emerald-950/20"
                            : isWinner
                            ? "bg-amber-500/15 border-2 border-amber-500/80 text-amber-300 shadow-md shadow-amber-950/30 hover:border-amber-400 animate-pulse"
                            : isClaimed
                            ? "bg-slate-950/70 border border-slate-800/80 text-slate-500 opacity-60"
                            : "bg-slate-950/40 hover:bg-slate-800/60 border border-slate-800/80 hover:border-slate-700 text-slate-300"
                        }`}
                      >
                        <div className="flex items-center gap-1 font-mono font-bold text-sm">
                          <span>#{ticket.number.toString().padStart(2, "0")}</span>
                          {isWinner && <Trophy className="w-3.5 h-3.5 text-amber-400 shrink-0" />}
                        </div>
                        <span className="text-[9px] font-mono mt-1 uppercase font-bold tracking-wider">
                          {isWinner && isClaimed
                            ? "WON"
                            : isWinner
                            ? "WINNER"
                            : isClaimed
                            ? "TAKEN"
                            : "OPEN"}
                        </span>
                      </button>
                    );
                  })}
              </div>

              {/* Selected Ticket Popover Card */}
              {selectedTicket && (
                <div className="p-4 rounded-2xl bg-slate-950/80 border border-slate-800 text-xs flex flex-col sm:flex-row sm:items-center justify-between gap-3 animate-fadeIn">
                  <div className="flex items-center gap-3">
                    <div
                      className={`w-10 h-10 rounded-xl flex items-center justify-center font-mono font-bold text-sm ${
                        selectedTicket.is_winner
                          ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                          : "bg-slate-800 text-slate-300 border border-slate-700"
                      }`}
                    >
                      #{selectedTicket.number.toString().padStart(2, "0")}
                    </div>
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-bold text-white text-sm">
                          Ticket #{selectedTicket.number}
                        </span>
                        {selectedTicket.is_winner && (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30">
                            🏆 Winning Ticket
                          </span>
                        )}
                        <span
                          className={`px-2 py-0.5 rounded-full text-[10px] font-mono font-bold border ${
                            selectedTicket.is_claimed
                              ? "bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
                              : "bg-slate-800 text-slate-400 border-slate-700"
                          }`}
                        >
                          {selectedTicket.is_claimed ? "CLAIMED" : "AVAILABLE"}
                        </span>
                      </div>
                      <p className="text-slate-400 text-xs mt-0.5">
                        {selectedTicket.is_claimed ? (
                          <>
                            Claimed by{" "}
                            {selectedTicket.claimed_by_user_id ? (
                              <Link
                                href={`/customers/${selectedTicket.claimed_by_user_id}`}
                                className="text-emerald-400 hover:underline font-medium"
                              >
                                {selectedTicket.claimed_by_username
                                  ? `@${selectedTicket.claimed_by_username}`
                                  : selectedTicket.claimed_by_telegram_id
                                  ? `TG: ${selectedTicket.claimed_by_telegram_id}`
                                  : `Customer #${selectedTicket.claimed_by_user_id}`}
                              </Link>
                            ) : (
                              "Anonymous Customer"
                            )}
                            {selectedTicket.claimed_at && ` on ${formatDate(selectedTicket.claimed_at)}`}
                          </>
                        ) : (
                          "This ticket is open in the active pool and has not yet been selected by any player."
                        )}
                      </p>
                    </div>
                  </div>

                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setSelectedTicket(null)}
                    className="h-7 px-2.5 text-xs text-slate-400 hover:text-white self-end sm:self-auto"
                  >
                    Close
                  </Button>
                </div>
              )}
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-800 bg-slate-950/50 text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                    <th className="px-4 py-2.5">Ticket #</th>
                    <th className="px-4 py-2.5">Type</th>
                    <th className="px-4 py-2.5">Pool Status</th>
                    <th className="px-4 py-2.5">Claimed By</th>
                    <th className="px-4 py-2.5 text-right">Claimed At (UTC)</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 text-xs font-mono">
                  {tickets
                    .filter((t) => {
                      if (ticketFilter === "WINNERS") return t.is_winner;
                      if (ticketFilter === "CLAIMED") return t.is_claimed;
                      if (ticketFilter === "AVAILABLE") return !t.is_claimed;
                      return true;
                    })
                    .map((ticket) => (
                      <tr key={ticket.id} className="hover:bg-slate-800/30 transition-colors">
                        <td className="px-4 py-2.5 font-bold text-white">
                          #{ticket.number.toString().padStart(2, "0")}
                        </td>
                        <td className="px-4 py-2.5">
                          {ticket.is_winner ? (
                            <span className="inline-flex items-center gap-1 text-amber-300 font-sans font-bold text-[11px]">
                              <Trophy className="w-3.5 h-3.5 text-amber-400" />
                              <span>Winning Ticket</span>
                            </span>
                          ) : (
                            <span className="text-slate-500 font-sans text-[11px]">Standard</span>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          <span
                            className={`text-[10px] px-2 py-0.5 rounded-full border font-sans font-bold ${
                              ticket.is_claimed
                                ? "bg-emerald-950/60 text-emerald-300 border-emerald-800/50"
                                : "bg-slate-800 text-slate-400 border-slate-700"
                            }`}
                          >
                            {ticket.is_claimed ? "CLAIMED" : "AVAILABLE"}
                          </span>
                        </td>
                        <td className="px-4 py-2.5 font-sans">
                          {ticket.claimed_by_user_id ? (
                            <Link
                              href={`/customers/${ticket.claimed_by_user_id}`}
                              className="text-slate-300 hover:text-white hover:underline text-[11px]"
                            >
                              {ticket.claimed_by_username
                                ? `@${ticket.claimed_by_username}`
                                : ticket.claimed_by_telegram_id
                                ? `TG: ${ticket.claimed_by_telegram_id}`
                                : `Customer #${ticket.claimed_by_user_id}`}
                            </Link>
                          ) : (
                            <span className="text-slate-600 italic">None</span>
                          )}
                        </td>
                        <td className="px-4 py-2.5 text-right text-slate-400 font-sans text-[11px]">
                          {ticket.claimed_at ? formatDate(ticket.claimed_at) : "—"}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Claimed Winners Table */}
      <Card className="border-slate-800 bg-slate-900/80 overflow-hidden">
        <CardHeader className="border-b border-slate-800 bg-slate-950/30">
          <div className="flex items-center justify-between">
            <div>
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <Trophy className="w-4 h-4 text-amber-400" />
                <span>Pre-Selected Winners & Claim Log</span>
              </CardTitle>
              <CardDescription className="text-xs text-slate-400">
                Log of participants who have drawn winning tickets and claimed prize fulfillment.
              </CardDescription>
            </div>
            <Badge variant="neutral" className="text-xs font-mono">
              {winners.length} Winner(s)
            </Badge>
          </div>
        </CardHeader>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/50 text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                <th className="px-5 py-3">Ticket ID</th>
                <th className="px-5 py-3">Winner Account</th>
                <th className="px-5 py-3">Fulfillment Status</th>
                <th className="px-5 py-3">Linked Order</th>
                <th className="px-5 py-3 text-right">Claimed At (UTC)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-xs">
              {isWinnersLoading ? (
                Array.from({ length: 3 }).map((_, i) => (
                  <tr key={i} className="animate-pulse">
                    <td className="px-5 py-3.5"><Skeleton className="h-4 w-16 rounded" /></td>
                    <td className="px-5 py-3.5"><Skeleton className="h-4 w-28 rounded" /></td>
                    <td className="px-5 py-3.5"><Skeleton className="h-5 w-20 rounded-full" /></td>
                    <td className="px-5 py-3.5"><Skeleton className="h-4 w-24 rounded" /></td>
                    <td className="px-5 py-3.5 text-right"><Skeleton className="h-4 w-24 rounded ml-auto" /></td>
                  </tr>
                ))
              ) : winners.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-8 text-center">
                    <EmptyState
                      icon={<Trophy className="w-8 h-8 text-slate-500" />}
                      title="No prizes claimed yet"
                      description="When participants draw winning tickets in Telegram, claim records and order fulfillment links will appear here."
                    />
                  </td>
                </tr>
              ) : (
                winners.map((w: AdminGiveawayWinnerItem) => {
                  const winnerDisplay = w.username
                    ? `@${w.username}`
                    : w.telegram_user_id
                    ? `TG: ${w.telegram_user_id}`
                    : `Customer #${w.user_id}`;

                  return (
                    <tr key={w.id} className="hover:bg-slate-800/40 transition-colors">
                      <td className="px-5 py-3.5 font-mono text-emerald-400 font-semibold">
                        #{w.ticket_id}
                      </td>

                      <td className="px-5 py-3.5">
                        <Link
                          href={`/customers/${w.user_id}`}
                          className="text-slate-200 hover:text-white hover:underline font-medium inline-flex items-center gap-1"
                        >
                          <span>{winnerDisplay}</span>
                        </Link>
                      </td>

                      <td className="px-5 py-3.5">
                        <span
                          className={`text-[11px] font-mono px-2 py-0.5 rounded-full border ${
                            w.fulfillment_status === "FULFILLED" || w.fulfillment_status === "CLAIMED"
                              ? "bg-emerald-950/60 text-emerald-300 border-emerald-800/50"
                              : "bg-amber-950/60 text-amber-300 border-amber-800/50"
                          }`}
                        >
                          {w.fulfillment_status}
                        </span>
                      </td>

                      <td className="px-5 py-3.5">
                        {w.order_id ? (
                          <Link
                            href={`/orders/${w.order_id}`}
                            className="text-emerald-400 hover:text-emerald-300 hover:underline font-mono text-[11px] inline-flex items-center gap-1"
                          >
                            <span>Order #{w.order_id}</span>
                            <ChevronRight className="w-3 h-3" />
                          </Link>
                        ) : (
                          <span className="text-slate-500 italic">No order generated</span>
                        )}
                      </td>

                      <td className="px-5 py-3.5 text-right text-slate-400 whitespace-nowrap">
                        {formatDate(w.won_at)}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </Card>

      {/* Lifecycle Action Confirmation Dialog */}
      <GiveawayActionDialog
        isOpen={activeAction !== null}
        onClose={() => setActiveAction(null)}
        giveawayId={giveaway.id}
        giveawayName={giveaway.name}
        currentStatus={giveaway.status}
        action={activeAction}
        onSuccess={handleActionSuccess}
        refetchGiveaway={refetchGw}
      />

      {/* Edit Cooldowns Dialog */}
      <EditCooldownsDialog
        isOpen={isEditCooldownsOpen}
        onClose={() => setIsEditCooldownsOpen(false)}
        giveawayId={giveaway.id}
        currentFreeSeconds={giveaway.cooldown_seconds || 3600}
        currentBonusSeconds={giveaway.bonus_cooldown_seconds ?? 300}
        onSuccess={(updated) => {
          queryClient.invalidateQueries({ queryKey: ["giveaway", giveaway.id] });
          queryClient.invalidateQueries({ queryKey: ["giveaways"] });
          setSuccessNotice(
            `Cooldowns updated: Free Turn = ${Math.round((updated.cooldown_seconds || 3600) / 60)}m, Bonus Ticket = ${Math.round((updated.bonus_cooldown_seconds ?? 300) / 60)}m`
          );
        }}
      />
    </div>
  );
}
