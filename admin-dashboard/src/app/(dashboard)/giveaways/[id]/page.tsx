"use client";

import React, { useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getGiveaway, getGiveawayWinners } from "@/lib/api/giveaways";
import { AdminGiveawayDetail, AdminGiveawayWinnerItem } from "@/types/models";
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
} from "lucide-react";

export default function GiveawayDetailPage() {
  const params = useParams();
  const giveawayId = Number(params?.id);
  const queryClient = useQueryClient();

  // Action dialog state
  const [activeAction, setActiveAction] = useState<GiveawayActionType | null>(null);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);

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

  const winners = winnersData?.winners ?? [];

  const handleActionSuccess = () => {
    queryClient.invalidateQueries({ queryKey: ["giveaway", giveawayId] });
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
    </div>
  );
}
