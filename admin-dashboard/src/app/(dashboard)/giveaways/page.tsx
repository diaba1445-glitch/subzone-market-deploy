"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getGiveaways,
  getGiveawayNotificationSettings,
  updateGiveawayNotificationSettings,
  getGiveawayAttemptNotificationSettings,
  updateGiveawayAttemptNotificationSettings,
} from "@/lib/api/giveaways";
import { AdminGiveawayListItem } from "@/types/models";
import { formatDate } from "@/lib/utils";
import { CreateGiveawayDialog } from "@/components/giveaways/CreateGiveawayDialog";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { Dialog } from "@/components/ui/Dialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  Gift,
  Plus,
  RefreshCw,
  ChevronLeft,
  ChevronRight,
  ChevronRight as ChevronRightIcon,
  Package,
  Trophy,
  Calendar,
  MessageSquareText,
  Bell,
} from "lucide-react";

export function getGiveawayStatusBadgeVariant(
  status: string | null | undefined
): "default" | "success" | "warning" | "danger" | "info" | "neutral" {
  switch (status?.toUpperCase()) {
    case "ACTIVE":
      return "success";
    case "SCHEDULED":
    case "DRAFT":
      return "info";
    case "PAUSED":
      return "warning";
    case "CANCELLED":
      return "danger";
    case "ENDED":
      return "neutral";
    default:
      return "default";
  }
}

