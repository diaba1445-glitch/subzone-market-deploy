"use client";

import React from "react";
import { formatMoney, cn } from "@/lib/utils";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { Button } from "@/components/ui/Button";
import {
  DollarSign,
  TrendingUp,
  TrendingDown,
  ShoppingCart,
} from "lucide-react";

export interface PrimaryKpiData {
  todayRevenue: number;
  todayProfit: number;
  todayOrders: number;
  yesterdayRevenue?: number;
  yesterdayProfit?: number;
}

interface PrimaryKpiCardsProps {
  data: PrimaryKpiData | null;
  isLoading: boolean;
  isError?: boolean;
  onRetry?: () => void;
}

export function PrimaryKpiCards({
  data,
  isLoading,
  isError = false,
  onRetry,
}: PrimaryKpiCardsProps) {
  if (isLoading) {
    return (
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 sm:gap-4">
        <Skeleton className="h-28 rounded-xl bg-slate-900/80 border border-slate-800" />
        <Skeleton className="h-28 rounded-xl bg-slate-900/80 border border-slate-800" />
        <Skeleton className="h-28 rounded-xl bg-slate-900/80 border border-slate-800" />
      </div>
    );
  }

  if (isError || !data) {
    return (
      <div className="flex flex-col gap-3 rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <p className="text-sm font-semibold text-slate-200">Today&apos;s sales metrics are unavailable</p>
          <p className="mt-0.5 text-xs text-slate-400">Refresh the report to try again.</p>
        </div>
        {onRetry && (
          <Button type="button" variant="secondary" size="sm" onClick={onRetry} className="self-start sm:self-auto">
            Retry
          </Button>
        )}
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

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 sm:gap-4">
      {/* Card 1: Today's Revenue */}
      <Card className="border-slate-800/80 bg-slate-900/80 p-3 sm:p-4 flex flex-col justify-between shadow-lg">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-semibold text-slate-300">Revenue today</span>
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
          <span className="truncate">Paid customer payments</span>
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
          <span className="text-xs font-semibold text-slate-300">Profit today</span>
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
          <span className="truncate">Profit on fulfilled orders</span>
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
          <span className="text-xs font-semibold text-slate-300">Paid orders today</span>
          <div className="w-7 h-7 rounded-lg bg-slate-800 border border-slate-700/60 flex items-center justify-center text-slate-300 shrink-0">
            <ShoppingCart className="w-3.5 h-3.5" />
          </div>
        </div>

        <div className="my-1.5">
          <div className="text-xl sm:text-2xl font-extrabold text-white tracking-tight font-mono">
            {data.todayOrders}
          </div>
        </div>

        <div className="border-t border-slate-800/60 pt-2 text-[11px] text-slate-400">
          Paid orders created today (UTC)
        </div>
      </Card>
    </div>
  );
}
