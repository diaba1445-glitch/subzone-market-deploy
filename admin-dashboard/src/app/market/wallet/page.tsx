"use client";

import React, { useState, useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Wallet,
  ArrowDownToLine,
  ArrowUpToLine,
  Lock,
  Sparkles,
  TrendingUp,
  ChevronLeft,
  ChevronRight,
  ArrowDownLeft,
  Clock,
  RefreshCw,
  AlertCircle,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { getIntlLocale } from "@/lib/intl";
import {
  getCustomerWallet,
  getCustomerWithdrawals,
  getCustomerDeposits,
} from "@/lib/api/market";
import {
  CustomerWalletInfo,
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
  const {
    t,
    isRTL,
    haptic,
    isReady,
    lang,
    currency,
    setCurrency,
    formatPrice,
    marketConfig,
    refreshMarketConfig,
  } = useTelegram();
  const queryClient = useQueryClient();
  const [isWithdrawalModalOpen, setIsWithdrawalModalOpen] = useState(false);
  const [isDepositModalOpen, setIsDepositModalOpen] = useState(false);
  const [selectedDeposit, setSelectedDeposit] = useState<import("@/types/market").CustomerDepositItem | null>(null);
  const [ledgerPage, setLedgerPage] = useState(1);
  const [activeTab, setActiveTab] = useState<"withdrawals" | "deposits">("withdrawals");
  const [depositCooldown, setDepositCooldown] = useState<number>(0);
  const [walletRefreshing, setWalletRefreshing] = useState(false);

  const fxRate = marketConfig?.effective_usd_to_egp_rate
    ? Number(marketConfig.effective_usd_to_egp_rate)
    : 0;

  const handleWalletRefresh = async () => {
    if (walletRefreshing) return;
    setWalletRefreshing(true);
    haptic.impact("light");
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["market", "wallet"] }),
      queryClient.invalidateQueries({ queryKey: ["market", "deposits"] }),
      queryClient.invalidateQueries({ queryKey: ["market", "withdrawals"] }),
      refreshMarketConfig?.(),
    ]);
    setWalletRefreshing(false);
  };

  // React Query: Wallet Info
  const {
    data: wallet,
    isLoading: walletLoading,
    isError: walletError,
    refetch: refetchWallet,
  } = useQuery<CustomerWalletInfo>({
    queryKey: ["market", "wallet"],
    queryFn: getCustomerWallet,
    enabled: isReady,
  });

  // Authoritative server cooldown synchronization
  useEffect(() => {
    const remaining = wallet?.deposit_cooldown_remaining_seconds;
    if (remaining !== undefined && remaining > 0) {
      const timer = setTimeout(() => {
        setDepositCooldown(remaining);
      }, 0);
      return () => clearTimeout(timer);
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

  const locale = getIntlLocale(lang);
  const formatAmount = (value: number) =>
    new Intl.NumberFormat(locale, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(Number.isFinite(value) ? value : 0);

  // React Query: Active Withdrawals check
  const {
    data: withdrawalsData,
    isLoading: withdrawalsLoading,
    isError: withdrawalsError,
    refetch: refetchWithdrawals,
  } = useQuery<CustomerWithdrawalsResponse>({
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
  const {
    data: depositsData,
    isLoading: depositsLoading,
    isError: depositsError,
    refetch: refetchDeposits,
  } = useQuery<CustomerDepositsResponse>({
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
    <div className="space-y-4 pb-12">
      {(walletError || withdrawalsError) && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-2xl border border-rose-500/25 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-300"
        >
          <span className="flex items-center gap-1.5">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            {t("wallet_load_failed")}
          </span>
          <button
            type="button"
            onClick={() => {
              if (walletError) refetchWallet();
              if (withdrawalsError) refetchWithdrawals();
            }}
            className="inline-flex min-h-9 shrink-0 items-center gap-1 rounded-lg bg-rose-500/20 px-2.5 font-semibold text-rose-200 hover:bg-rose-500/30"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            {t("retry")}
          </button>
        </div>
      )}

      {/* Wallet Balance Hero Card */}
      <div className="relative overflow-hidden rounded-3xl border border-white/10 bg-gradient-to-br from-[#121829] via-[#0a0e19] to-[#04060c] p-6 shadow-[0_12px_36px_rgba(0,0,0,0.6),inset_0_1px_1px_rgba(255,255,255,0.12)]">
        <div className="absolute -top-12 -end-12 h-44 w-44 rounded-full bg-indigo-500/15 blur-3xl pointer-events-none" />
        <div className="absolute -bottom-12 -start-12 h-44 w-44 rounded-full bg-purple-500/10 blur-3xl pointer-events-none" />

        <div className="relative z-10 mb-4 flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs font-bold text-slate-200">
            <div className="flex h-8 w-8 items-center justify-center rounded-xl border border-indigo-400/30 bg-gradient-to-br from-indigo-500/20 to-purple-500/20 text-indigo-400 shadow-[0_0_12px_rgba(99,102,241,0.25)]">
              <Wallet className="h-4 w-4" aria-hidden="true" />
            </div>
            <span>{isRTL ? "محفظة سب زون الرقمية" : "SubZone Digital Wallet"}</span>
          </div>
          <button
            type="button"
            onClick={() => {
              haptic.selection();
              setCurrency(currency === "EGP" ? "USD" : "EGP");
            }}
            aria-label={
              currency === "EGP"
                ? isRTL ? "التبديل إلى الدولار" : "Switch to USD"
                : isRTL ? "التبديل إلى الجنيه المصري" : "Switch to EGP"
            }
            className="flex h-7 items-center gap-1.5 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 font-mono text-2xs font-bold text-indigo-300 transition-all hover:bg-indigo-500/25 hover:border-indigo-400/50 active:scale-95 shadow-sm"
          >
            <span>{currency}</span>
            <span className="text-[10px] text-indigo-400/70">⇄ {currency === "EGP" ? "USD" : "EGP"}</span>
          </button>
        </div>

        <div className="relative z-10 my-5 flex flex-col items-center justify-center space-y-1.5 text-center">
          <span className="block text-xs font-semibold text-slate-400">
            {isRTL ? "الرصيد المتاح" : "Available balance"}
          </span>
          <div className="flex items-baseline justify-center gap-2">
            <span
              aria-live="polite"
              aria-busy={walletLoading}
              className="text-4xl font-extrabold tracking-tight text-white tabular-nums sm:text-5xl"
            >
              {walletLoading
                ? "…"
                : walletError
                ? "—"
                : currency === "USD"
                ? formatPrice(availableBalance)
                : formatAmount(availableBalance)}
            </span>
            <span className="text-base font-bold text-slate-400 sm:text-lg">
              {currency === "USD" ? "USD" : (wallet?.currency ?? "EGP")}
            </span>
          </div>

          {/* Secondary Currency Equivalent Display */}
          {!walletLoading && !walletError && availableBalance > 0 && (
            <div className="text-xs font-medium text-slate-400 flex items-center justify-center gap-1 pt-0.5">
              <span>≈</span>
              {currency === "USD" ? (
                <span className="tabular-nums font-semibold text-slate-300">
                  {formatAmount(availableBalance)} {wallet?.currency ?? "EGP"}
                </span>
              ) : (
                <span className="tabular-nums font-semibold text-indigo-300">
                  {formatPrice(availableBalance)}
                </span>
              )}
              {fxRate > 0 && (
                <span className="text-[10px] text-slate-500 ps-1 font-mono">
                  (1 USD = {fxRate.toFixed(2)} EGP)
                </span>
              )}
            </div>
          )}

          {lockedBalance > 0 && (
            <div className="flex items-center justify-center gap-1 pt-1 text-xs text-amber-400">
              <Lock className="h-3.5 w-3.5" aria-hidden="true" />
              <span>
                {isRTL
                  ? `محجوز لطلبات السحب: ${currency === "USD" ? formatPrice(lockedBalance) : `${formatAmount(lockedBalance)} ج.م`}`
                  : `Locked in withdrawals: ${currency === "USD" ? formatPrice(lockedBalance) : `${formatAmount(lockedBalance)} EGP`}`}
                {currency === "USD" && ` (${formatAmount(lockedBalance)} EGP)`}
              </span>
            </div>
          )}
        </div>

        {/* Action Buttons: Deposit & Withdraw */}
        <div className="relative z-10 grid grid-cols-2 gap-2.5 mt-4">
          <button
            type="button"
            onClick={() => {
              if (depositCooldown > 0) return;
              setIsDepositModalOpen(true);
              haptic.impact("medium");
            }}
            disabled={depositCooldown > 0 || walletError}
            className={`flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-3 text-xs font-bold transition-all sm:text-sm active:scale-95 ${
              depositCooldown > 0 || walletError
                ? "cursor-not-allowed border border-white/10 bg-slate-800 text-slate-400 opacity-70"
                : "bg-gradient-to-r from-emerald-500 to-teal-600 hover:from-emerald-400 hover:to-teal-500 text-white shadow-md shadow-emerald-500/20"
            }`}
          >
            {depositCooldown > 0 ? (
              <>
                <Clock className="h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
                <span className="font-mono">
                  {isRTL
                    ? `حاول مجدداً خلال ${formatCountdown(depositCooldown)}`
                    : `Try again in ${formatCountdown(depositCooldown)}`}
                </span>
              </>
            ) : (
              <>
                <ArrowUpToLine className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{isRTL ? "إيداع رصيد" : "Deposit funds"}</span>
              </>
            )}
          </button>

          <button
            type="button"
            onClick={() => {
              setIsWithdrawalModalOpen(true);
              haptic.impact("medium");
            }}
            disabled={availableBalance < 50 || !!activeWithdrawal || walletError}
            className="flex min-h-11 items-center justify-center gap-1.5 rounded-xl bg-gradient-to-r from-indigo-500 via-indigo-600 to-purple-600 hover:from-indigo-400 hover:to-purple-500 px-3 text-xs font-bold text-white shadow-md shadow-indigo-500/25 transition-all active:scale-95 disabled:cursor-not-allowed disabled:opacity-40 sm:text-sm"
          >
            <ArrowDownToLine className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {activeWithdrawal
                ? isRTL
                  ? "سحب قيد التنفيذ"
                  : "Withdrawal in Progress"
                : availableBalance < 50
                ? isRTL
                  ? `الحد الأدنى ${currency === "USD" ? formatPrice(50) : "50 ج.م"}`
                  : `Min. ${currency === "USD" ? formatPrice(50) : "50 EGP"}`
                : isRTL
                ? "طلب سحب الأرباح"
                : "Withdraw Funds"}
            </span>
          </button>
        </div>

        {/* Stats Row */}
        <div className="mt-4 grid grid-cols-2 gap-2 border-t border-white/5 pt-4 text-xs text-slate-300">
          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-md bg-emerald-500/15 text-emerald-400">
              <TrendingUp className="h-3.5 w-3.5" aria-hidden="true" />
            </div>
            <div>
              <span className="block text-2xs text-slate-400">{isRTL ? "إجمالي الأرباح" : "Total earned"}</span>
              <span className="font-bold tabular-nums text-emerald-400">
                {currency === "USD"
                  ? formatPrice(Number(wallet?.total_earned ?? 0))
                  : `${formatAmount(Number(wallet?.total_earned ?? 0))} EGP`}
              </span>
              {currency === "USD" && (
                <span className="block text-[10px] text-slate-400 tabular-nums">
                  {formatAmount(Number(wallet?.total_earned ?? 0))} EGP
                </span>
              )}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-md bg-primary/15 text-primary">
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            </div>
            <div>
              <span className="block text-2xs text-slate-400">{isRTL ? "إجمالي المشتريات" : "Total spent"}</span>
              <span className="font-bold tabular-nums text-slate-300">
                {currency === "USD"
                  ? formatPrice(Number(wallet?.total_spent ?? 0))
                  : `${formatAmount(Number(wallet?.total_spent ?? 0))} EGP`}
              </span>
              {currency === "USD" && (
                <span className="block text-[10px] text-slate-400 tabular-nums">
                  {formatAmount(Number(wallet?.total_spent ?? 0))} EGP
                </span>
              )}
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
            aria-pressed={activeTab === "withdrawals"}
            className={`min-h-11 rounded-xl px-3 text-xs font-bold transition-colors ${
              activeTab === "withdrawals"
                ? "bg-primary text-primary-foreground"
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
            aria-pressed={activeTab === "deposits"}
            className={`min-h-11 rounded-xl px-3 text-xs font-bold transition-colors ${
              activeTab === "deposits"
                ? "bg-primary text-primary-foreground"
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
          aria-label={isRTL ? "تحديث المحفظة" : "Refresh wallet"}
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-white/5 bg-slate-900/60 text-slate-400 transition-colors hover:text-white disabled:opacity-40"
        >
          <RefreshCw
            className={`h-4 w-4 ${walletRefreshing ? "animate-spin" : ""}`}
            aria-hidden="true"
          />
        </button>
      </div>

      {/* Active Tab View */}
      {activeTab === "withdrawals" ? (
        <CustomerWithdrawalHistory />
      ) : (
        <div className="space-y-2">
          {depositsLoading ? (
            <div role="status" aria-live="polite" className="space-y-2">
              <span className="sr-only">{t("loading_wallet")}</span>
              {[1, 2, 3].map((i) => (
                <div
                  key={i}
                  aria-hidden="true"
                  className="h-16 animate-pulse rounded-2xl bg-slate-900/60"
                />
              ))}
            </div>
          ) : depositsError ? (
            <div className="flex flex-col items-center gap-2.5 rounded-2xl border border-rose-500/20 bg-slate-900/40 p-6 text-center">
              <AlertCircle className="h-7 w-7 text-rose-400" aria-hidden="true" />
              <p className="text-xs text-slate-300">{t("wallet_load_failed")}</p>
              <button
                type="button"
                onClick={() => refetchDeposits()}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground hover:bg-primary-hover"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                {t("retry")}
              </button>
            </div>
          ) : !depositsData || (depositsData.items?.length ?? 0) === 0 ? (
            <div className="rounded-2xl border border-white/5 bg-slate-900/40 p-6 text-center text-xs text-slate-400">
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
                    className="flex w-full items-center justify-between rounded-2xl border border-white/5 bg-slate-900/70 p-3.5 text-start transition-transform active:scale-[0.98]"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <div
                        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${
                          isCompleted
                            ? "bg-emerald-500/15 text-emerald-400"
                            : isPending
                              ? "bg-amber-500/15 text-amber-400"
                              : "bg-rose-500/15 text-rose-400"
                        }`}
                      >
                        <ArrowDownLeft className="h-4 w-4" aria-hidden="true" />
                      </div>
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <span className="block truncate text-xs font-semibold text-white">
                            {item.wallet_method.toUpperCase().replace("_", " ")}
                          </span>
                          {item.wallet_number_last4 && (
                            <span dir="ltr" className="truncate font-mono text-2xs text-slate-400">
                              (••• {item.wallet_number_last4})
                            </span>
                          )}
                        </div>
                        <span className="block text-2xs text-slate-400">
                          {new Date(item.created_at).toLocaleString(locale, {
                            month: "short",
                            day: "numeric",
                            hour: "2-digit",
                            minute: "2-digit",
                          })}
                        </span>
                      </div>
                    </div>

                    <div className="flex shrink-0 flex-col items-end gap-1 text-end">
                      <span className="text-sm font-bold tabular-nums text-emerald-400">
                        +{formatAmount(Number(item.amount ?? 0))} {item.currency}
                      </span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-2xs font-bold ${
                          isCompleted
                            ? "border-emerald-500/30 bg-emerald-500/15 text-emerald-400"
                            : isPending
                              ? "border-amber-500/30 bg-amber-500/15 text-amber-400"
                              : "border-rose-500/30 bg-rose-500/15 text-rose-400"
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
                <div className="flex items-center justify-between px-1 pt-2 text-xs text-slate-400">
                  <button
                    type="button"
                    onClick={() => setLedgerPage((p) => Math.max(1, p - 1))}
                    disabled={ledgerPage <= 1}
                    aria-label={isRTL ? "الصفحة السابقة" : "Previous page"}
                    className="flex h-11 w-11 items-center justify-center rounded-xl border border-white/5 bg-slate-900 disabled:opacity-40"
                  >
                    {isRTL ? (
                      <ChevronRight className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <ChevronLeft className="h-4 w-4" aria-hidden="true" />
                    )}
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
                    aria-label={isRTL ? "الصفحة التالية" : "Next page"}
                    className="flex h-11 w-11 items-center justify-center rounded-xl border border-white/5 bg-slate-900 disabled:opacity-40"
                  >
                    {isRTL ? (
                      <ChevronLeft className="h-4 w-4" aria-hidden="true" />
                    ) : (
                      <ChevronRight className="h-4 w-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* Active Pending Deposit Notification Banner */}
      {activePendingDeposit && (
        <div className="flex items-center justify-between gap-3 rounded-2xl border border-emerald-500/20 bg-emerald-500/[0.06] p-4">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-400">
              <ArrowUpToLine className="h-5 w-5" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <span className="block text-xs font-bold text-white">
                {isRTL ? "طلب إيداع قيد المتابعة" : "Deposit pending"}
              </span>
              <span className="block truncate font-mono text-2xs text-emerald-400/90">
                +{formatAmount(Number(activePendingDeposit.amount ?? 0))} EGP (
                {activePendingDeposit.wallet_method.replace(/_/g, " ").toUpperCase()})
              </span>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              setSelectedDeposit(activePendingDeposit);
              haptic.impact("light");
            }}
            aria-label={
              isRTL
                ? `عرض طلب الإيداع بمبلغ ${formatAmount(Number(activePendingDeposit.amount ?? 0))} جنيه`
                : `View deposit of ${formatAmount(Number(activePendingDeposit.amount ?? 0))} EGP`
            }
            className="min-h-11 shrink-0 rounded-xl bg-emerald-600 px-3 text-xs font-bold text-white transition-colors hover:bg-emerald-500"
          >
            {isRTL ? "متابعة" : "View"}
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
