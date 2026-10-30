"use client";

import React from "react";
import { Button } from "@/components/ui/Button";
import { RefreshCw, ExternalLink } from "lucide-react";
import Link from "next/link";

interface DashboardHeaderProps {
  currentDateStr: string;
  isRefreshing: boolean;
  onRefreshAll: () => void;
}

export function DashboardHeader({
  currentDateStr,
  isRefreshing,
  onRefreshAll,
}: DashboardHeaderProps) {
  return (
    <header className="flex flex-col gap-4 border-b border-slate-800/80 pb-4 sm:flex-row sm:items-end sm:justify-between">
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-emerald-400">
          Operations
        </p>
        <h1 className="mt-1 text-xl font-bold tracking-tight text-white sm:text-2xl">
          Dashboard
        </h1>
        <p className="mt-1 text-sm text-slate-400">
          Daily sales, open work, and supplier health · {currentDateStr}
        </p>
      </div>

      <div className="flex items-center gap-2 self-start sm:self-auto">
        <Link
          href="/market"
          target="_blank"
          className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 text-xs font-medium text-slate-300 transition-colors hover:border-slate-600 hover:text-white"
          title="Open customer storefront"
        >
          Storefront
          <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
        <Button
          variant="outline"
          size="sm"
          onClick={onRefreshAll}
          disabled={isRefreshing}
          className="h-9 gap-1.5 border-slate-700 bg-slate-900 px-3 text-xs text-slate-200 hover:text-white"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin text-emerald-400" : ""}`}
            aria-hidden="true"
          />
          {isRefreshing ? "Refreshing…" : "Refresh all"}
        </Button>
      </div>
    </header>
  );
}
