"use client";

import React from "react";
import { formatMoney, cn } from "@/lib/utils";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  DollarSign,
  TrendingUp,
  TrendingDown,
  ShoppingCart,
  AlertOctagon,
  CheckCircle2,
} from "lucide-react";

export interface PrimaryKpiData {
  todayRevenue: number;
  todayProfit: number;
  todayOrders: number;
  yesterdayRevenue?: number;
  yesterdayProfit?: number;
  // Breakdown from overview
  totalOrders: number;
  completedOrders: number;
  pendingOrders: number;
  failedOrders: number;
  grossRevenueStore: string;
  netRevenueStore: string;
  // Action required items
  actionRequiredCount: number;
  pendingApprovalsCount: number;
  providerErrorsCount: number;
  lowBalanceCount: number;
}

interface PrimaryKpiCardsProps {
  data: PrimaryKpiData | null;
  isLoading: boolean;
  onActionClick?: () => void;
}

export function PrimaryKpiCards({
  data,
  isLoading,
  onActionClick,
}: PrimaryKpiCardsProps) {
  if (isLoading || !data) {
    return (
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
        <Skeleton className="h-28 rounded-xl bg-slate-900/80 border border-slate-800" />
        <Skeleton className="h-28 rounded-xl bg-slate-900/80 border border-slate-800" />
        <Skeleton className="h-28 rounded-xl bg-slate-900/80 border border-slate-800" />
        <Skeleton className="h-28 rounded-xl bg-slate-900/80 border border-slate-800" />
      </div>
    );
  }

  // Calculate Revenue Trend vs Yesterday
  let revenueTrendDisplay = "—";
  let isRevenueUp = false;
  let isRevenueDown = false;
  if (
    data.yesterdayRevenue !== undefined &&
    data.yesterdayRevenue > 0
  ) {
    const diffPct =
      ((data.todayRevenue - data.yesterdayRevenue) / data.yesterdayRevenue) * 100;
    isRevenueUp = diffPct > 0;
    isRevenueDown = diffPct < 0;
    revenueTrendDisplay = `${diffPct >= 0 ? "↑" : "↓"} ${Math.abs(diffPct).toFixed(1)}% vs yest`;
  }

  // Calculate Profit Trend vs Yesterday
  let profitTrendDisplay = "—";
  let isProfitUp = false;
  let isProfitDown = false;
  if (
    data.yesterdayProfit !== undefined &&
    data.yesterdayProfit > 0
  ) {
    const diffPct =
      ((data.todayProfit - data.yesterdayProfit) / data.yesterdayProfit) * 100;
    isProfitUp = diffPct > 0;
    isProfitDown = diffPct < 0;
    profitTrendDisplay = `${diffPct >= 0 ? "↑" : "↓"} ${Math.abs(diffPct).toFixed(1)}% vs yest`;
  }

  const isProfitLoss = data.todayProfit < 0;
  const hasActions = data.actionRequiredCount > 0;

  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-2.5 sm:gap-4">
      {/* Card 1: Today's Revenue */}
      <Card className="border-slate-800/80 bg-slate-900/80 p-3 sm:p-4 flex flex-col justify-between shadow-lg">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Today's Revenue
          </span>
          <div className="w-7 h-7 rounded-lg bg-emerald-950/60 border border-emerald-800/40 flex items-center justify-center text-emerald-400 shrink-0">
            <DollarSign className="w-3.5 h-3.5" />
          </div>
        </div>

        <div className="my-1.5">
          <div className="text-xl sm:text-2xl font-extrabold text-white tracking-tight font-mono">
            {formatMoney(data.todayRevenue, "EGP")}
          </div>
        </div>

        <div className="flex items-center justify-between text-[11px] text-slate-400 pt-1 border-t border-slate-800/60">
          <span className="truncate">Gross from paid orders</span>
          <span
            className={cn(
              "font-medium shrink-0 ml-1 text-[10px]",
              isRevenueUp
                ? "text-emerald-400"
                : isRevenueDown
                ? "text-rose-400"
                : "text-slate-500"
            )}
          >
            {revenueTrendDisplay}
          </span>
        </div>
      </Card>

      {/* Card 2: Today's Net Profit */}
      <Card className="border-slate-800/80 bg-slate-900/80 p-3 sm:p-4 flex flex-col justify-between shadow-lg">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Today's Net Profit
          </span>
          <div
            className={cn(
              "w-7 h-7 rounded-lg border flex items-center justify-center shrink-0",
              isProfitLoss
                ? "bg-rose-950/60 border-rose-800/40 text-rose-400"
                : "bg-emerald-950/60 border-emerald-800/40 text-emerald-400"
            )}
          >
            {isProfitLoss ? (
              <TrendingDown className="w-3.5 h-3.5" />
            ) : (
              <TrendingUp className="w-3.5 h-3.5" />
            )}
          </div>
        </div>

        <div className="my-1.5">
          <div
            className={cn(
              "text-xl sm:text-2xl font-extrabold tracking-tight font-mono",
              isProfitLoss ? "text-rose-400" : "text-emerald-400"
            )}
          >
            {formatMoney(data.todayProfit, "EGP")}
          </div>
        </div>

        <div className="flex items-center justify-between text-[11px] text-slate-400 pt-1 border-t border-slate-800/60">
          <span className="truncate">Net of supplier & fees</span>
          <span
            className={cn(
              "font-medium shrink-0 ml-1 text-[10px]",
              isProfitUp
                ? "text-emerald-400"
                : isProfitDown
                ? "text-rose-400"
                : "text-slate-500"
            )}
          >
            {profitTrendDisplay}
          </span>
        </div>
      </Card>

      {/* Card 3: Today's Orders */}
      <Card className="border-slate-800/80 bg-slate-900/80 p-3 sm:p-4 flex flex-col justify-between shadow-lg">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Today's Orders
          </span>
          <div className="w-7 h-7 rounded-lg bg-slate-800 border border-slate-700/60 flex items-center justify-center text-slate-300 shrink-0">
            <ShoppingCart className="w-3.5 h-3.5" />
          </div>
        </div>

        <div className="my-1.5 flex items-baseline gap-2">
          <div className="text-xl sm:text-2xl font-extrabold text-white tracking-tight font-mono">
            {data.todayOrders}
          </div>
          <span className="text-xs text-slate-400">
            ({data.totalOrders} total store)
          </span>
        </div>

        <div className="flex items-center gap-1 text-[10px] text-slate-400 pt-1 border-t border-slate-800/60 truncate">
          <span className="text-slate-500 shrink-0 font-medium">Store totals:</span>
          <span className="text-emerald-400 font-medium">
            {data.completedOrders} Fulfilled
          </span>
          <span>•</span>
          <span
            className={
              data.pendingOrders > 0 ? "text-amber-400 font-medium" : ""
            }
          >
            {data.pendingOrders} Pending
          </span>
          {data.failedOrders > 0 && (
            <>
              <span>•</span>
              <span className="text-rose-400 font-medium">
                {data.failedOrders} Failed
              </span>
            </>
          )}
        </div>
      </Card>

      {/* Card 4: Action Required (Replaced Customers for Operations focus) */}
      <Card
        onClick={onActionClick}
        className={cn(
          "border p-3 sm:p-4 flex flex-col justify-between shadow-lg cursor-pointer transition-all duration-200",
          hasActions
            ? "border-amber-500/30 bg-amber-950/20 hover:border-amber-500/50 hover:bg-amber-950/30"
            : "border-slate-800/80 bg-slate-900/80 hover:border-slate-700"
        )}
      >
        <div className="flex items-center justify-between gap-2">
          <span
            className={cn(
              "text-[11px] font-semibold uppercase tracking-wider",
              hasActions ? "text-amber-400" : "text-slate-400"
            )}
          >
            Action Required
          </span>
          <div
            className={cn(
              "w-7 h-7 rounded-lg border flex items-center justify-center shrink-0",
              hasActions
                ? "bg-amber-950/60 border-amber-800/60 text-amber-400"
                : "bg-emerald-950/60 border-emerald-800/60 text-emerald-400"
            )}
          >
            {hasActions ? (
              <AlertOctagon className="w-3.5 h-3.5" />
            ) : (
              <CheckCircle2 className="w-3.5 h-3.5" />
            )}
          </div>
        </div>

        <div className="my-1.5 flex items-baseline gap-2">
          <div
            className={cn(
              "text-xl sm:text-2xl font-extrabold tracking-tight font-mono",
              hasActions ? "text-amber-400" : "text-emerald-400"
            )}
          >
            {data.actionRequiredCount}
          </div>
          <span className="text-xs text-slate-400">
            {hasActions ? "items need review" : "all clear"}
          </span>
        </div>

        <div className="flex items-center gap-1.5 text-[10px] text-slate-400 pt-1 border-t border-slate-800/60 truncate">
          {hasActions ? (
            <>
              {data.pendingApprovalsCount > 0 && (
                <span>{data.pendingApprovalsCount} Approvals</span>
              )}
              {data.pendingOrders > 0 && (
                <span>• {data.pendingOrders} Orders</span>
              )}
              {data.failedOrders > 0 && (
                <span className="text-rose-400 font-medium">
                  • {data.failedOrders} Failed
                </span>
              )}
              {data.providerErrorsCount + data.lowBalanceCount > 0 && (
                <span className="text-amber-400">
                  • {data.providerErrorsCount + data.lowBalanceCount} Providers
                </span>
              )}
            </>
          ) : (
            <span className="text-emerald-400 font-medium">
              No pending issues
            </span>
          )}
        </div>
      </Card>
    </div>
  );
}
