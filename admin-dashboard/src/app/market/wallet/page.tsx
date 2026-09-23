"use client";

import React, { useState, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Wallet,
  ArrowDownToLine,
  ArrowUpToLine,
  ShieldCheck,
  History,
  Lock,
  Sparkles,
  TrendingUp,
  Loader2,
  ChevronLeft,
  ChevronRight,
  ArrowUpRight,
  ArrowDownLeft,
  Clock,
  RefreshCw,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import {
  getCustomerWallet,
  getCustomerWalletHistory,
  getCustomerWithdrawals,
  getCustomerDeposits,
} from "@/lib/api/market";
import {
  CustomerWalletInfo,
  CustomerWalletHistoryResponse,
  CustomerWithdrawalsResponse,
  CustomerWithdrawalItem,
  CustomerDepositsResponse,
} from "@/types/market";
import { WithdrawalModal } from "@/components/market/WithdrawalModal";
import { DepositModal } from "@/components/market/DepositModal";
import { DepositDetailModal } from "@/components/market/DepositDetailModal";
import { ActiveWithdrawalCard } from "@/components/market/ActiveWithdrawalCard";
import { CustomerWithdrawalHistory } from "@/components/market/CustomerWithdrawalHistory";

export default function MarketWalletPage() {
  const { t, isRTL, haptic, isReady } = useTelegram();
  const queryClient = useQueryClient();
  const [isWithdrawalModalOpen, setIsWithdrawalModalOpen] = useState(false);
  const [isDepositModalOpen, setIsDepositModalOpen] = useState(false);
  const [selectedDeposit, setSelectedDeposit] = useState<import("@/types/market").CustomerDepositItem | null>(null);
  const [ledgerPage, setLedgerPage] = useState(1);
  const [activeTab, setActiveTab] = useState<"withdrawals" | "deposits">("withdrawals");
  const [depositCooldown, setDepositCooldown] = useState<number>(0);
  const [walletRefreshing, setWalletRefreshing] = useState(false);

  const handleWalletRefresh = async () => {
    if (walletRefreshing) return;
    setWalletRefreshing(true);
    haptic.impact("light");
    await queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
    await queryClient.invalidateQueries({ queryKey: ["market", "deposits"] });
    await queryClient.invalidateQueries({ queryKey: ["market", "withdrawals"] });
    setWalletRefreshing(false);
  };

  // React Query: Wallet Info
  const { data: wallet, isLoading: walletLoading } = useQuery<CustomerWalletInfo>({
    queryKey: ["market", "wallet"],
    queryFn: getCustomerWallet,
    enabled: isReady,
  });

  // Authoritative server cooldown synchronization
  useEffect(() => {
    if (wallet?.deposit_cooldown_remaining_seconds !== undefined) {
      setDepositCooldown(wallet.deposit_cooldown_remaining_seconds);
    }
  }, [wallet?.deposit_cooldown_remaining_seconds]);

  // Live 1-second countdown timer (survives reload and updates until 00:00)
  useEffect(() => {
    if (depositCooldown <= 0) return;
    const interval = setInterval(() => {
      setDepositCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(interval);
  }, [depositCooldown]);

  const formatCountdown = (seconds: number) => {
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}`;
  };

  // React Query: Active Withdrawals check
  const { data: withdrawalsData, isLoading: withdrawalsLoading } = useQuery<CustomerWithdrawalsResponse>({
    queryKey: ["market", "withdrawals", { page: 1, pageSize: 10 }],
    queryFn: () => getCustomerWithdrawals(1, 10),
    enabled: isReady,
  });

  // React Query: Active Deposits check
  const { data: pendingDepositsData } = useQuery<CustomerDepositsResponse>({
    queryKey: ["market", "deposits", { status: "PENDING" }],
    queryFn: () => getCustomerDeposits(1, 5, "PENDING"),
    enabled: isReady,
  });

  // React Query: Deposits History for Deposits tab
  const { data: depositsData, isLoading: depositsLoading } = useQuery<CustomerDepositsResponse>({
    queryKey: ["market", "deposits", { page: ledgerPage, pageSize: 20 }],
    queryFn: () => getCustomerDeposits(ledgerPage, 20),
    enabled: isReady && activeTab === "deposits",
  });

  const availableBalance = Number(wallet?.balance ?? 0);
  const activePendingDeposit = pendingDepositsData?.items?.[0] || null;
  const lockedBalance = Number(wallet?.locked_balance ?? 0);

  // Find active withdrawal if any (REQUESTED, APPROVED, PROCESSING)
  const activeWithdrawal =
    withdrawalsData?.items.find((w: CustomerWithdrawalItem) =>
      ["REQUESTED", "APPROVED", "PROCESSING"].includes(w.status)
    ) || null;

  return (
    <div className="space-y-4 pb-12" dir={isRTL ? "rtl" : "ltr"}>
      {/* Wallet Balance Hero Card */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-tr from-slate-900 via-slate-900/90 to-blue-950/70 border border-white/10 p-6 shadow-2xl">
        <div className="absolute -top-10 -right-10 w-44 h-44 bg-primary/20 blur-3xl pointer-events-none rounded-full" />
        <div className="absolute -bottom-10 -left-10 w-44 h-44 bg-blue-600/10 blur-3xl pointer-events-none rounded-full" />

        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2 text-slate-300 text-xs font-semibold">
            <div className="w-7 h-7 rounded-lg bg-primary/20 text-primary flex items-center justify-center">
              <Wallet className="w-4 h-4" />
            </div>
            <span>{isRTL ? "محفظة سب زون الرقمية" : "SubZone Digital Wallet"}</span>
          </div>
          <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-blue-500/10 text-blue-400 border border-blue-500/20">
            {wallet?.currency ?? "EGP"}
          </span>
        </div>

        <div className="flex flex-col items-center justify-center text-center space-y-1.5 my-5">
          <span className="text-xs text-slate-400 block font-medium">{isRTL ? "الرصيد المتاح" : "Available Balance"}</span>
          <div className="flex items-baseline justify-center gap-2">
            <span className="text-4xl sm:text-5xl font-black text-white tracking-tight">
              {walletLoading ? "..." : availableBalance.toFixed(2)}
            </span>
            <span className="text-base sm:text-lg font-bold text-slate-400">{wallet?.currency ?? "EGP"}</span>
          </div>

          {lockedBalance > 0 && (
            <div className="flex items-center justify-center gap-1 text-xs text-amber-400 pt-1">
              <Lock className="w-3.5 h-3.5" />
              <span>
                {isRTL
                  ? `محجوز لطلبات السحب: ${lockedBalance.toFixed(2)} ج.م`
                  : `Locked in withdrawals: ${lockedBalance.toFixed(2)} EGP`}
              </span>
            </div>
          )}
        </div>

        {/* Action Buttons: Deposit & Withdraw */}
        <div className="grid grid-cols-2 gap-2 mt-4">
          <button
            type="button"
            onClick={() => {
              if (depositCooldown > 0) return;
              setIsDepositModalOpen(true);
              haptic.impact("medium");
            }}
            disabled={depositCooldown > 0}
            className={`py-3 px-3 rounded-2xl font-bold text-xs sm:text-sm transition flex items-center justify-center gap-1.5 min-h-[44px] ${
              depositCooldown > 0
                ? "bg-slate-800 text-slate-400 border border-white/10 opacity-70 cursor-not-allowed"
                : "bg-gradient-to-r from-emerald-600 to-teal-500 hover:from-emerald-500 hover:to-teal-400 text-white shadow-lg shadow-emerald-600/30"
            }`}
          >
            {depositCooldown > 0 ? (
              <>
                <Clock className="w-4 h-4 shrink-0 text-amber-400 animate-pulse" />
                <span className="font-mono">
                  {isRTL
                    ? `حاول مجدداً خلال ${formatCountdown(depositCooldown)}`
                    : `Try again in ${formatCountdown(depositCooldown)}`}
                </span>
              </>
            ) : (
              <>
                <ArrowUpToLine className="w-4 h-4 shrink-0" />
                <span>{isRTL ? "إيداع رصيد" : "Deposit Funds"}</span>
              </>
            )}
          </button>

          <button
            type="button"
            onClick={() => {
              setIsWithdrawalModalOpen(true);
              haptic.impact("medium");
            }}
            disabled={availableBalance < 50 || !!activeWithdrawal}
            className="py-3 px-3 rounded-2xl bg-gradient-to-r from-blue-600 to-primary hover:from-blue-500 hover:to-primary-hover font-bold text-white text-xs sm:text-sm transition shadow-lg shadow-blue-600/30 flex items-center justify-center gap-1.5 min-h-[44px] disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <ArrowDownToLine className="w-4 h-4 shrink-0" />
            <span>
              {activeWithdrawal
                ? isRTL
                  ? "سحب قيد التنفيذ"
                  : "Withdrawal in Progress"
                : availableBalance < 50
                ? isRTL
                  ? "الحد الأدنى 50 ج.م"
                  : "Min. 50 EGP"
                : isRTL
                ? "طلب سحب الأرباح"
                : "Withdraw Funds"}
            </span>
          </button>
        </div>

        {/* Stats Row */}
        <div className="grid grid-cols-2 gap-2 mt-4 pt-4 border-t border-white/5 text-xs text-slate-300">
          <div className="flex items-center gap-2">
            <div className="w-6 h-6 rounded-md bg-emerald-500/20 text-emerald-400 flex items-center justify-center">
              <TrendingUp className="w-3.5 h-3.5" />
            </div>
            <div>
              <span className="text-[10px] text-slate-400 block">{isRTL ? "إجمالي الأرباح" : "Total Earned"}</span>
              <span className="font-bold text-emerald-400">
                {wallet?.total_earned ? Number(wallet.total_earned).toFixed(2) : "0.00"} EGP
              </span>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="w-6 h-6 rounded-md bg-purple-500/20 text-purple-400 flex items-center justify-center">
              <Sparkles className="w-3.5 h-3.5" />
            </div>
            <div>
              <span className="text-[10px] text-slate-400 block">{isRTL ? "إجمالي المشتريات" : "Total Spent"}</span>
              <span className="font-bold text-slate-300">
                {wallet?.total_spent ? Number(wallet.total_spent).toFixed(2) : "0.00"} EGP
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* Active Withdrawal Card (if exists) */}
      <ActiveWithdrawalCard
        withdrawal={activeWithdrawal}
        isLoading={withdrawalsLoading}
      />

      {/* Segmented Tab Buttons + Refresh */}
      <div className="flex items-center gap-2">
        <div className="flex-1 grid grid-cols-2 gap-1 p-1 bg-slate-900/60 rounded-2xl border border-white/5">
          <button
            type="button"
            onClick={() => {
              setActiveTab("withdrawals");
              haptic.selection();
            }}
            className={`py-2 px-3 rounded-xl text-xs font-bold transition min-h-[40px] ${
              activeTab === "withdrawals"
                ? "bg-slate-800 text-white shadow"
                : "text-slate-400 hover:text-white"
            }`}
          >
            {isRTL ? "عمليات السحب" : "Withdrawals"}
          </button>
          <button
            type="button"
            onClick={() => {
              setActiveTab("deposits");
              haptic.selection();
            }}
            className={`py-2 px-3 rounded-xl text-xs font-bold transition min-h-[40px] ${
              activeTab === "deposits"
                ? "bg-slate-800 text-white shadow"
                : "text-slate-400 hover:text-white"
            }`}
          >
            {isRTL ? "الإيداعات" : "Deposits"}
          </button>
        </div>
        {/* Refresh button */}
        <button
          type="button"
          onClick={handleWalletRefresh}
          disabled={walletRefreshing}
          title={isRTL ? "تحديث" : "Refresh"}
          className="w-10 h-10 shrink-0 rounded-2xl bg-slate-900/60 border border-white/5 flex items-center justify-center text-slate-400 hover:text-white transition disabled:opacity-40"
        >
          <RefreshCw className={`w-4 h-4 ${walletRefreshing ? "animate-spin" : ""}`} />
        </button>
      </div>

      {/* Active Tab View */}
      {activeTab === "withdrawals" ? (
        <CustomerWithdrawalHistory />
      ) : (
        <div className="space-y-2">
          {depositsLoading ? (
            <div className="space-y-2">
              {[1, 2, 3].map((i) => (
                <div key={i} className="h-16 bg-slate-900/60 rounded-2xl animate-pulse" />
              ))}
            </div>
          ) : !depositsData || (depositsData.items?.length ?? 0) === 0 ? (
            <div className="p-6 rounded-2xl bg-slate-900/40 border border-white/5 text-center text-xs text-slate-400">
              {isRTL ? "لا توجد إيداعات سابقة." : "No deposits yet."}
            </div>
          ) : (
            <>
              {(depositsData.items ?? []).map((item) => {
                const isCompleted = item.status === "COMPLETED";
                const isPending = item.status === "PENDING";
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setSelectedDeposit(item);
                      haptic.impact("light");
                    }}
                    className="w-full p-3.5 rounded-2xl bg-slate-900/70 border border-white/5 flex items-center justify-between active:scale-[0.98] transition-transform text-left rtl:text-right"
                  >
                    <div className="flex items-center gap-2.5">
                      <div
                        className={`w-8 h-8 rounded-xl flex items-center justify-center ${
                          isCompleted
                            ? "bg-emerald-500/20 text-emerald-400"
                            : isPending
                            ? "bg-amber-500/20 text-amber-400"
                            : "bg-rose-500/20 text-rose-400"
                        }`}
                      >
                        <ArrowDownLeft className="w-4 h-4" />
                      </div>
                      <div>
                        <div className="flex items-center gap-1.5">
                          <span className="block text-xs font-semibold text-white">
                            {item.wallet_method.toUpperCase().replace("_", " ")}
                          </span>
                          {item.wallet_number_last4 && (
                            <span className="text-[10px] text-slate-400 font-mono">
                              (••• {item.wallet_number_last4})
                            </span>
                          )}
                        </div>
                        <span className="block text-[10px] text-slate-400 font-mono">
                          {new Date(item.created_at).toLocaleDateString(isRTL ? "ar-EG" : "en-US", {
                            month: "short",
                            day: "numeric",
                            hour: "2-digit",
                            minute: "2-digit",
                          })}
                        </span>
                      </div>
                    </div>

                    <div className="text-right rtl:text-left flex flex-col items-end rtl:items-start gap-1">
                      <span className="text-sm font-bold text-emerald-400">
                        +{Number(item.amount ?? 0).toFixed(2)} {item.currency}
                      </span>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                          isCompleted
                            ? "bg-emerald-500/20 text-emerald-400 border-emerald-500/30"
                            : isPending
                            ? "bg-amber-500/20 text-amber-400 border-amber-500/30"
                            : "bg-rose-500/20 text-rose-400 border-rose-500/30"
                        }`}
                      >
                        {isCompleted
                          ? isRTL ? "مكتمل" : "Completed"
                          : isPending
                          ? isRTL ? "قيد المراجعة" : "Pending"
                          : item.status === "CANCELLED"
                          ? isRTL ? "ملغى" : "Cancelled"
                          : isRTL ? "فشل" : "Failed"}
                      </span>
                    </div>
                  </button>
                );
              })}

              {(depositsData.total_pages ?? 1) > 1 && (
                <div className="flex items-center justify-between pt-2 px-1 text-xs text-slate-400">
                  <button
                    type="button"
                    onClick={() => setLedgerPage((p) => Math.max(1, p - 1))}
                    disabled={ledgerPage <= 1}
                    className="p-2 rounded-xl bg-slate-900 border border-white/5 disabled:opacity-40"
                  >
                    <ChevronLeft className="w-4 h-4" />
                  </button>
                  <span>
                    {isRTL
                      ? `صفحة ${ledgerPage} من ${depositsData.total_pages}`
                      : `Page ${ledgerPage} of ${depositsData.total_pages}`}
                  </span>
                  <button
                    type="button"
                    onClick={() => setLedgerPage((p) => Math.min(depositsData.total_pages ?? 1, p + 1))}
                    disabled={ledgerPage >= (depositsData.total_pages ?? 1)}
                    className="p-2 rounded-xl bg-slate-900 border border-white/5 disabled:opacity-40"
                  >
                    <ChevronRight className="w-4 h-4" />
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* Active Pending Deposit Notification Banner */}
      {activePendingDeposit && (
        <div className="p-4 rounded-3xl bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-2xl bg-emerald-500/20 text-emerald-400 flex items-center justify-center shrink-0">
              <ArrowUpToLine className="w-5 h-5 animate-pulse" />
            </div>
            <div>
              <span className="text-xs font-bold text-white block">
                {isRTL ? "طلب إيداع قيد المتابعة" : "Pending Deposit in Progress"}
              </span>
              <span className="text-[11px] text-emerald-400/90 block font-mono">
                +{Number(activePendingDeposit.amount).toFixed(2)} EGP ({activePendingDeposit.wallet_method.toUpperCase()})
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              setSelectedDeposit(activePendingDeposit);
              haptic.impact("light");
            }}
            className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-[11px] transition shadow"
          >
            {isRTL ? "متابعة الطلب" : "View"}
          </button>
        </div>
      )}

      {/* Withdrawal Request Modal */}
      <WithdrawalModal
        isOpen={isWithdrawalModalOpen}
        onClose={() => setIsWithdrawalModalOpen(false)}
        availableBalance={availableBalance}
      />

      {/* Deposit Request Modal */}
      <DepositModal
        isOpen={isDepositModalOpen}
        onClose={() => setIsDepositModalOpen(false)}
        currentBalance={availableBalance}
        initialCooldownRemainingSeconds={depositCooldown}
        onCooldownSync={(secs) => setDepositCooldown(secs)}
      />

      {/* Deposit Detail Modal */}
      <DepositDetailModal
        deposit={selectedDeposit}
        onClose={() => setSelectedDeposit(null)}
      />
    </div>
  );
}
