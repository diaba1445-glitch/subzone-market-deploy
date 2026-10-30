"use client";

import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getAnalyticsOverview,
  getSalesAnalytics,
  getProductsAnalytics,
} from "@/lib/api/analytics";
import { getOrders } from "@/lib/api/orders";
import { getProviderWallets } from "@/lib/api/providers";
import { getPendingApprovalsCount } from "@/lib/api/approvals";
import { getPendingDraftsCount } from "@/lib/api/broadcast";
import { DashboardHeader } from "@/components/dashboard/DashboardHeader";
import { PrimaryKpiCards, PrimaryKpiData } from "@/components/dashboard/PrimaryKpiCards";
import { AttentionItem, NeedsAttentionSection } from "@/components/dashboard/NeedsAttentionSection";
import { QuickActionsBar } from "@/components/dashboard/QuickActionsBar";
import { RecentOrdersCard } from "@/components/dashboard/RecentOrdersCard";
import { CompactProviderStatus } from "@/components/dashboard/CompactProviderStatus";
import { SalesPerformanceCard } from "@/components/dashboard/SalesPerformanceCard";
import { TopProductsCard } from "@/components/dashboard/TopProductsCard";

export default function DashboardOverviewPage() {
  const queryClient = useQueryClient();
  const [rangeDays, setRangeDays] = useState<number>(30);
  const [isManualRefreshingWallets, setIsManualRefreshingWallets] = useState(false);

  // 1. Fetch Analytics Overview Metrics
  const {
    data: overview,
    isLoading: isOverviewLoading,
    isError: isOverviewError,
    refetch: refetchOverview,
    isFetching: isOverviewFetching,
  } = useQuery({
    queryKey: ["analytics", "overview"],
    queryFn: getAnalyticsOverview,
  });

  // 2. Fetch Sales Time Series based on rangeDays
  const {
    data: salesData,
    isLoading: isSalesLoading,
    isError: isSalesError,
    refetch: refetchSales,
    isFetching: isSalesFetching,
  } = useQuery({
    queryKey: ["analytics", "sales", rangeDays],
    queryFn: () => {
      const dateFrom = new Date(Date.now() - rangeDays * 86400000).toISOString();
      return getSalesAnalytics({ date_from: dateFrom });
    },
  });

  // 3. Fetch Top 5 Products by revenue
  const {
    data: topProductsData,
    isLoading: isProductsLoading,
    isError: isProductsError,
    refetch: refetchTopProducts,
    isFetching: isProductsFetching,
  } = useQuery({
    queryKey: ["analytics", "products", 5],
    queryFn: () => getProductsAnalytics(5),
  });

  // 4. Fetch 6 Latest Recent Orders
  const {
    data: ordersData,
    isLoading: isOrdersLoading,
    isError: isOrdersError,
    refetch: refetchOrders,
    isFetching: isOrdersFetching,
  } = useQuery({
    queryKey: ["orders", "recent", 6],
    queryFn: () =>
      getOrders({
        page: 1,
        page_size: 6,
        sort_by: "created_at",
        sort_dir: "desc",
      }),
  });

  // 5. Fetch Provider Wallets
  const {
    data: walletsData,
    isLoading: isWalletsLoading,
    isError: isWalletsError,
    isFetching: isWalletsFetching,
  } = useQuery({
    queryKey: ["providers", "wallets"],
    queryFn: () => getProviderWallets(false),
    staleTime: 30 * 1000,
  });

  // 6. Fetch Pending Catalog Approvals Count
  const {
    data: approvalsCountData,
    isLoading: isApprovalsLoading,
    isError: isApprovalsError,
    refetch: refetchApprovals,
    isFetching: isApprovalsFetching,
  } = useQuery({
    queryKey: ["approvalsCount"],
    queryFn: () => getPendingApprovalsCount(),
    refetchInterval: 15000,
  });

  // 7. Fetch Pending Broadcast Drafts Count
  const {
    data: broadcastCountData,
    isLoading: isBroadcastsLoading,
    isError: isBroadcastsError,
    refetch: refetchBroadcasts,
    isFetching: isBroadcastsFetching,
  } = useQuery({
    queryKey: ["broadcastPendingCount"],
    queryFn: () => getPendingDraftsCount(),
    refetchInterval: 15000,
  });

  // Manual provider wallets refresh
  const handleManualWalletRefresh = async () => {
    setIsManualRefreshingWallets(true);
    try {
      await queryClient.fetchQuery({
        queryKey: ["providers", "wallets"],
        queryFn: () => getProviderWallets(true),
      });
    } finally {
      setIsManualRefreshingWallets(false);
    }
  };

  // Global "Refresh All" action
  const isGlobalRefreshing =
    isOverviewFetching ||
    isSalesFetching ||
    isProductsFetching ||
    isOrdersFetching ||
    isWalletsFetching ||
    isApprovalsFetching ||
    isBroadcastsFetching ||
    isManualRefreshingWallets;

  const handleRefreshAll = () => {
    refetchOverview();
    refetchSales();
    refetchTopProducts();
    refetchOrders();
    // Force live supplier balances on manual Refresh All action
    handleManualWalletRefresh();
    refetchApprovals();
    refetchBroadcasts();
  };

  // UTC Date Calculations
  const now = new Date();
  const todayUtc = now.toISOString().split("T")[0];
  const yesterday = new Date(now.getTime() - 86400000);
  const yesterdayUtc = yesterday.toISOString().split("T")[0];
  const formattedToday = now.toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });

  // Extract Today & Yesterday metrics from live sales data
  const todaySales = salesData?.days?.find((d) => d.date === todayUtc);
  const yesterdaySales = salesData?.days?.find((d) => d.date === yesterdayUtc);

  const todayRevenue = parseFloat(todaySales?.revenue || "0");
  const todayProfit = parseFloat(todaySales?.profit || "0");
  const todayOrders = todaySales?.orders || 0;
  const yesterdayRevenue = yesterdaySales
    ? parseFloat(yesterdaySales.revenue || "0")
    : undefined;
  const yesterdayProfit = yesterdaySales
    ? parseFloat(yesterdaySales.profit || "0")
    : undefined;

  // Operational Attention Items
  const pendingApprovalsCount = approvalsCountData?.pending_count || 0;
  const pendingOrdersCount = overview?.pending_orders || 0;
  const failedOrdersCount = overview?.failed_orders || 0;
  const providerErrorsCount =
    walletsData?.wallets?.filter((w) => w.status === "error").length || 0;
  const lowBalanceCount =
    walletsData?.wallets?.filter(
      (w) =>
        w.status === "ok" &&
        ((w.balance_egp !== null &&
          w.balance_egp !== undefined &&
          Number(w.balance_egp) < 500) ||
          (walletIsLowUsd(w.currency, w.balance)))
    ).length || 0;
  const pendingBroadcastsCount = broadcastCountData?.pending_count || 0;

  function walletIsLowUsd(currency: string | null, balance: number | string | null): boolean {
    if (balance === null || balance === undefined) return false;
    const num = typeof balance === "string" ? parseFloat(balance) : balance;
    if (isNaN(num)) return false;
    if (currency === "USDT" || currency === "USD") {
      return num < 10;
    }
    return false;
  }

  const attentionItems: AttentionItem[] = [
    {
      id: "failed-orders",
      count: failedOrdersCount,
      title: "Failed orders",
      description: "Review payment or fulfillment failures.",
      severity: "danger",
      actionLabel: "Open orders",
      href: "/orders?status=FAILED",
    },
    {
      id: "pending-orders",
      count: pendingOrdersCount,
      title: "Orders in progress",
      description: "Check orders awaiting payment or delivery.",
      severity: "warning",
      actionLabel: "Open orders",
      href: "/orders",
    },
    {
      id: "provider-errors",
      count: providerErrorsCount,
      title: "Provider connection errors",
      description: "Supplier wallet checks need attention.",
      severity: "danger",
      actionLabel: "Check health",
      href: "#provider-status",
    },
    {
      id: "low-balances",
      count: lowBalanceCount,
      title: "Low provider balances",
      description: "Automated purchasing capacity is running low.",
      severity: "warning",
      actionLabel: "Check balances",
      href: "#provider-status",
    },
    {
      id: "catalog-approvals",
      count: pendingApprovalsCount,
      title: "Catalog approvals",
      description: "Product changes are waiting for review.",
      severity: "warning",
      actionLabel: "Review",
      href: "/approvals",
    },
    {
      id: "broadcast-drafts",
      count: pendingBroadcastsCount,
      title: "Broadcast drafts",
      description: "Draft messages are waiting for an action.",
      severity: "info",
      actionLabel: "Review",
      href: "/broadcast",
    },
  ];

  // Keep the first row scoped to the same day and the same sales endpoint.
  const kpiData: PrimaryKpiData | null = salesData
    ? {
        todayRevenue,
        todayProfit,
        todayOrders,
        yesterdayRevenue,
        yesterdayProfit,
      }
    : null;

  return (
    <div className="space-y-4 sm:space-y-5">
      {/* 1. COMPACT DASHBOARD HEADER */}
      <DashboardHeader
        currentDateStr={formattedToday}
        isRefreshing={isGlobalRefreshing}
        onRefreshAll={handleRefreshAll}
      />

      {/* Daily metrics use one period and one data source. */}
      <PrimaryKpiCards
        data={kpiData}
        isLoading={isSalesLoading}
        isError={isSalesError}
        onRetry={refetchSales}
      />

      <NeedsAttentionSection
        items={attentionItems}
        isLoading={isOverviewLoading || isWalletsLoading || isApprovalsLoading || isBroadcastsLoading}
        isIncomplete={isOverviewError || isWalletsError || isApprovalsError || isBroadcastsError}
      />

      <QuickActionsBar
        pendingApprovalsCount={pendingApprovalsCount}
        pendingBroadcastsCount={pendingBroadcastsCount}
      />

      {/* Live work and supplier capacity */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Left 65%: Recent Orders Table */}
        <div className="lg:col-span-7 xl:col-span-8">
          <RecentOrdersCard
            orders={ordersData?.items || []}
            totalOrders={overview?.total_orders ?? ordersData?.total ?? 0}
            failedOrdersCount={overview?.failed_orders || 0}
            isLoading={isOrdersLoading}
            isError={isOrdersError}
            onRetry={() => refetchOrders()}
          />
        </div>

        {/* Right 35%: Compact Provider Status Table */}
        <div id="provider-status" className="lg:col-span-5 xl:col-span-4">
          <CompactProviderStatus
            wallets={walletsData?.wallets || []}
            isLoading={isWalletsLoading}
            isRefreshing={isManualRefreshingWallets || isWalletsFetching}
            isError={isWalletsError}
            onRefresh={handleManualWalletRefresh}
          />
        </div>
      </div>

      {/* 6. SECONDARY ANALYTICS & CATALOG: SALES PERFORMANCE (65%) + TOP PRODUCTS (35%) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Left: Sales Performance with 7D/30D/90D Range Control */}
        <div className="lg:col-span-7 xl:col-span-8">
          <SalesPerformanceCard
            salesData={salesData || null}
            rangeDays={rangeDays}
            onRangeChange={setRangeDays}
            isLoading={isSalesLoading}
            isError={isSalesError}
            onRetry={() => refetchSales()}
          />
        </div>

        {/* Right: Top Products Ranking */}
        <div className="lg:col-span-5 xl:col-span-4">
          <TopProductsCard
            products={topProductsData?.top_products || []}
            isLoading={isProductsLoading}
            isError={isProductsError}
            onRetry={() => refetchTopProducts()}
          />
        </div>
      </div>
    </div>
  );
}
