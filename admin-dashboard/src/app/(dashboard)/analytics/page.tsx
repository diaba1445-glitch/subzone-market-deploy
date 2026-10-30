"use client";

import React, { useState, useMemo } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getAnalyticsOverview,
  getSalesAnalytics,
  getProductsAnalytics,
  getCustomersAnalytics,
} from "@/lib/api/analytics";
import { formatMoney, formatDate, cn } from "@/lib/utils";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { SalesTrendChart } from "@/components/analytics/SalesTrendChart";
import { ResourceBotWallets } from "@/components/providers/ResourceBotWallets";
import {
  TrendingUp,
  TrendingDown,
  DollarSign,
  ShoppingBag,
  Users,
  RefreshCw,
  Calendar,
  ShieldCheck,
  AlertCircle,
  ExternalLink,
  ChevronDown,
  ChevronUp,
  Award,
  UserCheck,
  UserPlus,
  Receipt,
  PieChart,
} from "lucide-react";

type PresetRange = "7d" | "30d" | "90d" | "custom";

export default function AnalyticsPage() {
  const queryClient = useQueryClient();

  // Date range selection state
  const [rangePreset, setRangePreset] = useState<PresetRange>("30d");
  const [customStart, setCustomStart] = useState("");
  const [customEnd, setCustomEnd] = useState("");
  const [showCustomRangeForm, setShowCustomRangeForm] = useState(false);
  const [appliedCustomRange, setAppliedCustomRange] = useState<{ start: string; end: string } | null>(null);
  const [dateError, setDateError] = useState<string | null>(null);
  const [showDailyTable, setShowDailyTable] = useState(false);

  // Compute active date_from and date_to
  const { dateFrom, dateTo } = useMemo(() => {
    const now = new Date();
    if (rangePreset === "7d") {
      const from = new Date(now.getTime() - 7 * 24 * 60 * 60 * 1000);
      return { dateFrom: from.toISOString(), dateTo: now.toISOString() };
    }
    if (rangePreset === "90d") {
      const from = new Date(now.getTime() - 90 * 24 * 60 * 60 * 1000);
      return { dateFrom: from.toISOString(), dateTo: now.toISOString() };
    }
    if (rangePreset === "custom" && appliedCustomRange) {
      return {
        dateFrom: `${appliedCustomRange.start}T00:00:00Z`,
        dateTo: `${appliedCustomRange.end}T23:59:59Z`,
      };
    }
    // Default 30d
    const from = new Date(now.getTime() - 30 * 24 * 60 * 60 * 1000);
    return { dateFrom: from.toISOString(), dateTo: now.toISOString() };
  }, [rangePreset, appliedCustomRange]);

  // Queries
  const {
    data: overview,
    isLoading: overviewLoading,
    isError: overviewError,
    refetch: refetchOverview,
    isFetching: overviewFetching,
  } = useQuery({
    queryKey: ["analytics", "overview"],
    queryFn: getAnalyticsOverview,
    staleTime: 60 * 1000,
  });

  const {
    data: salesData,
    isLoading: salesLoading,
    isError: salesError,
    refetch: refetchSales,
    isFetching: salesFetching,
  } = useQuery({
    queryKey: ["analytics", "sales", dateFrom, dateTo],
    queryFn: () => getSalesAnalytics({ date_from: dateFrom, date_to: dateTo }),
    staleTime: 60 * 1000,
  });

  const {
    data: productsData,
    isLoading: productsLoading,
    isError: productsError,
    isFetching: productsFetching,
  } = useQuery({
    queryKey: ["analytics", "products", 5],
    queryFn: () => getProductsAnalytics(5),
    staleTime: 60 * 1000,
  });

  const {
    data: customersData,
    isLoading: customersLoading,
    isError: customersError,
    refetch: refetchCustomers,
    isFetching: customersFetching,
  } = useQuery({
    queryKey: ["analytics", "customers", dateFrom, dateTo],
    queryFn: () => getCustomersAnalytics({ date_from: dateFrom, date_to: dateTo }),
    staleTime: 60 * 1000,
  });

  const isRefreshingAny =
    overviewFetching || salesFetching || customersFetching || productsFetching;

  const handleRefreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["analytics"] });
  };

  const handleApplyCustom = (e: React.FormEvent) => {
    e.preventDefault();
    setDateError(null);
    if (!customStart || !customEnd) {
      setDateError("Please specify both start and end dates.");
      return;
    }
    const dStart = new Date(customStart);
    const dEnd = new Date(customEnd);
    if (dEnd < dStart) {
      setDateError("End date must be greater than or equal to start date.");
      return;
    }
    const diffDays = (dEnd.getTime() - dStart.getTime()) / (1000 * 3600 * 24);
    if (diffDays > 366) {
      setDateError("Selected date range cannot exceed 366 days.");
      return;
    }
    setAppliedCustomRange({ start: customStart, end: customEnd });
    setRangePreset("custom");
    setShowCustomRangeForm(false);
  };

  return (
    <div className="space-y-6">
      {/* Top Header & Range Controls */}
      <header className="flex flex-col gap-4 border-b border-slate-800 pb-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-emerald-400">Reports</p>
          <h1 className="mt-1 text-xl font-bold tracking-tight text-white sm:text-2xl">Business analytics</h1>
          <p className="mt-1 text-sm text-slate-400">
            Sales for the selected period, with customer and all-time store context.
          </p>
          <p className="mt-1 text-xs text-slate-500">
            Reporting period: {formatDate(dateFrom)} – {formatDate(dateTo)}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Preset Buttons */}
          <div className="flex items-center p-1 border rounded-lg border-slate-800 bg-slate-900/80">
            <button
              type="button"
              onClick={() => {
                setRangePreset("7d");
                setShowCustomRangeForm(false);
                setDateError(null);
              }}
              aria-pressed={rangePreset === "7d"}
              className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
                rangePreset === "7d"
                  ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              7 Days
            </button>
            <button
              type="button"
              onClick={() => {
                setRangePreset("30d");
                setShowCustomRangeForm(false);
                setDateError(null);
              }}
              aria-pressed={rangePreset === "30d"}
              className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
                rangePreset === "30d"
                  ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              30 Days
            </button>
            <button
              type="button"
              onClick={() => {
                setRangePreset("90d");
                setShowCustomRangeForm(false);
                setDateError(null);
              }}
              aria-pressed={rangePreset === "90d"}
              className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
                rangePreset === "90d"
                  ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              90 Days
            </button>
            <button
              type="button"
              onClick={() => {
                if (!showCustomRangeForm && appliedCustomRange) {
                  setCustomStart(appliedCustomRange.start);
                  setCustomEnd(appliedCustomRange.end);
                }
                setShowCustomRangeForm((visible) => !visible);
                setDateError(null);
              }}
              aria-expanded={showCustomRangeForm}
              aria-controls="custom-date-range"
              aria-pressed={rangePreset === "custom"}
              className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
                rangePreset === "custom"
                  ? "bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Custom
            </button>
          </div>

          <Button
            variant="outline"
            size="sm"
            onClick={handleRefreshAll}
            disabled={isRefreshingAny}
            className="border-slate-800 bg-slate-900/80 text-slate-300 hover:text-white"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 mr-1.5 ${isRefreshingAny ? "animate-spin text-emerald-400" : ""}`}
            />
            Refresh
          </Button>
        </div>
      </header>

      {/* Custom Date Form (if selected) */}
      {showCustomRangeForm && (
        <form
          id="custom-date-range"
          onSubmit={handleApplyCustom}
          className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-800 bg-slate-900/50 p-4"
        >
          <div className="flex items-center gap-2 self-center">
            <Calendar className="h-4 w-4 text-emerald-400" />
            <span className="text-sm font-medium text-slate-200">Choose a date range</span>
          </div>
          <label className="grid gap-1 text-xs text-slate-400">
            Start date
            <Input
              type="date"
              value={customStart}
              onChange={(e) => setCustomStart(e.target.value)}
              className="h-9 w-40 border-slate-700 bg-slate-950 text-sm text-slate-200"
            />
          </label>
          <label className="grid gap-1 text-xs text-slate-400">
            End date
            <Input
              type="date"
              value={customEnd}
              onChange={(e) => setCustomEnd(e.target.value)}
              className="h-9 w-40 border-slate-700 bg-slate-950 text-sm text-slate-200"
            />
          </label>
          <div className="flex gap-2">
            <Button type="submit" size="sm" className="h-9 px-4">Apply dates</Button>
            <Button type="button" variant="outline" size="sm" className="h-9" onClick={() => setShowCustomRangeForm(false)}>Cancel</Button>
          </div>
          {dateError && (
            <span role="alert" className="flex items-center gap-1 text-xs text-rose-400">
              <AlertCircle className="w-3.5 h-3.5" />
              {dateError}
            </span>
          )}
        </form>
      )}

      {/* 2. SALES TREND VISUALIZATION (PERIOD-BOUND) */}
      <Card className="border-slate-800 bg-slate-900/80">
        <CardHeader className="pb-4">
          <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <CardTitle className="flex items-center gap-2">
                <TrendingUp className="w-5 h-5 text-emerald-400" />
                Sales performance
              </CardTitle>
              <CardDescription>
                Paid order revenue, fulfilled order profit, and order volume by day.
              </CardDescription>
            </div>
            {salesData && (
              <span className="text-xs text-slate-400">
                {formatDate(salesData.date_from)} – {formatDate(salesData.date_to)}
              </span>
            )}
          </div>
        </CardHeader>
        <CardContent>
          {salesLoading ? (
            <div className="space-y-4">
              <Skeleton className="h-16 rounded-lg bg-slate-900" />
              <Skeleton className="h-64 rounded-xl bg-slate-900" />
            </div>
          ) : salesError || !salesData ? (
            <div className="p-4 border rounded-xl border-rose-900/50 bg-rose-950/20 text-rose-300 text-xs flex items-center justify-between">
              <div className="flex items-center gap-2">
                <AlertCircle className="w-4 h-4 text-rose-400" />
                Failed to load sales time-series data.
              </div>
              <Button size="sm" variant="outline" onClick={() => refetchSales()}>
                Retry
              </Button>
            </div>
          ) : (
            <div className="space-y-5">
              <SalesTrendChart
                days={salesData.days}
                totalRevenue={salesData.total_revenue}
                totalProfit={salesData.total_profit}
                totalOrders={salesData.total_orders}
              />

              {/* Daily Breakdown Table Toggle */}
              {salesData.days.length > 0 && (
                <div className="pt-2 border-t border-slate-800/80">
                  <button
                    onClick={() => setShowDailyTable(!showDailyTable)}
                    className="flex items-center gap-1.5 text-xs text-slate-400 hover:text-slate-200 transition-colors"
                  >
                    {showDailyTable ? (
                      <>
                        <ChevronUp className="w-3.5 h-3.5" />
                        Hide Daily Sales Ledger
                      </>
                    ) : (
                      <>
                        <ChevronDown className="w-3.5 h-3.5" />
                        Show Daily Sales Ledger ({salesData.days.length} days)
                      </>
                    )}
                  </button>

                  {showDailyTable && (
                    <div className="mt-3 overflow-x-auto rounded-lg border border-slate-800">
                      <table className="w-full text-xs text-left">
                        <thead className="text-[11px] uppercase bg-slate-950/70 text-slate-400 border-b border-slate-800">
                          <tr>
                            <th className="px-4 py-2.5 font-medium">Date</th>
                            <th className="px-4 py-2.5 font-medium text-right">Orders</th>
                            <th className="px-4 py-2.5 font-medium text-right">Revenue</th>
                            <th className="px-4 py-2.5 font-medium text-right">Profit</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/60 bg-slate-900/40">
                          {salesData.days.map((d) => (
                            <tr key={d.date} className="hover:bg-slate-800/30">
                              <td className="px-4 py-2 font-mono text-slate-300">{d.date}</td>
                              <td className="px-4 py-2 text-right text-slate-200">
                                {d.orders.toLocaleString()}
                              </td>
                              <td className="px-4 py-2 font-medium text-right text-emerald-400">
                                {formatMoney(d.revenue)}
                              </td>
                              <td
                                className={cn(
                                  "px-4 py-2 font-medium text-right",
                                  (parseFloat(d.profit) || 0) < 0 ? "text-rose-400" : "text-cyan-400"
                                )}
                              >
                                {formatMoney(d.profit)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Lifetime totals are available on demand without competing with the selected-period report. */}
      <details className="group rounded-xl border border-slate-800 bg-slate-900/30">
        <summary className="flex min-h-14 cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 [&::-webkit-details-marker]:hidden">
          <span>
            <span className="block text-sm font-semibold text-slate-200">All-time store totals</span>
            <span className="mt-0.5 block text-xs text-slate-500">Lifetime financial summary and order status breakdown</span>
          </span>
          <ChevronDown className="h-4 w-4 shrink-0 text-slate-400 transition-transform group-open:rotate-180" aria-hidden="true" />
        </summary>
        <div className="space-y-4 border-t border-slate-800 p-4">
      {/* 1. EXECUTIVE OVERVIEW METRICS (ALL TIME) */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-semibold text-slate-200">Financial summary</h2>
            <span className="text-xs text-slate-500">Lifetime · not affected by the date filter</span>
          </div>
          {overview?.generated_at && (
            <span className="text-xs text-slate-500">
              Updated {formatDate(overview.generated_at)}
            </span>
          )}
        </div>

        {overviewLoading ? (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[1, 2, 3, 4].map((i) => (
              <Skeleton key={i} className="h-28 rounded-xl bg-slate-900" />
            ))}
          </div>
        ) : overviewError || !overview ? (
          <div className="p-4 border rounded-xl border-rose-900/50 bg-rose-950/20 text-rose-300 text-xs flex items-center justify-between">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-4 h-4 text-rose-400" />
              Failed to load overview analytics.
            </div>
            <Button size="sm" variant="outline" onClick={() => refetchOverview()}>
              Retry
            </Button>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {/* Gross Revenue */}
            <Card className="border-slate-800 bg-slate-900/80">
              <CardContent className="p-5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-400">Gross Revenue</span>
                  <div className="p-2 border rounded-lg bg-emerald-500/10 border-emerald-500/20 text-emerald-400">
                    <DollarSign className="w-4 h-4" />
                  </div>
                </div>
                <p className="mt-2 text-2xl font-bold tracking-tight text-white">
                  {formatMoney(overview.gross_revenue)}
                </p>
                <p className="mt-1 text-[11px] text-slate-400">
                  Paid orders (Fulfilled + Refund states)
                </p>
              </CardContent>
            </Card>

            {/* Net Revenue */}
            <Card className="border-slate-800 bg-slate-900/80">
              <CardContent className="p-5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-400">Net Revenue</span>
                  <div className="p-2 border rounded-lg bg-emerald-500/10 border-emerald-500/20 text-emerald-400">
                    <Receipt className="w-4 h-4" />
                  </div>
                </div>
                <p className="mt-2 text-2xl font-bold tracking-tight text-white">
                  {formatMoney(overview.net_revenue)}
                </p>
                <p className="mt-1 text-[11px] text-slate-400">
                  Gross minus gateway processing fees
                </p>
              </CardContent>
            </Card>

            {/* Estimated Profit */}
            {(() => {
              const isLoss = (parseFloat(overview.estimated_profit) || 0) < 0;
              return (
                <Card className="border-slate-800 bg-slate-900/80">
                  <CardContent className="p-5">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-medium text-slate-400">Estimated Profit</span>
                      <div
                        className={cn(
                          "p-2 border rounded-lg",
                          isLoss
                            ? "bg-rose-500/10 border-rose-500/20 text-rose-400"
                            : "bg-cyan-500/10 border-cyan-500/20 text-cyan-400"
                        )}
                      >
                        {isLoss ? <TrendingDown className="w-4 h-4" /> : <TrendingUp className="w-4 h-4" />}
                      </div>
                    </div>
                    <p
                      className={cn(
                        "mt-2 text-2xl font-bold tracking-tight",
                        isLoss ? "text-rose-400" : "text-cyan-300"
                      )}
                    >
                      {formatMoney(overview.estimated_profit)}
                    </p>
                    <p className="mt-1 text-[11px] text-slate-400">
                      Fulfilled orders margin snapshot
                    </p>
                  </CardContent>
                </Card>
              );
            })()}

            {/* Supplier Cost */}
            <Card className="border-slate-800 bg-slate-900/80">
              <CardContent className="p-5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-400">Total Supplier Cost</span>
                  <div className="p-2 border rounded-lg bg-slate-800 border-slate-700 text-slate-400">
                    <ShoppingBag className="w-4 h-4" />
                  </div>
                </div>
                <p className="mt-2 text-2xl font-bold tracking-tight text-slate-200">
                  {formatMoney(overview.total_supplier_cost)}
                </p>
                <p className="mt-1 text-[11px] text-slate-400">
                  Direct COGS on fulfilled inventory
                </p>
              </CardContent>
            </Card>
          </div>
        )}
      </div>

      {/* Order Status Breakdown Strip */}
      {overview && (
        <div className="p-4 border rounded-xl border-slate-800 bg-slate-900/60">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <div className="flex items-center gap-2">
              <PieChart className="w-4 h-4 text-slate-400" />
              <span className="text-xs font-semibold text-slate-300">
                Order Lifecycle Distribution
              </span>
              <span className="text-xs text-slate-500">
                ({overview.total_orders.toLocaleString()} total orders)
              </span>
            </div>
            <Link
              href="/orders"
              className="flex items-center gap-1 text-xs text-emerald-400 hover:text-emerald-300"
            >
              View Orders Table <ExternalLink className="w-3 h-3" />
            </Link>
          </div>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            <div className="p-2.5 rounded-lg bg-emerald-950/30 border border-emerald-800/40">
              <p className="text-[11px] text-emerald-400 font-medium">Completed</p>
              <p className="text-lg font-bold text-white">
                {overview.completed_orders.toLocaleString()}
              </p>
            </div>
            <div className="p-2.5 rounded-lg bg-amber-950/30 border border-amber-800/40">
              <p className="text-[11px] text-amber-400 font-medium">Pending / Processing</p>
              <p className="text-lg font-bold text-white">
                {overview.pending_orders.toLocaleString()}
              </p>
            </div>
            <div className="p-2.5 rounded-lg bg-rose-950/30 border border-rose-800/40">
              <p className="text-[11px] text-rose-400 font-medium">Cancelled</p>
              <p className="text-lg font-bold text-white">
                {overview.cancelled_orders.toLocaleString()}
              </p>
            </div>
            <div className="p-2.5 rounded-lg bg-red-950/40 border border-red-800/50">
              <p className="text-[11px] text-red-400 font-medium">Failed</p>
              <p className="text-lg font-bold text-white">
                {overview.failed_orders.toLocaleString()}
              </p>
            </div>
            <div className="p-2.5 rounded-lg bg-purple-950/30 border border-purple-800/40">
              <p className="text-[11px] text-purple-400 font-medium">Refunded</p>
              <p className="text-lg font-bold text-white">
                {overview.refunded_orders.toLocaleString()}
              </p>
            </div>
          </div>
        </div>
      )}

        </div>
      </details>

      {/* 3. PRODUCT & CUSTOMER METRICS ROW */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* TOP PRODUCTS BY REVENUE */}
        <Card className="border-slate-800 bg-slate-900/80">
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Award className="w-4 h-4 text-emerald-400" />
                  Top Products by Revenue
                </CardTitle>
                <CardDescription>
                  All-time fulfilled sales · not affected by the date filter
                </CardDescription>
              </div>
              <Badge variant="info">Top 5</Badge>
            </div>
          </CardHeader>
          <CardContent className="p-0">
            {productsLoading ? (
              <div className="p-5 space-y-3">
                {[1, 2, 3, 4, 5].map((i) => (
                  <Skeleton key={i} className="h-10 rounded-lg bg-slate-900" />
                ))}
              </div>
            ) : productsError || !productsData ? (
              <div className="p-5 text-xs text-rose-300">
                Failed to load top product analytics.
              </div>
            ) : productsData.top_products.length === 0 ? (
              <div className="p-8 text-center text-slate-500 text-xs">
                No fulfilled product orders recorded yet.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs text-left">
                  <thead className="text-[11px] uppercase bg-slate-950/60 text-slate-400 border-y border-slate-800">
                    <tr>
                      <th className="px-4 py-2.5 font-medium">Rank</th>
                      <th className="px-4 py-2.5 font-medium">Product</th>
                      <th className="px-4 py-2.5 font-medium text-right">Units</th>
                      <th className="px-4 py-2.5 font-medium text-right">Revenue</th>
                      <th className="px-4 py-2.5 font-medium text-right">Profit</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {productsData.top_products.map((p, idx) => (
                      <tr key={p.product_id} className="hover:bg-slate-800/30 transition-colors">
                        <td className="px-4 py-3 font-bold text-slate-500">#{idx + 1}</td>
                        <td className="px-4 py-3">
                          <Link
                            href={`/products`}
                            className="font-medium text-slate-200 hover:text-emerald-400 transition-colors line-clamp-1"
                          >
                            {p.product_name || `Product #${p.product_id}`}
                          </Link>
                          <span className="text-[11px] text-slate-500">
                            {p.order_count} orders
                          </span>
                        </td>
                        <td className="px-4 py-3 text-right font-mono text-slate-300">
                          {p.units_sold.toLocaleString()}
                        </td>
                        <td className="px-4 py-3 text-right font-semibold text-emerald-400">
                          {formatMoney(p.revenue)}
                        </td>
                        <td
                          className={cn(
                            "px-4 py-3 text-right font-medium",
                            (parseFloat(p.profit) || 0) < 0 ? "text-rose-400" : "text-cyan-400"
                          )}
                        >
                          {formatMoney(p.profit)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardContent>
        </Card>

        {/* CUSTOMER ANALYTICS & COHORTS */}
        <Card className="border-slate-800 bg-slate-900/80">
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <Users className="w-4 h-4 text-purple-400" />
                  Customers
                </CardTitle>
                <CardDescription>
                  Lifetime customer totals plus activity in the selected period
                </CardDescription>
              </div>
              <Link
                href="/customers"
                className="flex items-center gap-1 text-xs text-purple-400 hover:text-purple-300"
              >
                Directory <ExternalLink className="w-3 h-3" />
              </Link>
            </div>
          </CardHeader>
          <CardContent>
            {customersLoading ? (
              <div className="space-y-3">
                <Skeleton className="h-20 rounded-lg bg-slate-900" />
                <Skeleton className="h-20 rounded-lg bg-slate-900" />
              </div>
            ) : customersError || !customersData ? (
              <div className="p-4 border rounded-xl border-rose-900/50 bg-rose-950/20 text-rose-300 text-xs flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <AlertCircle className="w-4 h-4 text-rose-400" />
                  Failed to load customer analytics.
                </div>
                <Button size="sm" variant="outline" onClick={() => refetchCustomers()}>
                  Retry
                </Button>
              </div>
            ) : (
              <div className="space-y-4">
                <div className="grid grid-cols-2 gap-3">
                  <div className="p-3.5 border rounded-xl border-slate-800 bg-slate-950/50">
                    <div className="flex items-center justify-between">
                      <span className="text-xs text-slate-400">Registered customers</span>
                      <Users className="w-4 h-4 text-slate-500" />
                    </div>
                    <p className="mt-1 text-xl font-bold text-white">
                      {customersData.total_customers.toLocaleString()}
                    </p>
                    <p className="text-[11px] text-slate-500">All-time total</p>
                  </div>

                  <div className="p-3.5 border rounded-xl border-slate-800 bg-slate-950/50">
                    <div className="flex items-center justify-between">
                      <span className="text-xs text-slate-400">Avg. Order Value</span>
                      <DollarSign className="w-4 h-4 text-emerald-400" />
                    </div>
                    <p className="mt-1 text-xl font-bold text-emerald-300">
                      {formatMoney(customersData.average_order_value)}
                    </p>
                    <p className="text-[11px] text-slate-500">All-time fulfilled orders</p>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="p-3.5 border rounded-xl border-slate-800 bg-slate-950/50">
                    <div className="flex items-center justify-between">
                      <span className="text-xs text-slate-400">Active Buyers</span>
                      <UserCheck className="w-4 h-4 text-emerald-400" />
                    </div>
                    <p className="mt-1 text-xl font-bold text-white">
                      {customersData.active_customers.toLocaleString()}
                    </p>
                    <p className="text-[11px] text-slate-500">At least one · selected period</p>
                  </div>

                  <div className="p-3.5 border rounded-xl border-slate-800 bg-slate-950/50">
                    <div className="flex items-center justify-between">
                      <span className="text-xs text-slate-400">Repeat Buyers</span>
                      <Award className="w-4 h-4 text-cyan-400" />
                    </div>
                    <p className="mt-1 text-xl font-bold text-cyan-300">
                      {customersData.repeat_customers.toLocaleString()}
                    </p>
                    <p className="text-[11px] text-slate-500">More than one · selected period</p>
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3.5">
                    <div className="flex items-center gap-2 text-xs text-slate-400">
                      <UserPlus className="h-3.5 w-3.5 text-purple-400" />New customers · 7 days
                    </div>
                    <p className="mt-1 text-xl font-bold text-white">{customersData.new_customers_last_7d.toLocaleString()}</p>
                    <p className="text-[11px] text-slate-500">Rolling window</p>
                  </div>
                  <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3.5">
                    <div className="flex items-center gap-2 text-xs text-slate-400">
                      <UserPlus className="h-3.5 w-3.5 text-purple-400" />New customers · 30 days
                    </div>
                    <p className="mt-1 text-xl font-bold text-white">{customersData.new_customers_last_30d.toLocaleString()}</p>
                    <p className="text-[11px] text-slate-500">Rolling window</p>
                  </div>
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      <details className="group rounded-xl border border-slate-800 bg-slate-900/30">
        <summary className="flex min-h-14 cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 [&::-webkit-details-marker]:hidden">
          <span>
            <span className="block text-sm font-semibold text-slate-200">Supplier balances</span>
            <span className="mt-0.5 block text-xs text-slate-500">Live wallets and automated purchasing capacity</span>
          </span>
          <ChevronDown className="h-4 w-4 shrink-0 text-slate-400 transition-transform group-open:rotate-180" aria-hidden="true" />
        </summary>
        <div className="border-t border-slate-800 p-4">
          <ResourceBotWallets />
        </div>
      </details>

      <details className="group rounded-xl border border-slate-800 bg-slate-900/30">
        <summary className="flex min-h-14 cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 [&::-webkit-details-marker]:hidden">
          <span>
            <span className="block text-sm font-semibold text-slate-200">Metric definitions</span>
            <span className="mt-0.5 block text-xs text-slate-500">What the reporting periods include</span>
          </span>
          <ChevronDown className="h-4 w-4 shrink-0 text-slate-400 transition-transform group-open:rotate-180" aria-hidden="true" />
        </summary>
        <div className="space-y-2 border-t border-slate-800 p-4 text-sm text-slate-400">
          <p className="flex items-start gap-2"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" /><span>Sales revenue and paid order totals follow the selected date range. Profit and supplier cost are counted only for fulfilled orders.</span></p>
          <p>All-time store totals and top product rankings do not change with the date filter. New customer counts use rolling 7-day and 30-day windows.</p>
        </div>
      </details>
    </div>
  );
}
