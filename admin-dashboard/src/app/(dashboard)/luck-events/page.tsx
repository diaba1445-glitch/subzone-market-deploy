"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "@/context/AuthContext";
import {
  listLuckEvents,
  getLuckAttemptNotificationSettings,
  updateLuckAttemptNotificationSettings,
} from "@/lib/api/luckEvents";
import { LuckEventForm } from "@/components/luck-events/LuckEventForm";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { EmptyState } from "@/components/ui/EmptyState";
import { Alert } from "@/components/ui/Alert";
import { Dialog } from "@/components/ui/Dialog";
import {
  Sparkles,
  Plus,
  Search,
  RotateCw,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Bell,
} from "lucide-react";

const STATUS_FILTERS = [
  { label: "All Events", value: "" },
  { label: "Draft", value: "DRAFT" },
  { label: "Active", value: "ACTIVE" },
  { label: "Paused", value: "PAUSED" },
  { label: "Exhausted", value: "EXHAUSTED" },
  { label: "Completed", value: "COMPLETED" },
  { label: "Archived", value: "ARCHIVED" },
];

export default function LuckEventsPage() {
  const { user } = useAuth();
  const isSuperadmin = user?.role === "superadmin";

  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [search, setSearch] = useState<string>("");
  const [page, setPage] = useState<number>(1);
  const [isCreateOpen, setIsCreateOpen] = useState<boolean>(false);

  // Attempt notification settings
  const [attemptNotifOpen, setAttemptNotifOpen] = useState(false);
  const [attemptNotifSuccess, setAttemptNotifSuccess] = useState<string | null>(null);
  const [attemptNotifError, setAttemptNotifError] = useState<string | null>(null);

  const { data: attemptNotifySettings } = useQuery({
    queryKey: ["luckAttemptNotificationSettings"],
    queryFn: () => getLuckAttemptNotificationSettings(),
  });

  const updateAttemptNotifyMutation = useMutation({
    mutationFn: (payload: { enabled: boolean }) =>
      updateLuckAttemptNotificationSettings(payload),
    onSuccess: (data) => {
      queryClient.setQueryData(["luckAttemptNotificationSettings"], data);
      queryClient.invalidateQueries({ queryKey: ["luckAttemptNotificationSettings"] });
      setAttemptNotifSuccess("Attempt notification settings updated!");
      setAttemptNotifError(null);
      setTimeout(() => setAttemptNotifSuccess(null), 3000);
    },
    onError: (err: any) => {
      setAttemptNotifError(err?.message || "Failed to update attempt notification settings");
      setAttemptNotifSuccess(null);
    },
  });

  const { data, isLoading, refetch, isFetching } = useQuery({
    queryKey: ["luckEventsList", statusFilter, search, page],
    queryFn: () =>
      listLuckEvents({
        status: statusFilter || undefined,
        search: search || undefined,
        page,
        page_size: 15,
      }),
  });

  const events = data?.items || [];
  const totalPages = data?.total_pages || 1;
  const total = data?.total || 0;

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

  return (
    <div className="p-6 max-w-7xl mx-auto space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-gradient-to-tr from-indigo-600 to-purple-600 flex items-center justify-center text-white shadow-sm">
              <Sparkles className="w-4 h-4" />
            </div>
            <h1 className="text-xl font-bold text-white tracking-tight">Luck Events</h1>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Configure, monitor, and manage probability draw events, prize allocations, and ledger reconciliation.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {/* Attempt Notification Toggle Button */}
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setAttemptNotifSuccess(null);
              setAttemptNotifError(null);
              setAttemptNotifOpen(true);
            }}
            className="h-9 px-3 text-slate-300 hover:text-white border-slate-700/80 bg-slate-800/40"
            title="Configure Luck Attempt Notifications"
          >
            <Bell className="w-3.5 h-3.5 mr-1.5 text-indigo-400" />
            <span>Notifications</span>
            <Badge
              variant={attemptNotifySettings?.enabled ? "success" : "neutral"}
              className="ml-2 text-[10px] px-1.5 py-0"
            >
              {attemptNotifySettings?.enabled ? "ON" : "OFF"}
            </Badge>
          </Button>

          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            className="gap-1.5"
          >
            <RotateCw className={`w-3.5 h-3.5 ${isFetching ? "animate-spin" : ""}`} />
            Refresh
          </Button>

          {isSuperadmin && (
            <Button
              variant="primary"
              size="sm"
              onClick={() => setIsCreateOpen(true)}
              className="gap-1.5"
            >
              <Plus className="w-3.5 h-3.5" />
              Create Event
            </Button>
          )}
        </div>
      </div>

      {/* Filters & Search */}
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3">
        {/* Status Filter Pills */}
        <div className="flex items-center gap-1.5 overflow-x-auto pb-1 sm:pb-0 scrollbar-none">
          {STATUS_FILTERS.map((f) => {
            const active = statusFilter === f.value;
            return (
              <button
                key={f.value}
                onClick={() => {
                  setStatusFilter(f.value);
                  setPage(1);
                }}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-all whitespace-nowrap ${
                  active
                    ? "bg-indigo-600 text-white shadow-sm shadow-indigo-950/40"
                    : "bg-slate-900/60 text-slate-400 hover:text-slate-200 border border-slate-800"
                }`}
              >
                {f.label}
              </button>
            );
          })}
        </div>

        {/* Search */}
        <div className="relative w-full sm:w-64">
          <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <Input
            type="text"
            placeholder="Search by event name..."
            className="pl-8 text-xs h-9 bg-slate-900/60 border-slate-800"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
          />
        </div>
      </div>

      {/* Table */}
      <div className="rounded-xl border border-slate-800/80 bg-slate-900/60 overflow-hidden shadow-md">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs text-slate-300">
            <thead className="bg-slate-950/80 text-slate-400 font-semibold uppercase tracking-wider border-b border-slate-800/80">
              <tr>
                <th className="py-3 px-4">Event</th>
                <th className="py-3 px-4">Status</th>
                <th className="py-3 px-4">Ticket Cost</th>
                <th className="py-3 px-4">Prize Amount</th>
                <th className="py-3 px-4">Budget Progress</th>
                <th className="py-3 px-4">Winners</th>
                <th className="py-3 px-4">Win Prob.</th>
                <th className="py-3 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 font-medium">
              {isLoading ? (
                [...Array(5)].map((_, i) => (
                  <tr key={i}>
                    <td colSpan={8} className="py-3.5 px-4">
                      <Skeleton className="h-5 w-full" />
                    </td>
                  </tr>
                ))
              ) : events.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-12 text-center">
                    <EmptyState
                      title="No luck events found"
                      description={
                        search || statusFilter
                          ? "Try changing your search keywords or filter."
                          : "Create your first luck event draw to get started."
                      }
                    />
                  </td>
                </tr>
              ) : (
                events.map((ev) => {
                  const budgetCapNum = Number(ev.budget_cap) || 1;
                  const distNum = Number(ev.distributed_budget) || 0;
                  const budgetPercent = Math.min(100, (distNum / budgetCapNum) * 100);

                  return (
                    <tr key={ev.id} className="hover:bg-slate-800/40 transition-colors">
                      <td className="py-3.5 px-4">
                        <div>
                          <Link
                            href={`/luck-events/${ev.id}`}
                            className="font-semibold text-white hover:text-indigo-400 transition-colors inline-flex items-center gap-1"
                          >
                            <span>{ev.name}</span>
                            <span className="text-[10px] text-slate-500 font-mono">#{ev.id}</span>
                          </Link>
                          {ev.description && (
                            <p className="text-[11px] text-slate-400 truncate max-w-xs mt-0.5">
                              {ev.description}
                            </p>
                          )}
                        </div>
                      </td>
                      <td className="py-3.5 px-4">
                        <Badge variant={getStatusBadgeVariant(ev.status)} className="font-semibold">
                          {ev.status}
                        </Badge>
                      </td>
                      <td className="py-3.5 px-4 font-semibold text-amber-400">
                        {ev.ticket_cost} Tickets
                      </td>
                      <td className="py-3.5 px-4 font-semibold text-emerald-400">
                        {Number(ev.prize_amount).toLocaleString()} {ev.currency}
                      </td>
                      <td className="py-3.5 px-4 min-w-[140px]">
                        <div className="space-y-1">
                          <div className="flex justify-between text-[11px] text-slate-400">
                            <span>{distNum.toLocaleString()}</span>
                            <span className="text-slate-500">/ {budgetCapNum.toLocaleString()} {ev.currency}</span>
                          </div>
                          <div className="w-full h-1.5 bg-slate-800 rounded-full overflow-hidden">
                            <div
                              className="h-full bg-indigo-500 rounded-full"
                              style={{ width: `${budgetPercent}%` }}
                            />
                          </div>
                        </div>
                      </td>
                      <td className="py-3.5 px-4">
                        <span className="font-semibold text-slate-200">{ev.winners_count}</span>
                        <span className="text-slate-500">
                          {ev.max_winners !== null ? ` / ${ev.max_winners}` : " (unlimited)"}
                        </span>
                      </td>
                      <td className="py-3.5 px-4 font-mono text-indigo-300">
                        {(ev.win_probability_basis_points / 100).toFixed(2)}%
                      </td>
                      <td className="py-3.5 px-4 text-right">
                        <Link
                          href={`/luck-events/${ev.id}`}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 text-slate-200 hover:text-white hover:bg-slate-700 transition-colors text-xs font-medium"
                        >
                          <span>Manage</span>
                          <ExternalLink className="w-3 h-3 text-slate-400" />
                        </Link>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="flex items-center justify-between px-4 py-3 border-t border-slate-800/80 bg-slate-950/50">
            <span className="text-xs text-slate-400">
              Showing {events.length} of {total} events (Page {page} of {totalPages})
            </span>
            <div className="flex items-center gap-1">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                <ChevronLeft className="w-3.5 h-3.5" />
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                <ChevronRight className="w-3.5 h-3.5" />
              </Button>
            </div>
          </div>
        )}
      </div>

      {/* Create Dialog */}
      <LuckEventForm
        isOpen={isCreateOpen}
        onClose={() => setIsCreateOpen(false)}
        onSuccess={() => {
          refetch();
        }}
      />

      {/* Luck Attempt Notification Settings Dialog */}
      <Dialog
        isOpen={attemptNotifOpen}
        onClose={() => setAttemptNotifOpen(false)}
        title="Luck Event Attempt Notifications"
        description="Enable or disable automated Telegram alerts for every luck event play attempt (WIN and LOSS)."
        size="md"
      >
        <div className="space-y-5 py-1">
          {attemptNotifSuccess && (
            <Alert variant="success" className="text-xs py-2">
              {attemptNotifSuccess}
            </Alert>
          )}
          {attemptNotifError && (
            <Alert variant="error" className="text-xs py-2">
              {attemptNotifError}
            </Alert>
          )}

          {/* Toggle Card */}
          <div className="bg-slate-900/60 border border-slate-800 rounded-xl p-4 flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-white">Attempt Notifications</p>
              <p className="text-xs text-slate-400 mt-0.5">
                Alert admins for every luck event play (WIN and LOSS) in a dedicated Telegram topic.
              </p>
              {attemptNotifySettings?.topic_name && (
                <p className="text-[10px] text-indigo-400 mt-1">
                  Topic: {attemptNotifySettings.topic_name}
                  {attemptNotifySettings.topic_thread_id
                    ? ` (ID: ${attemptNotifySettings.topic_thread_id})`
                    : " (not yet created)"}
                </p>
              )}
            </div>
            <Button
              type="button"
              variant={attemptNotifySettings?.enabled ? "primary" : "outline"}
              size="sm"
              onClick={() =>
                updateAttemptNotifyMutation.mutate({ enabled: !attemptNotifySettings?.enabled })
              }
              disabled={updateAttemptNotifyMutation.isPending}
              className={
                attemptNotifySettings?.enabled
                  ? "bg-indigo-600 hover:bg-indigo-500 text-white"
                  : "text-slate-400"
              }
            >
              <><span className={`w-2 h-2 rounded-full mr-1.5 inline-block ${attemptNotifySettings?.enabled ? "bg-white" : "bg-slate-500"}`} />{attemptNotifySettings?.enabled ? "Enabled" : "Disabled"}</>
            </Button>
          </div>

          <div className="text-[11px] text-slate-400 bg-slate-950/40 p-3 rounded-lg border border-slate-800 flex items-start gap-2">
            <span className="text-indigo-400 font-bold">i</span>
            <span>
              When enabled, every luck event play (both win and loss) triggers an admin notification in a separate Telegram Forum Topic. Re-enabling resumes for new plays only.
            </span>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
