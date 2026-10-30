"use client";

import React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";
import { useAuth } from "@/context/AuthContext";
import { useQuery } from "@tanstack/react-query";
import { getPendingApprovalsCount } from "@/lib/api/approvals";
import { getPendingDraftsCount } from "@/lib/api/broadcast";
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
  Share2,
  Radio,
  Ticket,
  Trophy,
  Sparkles,
  Banknote,
  ArrowDownToLine,
  Headset,
} from "lucide-react";

export const NAV_ITEMS = [
  { label: "Dashboard", href: "/dashboard", icon: LayoutDashboard },
  { label: "Products", href: "/products", icon: Package },
  { label: "Approvals", href: "/approvals", icon: CheckCheck },
  { label: "Categories", href: "/categories", icon: FolderTree },
  { label: "Pricing", href: "/pricing", icon: DollarSign },
  { label: "Orders", href: "/orders", icon: ShoppingCart },
  { label: "Purchase Requests", href: "/purchase-inquiries", icon: Headset },
  { label: "Withdrawals", href: "/withdrawals", icon: Banknote },
  { label: "Deposits", href: "/deposits", icon: ArrowDownToLine },
  { label: "Customers", href: "/customers", icon: Users },
  { label: "Referrals", href: "/referrals", icon: Share2 },
  { label: "Broadcast", href: "/broadcast", icon: Radio },
  { label: "Campaigns", href: "/campaigns", icon: Trophy },
  { label: "Promo Codes", href: "/promotions", icon: Ticket },
  { label: "Giveaways", href: "/giveaways", icon: Gift },
  { label: "Luck Events", href: "/luck-events", icon: Sparkles },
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

  const { data: broadcastCountData } = useQuery({
    queryKey: ["broadcastPendingCount"],
    queryFn: () => getPendingDraftsCount(),
    refetchInterval: 15000,
  });
  const broadcastPendingCount = broadcastCountData?.pending_count || 0;

  return (
    <aside className="w-64 bg-[#0a0d16]/95 border-r border-slate-800/80 flex flex-col h-full select-none backdrop-blur-xl">
      {/* Brand Header */}
      <div className="h-16 flex items-center px-6 border-b border-slate-800/80 gap-3">
        <div className="w-8 h-8 rounded-xl bg-gradient-to-tr from-indigo-600 via-purple-600 to-indigo-500 border border-indigo-400/40 flex items-center justify-center text-white font-black text-sm shadow-[0_0_15px_rgba(99,102,241,0.35)]">
          S
        </div>
        <div>
          <span className="font-bold text-sm tracking-wide text-white flex items-center gap-1.5">
            <span>SUBZONE</span>
          </span>
          <span className="block text-[10px] uppercase tracking-wider text-indigo-400 font-semibold -mt-0.5">
            Admin Console
          </span>
        </div>
      </div>

      {/* Navigation items */}
      <nav className="flex-1 px-3 py-4 space-y-1 overflow-y-auto">
        <div className="px-3 pb-2 text-[10px] font-bold uppercase tracking-widest text-slate-500">
          Management
        </div>
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = pathname === item.href || (item.href !== "/dashboard" && pathname.startsWith(item.href));
          const isApprovals = item.href === "/approvals";
          const isBroadcast = item.href === "/broadcast";

          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={onClose}
              className={cn(
                "flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-xs font-medium transition-all",
                isActive
                  ? "bg-indigo-600/15 text-indigo-300 border border-indigo-500/30 shadow-sm shadow-indigo-950/40"
                  : "text-slate-400 hover:text-slate-200 hover:bg-slate-900/60"
              )}
            >
              <Icon className={cn("w-4 h-4 shrink-0", isActive ? "text-indigo-400" : "text-slate-400")} />
              <span>{item.label}</span>
              {isApprovals && pendingCount > 0 && (
                <span className="ml-auto px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-indigo-500/25 text-indigo-300 border border-indigo-500/40 animate-pulse">
                  {pendingCount}
                </span>
              )}
              {isBroadcast && broadcastPendingCount > 0 && (
                <span className="ml-auto px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/25 text-amber-300 border border-amber-500/40 animate-pulse">
                  {broadcastPendingCount}
                </span>
              )}
            </Link>
          );
        })}
      </nav>

      {/* Footer / User Profile */}
      <div className="p-3 border-t border-slate-800/80 bg-slate-950/60">
        <div className="flex items-center gap-3 p-2 rounded-xl bg-slate-900/70 border border-slate-800/80">
          <div className="w-7 h-7 rounded-lg bg-gradient-to-tr from-indigo-900/80 to-purple-900/80 flex items-center justify-center text-xs font-bold text-indigo-300 border border-indigo-700/50 shadow-sm">
            {user?.username?.[0]?.toUpperCase() || "A"}
          </div>
          <div className="flex-1 min-w-0">
            <p className="text-xs font-semibold text-slate-200 truncate">{user?.username || "Admin"}</p>
            <span className="inline-flex items-center px-1.5 py-0.2 rounded text-[9px] font-semibold bg-indigo-950/80 text-indigo-400 border border-indigo-800/60">
              {user?.role || "superadmin"}
            </span>
          </div>
        </div>
      </div>
    </aside>
  );
}
