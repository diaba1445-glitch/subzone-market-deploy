"use client";

import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getProviderWallets } from "@/lib/api/providers";
import { ProviderWallet } from "@/types/models";
import { formatMoney, formatDate } from "@/lib/utils";
import { Card } from "@/components/ui/Card";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Skeleton } from "@/components/ui/Skeleton";
import { Alert } from "@/components/ui/Alert";
import {
  Wallet,
  Bot,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Clock,
  ArrowUpRight,
  ShieldAlert,
} from "lucide-react";

interface ResourceBotWalletsProps {
  className?: string;
  compact?: boolean;
}

export function ResourceBotWallets({ className = "", compact = false }: ResourceBotWalletsProps) {
  const queryClient = useQueryClient();
  const [isManualRefreshing, setIsManualRefreshing] = useState(false);

  const {
    data,
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useQuery({
    queryKey: ["providers", "wallets"],
    queryFn: () => getProviderWallets(false),
    staleTime: 30 * 1000,
  });

  const handleManualRefresh = async () => {
    setIsManualRefreshing(true);
    try {
      await queryClient.fetchQuery({
        queryKey: ["providers", "wallets"],
        queryFn: () => getProviderWallets(true),
      });
    } finally {
      setIsManualRefreshing(false);
    }
  };

  const isSpinning = isFetching || isManualRefreshing;

  return (
    <div className={`space-y-4 ${className}`}>
      {/* Section Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-emerald-500/20 to-cyan-500/20 border border-emerald-500/30 flex items-center justify-center text-emerald-400 shadow-inner">
            <Wallet className="w-4 h-4" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-sm sm:text-base font-bold tracking-tight text-white flex items-center gap-1.5">
                Resource Bot Wallets
              </h2>
              <Badge variant="info">Live Supplier Balances</Badge>
            </div>
            <p className="text-[11px] sm:text-xs text-slate-400">
              Operational balances available across automated supplier fulfillment bots
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 self-start sm:self-auto">
          {data?.updated_at && (
            <span className="text-[11px] text-slate-500 hidden sm:inline-flex items-center gap-1">
              <Clock className="w-3 h-3" />
              {formatDate(data.updated_at)}
            </span>
          )}
          <Button
            variant="outline"
            size="sm"
            onClick={handleManualRefresh}
            disabled={isSpinning}
            className="h-8 text-xs border-slate-800 bg-slate-900/80 text-slate-300 hover:text-white gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isSpinning ? "animate-spin text-emerald-400" : ""}`} />
            <span>{isSpinning ? "Refreshing..." : "Refresh"}</span>
          </Button>
        </div>
      </div>

      {/* Error state */}
      {isError && (
        <Alert variant="error">
          <div className="flex items-center justify-between gap-2 w-full text-xs">
            <div className="flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 text-red-400 shrink-0" />
              <span>Failed to fetch live resource bot wallet balances: {(error as Error)?.message || "Unknown error"}</span>
            </div>
            <Button variant="ghost" size="sm" onClick={() => refetch()} className="h-7 text-xs">
              Retry
            </Button>
          </div>
        </Alert>
      )}

      {/* Loading state */}
      {isLoading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <Skeleton className="h-40 rounded-2xl bg-slate-900/80 border border-slate-800/80" />
          <Skeleton className="h-40 rounded-2xl bg-slate-900/80 border border-slate-800/80" />
        </div>
      ) : data?.wallets && data.wallets.length > 0 ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {data.wallets.map((wallet) => (
            <WalletCard key={wallet.provider_id} wallet={wallet} compact={compact} />
          ))}
        </div>
      ) : (
        <Card className="p-6 border-slate-800 bg-slate-900/60 text-center text-xs text-slate-400">
          No active supplier resource bot providers configured.
        </Card>
      )}
    </div>
  );
}

