"use client";

import React from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  getAnalyticsOverview,
  getSalesAnalytics,
  getProductsAnalytics,
} from "@/lib/api/analytics";
import { ApiError } from "@/lib/api/client";
import { cn, formatMoney } from "@/lib/utils";
import { useAuth } from "@/context/AuthContext";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Skeleton } from "@/components/ui/Skeleton";
import { Alert } from "@/components/ui/Alert";
import { ResourceBotWallets } from "@/components/providers/ResourceBotWallets";
import {
  DollarSign,
  ShoppingCart,
  Users,
  TrendingUp,
  TrendingDown,
  Package,
  ArrowRight,
  ShieldCheck,
  RefreshCw,
  AlertTriangle,
  Calendar,
} from "lucide-react";

export default function DashboardOverviewPage() {
  const { user } = useAuth();

  // 1. Fetch Analytics Overview Metrics
  const {
    data: overview,
    isLoading: isOverviewLoading,
    isError: isOverviewError,
    error: overviewError,
    refetch: refetchOverview,
  } = useQuery({
    queryKey: ["analytics", "overview"],
    queryFn: getAnalyticsOverview,
  });

  // 2. Fetch 30-day Sales Time Series
  const {
    data: salesData,
    isLoading: isSalesLoading,
    isError: isSalesError,
    refetch: refetchSales,
  } = useQuery({
    queryKey: ["analytics", "sales"],
    queryFn: () => getSalesAnalytics(),
  });

  // 3. Fetch Top Products by revenue
  const {
    data: topProductsData,
    isLoading: isProductsLoading,
    isError: isProductsError,
    refetch: refetchTopProducts,
  } = useQuery({
    queryKey: ["analytics", "products", 5],
    queryFn: () => getProductsAnalytics(5),
  });

  const handleRetryAll = () => {
    refetchOverview();
    refetchSales();
    refetchTopProducts();
  };

  return (
    <div className="space-y-8">
      {/* Header Banner */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-6 rounded-2xl bg-gradient-to-r from-slate-900 via-slate-900 to-emerald-950/30 border border-slate-800 shadow-xl">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
              Operations Command Center
            </span>
            <Badge variant="success">Live Backend Data</Badge>
          </div>
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-white">
            Welcome back, {user?.username || "Administrator"}
          </h1>
          <p className="text-xs sm:text-sm text-slate-400">
            Real-time commerce overview, store revenue, order volume, and catalog performance.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <div className="px-3.5 py-2 rounded-xl bg-slate-950/80 border border-slate-800 text-xs flex items-center gap-2.5">
            <ShieldCheck className="w-4 h-4 text-emerald-400" />
            <div className="text-left">
              <span className="text-slate-400 block text-[10px]">Session Status</span>
              <span className="text-slate-200 font-medium">HttpOnly Authenticated</span>
            </div>
          </div>
        </div>
      </div>

      {/* Overview API Error Banner */}
      {isOverviewError && (
        <Alert variant="error">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 w-full">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
              <span>
                {(overviewError as ApiError)?.message || "Failed to load live overview metrics."}
              </span>
            </div>
            <Button variant="outline" size="sm" onClick={handleRetryAll} className="gap-1.5 shrink-0">
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Retry</span>
            </Button>
          </div>
        </Alert>
      )}

      {/* RESOURCE BOT WALLETS (SUPPLIER BALANCES) */}
      <ResourceBotWallets />

      {/* METRIC CARDS GRID */}
      {isOverviewLoading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <Skeleton className="h-32 rounded-2xl" />
          <Skeleton className="h-32 rounded-2xl" />
          <Skeleton className="h-32 rounded-2xl" />
          <Skeleton className="h-32 rounded-2xl" />
        </div>
      ) : overview ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {/* Card 1: Gross Revenue */}
          <Card className="border-slate-800/80 bg-slate-900/80 shadow-xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-400">Gross Revenue</span>
              <div className="w-8 h-8 rounded-lg bg-emerald-950/60 border border-emerald-800/40 flex items-center justify-center text-emerald-400">
                <DollarSign className="w-4 h-4" />
              </div>
            </div>
            <div>
              <div className="text-2xl font-bold text-white tracking-tight">
                {formatMoney(overview.gross_revenue, "EGP")}
              </div>
              <p className="text-[11px] text-slate-400 mt-1">
                Net: {formatMoney(overview.net_revenue, "EGP")} (after gateway fees)
              </p>
            </div>
          </Card>

          {/* Card 2: Estimated Profit */}
          {(() => {
            const isLoss = parseFloat(overview.estimated_profit || "0") < 0;
            return (
              <Card className="border-slate-800/80 bg-slate-900/80 shadow-xl p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-slate-400">Estimated Profit</span>
                  <div
                    className={cn(
                      "w-8 h-8 rounded-lg flex items-center justify-center border",
                      isLoss
                        ? "bg-rose-950/60 border-rose-800/40 text-rose-400"
                        : "bg-emerald-950/60 border-emerald-800/40 text-emerald-400"
                    )}
                  >
                    {isLoss ? <TrendingDown className="w-4 h-4" /> : <TrendingUp className="w-4 h-4" />}
                  </div>
                </div>
                <div>
                  <div
                    className={cn(
                      "text-2xl font-bold tracking-tight",
                      isLoss ? "text-rose-400" : "text-emerald-400"
                    )}
                  >
                    {formatMoney(overview.estimated_profit, "EGP")}
                  </div>
                  <p className="text-[11px] text-slate-400 mt-1">
                    Supplier Cost: {formatMoney(overview.total_supplier_cost, "EGP")}
                  </p>
                </div>
              </Card>
            );
          })()}

          {/* Card 3: Total Orders */}
          <Card className="border-slate-800/80 bg-slate-900/80 shadow-xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-400">Total Orders</span>
              <div className="w-8 h-8 rounded-lg bg-slate-800 flex items-center justify-center text-slate-300">
                <ShoppingCart className="w-4 h-4" />
              </div>
            </div>
            <div>
              <div className="text-2xl font-bold text-white tracking-tight">
                {overview.total_orders.toLocaleString()}
              </div>
              <div className="flex items-center gap-1.5 flex-wrap mt-1">
                <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-950/60 text-emerald-400 border border-emerald-800/40">
                  {overview.completed_orders} Fulfilled
                </span>
                {overview.pending_orders > 0 && (
                  <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-950/60 text-amber-400 border border-amber-800/40">
                    {overview.pending_orders} Pending
                  </span>
                )}
                {overview.cancelled_orders > 0 && (
                  <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-slate-800 text-slate-400">
                    {overview.cancelled_orders} Cancelled
                  </span>
                )}
              </div>
            </div>
          </Card>

          {/* Card 4: Customers */}
          <Card className="border-slate-800/80 bg-slate-900/80 shadow-xl p-5 space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-400">Customers</span>
              <div className="w-8 h-8 rounded-lg bg-slate-800 flex items-center justify-center text-slate-300">
                <Users className="w-4 h-4" />
              </div>
            </div>
            <div>
              <div className="text-2xl font-bold text-white tracking-tight">
                {overview.total_customers.toLocaleString()}
              </div>
              <p className="text-[11px] text-slate-400 mt-1">
                {overview.active_customers} active buyers • {overview.new_customers_last_30d} new (30d)
              </p>
            </div>
          </Card>
        </div>
      ) : null}

      {/* TWO COLUMN ANALYTICS BREAKDOWN */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Left 2 Columns: 30-Day Sales Overview */}
        <div className="lg:col-span-2 space-y-4">
          <Card className="border-slate-800/80 bg-slate-900/70 shadow-xl">
            <CardHeader className="border-b border-slate-800 pb-4">
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle className="text-sm font-semibold text-white flex items-center gap-2">
                    <Calendar className="w-4 h-4 text-emerald-400" />
                    <span>30-Day Sales Overview</span>
                  </CardTitle>
                  <CardDescription className="text-xs text-slate-400">
                    Aggregated daily order volume, revenue, and profit from fulfilled orders
                  </CardDescription>
                </div>
                {salesData && (
                  <div className="text-right">
                    <span className="text-xs font-semibold text-emerald-400 block">
                      {formatMoney(salesData.total_revenue, "EGP")}
                    </span>
                    <span className="text-[10px] text-slate-500">
                      {salesData.total_orders} orders in period
                    </span>
                  </div>
                )}
              </div>
            </CardHeader>

            <CardContent className="pt-4">
              {isSalesLoading ? (
                <div className="space-y-3">
                  <Skeleton className="h-8 w-full rounded-xl" />
                  <Skeleton className="h-8 w-full rounded-xl" />
                  <Skeleton className="h-8 w-full rounded-xl" />
                </div>
              ) : isSalesError ? (
                <div className="p-4 rounded-xl bg-red-950/20 text-xs text-red-300 flex justify-between items-center">
                  <span>Failed to load daily sales history.</span>
                  <Button variant="ghost" size="sm" onClick={() => refetchSales()}>Retry</Button>
                </div>
              ) : !salesData || salesData.days.length === 0 ? (
                <div className="text-center py-8 text-xs text-slate-500">
                  No orders recorded in the last 30 days.
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-950/40 text-slate-400 uppercase text-[10px] tracking-wider border-b border-slate-800">
                      <tr>
                        <th className="px-4 py-2.5 font-medium">Date (UTC)</th>
                        <th className="px-4 py-2.5 font-medium text-center">Orders</th>
                        <th className="px-4 py-2.5 font-medium text-right">Revenue</th>
                        <th className="px-4 py-2.5 font-medium text-right">Profit</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/50 text-slate-300">
                      {salesData.days.slice(-10).reverse().map((day) => (
                        <tr key={day.date} className="hover:bg-slate-800/20">
                          <td className="px-4 py-2.5 font-mono text-slate-300">{day.date}</td>
                          <td className="px-4 py-2.5 text-center font-semibold text-slate-200">
                            {day.orders}
                          </td>
                          <td className="px-4 py-2.5 text-right font-medium text-emerald-400">
                            {formatMoney(day.revenue, "EGP")}
                          </td>
                          <td
                            className={cn(
                              "px-4 py-2.5 text-right font-medium",
                              parseFloat(day.profit || "0") < 0
                                ? "text-rose-400"
                                : "text-slate-200"
                            )}
                          >
                            {formatMoney(day.profit, "EGP")}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </CardContent>
          </Card>
        </div>

        {/* Right 1 Column: Top Fulfilled Products */}
        <div className="space-y-4">
          <Card className="border-slate-800/80 bg-slate-900/70 shadow-xl">
            <CardHeader className="border-b border-slate-800 pb-4">
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle className="text-sm font-semibold text-white flex items-center gap-2">
                    <Package className="w-4 h-4 text-emerald-400" />
                    <span>Top Products</span>
                  </CardTitle>
                  <CardDescription className="text-xs text-slate-400">
                    Highest revenue fulfilled products
                  </CardDescription>
                </div>
                <Link href="/products" className="text-xs text-emerald-400 hover:text-emerald-300 flex items-center gap-0.5">
                  <span>Catalog</span>
                  <ArrowRight className="w-3 h-3" />
                </Link>
              </div>
            </CardHeader>

            <CardContent className="pt-4">
              {isProductsLoading ? (
                <div className="space-y-3">
                  <Skeleton className="h-10 w-full rounded-xl" />
                  <Skeleton className="h-10 w-full rounded-xl" />
                  <Skeleton className="h-10 w-full rounded-xl" />
                </div>
              ) : isProductsError ? (
                <div className="p-4 rounded-xl bg-red-950/20 text-xs text-red-300 flex justify-between items-center">
                  <span>Failed to load top products.</span>
                  <Button variant="ghost" size="sm" onClick={() => refetchTopProducts()}>Retry</Button>
                </div>
              ) : !topProductsData || topProductsData.top_products.length === 0 ? (
                <div className="text-center py-8 text-xs text-slate-500">
                  No fulfilled product sales recorded yet.
                </div>
              ) : (
                <div className="space-y-3">
                  {topProductsData.top_products.map((item, index) => (
                    <div
                      key={item.product_id}
                      className="p-3 rounded-xl bg-slate-950/50 border border-slate-800/70 flex items-center justify-between gap-3 text-xs"
                    >
                      <div className="space-y-0.5 min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="text-[10px] font-mono text-slate-500">#{index + 1}</span>
                          <Link
                            href={`/products/${item.product_id}`}
                            className="font-medium text-slate-200 hover:text-emerald-400 truncate block transition-colors"
                          >
                            {item.product_name || `Product #${item.product_id}`}
                          </Link>
                        </div>
                        <span className="text-[11px] text-slate-400 block">
                          {item.units_sold} units • {item.order_count} orders
                        </span>
                      </div>

                      <div className="text-right shrink-0">
                        <span className="font-semibold text-emerald-400 block">
                          {formatMoney(item.revenue, "EGP")}
                        </span>
                        <span className="text-[10px] text-slate-400 block">
                          Profit: {formatMoney(item.profit, "EGP")}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
