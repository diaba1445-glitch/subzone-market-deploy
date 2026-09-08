"use client";

import React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";
import { useAuth } from "@/context/AuthContext";
import { useQuery } from "@tanstack/react-query";
import { getPendingApprovalsCount } from "@/lib/api/approvals";
import {
  LayoutDashboard,
  Package,
  CheckCheck,
  FolderTree,
  DollarSign,
  ShoppingCart,
  Users,
  Megaphone,
  Gift,
  BarChart3,
} from "lucide-react";

export const NAV_ITEMS = [
  { label: "Dashboard", href: "/dashboard", icon: LayoutDashboard },
  { label: "Products", href: "/products", icon: Package },
  { label: "Approvals", href: "/approvals", icon: CheckCheck },
  { label: "Categories", href: "/categories", icon: FolderTree },
  { label: "Pricing", href: "/pricing", icon: DollarSign },
  { label: "Orders", href: "/orders", icon: ShoppingCart },
  { label: "Customers", href: "/customers", icon: Users },
  { label: "Promotions", href: "/promotions", icon: Megaphone },
  { label: "Giveaways", href: "/giveaways", icon: Gift },
  { label: "Analytics", href: "/analytics", icon: BarChart3 },
];

export function AdminSidebar({ onClose }: { onClose?: () => void }) {
  const pathname = usePathname();
  const { user } = useAuth();

  const { data: countData } = useQuery({
    queryKey: ["approvalsCount"],
    queryFn: () => getPendingApprovalsCount(),
    refetchInterval: 15000,
  });
  const pendingCount = countData?.pending_count || 0;

  return (
    <aside className="w-64 bg-slate-950/95 border-r border-slate-850 flex flex-col h-full select-none">
      {/* Brand Header */}
      <div className="h-16 flex items-center px-6 border-b border-slate-800/80 gap-3">
        <div className="w-8 h-8 rounded-lg bg-emerald-600/20 border border-emerald-500/30 flex items-center justify-center text-emerald-400 font-bold text-base shadow-sm">
          S
        </div>
        <div>
          <span className="font-bold text-sm tracking-wide text-white">SUBZONE</span>
          <span className="block text-[10px] uppercase tracking-wider text-emerald-400 font-medium -mt-0.5">
            Admin Console
          </span>
        </div>
      </div>

      {/* Navigation items */}
      <nav className="flex-1 px-3 py-4 space-y-1 overflow-y-auto">
        <div className="px-3 pb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Management
        </div>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = pathname === item.href || (item.href !== "/dashboard" && pathname.startsWith(item.href));
          const isApprovals = item.href === "/approvals";

          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={onClose}
              className={cn(
                "flex items-center gap-3 px-3.5 py-2.5 rounded-lg text-xs font-medium transition-all",
                isActive
                  ? "bg-emerald-600/15 text-emerald-400 border border-emerald-500/20 shadow-sm"
                  : "text-slate-400 hover:text-slate-200 hover:bg-slate-900/60"
              )}
            >
              <Icon className={cn("w-4 h-4 shrink-0", isActive ? "text-emerald-400" : "text-slate-400")} />
              <span>{item.label}</span>
              {isApprovals && pendingCount > 0 && (
                <span className="ml-auto px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/40 animate-pulse">
                  {pendingCount}
                </span>
              )}
            </Link>
          );
        })}
      </nav>

      {/* Footer / User Profile */}
      <div className="p-3 border-t border-slate-800/80 bg-slate-950/60">
        <div className="flex items-center gap-3 p-2 rounded-lg bg-slate-900/80 border border-slate-800">
          <div className="w-7 h-7 rounded-full bg-slate-800 flex items-center justify-center text-xs font-bold text-emerald-400 border border-slate-700">
            {user?.username?.[0]?.toUpperCase() || "A"}
          </div>
          <div className="flex-1 min-w-0">
            <p className="text-xs font-medium text-slate-200 truncate">{user?.username || "Admin"}</p>
            <span className="inline-flex items-center px-1.5 py-0.2 rounded text-[9px] font-medium bg-emerald-950 text-emerald-400 border border-emerald-800/60">
              {user?.role || "superadmin"}
            </span>
          </div>
        </div>
      </div>
    </aside>
  );
}
