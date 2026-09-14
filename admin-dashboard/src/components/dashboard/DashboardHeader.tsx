"use client";

import React from "react";
import { Button } from "@/components/ui/Button";
import { RefreshCw, ExternalLink } from "lucide-react";
import Link from "next/link";

interface DashboardHeaderProps {
  currentDateStr: string;
  actionRequiredCount: number;
  isRefreshing: boolean;
  onRefreshAll: () => void;
}

export function DashboardHeader({
  currentDateStr,
  actionRequiredCount,
  isRefreshing,
  onRefreshAll,
}: DashboardHeaderProps) {
  const hasIssues = actionRequiredCount > 0;

  return (
    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-slate-800/80">
      <div className="space-y-0.5">
        <div className="flex items-center gap-2.5">
          <h1 className="text-lg sm:text-xl font-bold tracking-tight text-white">
            Dashboard
          </h1>
          <div
            className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium border transition-colors ${
              hasIssues
                ? "bg-amber-950/50 text-amber-300 border-amber-800/50"
                : "bg-emerald-950/50 text-emerald-300 border-emerald-800/50"
            }`}
          >
            <span
              className={`w-2 h-2 rounded-full ${
                hasIssues
                  ? "bg-amber-400 animate-pulse"
                  : "bg-emerald-400 animate-pulse"
              }`}
            />
            <span>
              {hasIssues
                ? `${actionRequiredCount} Action${actionRequiredCount > 1 ? "s" : ""} Required`
                : "All Systems Operational"}
            </span>
          </div>
        </div>
        <p className="text-xs text-slate-400">
          Operations Command Center · Today, {currentDateStr}
        </p>
      </div>

      <div className="flex items-center gap-2 self-start sm:self-auto">
        <Link
          href="/market"
          target="_blank"
          className="h-8 px-2.5 rounded-lg border border-slate-800 bg-slate-900/60 text-slate-400 hover:text-slate-200 hover:bg-slate-800 text-xs inline-flex items-center gap-1.5 transition-colors"
          title="Open Customer Web Storefront"
        >
          <span>Storefront</span>
          <ExternalLink className="w-3 h-3" />
        </Link>

        <Button
          variant="outline"
          size="sm"
          onClick={onRefreshAll}
          disabled={isRefreshing}
          className="h-8 px-3 border-slate-800 bg-slate-900/80 text-slate-300 hover:text-white text-xs gap-1.5"
          title="Refresh All Dashboard Metrics"
        >
          <RefreshCw
            className={`w-3.5 h-3.5 ${
              isRefreshing ? "animate-spin text-emerald-400" : ""
            }`}
          />
          <span>{isRefreshing ? "Refreshing..." : "Refresh All"}</span>
        </Button>
      </div>
    </div>
  );
}
