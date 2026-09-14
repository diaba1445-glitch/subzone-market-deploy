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
}

export function NeedsAttentionSection({ items }: NeedsAttentionSectionProps) {
  const activeItems = items.filter((item) => item.count > 0);

  if (activeItems.length === 0) {
    return (
      <div className="flex items-center gap-2.5 px-3.5 py-2.5 rounded-xl border border-emerald-900/40 bg-emerald-950/20 text-xs text-emerald-300">
        <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
        <span className="font-semibold text-emerald-300">All Systems Operational</span>
        <span className="text-emerald-500/80 hidden sm:inline">—</span>
        <span className="text-slate-400 hidden sm:inline">
          No pending orders, failed deliveries, or provider errors requiring action.
        </span>
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-amber-500/25 bg-amber-950/10 p-3 sm:p-3.5 space-y-2.5 shadow-sm">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
          <h2 className="text-xs font-bold uppercase tracking-wider text-amber-300">
            Needs Attention
          </h2>
          <span className="px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30">
            {activeItems.reduce((acc, i) => acc + i.count, 0)} total
          </span>
        </div>
        <span className="text-[11px] text-slate-400 hidden sm:inline">
          Actionable items requiring operator intervention
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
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
              className={`flex items-center justify-between gap-3 px-3 py-2 rounded-lg border transition-colors ${cardStyles}`}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <span
                  className={`px-2 py-0.5 rounded text-xs font-mono font-bold border shrink-0 ${badgeStyles}`}
                >
                  {item.count}
                </span>
                <div className="min-w-0">
                  <p className="text-xs font-semibold text-slate-200 truncate">
                    {item.title}
                  </p>
                  <p className="text-[10px] text-slate-400 truncate">
                    {item.description}
                  </p>
                </div>
              </div>

              {item.onClick ? (
                <button
                  type="button"
                  onClick={item.onClick}
                  className={`h-7 px-2 rounded-md border text-[11px] font-medium shrink-0 flex items-center gap-1 transition-colors ${btnStyles}`}
                >
                  <span>{item.actionLabel}</span>
                  <ArrowRight className="w-3 h-3" />
                </button>
              ) : (
                <Link
                  href={item.href}
                  className={`h-7 px-2 rounded-md border text-[11px] font-medium shrink-0 flex items-center gap-1 transition-colors ${btnStyles}`}
                >
                  <span>{item.actionLabel}</span>
                  <ArrowRight className="w-3 h-3" />
                </Link>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