function WalletCard({ wallet, compact }: { wallet: ProviderWallet; compact?: boolean }) {
  const isInsightX = wallet.slug === "insightx";
  const isReseller = wallet.slug === "reseller";

  // Provider branding theme
  const theme = isInsightX
    ? {
        accentBorder: "border-emerald-500/20 hover:border-emerald-500/40",
        glowBg: "from-emerald-950/20 via-slate-900 to-slate-900/90",
        iconBg: "bg-emerald-500/10 border-emerald-500/30 text-emerald-400",
        currencyBadge: "bg-emerald-950/60 text-emerald-300 border-emerald-800/40",
        textHighlight: "text-emerald-400",
        tag: "Provider A • Store Catalog",
      }
    : isReseller
    ? {
        accentBorder: "border-purple-500/20 hover:border-purple-500/40",
        glowBg: "from-purple-950/20 via-slate-900 to-slate-900/90",
        iconBg: "bg-purple-500/10 border-purple-500/30 text-purple-400",
        currencyBadge: "bg-purple-950/60 text-purple-300 border-purple-800/40",
        textHighlight: "text-purple-400",
        tag: "Provider B • Reseller API",
      }
    : {
        accentBorder: "border-cyan-500/20 hover:border-cyan-500/40",
        glowBg: "from-cyan-950/20 via-slate-900 to-slate-900/90",
        iconBg: "bg-cyan-500/10 border-cyan-500/30 text-cyan-400",
        currencyBadge: "bg-cyan-950/60 text-cyan-300 border-cyan-800/40",
        textHighlight: "text-cyan-400",
        tag: "Resource Bot",
      };

  const isConnected = wallet.status === "ok";
  const isError = wallet.status === "error";
  const isUnconfigured = wallet.status === "unconfigured";

  // Formatted balance display
  let balanceDisplay = "—";
  if (isConnected && wallet.balance !== null && wallet.balance !== undefined) {
    const balNum = typeof wallet.balance === "string" ? parseFloat(wallet.balance) : wallet.balance;
    const formatted = balNum.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (wallet.currency === "USDT") {
      balanceDisplay = `${formatted} USDT`;
    } else if (wallet.currency === "USD") {
      balanceDisplay = `$${formatted} USD`;
    } else {
      balanceDisplay = `${formatted} ${wallet.currency || ""}`.trim();
    }
  }

  return (
    <Card
      className={`relative overflow-hidden border bg-gradient-to-br ${theme.glowBg} ${theme.accentBorder} transition-all duration-200 shadow-xl p-5`}
    >
      {/* Top row: Identity & Status */}
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div
            className={`w-10 h-10 rounded-xl border flex items-center justify-center shrink-0 shadow-sm ${theme.iconBg}`}
          >
            <Bot className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-1.5">
              <h3 className="text-sm font-bold text-white tracking-tight">{wallet.name}</h3>
              <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded border uppercase ${theme.currencyBadge}`}>
                {wallet.currency || "USD"}
              </span>
            </div>
            <p className="text-[11px] text-slate-400">{theme.tag}</p>
          </div>
        </div>

        <div>
          {isConnected && (
            <Badge variant="success" className="gap-1 text-[11px] py-0.5">
              <CheckCircle2 className="w-3 h-3 text-emerald-400" />
              <span>Live</span>
            </Badge>
          )}
          {isError && (
            <Badge variant="danger" className="gap-1 text-[11px] py-0.5">
              <XCircle className="w-3 h-3 text-rose-400" />
              <span>Error</span>
            </Badge>
          )}
          {isUnconfigured && (
            <Badge variant="neutral" className="gap-1 text-[11px] py-0.5">
              <ShieldAlert className="w-3 h-3 text-slate-400" />
              <span>Unconfigured</span>
            </Badge>
          )}
        </div>
      </div>

      {/* Middle row: Balance & EGP conversion */}
      <div className="mt-4 pt-3 border-t border-slate-800/80">
        <div className="flex items-baseline justify-between gap-2">
          <span className="text-xs text-slate-400 font-medium">Available Balance</span>
          {wallet.rate_to_egp && Number(wallet.rate_to_egp) > 0 && (
            <span className="text-[10px] text-slate-500">
              Rate: 1 {wallet.currency} = {Number(wallet.rate_to_egp).toFixed(2)} EGP
            </span>
          )}
        </div>

        {isConnected ? (
          <div className="mt-1">
            <div className="text-2xl sm:text-3xl font-extrabold text-white tracking-tight font-mono">
              {balanceDisplay}
            </div>
            {wallet.balance_egp !== null && wallet.balance_egp !== undefined ? (
              <p className={`text-xs mt-1 font-semibold flex items-center gap-1 ${theme.textHighlight}`}>
                <span>≈ {formatMoney(wallet.balance_egp, "EGP")}</span>
                <span className="text-[10px] text-slate-400 font-normal">(purchasing capacity)</span>
              </p>
            ) : (
              <p className="text-[11px] text-slate-500 mt-1">EGP conversion rate unconfigured</p>
            )}
          </div>
        ) : isError ? (
          <div className="mt-2 p-2.5 rounded-xl bg-rose-950/30 border border-rose-800/40 text-rose-300 text-xs flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0 text-rose-400" />
            <span className="truncate">
              {wallet.error_message || "Supplier API endpoint unreachable or timed out."}
            </span>
          </div>
        ) : (
          <div className="mt-2 p-2.5 rounded-xl bg-slate-950/40 border border-slate-800/60 text-slate-400 text-xs">
            {wallet.error_message || "API credentials not set in environment."}
          </div>
        )}
      </div>

      {/* Bottom row: Operational hints */}
      <div className="mt-3 pt-2.5 border-t border-slate-800/50 flex items-center justify-between text-[10px] text-slate-500">
        <span>Fulfillment: Automated API Dispatch</span>
        <span className="font-mono text-slate-400">slug: {wallet.slug}</span>
      </div>
    </Card>
  );
}
