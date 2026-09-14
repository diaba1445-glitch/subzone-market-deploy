"use client";

import React from "react";
import Link from "next/link";
import {
  PackagePlus,
  CheckCheck,
  ShoppingCart,
  Ticket,
  Trophy,
  Radio,
} from "lucide-react";

interface QuickActionsBarProps {
  pendingApprovalsCount?: number;
  pendingBroadcastsCount?: number;
}

export function QuickActionsBar({
  pendingApprovalsCount = 0,
  pendingBroadcastsCount = 0,
}: QuickActionsBarProps) {
  const actions = [
    {
      label: "+ Add Product",
      href: "/products",
      icon: PackagePlus,
      accent: "hover:border-emerald-500/40 hover:text-emerald-300",
    },
    {
      label: "Review Approvals",
      href: "/approvals",
      icon: CheckCheck,
      badge: pendingApprovalsCount > 0 ? pendingApprovalsCount : undefined,
      accent: "hover:border-indigo-500/40 hover:text-indigo-300",
    },
    {
      label: "View Orders",
      href: "/orders",
      icon: ShoppingCart,
      accent: "hover:border-emerald-500/40 hover:text-emerald-300",
    },
    {
      label: "Add Promo Code",
      href: "/promotions",
      icon: Ticket,
      accent: "hover:border-cyan-500/40 hover:text-cyan-300",
    },
    {
      label: "Create Campaign",
      href: "/campaigns",
      icon: Trophy,
      accent: "hover:border-purple-500/40 hover:text-purple-300",
    },
    {
      label: "Send Broadcast",
      href: "/broadcast",
      icon: Radio,
      badge: pendingBroadcastsCount > 0 ? pendingBroadcastsCount : undefined,
      accent: "hover:border-amber-500/40 hover:text-amber-300",
    },
  ];

  return (
    <div className="flex items-center gap-2 overflow-x-auto pb-1 scrollbar-none">
      <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 shrink-0 mr-1 hidden sm:inline">
        Quick Actions:
      </span>
      {actions.map((action) => {
        const Icon = action.icon;
        return (
          <Link
            key={action.label}
            href={action.href}
            className={`h-8 px-3 rounded-lg border border-slate-800/80 bg-slate-900/70 hover:bg-slate-850 text-slate-300 text-xs font-medium inline-flex items-center gap-2 shrink-0 transition-all shadow-sm ${action.accent}`}
          >
            <Icon className="w-3.5 h-3.5 shrink-0 text-slate-400" />
            <span>{action.label}</span>
            {action.badge !== undefined && (
              <span className="px-1.5 py-0.2 rounded-full text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30">
                {action.badge}
              </span>
            )}
          </Link>
        );
      })}
    </div>
  );
}
