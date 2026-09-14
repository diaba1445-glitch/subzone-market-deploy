"use client";

import React from "react";
import { ProviderWallet } from "@/types/models";
import { formatMoney } from "@/lib/utils";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { Bot, RefreshCw, AlertTriangle, CheckCircle2, XCircle } from "lucide-react";

interface CompactProviderStatusProps {
  wallets: ProviderWallet[];
  isLoading: boolean;
  isRefreshing: boolean;
  isError: boolean;
  onRefresh: () => void;
}

export function CompactProviderStatus({
  wallets,
  isLoading,
  isRefreshing,
  isError,
  onRefresh,
}: CompactProviderStatusProps) {
  return (
    <Card className="border-slate-800/80 bg-slate-900/80 shadow-xl flex flex-col h-full">
      <CardHeader className="p-3.5 sm:p-4 pb-3 border-b border-slate-800/80 flex flex-row items-center justify-between space-y-0">
        <div className="flex items-center gap-2">
          <div className="w-6 h-6 rounded-md bg-gradient-to-br from-emerald-500/20 to-cyan-500/20 border border-emerald-500/30 flex items-center justify-center text-emerald-400">
            <Bot className="w-3.5 h-3.5" />
          </div>
          <CardTitle className="text-sm font-bold text-white tracking-tight">
            Provider Health
          </CardTitle>
          <span className="text-[10px] text-slate-400 font-mono">
            ({wallets.length} active)
          </span>
        </div>

        <button
          type="button"
          onClick={onRefresh}
          disabled={isRefreshing}
          className="text-xs text-slate-400 hover:text-emerald-300 flex items-center gap-1 font-medium transition-colors"
          title="Refresh live wallet balances from supplier APIs"
        >
          <RefreshCw
            className={`w-3 h-3 ${isRefreshing ? "animate-spin text-emerald-400" : ""}`}
          />
          <span>{isRefreshing ? "Refreshing..." : "Refresh"}</span>
        </button>
      </CardHeader>

      <CardContent className="p-0 flex-1 flex flex-col justify-between">
        {isLoading ? (
          <div className="p-4 space-y-3">
            <Skeleton className="h-12 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-12 w-full rounded-lg bg-slate-800/50" />
          </div>
        ) : isError ? (
          <div className="p-6 text-center text-xs text-red-300 space-y-2">
            <AlertTriangle className="w-5 h-5 mx-auto text-red-400" />
            <p>Failed to load supplier wallet balances.</p>
            <button
              type="button"
              onClick={onRefresh}
              className="text-emerald-400 underline hover:text-emerald-300"
            >
              Retry
            </button>
          </div>
        ) : wallets.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            No supplier fulfillment providers configured.
          </div>
        ) : (
          <div className="divide-y divide-slate-800/50">
            {wallets.map((wallet) => {
              const isOk = wallet.status === "ok";
              const isErr = wallet.status === "error";
              const isLowBalance =
                isOk &&
                ((wallet.balance_egp !== null &&
                  wallet.balance_egp !== undefined &&
                  Number(wallet.balance_egp) < 500) ||
                  (wallet.balance !== null &&
                    wallet.balance !== undefined &&
                    Number(wallet.balance) < 10));

              // Formatted balance
              let balanceDisplay = "—";
              if (isOk && wallet.balance !== null && wallet.balance !== undefined) {
                const balNum =
                  typeof wallet.balance === "string"
                    ? parseFloat(wallet.balance)
                    : wallet.balance;
                const formatted = balNum.toLocaleString("en-US", {
                  minimumFractionDigits: 2,
                  maximumFractionDigits: 2,
                });
                if (wallet.currency === "USDT") {
                  balanceDisplay = `${formatted} USDT`;
                } else if (wallet.currency === "USD") {
                  balanceDisplay = `$${formatted} USD`;
                } else {
                  balanceDisplay = `${formatted} ${wallet.currency || ""}`.trim();
                }
              }

              return (
                <div
                  key={wallet.provider_id}
                  className={`p-3 sm:px-4 sm:py-3 transition-colors ${
                    isErr
                      ? "bg-rose-950/20 border-l-2 border-rose-500"
                      : isLowBalance
                      ? "bg-amber-950/15 border-l-2 border-amber-500"
                      : "hover:bg-slate-800/20"
                  }`}
                >
                  <div className="flex items-start justify-between gap-3">
                    {/* Provider name & status */}
                    <div className="space-y-0.5 min-w-0">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="text-xs font-bold text-white tracking-tight">
                          {wallet.name}
                        </span>
                        <span className="text-[9px] font-mono uppercase px-1.5 py-0.2 rounded bg-slate-800 text-slate-300 border border-slate-700">
                          {wallet.currency || "USD"}
                        </span>
                        {isLowBalance && (
                          <span className="text-[9px] font-semibold px-1.5 py-0.2 rounded bg-amber-950/60 text-amber-300 border border-amber-800/50">
                            Low Balance
                          </span>
                        )}
                      </div>

                      <div className="flex items-center gap-1 text-[10px] text-slate-400">
                        {isOk && (
                          <span className="inline-flex items-center gap-1 text-emerald-400 font-medium">
                            <CheckCircle2 className="w-2.5 h-2.5" />
                            Live
                          </span>
                        )}
                        {isErr && (
                          <span className="inline-flex items-center gap-1 text-rose-400 font-medium">
                            <XCircle className="w-2.5 h-2.5" />
                            API Disconnected
                          </span>
                        )}
                        {!isOk && !isErr && (
                          <span className="inline-flex items-center gap-1 text-slate-400">
                            Unconfigured
                          </span>
                        )}
                        <span>•</span>
                        <span className="truncate">Automated API Dispatch</span>
                      </div>
                    </div>

                    {/* Balance & EGP capacity */}
                    <div className="text-right shrink-0">
                      {isOk ? (
                        <div>
                          <div className="text-xs sm:text-sm font-bold font-mono text-white tracking-tight">
                            {balanceDisplay}
                          </div>
                          {wallet.balance_egp !== null &&
                          wallet.balance_egp !== undefined ? (
                            <div className="text-[10px] font-medium text-emerald-400">
                              ≈ {formatMoney(wallet.balance_egp, "EGP")}
                            </div>
                          ) : null}
                        </div>
                      ) : isErr ? (
                        <div
                          className="text-[10px] text-rose-300 max-w-[140px] truncate"
                          title={wallet.error_message || "API Connection error"}
                        >
                          {wallet.error_message || "API unreachable"}
                        </div>
                      ) : (
                        <span className="text-[10px] text-slate-500">Unconfigured</span>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        <div className="p-2 sm:px-4 border-t border-slate-800/60 bg-slate-950/40 flex items-center justify-between text-[10px] text-slate-500">
          <span>Real-time provider bot balances</span>
          <span>FastAPI /api/v1/admin/providers/wallets</span>
        </div>
      </CardContent>
    </Card>
  );
}
