"use client";

import React from "react";
import Link from "next/link";
import { AlertTriangle, CheckCircle2, ArrowRight } from "lucide-react";

export interface AttentionItem {
  id: string;
  count: number;
  title: string;
  description: string;
  severity: "danger" | "warning" | "info";
  actionLabel: string;
  href: string;
  onClick?: () => void;
}

interface NeedsAttentionSectionProps {
  items: AttentionItem[];
  isLoading?: boolean;
  isIncomplete?: boolean;
}

export function NeedsAttentionSection({ items, isLoading = false, isIncomplete = false }: NeedsAttentionSectionProps) {
  const activeItems = items.filter((item) => item.count > 0);

  if (isLoading) {
    return (
      <div role="status" className="flex items-center gap-3 rounded-xl border border-slate-800 bg-slate-900/50 px-4 py-3 text-sm text-slate-300">
        <span className="h-2 w-2 animate-pulse rounded-full bg-cyan-400" />
        Checking orders, approvals, supplier balances, and broadcasts…
      </div>
    );
  }

  if (activeItems.length === 0) {
    if (isIncomplete) {
      return (
        <div role="status" className="flex items-center gap-3 rounded-xl border border-amber-900/50 bg-amber-950/20 px-4 py-3 text-sm text-amber-200">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
          <span className="font-semibold">Some status checks failed</span>
          <span className="text-slate-400">Refresh the dashboard to confirm all queues are clear.</span>
        </div>
      );
    }
    return (
      <div role="status" className="flex items-center gap-3 rounded-xl border border-emerald-900/40 bg-emerald-950/20 px-4 py-3 text-sm text-emerald-300">
        <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
        <span className="font-semibold text-emerald-300">No urgent work</span>
        <span className="text-slate-400">
          Approvals, orders, provider balances, and broadcasts are clear.
        </span>
      </div>
    );
  }

  return (
    <section aria-labelledby="needs-attention-title" className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/50 p-3.5 sm:p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
          <h2 id="needs-attention-title" className="text-sm font-semibold text-white">
            Needs Attention
          </h2>
          <span className="rounded-full border border-slate-700 bg-slate-950 px-2 py-0.5 text-[11px] font-medium text-slate-300">
            {activeItems.length} {activeItems.length === 1 ? "area" : "areas"}
          </span>
          {isIncomplete && <span className="text-[11px] font-medium text-amber-300">Some checks failed</span>}
        </div>
        <span className="hidden text-xs text-slate-400 sm:inline">
          Open the relevant queue to review each item.
        </span>
      </div>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {activeItems.map((item) => {
          const isDanger = item.severity === "danger";
          const isWarning = item.severity === "warning";

          const cardStyles = isDanger
            ? "border-rose-900/50 bg-rose-950/30 hover:border-rose-700/60"
            : isWarning
            ? "border-amber-900/50 bg-amber-950/30 hover:border-amber-700/60"
            : "border-slate-800 bg-slate-900/60 hover:border-slate-700";

          const badgeStyles = isDanger
            ? "bg-rose-500/20 text-rose-300 border-rose-500/30"
            : isWarning
            ? "bg-amber-500/20 text-amber-300 border-amber-500/30"
            : "bg-cyan-500/20 text-cyan-300 border-cyan-500/30";

          const btnStyles = isDanger
            ? "text-rose-300 hover:text-rose-100 hover:bg-rose-900/40 border-rose-800/60"
            : isWarning
            ? "text-amber-300 hover:text-amber-100 hover:bg-amber-900/40 border-amber-800/60"
            : "text-slate-300 hover:text-white hover:bg-slate-800 border-slate-700";

          return (
            <div
              key={item.id}
              className={`flex min-h-16 items-center justify-between gap-3 rounded-lg border px-3 py-2.5 transition-colors ${cardStyles}`}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <span className={`min-w-9 rounded-md border px-2 py-1 text-center text-sm font-bold tabular-nums ${badgeStyles}`}>
                  {item.count}
                </span>
                <div className="min-w-0">
                  <p className="truncate text-xs font-semibold text-slate-100">
                    {item.title}
                  </p>
                  <p className="mt-0.5 truncate text-[11px] text-slate-400">
                    {item.description}
                  </p>
                </div>
              </div>

              {item.onClick ? (
                <button
                  type="button"
                  onClick={item.onClick}
                  className={`inline-flex h-9 shrink-0 items-center gap-1 whitespace-nowrap rounded-md border px-2.5 text-xs font-medium transition-colors ${btnStyles}`}
                >
                  <span>{item.actionLabel}</span>
                  <ArrowRight className="w-3 h-3" />
                </button>
              ) : (
                <Link
                  href={item.href}
                  className={`inline-flex h-9 shrink-0 items-center gap-1 whitespace-nowrap rounded-md border px-2.5 text-xs font-medium transition-colors ${btnStyles}`}
                >
                  <span>{item.actionLabel}</span>
                  <ArrowRight className="w-3 h-3" />
                </Link>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