export default function GiveawaysPage() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);

  // Notification settings modal state
  const [notifSettingsOpen, setNotifSettingsOpen] = useState(false);
  const [notifySuccess, setNotifySuccess] = useState<string | null>(null);
  const [notifyError, setNotifyError] = useState<string | null>(null);

  const {
    data: giveawaysData,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["giveaways", page, pageSize, statusFilter],
    queryFn: () =>
      getGiveaways({
        page,
        page_size: pageSize,
        status: statusFilter || undefined,
      }),
  });

  // Query giveaway notification settings
  const { data: notifySettings } = useQuery({
    queryKey: ["giveawayNotificationSettings"],
    queryFn: () => getGiveawayNotificationSettings(),
  });

  const updateNotifyMutation = useMutation({
    mutationFn: (payload: { enabled: boolean }) =>
      updateGiveawayNotificationSettings(payload),
    onSuccess: (data) => {
      queryClient.setQueryData(["giveawayNotificationSettings"], data);
      queryClient.invalidateQueries({ queryKey: ["giveawayNotificationSettings"] });
      setNotifySuccess("Notification settings updated!");
      setNotifyError(null);
      setTimeout(() => setNotifySuccess(null), 3000);
    },
    onError: (err: any) => {
      setNotifyError(err?.message || "Failed to update notification settings");
      setNotifySuccess(null);
    },
  });

  // Query + mutation for attempt notification settings
  const { data: attemptNotifySettings } = useQuery({
    queryKey: ["giveawayAttemptNotificationSettings"],
    queryFn: () => getGiveawayAttemptNotificationSettings(),
  });

  const updateAttemptNotifyMutation = useMutation({
    mutationFn: (payload: { enabled: boolean }) =>
      updateGiveawayAttemptNotificationSettings(payload),
    onSuccess: (data) => {
      queryClient.setQueryData(["giveawayAttemptNotificationSettings"], data);
      queryClient.invalidateQueries({ queryKey: ["giveawayAttemptNotificationSettings"] });
      setNotifySuccess("Attempt notification settings updated!");
      setNotifyError(null);
      setTimeout(() => setNotifySuccess(null), 3000);
    },
    onError: (err: any) => {
      setNotifyError(err?.message || "Failed to update attempt notification settings");
      setNotifySuccess(null);
    },
  });

  const giveaways = giveawaysData?.items ?? [];
  const totalGiveaways = giveawaysData?.total ?? 0;
  const totalPages = giveawaysData?.total_pages ?? 1;

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-bold text-white tracking-tight">Giveaway Campaigns</h1>
            <Badge variant="neutral" className="text-xs">
              {totalGiveaways} Campaigns
            </Badge>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Ticket-based promotional campaigns with cryptographically pre-selected winners and lifecycle automation.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {/* Notification Settings Toggle Button */}
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setNotifySuccess(null);
              setNotifyError(null);
              setNotifSettingsOpen(true);
            }}
            className="h-9 px-3 text-slate-300 hover:text-white border-slate-700/80 bg-slate-800/40"
            title="Configure Giveaway Notifications"
          >
            <Bell className="w-3.5 h-3.5 mr-1.5 text-indigo-400" />
            <span>Notifications</span>
            <Badge
              variant={notifySettings?.enabled ? "success" : "neutral"}
              className="ml-2 text-[10px] px-1.5 py-0"
            >
              {notifySettings?.enabled ? "ON" : "OFF"}
            </Badge>
          </Button>

          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            className="h-9 px-3 text-slate-300 hover:text-white"
            title="Refresh Campaigns"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isFetching ? "animate-spin text-emerald-400" : ""}`} />
            <span>Refresh</span>
          </Button>

          <Button
            variant="primary"
            size="sm"
            onClick={() => setIsCreateOpen(true)}
            className="h-9 px-3 text-xs"
          >
            <Plus className="w-3.5 h-3.5 mr-1.5" />
            <span>Create Campaign</span>
          </Button>
        </div>
      </div>

      {/* Success Notification */}
      {successNotice && (
        <Alert variant="success" title="Campaign Initialized">
          {successNotice}
        </Alert>
      )}

      {/* Query Error Notice */}
      {isError && (
        <Alert variant="error" title="Failed to Load Giveaways">
          {(error as Error)?.message || "An operational error occurred while retrieving giveaway campaigns."}
        </Alert>
      )}

      {/* Filter Toolbar */}
      <Card className="p-4 bg-slate-900/90 border-slate-800">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <label className="text-xs font-medium text-slate-400">Filter by Status:</label>
            <select
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
              className="px-3 py-1.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
            >
              <option value="">All Statuses</option>
              <option value="DRAFT">DRAFT</option>
              <option value="SCHEDULED">SCHEDULED</option>
              <option value="ACTIVE">ACTIVE</option>
              <option value="PAUSED">PAUSED</option>
              <option value="ENDED">ENDED</option>
              <option value="CANCELLED">CANCELLED</option>
            </select>
          </div>

          <p className="text-[11px] text-slate-500">
            Cryptographic pre-selection assigns winning tickets securely upon campaign creation.
          </p>
        </div>
      </Card>

      {/* Giveaways Table */}
      <Card className="overflow-hidden border-slate-800 bg-slate-900/80">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/50 text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                <th className="px-5 py-3.5">Campaign Name</th>
                <th className="px-5 py-3.5">Prize Product</th>
                <th className="px-5 py-3.5">Status</th>
                <th className="px-5 py-3.5 text-center">Tickets</th>
                <th className="px-5 py-3.5 text-center">Winners Claimed</th>
                <th className="px-5 py-3.5">Schedule</th>
                <th className="px-5 py-3.5">Created (UTC)</th>
                <th className="px-5 py-3.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-xs">
              {isLoading ? (
                Array.from({ length: 5 }).map((_, i) => (
                  <tr key={i} className="animate-pulse">
                    <td className="px-5 py-4"><Skeleton className="h-4 w-36 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-28 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-5 w-20 rounded-full" /></td>
                    <td className="px-5 py-4 text-center"><Skeleton className="h-4 w-12 rounded mx-auto" /></td>
                    <td className="px-5 py-4 text-center"><Skeleton className="h-4 w-16 rounded mx-auto" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-24 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-24 rounded" /></td>
                    <td className="px-5 py-4 text-right"><Skeleton className="h-7 w-20 rounded ml-auto" /></td>
                  </tr>
                ))
              ) : giveaways.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-12 text-center">
                    <EmptyState
                      icon={<Gift className="w-10 h-10 text-slate-500" />}
                      title={statusFilter ? "No matching giveaways" : "No giveaways initialized"}
                      description={
                        statusFilter
                          ? `No giveaway campaigns currently exist with status ${statusFilter}.`
                          : "Create a giveaway campaign to engage customers with ticket prize draws."
                      }
                      action={
                        statusFilter ? (
                          <Button variant="outline" size="sm" onClick={() => setStatusFilter("")}>
                            Clear Status Filter
                          </Button>
                        ) : (
                          <Button variant="primary" size="sm" onClick={() => setIsCreateOpen(true)}>
                            <Plus className="w-3.5 h-3.5 mr-1.5" />
                            <span>Create First Campaign</span>
                          </Button>
                        )
                      }
                    />
                  </td>
                </tr>
              ) : (
                giveaways.map((gw: AdminGiveawayListItem) => {
                  const statusVariant = getGiveawayStatusBadgeVariant(gw.status);

                  return (
                    <tr
                      key={gw.id}
                      className="hover:bg-slate-800/40 transition-colors group"
                    >
                      {/* Campaign Name */}
                      <td className="px-5 py-4 font-semibold text-slate-200">
                        <div className="flex flex-col gap-0.5">
                          <Link
                            href={`/giveaways/${gw.id}`}
                            className="hover:text-emerald-400 hover:underline inline-flex items-center gap-1.5"
                          >
                            <Gift className="w-3.5 h-3.5 text-emerald-500 shrink-0" />
                            <span>{gw.name}</span>
                          </Link>
                          {gw.auto_broadcast_winners !== false && (
                            <span className="text-[10px] text-emerald-400/90 font-normal flex items-center gap-1">
                              <span className="text-[10px] font-bold mr-1">DM</span> Mass DM Enabled
                            </span>
                          )}
                        </div>
                      </td>

                      {/* Prize Product / Custom Message */}
                      <td className="px-5 py-4">
                        {gw.product_id ? (
                          <Link
                            href={`/products/${gw.product_id}`}
                            className="text-slate-300 hover:text-white hover:underline flex items-center gap-1"
                          >
                            <Package className="w-3 h-3 text-slate-500 shrink-0" />
                            <span>{gw.product_name || `Product #${gw.product_id}`}</span>
                          </Link>
                        ) : (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium bg-amber-500/10 border border-amber-500/20 text-amber-400">
                            <MessageSquareText className="w-3 h-3 shrink-0" />
                            <span>Custom Message</span>
                          </span>
                        )}
                      </td>

                      {/* Status */}
                      <td className="px-5 py-4 whitespace-nowrap">
                        <Badge variant={statusVariant} className="font-mono text-[11px]">
                          {gw.status}
                        </Badge>
                      </td>

                      {/* Tickets */}
                      <td className="px-5 py-4 text-center font-mono text-slate-300">
                        {gw.ticket_count.toLocaleString()}
                      </td>

                      {/* Winners Claimed */}
                      <td className="px-5 py-4 text-center">
                        <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-slate-950/80 border border-slate-800 text-slate-200">
                          <Trophy className="w-3 h-3 text-amber-400" />
                          <span>{gw.winners_claimed} / {gw.winner_count}</span>
                        </span>
                      </td>

                      {/* Schedule */}
                      <td className="px-5 py-4 text-slate-400 whitespace-nowrap text-[11px]">
                        {gw.starts_at ? (
                          <div className="flex items-center gap-1">
                            <Calendar className="w-3 h-3 text-slate-500" />
                            <span>{formatDate(gw.starts_at)}</span>
                          </div>
                        ) : (
                          <span className="text-slate-500 italic">Immediate / Unscheduled</span>
                        )}
                      </td>

                      {/* Created Date */}
                      <td className="px-5 py-4 text-slate-400 whitespace-nowrap">
                        {formatDate(gw.created_at)}
                      </td>

                      {/* Actions */}
                      <td className="px-5 py-4 text-right whitespace-nowrap">
                        <Link href={`/giveaways/${gw.id}`}>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-8 px-2.5 text-slate-300 hover:text-white"
                          >
                            <span>Manage</span>
                            <ChevronRightIcon className="w-3.5 h-3.5 ml-1 text-slate-500" />
                          </Button>
                        </Link>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination Footer */}
        <div className="flex flex-col sm:flex-row items-center justify-between gap-4 px-5 py-4 border-t border-slate-800 bg-slate-950/40 text-xs text-slate-400">
          <div className="flex items-center gap-4">
            <span>
              Showing {giveaways.length > 0 ? (page - 1) * pageSize + 1 : 0} to{" "}
              {Math.min(page * pageSize, totalGiveaways)} of {totalGiveaways} campaigns
            </span>
            <div className="flex items-center gap-1.5">
              <span>Per page:</span>
              <select
                value={pageSize}
                onChange={(e) => {
                  setPageSize(Number(e.target.value));
                  setPage(1);
                }}
                className="bg-slate-900 border border-slate-800 rounded-lg px-2 py-1 text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
              >
                <option value={10}>10</option>
                <option value={25}>25</option>
                <option value={50}>50</option>
                <option value={100}>100</option>
              </select>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-slate-400 text-xs mr-2">
              Page {page} of {totalPages}
            </span>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || isLoading}
              className="h-8 px-2 text-slate-300"
            >
              <ChevronLeft className="w-4 h-4" />
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages || isLoading}
              className="h-8 px-2 text-slate-300"
            >
              <ChevronRight className="w-4 h-4" />
            </Button>
          </div>
        </div>
      </Card>

      {/* Create Giveaway Dialog */}
      <CreateGiveawayDialog
        isOpen={isCreateOpen}
        onClose={() => setIsCreateOpen(false)}
        onSuccess={() => {
          setSuccessNotice("New giveaway campaign initialized successfully.");
          setTimeout(() => setSuccessNotice(null), 5000);
        }}
      />

      {/* Giveaway Notification Settings Dialog */}
      <Dialog
        isOpen={notifSettingsOpen}
        onClose={() => setNotifSettingsOpen(false)}
        title="Giveaway Admin Notifications"
        description="Enable or disable automated Telegram alerts for all giveaway lifecycle events."
        size="md"
      >
        <div className="space-y-5 py-1">
          {notifySuccess && (
            <Alert variant="success" className="text-xs py-2">
              {notifySuccess}
            </Alert>
          )}
          {notifyError && (
            <Alert variant="error" className="text-xs py-2">
              {notifyError}
            </Alert>
          )}

          {/* Toggle Card — Lifecycle Notifications */}
          <div className="bg-slate-900/60 border border-slate-800 rounded-xl p-4 flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-white">Lifecycle Notifications</p>
              <p className="text-xs text-slate-400 mt-0.5">
                Alerts for: Created, Winner Selected, Prize Delivered, Completed, and Cancelled.
              </p>
            </div>
            <Button
              type="button"
              variant={notifySettings?.enabled ? "primary" : "outline"}
              size="sm"
              onClick={() =>
                updateNotifyMutation.mutate({ enabled: !notifySettings?.enabled })
              }
              disabled={updateNotifyMutation.isPending}
              className={
                notifySettings?.enabled
                  ? "bg-emerald-600 hover:bg-emerald-500 text-white"
                  : "text-slate-400"
              }
            >
              <><span className={`w-2 h-2 rounded-full mr-1.5 inline-block ${notifySettings?.enabled ? "bg-white" : "bg-slate-500"}`} />{notifySettings?.enabled ? "Enabled" : "Disabled"}</>
            </Button>
          </div>

          {/* Toggle Card — Attempt Notifications */}
          <div className="bg-slate-900/60 border border-slate-800 rounded-xl p-4 flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-white">Ticket Attempt Notifications</p>
              <p className="text-xs text-slate-400 mt-0.5">
                Alert admins for every ticket pick attempt (WIN and LOSS) in a separate topic.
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
              Lifecycle notifications cover campaign milestones. Attempt notifications fire for every ticket pick and use a separate Telegram Forum Topic.
            </span>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
