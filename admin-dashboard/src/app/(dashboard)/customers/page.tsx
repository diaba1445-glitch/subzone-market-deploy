"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getCustomers,
  getCustomerNotificationSettings,
  updateCustomerNotificationSettings,
  syncCustomerNotificationTopic,
} from "@/lib/api/customers";
import { AdminCustomerListItem, CustomerNotificationSettings } from "@/types/models";
import { formatMoney, formatDate } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Input } from "@/components/ui/Input";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  Users,
  Search,
  RefreshCw,
  ChevronLeft,
  ChevronRight,
  RotateCcw,
  User,
  Bell,
  CheckCircle2,
  ShieldAlert,
} from "lucide-react";

export default function CustomersPage() {
  // Pagination and filter state
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [dateFrom, setDateFrom] = useState<string>("");
  const [dateTo, setDateTo] = useState<string>("");
  const [sortBy, setSortBy] = useState<string>("registered_at");
  const [sortDir, setSortDir] = useState<string>("desc");
  const [botStatusFilter, setBotStatusFilter] = useState<"all" | "active" | "blocked">("all");

  // Notification settings modal state
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [notifySuccess, setNotifySuccess] = useState<string | null>(null);
  const [notifyError, setNotifyError] = useState<string | null>(null);
  const [topicNameVal, setTopicNameVal] = useState("👤 New Customers");

  // Debounce search input
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search);
      setPage(1);
    }, 350);
    return () => clearTimeout(timer);
  }, [search]);

  // Query customers with server-side pagination, search, and sorting
  const {
    data: customersData,
    isLoading,
    isFetching,
    refetch,
  } = useQuery({
    queryKey: [
      "customers",
      page,
      pageSize,
      debouncedSearch,
      dateFrom,
      dateTo,
      sortBy,
      sortDir,
      botStatusFilter,
    ],
    queryFn: () =>
      getCustomers({
        page,
        page_size: pageSize,
        search: debouncedSearch || undefined,
        date_from: dateFrom ? new Date(dateFrom).toISOString() : undefined,
        date_to: dateTo ? new Date(dateTo).toISOString() : undefined,
        sort_by: sortBy,
        sort_dir: sortDir,
        is_blocked: botStatusFilter === "all" ? undefined : botStatusFilter === "blocked",
      }),
  });

  // Query notification settings
  const { data: notifySettings, refetch: refetchNotifySettings } = useQuery({
    queryKey: ["customerNotificationSettings"],
    queryFn: () => getCustomerNotificationSettings(),
  });

  useEffect(() => {
    if (notifySettings?.topic_name) {
      setTopicNameVal(notifySettings.topic_name);
    }
  }, [notifySettings?.topic_name]);

  const updateMutation = useMutation({
    mutationFn: (payload: { new_customer_enabled?: boolean; topic_name?: string }) =>
      updateCustomerNotificationSettings(payload),
    onSuccess: (data) => {
      queryClient.setQueryData(["customerNotificationSettings"], data);
      queryClient.invalidateQueries({ queryKey: ["customerNotificationSettings"] });
      setNotifySuccess("Settings updated successfully!");
      setNotifyError(null);
      setTimeout(() => setNotifySuccess(null), 3000);
    },
    onError: (err: any) => {
      setNotifyError(err?.message || "Failed to update notification settings");
      setNotifySuccess(null);
    },
  });

  const syncTopicMutation = useMutation({
    mutationFn: () => syncCustomerNotificationTopic(),
    onSuccess: (data) => {
      queryClient.setQueryData(["customerNotificationSettings"], data);
      queryClient.invalidateQueries({ queryKey: ["customerNotificationSettings"] });
      setNotifySuccess("Topic synced with Telegram successfully!");
      setNotifyError(null);
      setTimeout(() => setNotifySuccess(null), 3000);
    },
    onError: (err: any) => {
      setNotifyError(err?.message || "Failed to sync topic with Telegram");
      setNotifySuccess(null);
    },
  });

  const handleToggle = (newVal: boolean) => {
    updateMutation.mutate({ new_customer_enabled: newVal });
  };

  const handleSaveSettings = () => {
    updateMutation.mutate({ topic_name: topicNameVal });
  };

  const customers = customersData?.items ?? [];
  const totalCustomers = customersData?.total ?? 0;
  const totalPages = customersData?.total_pages ?? 1;

  const hasActiveFilters = Boolean(
    debouncedSearch || dateFrom || dateTo || botStatusFilter !== "all" || sortBy !== "registered_at" || sortDir !== "desc"
  );

  const resetFilters = () => {
    setSearch("");
    setDebouncedSearch("");
    setDateFrom("");
    setDateTo("");
    setBotStatusFilter("all");
    setSortBy("registered_at");
    setSortDir("desc");
    setPage(1);
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-bold text-white tracking-tight">Customers</h1>
            <Badge variant="neutral" className="text-xs">
              {totalCustomers} Registered
            </Badge>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Read-only view of customer accounts, engagement metrics, and lifetime completed order spending.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setSettingsOpen(true)}
            className="h-9 px-3 text-slate-300 hover:text-white border-slate-700/80 bg-slate-800/40"
            title="Configure Customer Notifications"
          >
            <Bell className="w-3.5 h-3.5 mr-1.5 text-indigo-400" />
            <span>Notifications</span>
            <Badge
              variant={notifySettings?.new_customer_enabled ? "success" : "neutral"}
              className="ml-2 text-[10px] px-1.5 py-0"
            >
              {notifySettings?.new_customer_enabled ? "ON" : "OFF"}
            </Badge>
          </Button>

          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            className="h-9 px-3 text-slate-300 hover:text-white"
            title="Refresh Customers"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isFetching ? "animate-spin text-emerald-400" : ""}`} />
            <span>Refresh</span>
          </Button>
        </div>
      </div>

      {/* Filters Bar */}
      <Card className="p-4 bg-slate-900/90 border-slate-800">
        <div className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
            {/* Search Input */}
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Search Customers</label>
              <div className="relative">
                <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  placeholder="Telegram ID, Username, Name..."
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  className="w-full pl-9 pr-4 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors"
                />
              </div>
            </div>

            {/* Bot Status Filter */}
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Bot Status</label>
              <select
                value={botStatusFilter}
                onChange={(e) => {
                  setBotStatusFilter(e.target.value as "all" | "active" | "blocked");
                  setPage(1);
                }}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              >
                <option value="all">All Statuses</option>
                <option value="active">🟢 Active</option>
                <option value="blocked">🚫 Bot Blocked</option>
              </select>
            </div>

            {/* Registration Date From */}
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Registered From (UTC)</label>
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => {
                  setDateFrom(e.target.value);
                  setPage(1);
                }}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              />
            </div>

            {/* Registration Date To */}
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Registered To (UTC)</label>
              <input
                type="date"
                value={dateTo}
                onChange={(e) => {
                  setDateTo(e.target.value);
                  setPage(1);
                }}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              />
            </div>
          </div>

          {/* Sort & Reset Row */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-1 border-t border-slate-800/60">
            <div className="flex flex-wrap items-center gap-3">
              <div>
                <span className="text-[11px] text-slate-400 mr-2">Sort by:</span>
                <select
                  value={sortBy}
                  onChange={(e) => {
                    setSortBy(e.target.value);
                    setPage(1);
                  }}
                  className="px-2.5 py-1 bg-slate-950/80 border border-slate-800 rounded-lg text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
                >
                  <option value="registered_at">Registration Date</option>
                  <option value="id">Customer ID</option>
                  <option value="last_activity_at">Last Activity</option>
                  <option value="telegram_user_id">Telegram ID</option>
                  <option value="username">Username</option>
                </select>
              </div>

              <div>
                <select
                  value={sortDir}
                  onChange={(e) => {
                    setSortDir(e.target.value);
                    setPage(1);
                  }}
                  className="px-2.5 py-1 bg-slate-950/80 border border-slate-800 rounded-lg text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
                >
                  <option value="desc">Descending</option>
                  <option value="asc">Ascending</option>
                </select>
              </div>
            </div>

            {hasActiveFilters && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={resetFilters}
                className="h-8 px-2.5 text-rose-400 hover:text-rose-300 hover:bg-rose-950/20 text-xs"
              >
                <RotateCcw className="w-3.5 h-3.5 mr-1" />
                <span>Reset Filters</span>
              </Button>
            )}
          </div>
        </div>
      </Card>

      {/* Customers Table Card */}
      <Card className="overflow-hidden border-slate-800 bg-slate-900/80">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/50 text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                <th className="px-5 py-3.5">Customer Profile</th>
                <th className="px-5 py-3.5">Telegram User ID</th>
                <th className="px-5 py-3.5 text-center">Bot Status</th>
                <th className="px-5 py-3.5">Language</th>
                <th className="px-5 py-3.5">Registered</th>
                <th className="px-5 py-3.5">Last Active</th>
                <th className="px-5 py-3.5 text-center">Completed Orders</th>
                <th className="px-5 py-3.5">Total Spent</th>
                <th className="px-5 py-3.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-xs">
              {isLoading ? (
                Array.from({ length: 6 }).map((_, i) => (
                  <tr key={i} className="animate-pulse">
                    <td className="px-5 py-4"><Skeleton className="h-4 w-32 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-24 rounded" /></td>
                    <td className="px-5 py-4 text-center"><Skeleton className="h-4 w-16 rounded mx-auto" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-10 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-24 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-24 rounded" /></td>
                    <td className="px-5 py-4 text-center"><Skeleton className="h-4 w-12 rounded mx-auto" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-20 rounded" /></td>
                    <td className="px-5 py-4 text-right"><Skeleton className="h-7 w-20 rounded ml-auto" /></td>
                  </tr>
                ))
              ) : customers.length === 0 ? (
                <tr>
                  <td colSpan={9} className="py-12 text-center">
                    <EmptyState
                      icon={<Users className="w-10 h-10 text-slate-500" />}
                      title={hasActiveFilters ? "No matching customers" : "No customers registered"}
                      description={
                        hasActiveFilters
                          ? "No user accounts match your search or registration date parameters."
                          : "Customer accounts will appear as users interact with the Subzone Telegram storefront bot."
                      }
                      action={
                        hasActiveFilters ? (
                          <Button variant="outline" size="sm" onClick={resetFilters}>
                            Clear Filters
                          </Button>
                        ) : undefined
                      }
                    />
                  </td>
                </tr>
              ) : (
                customers.map((c: AdminCustomerListItem) => {
                  const fullName = [c.first_name, c.last_name].filter(Boolean).join(" ");
                  const primaryName = c.username
                    ? `@${c.username}`
                    : fullName
                    ? fullName
                    : `Customer #${c.id}`;

                  return (
                    <tr
                      key={c.id}
                      className="hover:bg-slate-800/40 transition-colors group"
                    >
                      {/* Customer Profile */}
                      <td className="px-5 py-4">
                        <Link
                          href={`/customers/${c.id}`}
                          className="font-semibold text-slate-200 hover:text-white hover:underline inline-flex items-center gap-1.5"
                        >
                          <User className="w-3.5 h-3.5 text-slate-500" />
                          <span>{primaryName}</span>
                        </Link>
                        {c.username && fullName && (
                          <div className="text-[11px] text-slate-500 pl-5">{fullName}</div>
                        )}
                      </td>

                      {/* Telegram ID */}
                      <td className="px-5 py-4 font-mono text-slate-300">
                        {c.telegram_user_id}
                      </td>

                      {/* Bot Status */}
                      <td className="px-5 py-4 text-center whitespace-nowrap">
                        {c.is_bot_blocked ? (
                          <span
                            className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-rose-950/60 text-rose-300 border border-rose-800/60"
                            title={c.blocked_at ? `Bot blocked on ${formatDate(c.blocked_at)}` : "Customer blocked or stopped the bot"}
                          >
                            <ShieldAlert className="w-3.5 h-3.5 text-rose-400" />
                            <span>Blocked</span>
                          </span>
                        ) : (
                          <span
                            className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-emerald-950/60 text-emerald-300 border border-emerald-800/50"
                            title="Bot is active and reachable"
                          >
                            <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                            <span>Active</span>
                          </span>
                        )}
                      </td>

                      {/* Language */}
                      <td className="px-5 py-4">
                        {c.language_code ? (
                          <Badge variant="neutral" className="text-[10px] font-mono px-2 py-0.5 uppercase">
                            {c.language_code}
                          </Badge>
                        ) : (
                          <span className="text-slate-500">—</span>
                        )}
                      </td>

                      {/* Registered */}
                      <td className="px-5 py-4 text-slate-400 whitespace-nowrap">
                        {formatDate(c.registered_at)}
                      </td>

                      {/* Last Active */}
                      <td className="px-5 py-4 text-slate-400 whitespace-nowrap">
                        {formatDate(c.last_activity_at)}
                      </td>

                      {/* Completed Orders Count */}
                      <td className="px-5 py-4 text-center">
                        <span
                          className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium ${
                            c.order_count > 0
                              ? "bg-emerald-950/60 text-emerald-300 border border-emerald-800/50"
                              : "bg-slate-800/80 text-slate-500"
                          }`}
                        >
                          {c.order_count}
                        </span>
                      </td>

                      {/* Total Spent (Server-Computed) */}
                      <td className="px-5 py-4 font-semibold text-slate-100 whitespace-nowrap">
                        {formatMoney(c.total_spent, "EGP")}
                      </td>

                      {/* Actions */}
                      <td className="px-5 py-4 text-right whitespace-nowrap">
                        <Link href={`/customers/${c.id}`}>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-8 px-2.5 text-slate-300 hover:text-white"
                          >
                            <span>View Profile</span>
                            <ChevronRight className="w-3.5 h-3.5 ml-1 text-slate-500" />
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
              Showing {customers.length > 0 ? (page - 1) * pageSize + 1 : 0} to{" "}
              {Math.min(page * pageSize, totalCustomers)} of {totalCustomers} customers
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

      {/* Notification Settings Dialog */}
      <Dialog
        isOpen={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        title="New Customer Notifications"
        description="Configure automated Telegram Forum Topic alerts when new customers join."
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

          {/* Toggle Card */}
          <div className="bg-slate-900/60 border border-slate-800 rounded-xl p-4 flex items-center justify-between">
            <div>
              <p className="text-sm font-medium text-white">Notification Delivery</p>
              <p className="text-xs text-slate-400 mt-0.5">
                Send an alert message when a new customer registers.
              </p>
            </div>
            <Button
              type="button"
              variant={notifySettings?.new_customer_enabled ? "primary" : "outline"}
              size="sm"
              onClick={() => handleToggle(!notifySettings?.new_customer_enabled)}
              disabled={updateMutation.isPending}
              className={
                notifySettings?.new_customer_enabled
                  ? "bg-emerald-600 hover:bg-emerald-500 text-white"
                  : "text-slate-400"
              }
            >
              <><span className={`w-2 h-2 rounded-full mr-1.5 inline-block ${notifySettings?.new_customer_enabled ? "bg-white" : "bg-slate-500"}`} />{notifySettings?.new_customer_enabled ? "Enabled" : "Disabled"}</>
            </Button>
          </div>

          {/* Topic Configuration */}
          <div className="bg-slate-900/60 border border-slate-800 rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm font-medium text-white">Telegram Forum Topic</p>
                <p className="text-xs text-slate-400 mt-0.5">
                  The topic in your SubZone Support supergroup.
                </p>
              </div>
              <Badge
                variant={notifySettings?.topic_thread_id ? "success" : "neutral"}
                className="text-xs"
              >
                {notifySettings?.topic_thread_id
                  ? `Topic ID: ${notifySettings.topic_thread_id}`
                  : "Not created yet"}
              </Badge>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">Topic Name</label>
              <Input
                value={topicNameVal}
                onChange={(e) => setTopicNameVal(e.target.value)}
                placeholder="👤 New Customers"
                className="text-xs h-9"
              />
            </div>

            <div className="flex items-center justify-between pt-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => syncTopicMutation.mutate()}
                disabled={syncTopicMutation.isPending}
                className="text-xs h-8 text-indigo-400 hover:text-indigo-300 border-indigo-500/30"
              >
                <RefreshCw
                  className={`w-3 h-3 mr-1.5 ${syncTopicMutation.isPending ? "animate-spin" : ""}`}
                />
                <span>Auto-Create / Sync Topic</span>
              </Button>

              <Button
                type="button"
                variant="primary"
                size="sm"
                onClick={handleSaveSettings}
                disabled={updateMutation.isPending}
                className="text-xs h-8"
              >
                {updateMutation.isPending ? "Saving..." : "Save Topic Name"}
              </Button>
            </div>
          </div>

          <div className="text-[11px] text-slate-400 bg-slate-950/40 p-3 rounded-lg border border-slate-850 flex items-start gap-2">
            <span className="text-indigo-400 font-bold">ℹ️</span>
            <span>
              Notifications are queued automatically in the background outbox and delivered via your configured Support Bot into the dedicated Forum Topic.
            </span>
          </div>
        </div>
      </Dialog>
    </div>
  );
}

