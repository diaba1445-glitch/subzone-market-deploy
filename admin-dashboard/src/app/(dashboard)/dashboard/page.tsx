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
import {
  NeedsAttentionSection,
  AttentionItem,
} from "@/components/dashboard/NeedsAttentionSection";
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
    refetch: refetchWallets,
    isFetching: isWalletsFetching,
  } = useQuery({
    queryKey: ["providers", "wallets"],
    queryFn: () => getProviderWallets(false),
    staleTime: 30 * 1000,
  });

  // 6. Fetch Pending Catalog Approvals Count
  const {
    data: approvalsCountData,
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
  const yesterday = new Date(Date.now() - 86400000);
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

  const actionRequiredCount =
    pendingApprovalsCount +
    pendingOrdersCount +
    failedOrdersCount +
    providerErrorsCount +
    lowBalanceCount +
    pendingBroadcastsCount;

  // Formatted KPI payload
  const kpiData: PrimaryKpiData | null = overview
    ? {
        todayRevenue,
        todayProfit,
        todayOrders,
        yesterdayRevenue,
        yesterdayProfit,
        totalOrders: overview.total_orders,
        completedOrders: overview.completed_orders,
        pendingOrders: overview.pending_orders,
        failedOrders: overview.failed_orders,
        grossRevenueStore: overview.gross_revenue,
        netRevenueStore: overview.net_revenue,
        actionRequiredCount,
        pendingApprovalsCount,
        providerErrorsCount,
        lowBalanceCount,
      }
    : null;

  // Build Attention Items list in operational severity priority:
  // 1. Provider Disconnected (danger)
  // 2. Failed Orders (danger)
  // 3. Pending Orders (warning)
  // 4. Low Supplier Balance (warning)
  // 5. Pending Catalog Approvals (warning)
  // 6. Pending Broadcast Drafts (info)
  const attentionItems: AttentionItem[] = [
    {
      id: "provider_errors",
      count: providerErrorsCount,
      title: "Provider API Disconnected",
      description: "Supplier bot connection failed or timed out",
      severity: "danger",
      actionLabel: "Check Wallets →",
      href: "#provider-status",
      onClick: () => {
        const el = document.getElementById("provider-status");
        if (el) el.scrollIntoView({ behavior: "smooth" });
      },
    },
    {
      id: "failed_orders",
      count: failedOrdersCount,
      title: "Failed Orders",
      description: "Orders requiring inspection or retry",
      severity: "danger",
      actionLabel: "Inspect →",
      href: "/orders?status=FAILED",
    },
    {
      id: "pending_orders",
      count: pendingOrdersCount,
      title: "Pending Orders",
      description: "Orders in payment or fulfillment workflow",
      severity: "warning",
      actionLabel: "View Orders →",
      href: "/orders",
    },
    {
      id: "low_balances",
      count: lowBalanceCount,
      title: "Low Supplier Balance",
      description: "Insufficient balance for automated dispatches",
      severity: "warning",
      actionLabel: "Review →",
      href: "#provider-status",
      onClick: () => {
        const el = document.getElementById("provider-status");
        if (el) el.scrollIntoView({ behavior: "smooth" });
      },
    },
    {
      id: "approvals",
      count: pendingApprovalsCount,
      title: "Pending Catalog Approvals",
      description: "Supplier catalog changes waiting for review",
      severity: "warning",
      actionLabel: "Review →",
      href: "/approvals",
    },
    {
      id: "broadcast_drafts",
      count: pendingBroadcastsCount,
      title: "Pending Broadcast Drafts",
      description: "Automated event announcements waiting for approval",
      severity: "info",
      actionLabel: "Review Drafts →",
      href: "/broadcast",
    },
  ];

  const handleScrollToNeedsAttention = () => {
    const el = document.getElementById("needs-attention");
    if (el) el.scrollIntoView({ behavior: "smooth" });
  };

  return (
    <div className="space-y-4 sm:space-y-5">
      {/* 1. COMPACT DASHBOARD HEADER */}
      <DashboardHeader
        currentDateStr={formattedToday}
        actionRequiredCount={actionRequiredCount}
        isRefreshing={isGlobalRefreshing}
        onRefreshAll={handleRefreshAll}
      />

      {/* 2. PRIMARY KPI ROW (4 INFORMATION-DENSE CARDS) */}
      <PrimaryKpiCards
        data={kpiData}
        isLoading={isOverviewLoading || isSalesLoading}
        onActionClick={handleScrollToNeedsAttention}
      />

      {/* 3. NEEDS ATTENTION SECTION */}
      <div id="needs-attention">
        <NeedsAttentionSection items={attentionItems} />
      </div>

      {/* 4. QUICK ACTIONS BAR */}
      <QuickActionsBar
        pendingApprovalsCount={pendingApprovalsCount}
        pendingBroadcastsCount={pendingBroadcastsCount}
      />

      {/* 5. OPERATIONAL CORE: RECENT ORDERS (65%) + PROVIDER HEALTH (35%) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
        {/* Left 65%: Recent Orders Table */}
        <div className="lg:col-span-7 xl:col-span-8">
          <RecentOrdersCard
            orders={ordersData?.items || []}
            totalOrders={overview?.total_orders || ordersData?.total || 0}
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
