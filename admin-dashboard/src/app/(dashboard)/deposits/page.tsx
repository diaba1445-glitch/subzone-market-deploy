"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getDeposits } from "@/lib/api/deposits";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { EmptyState } from "@/components/ui/EmptyState";
import { formatMoney, formatDate, formatRelativeTime } from "@/lib/utils";
import {
  ArrowDownToLine,
  Search,
  RotateCw,
  ChevronLeft,
  ChevronRight,
  ArrowUpRight,
  CreditCard,
  Smartphone,
  Wallet,
  Coins,
} from "lucide-react";

const STATUS_FILTERS = [
  { label: "All Statuses", value: "" },
  { label: "Pending", value: "PENDING" },
  { label: "Completed", value: "COMPLETED" },
  { label: "Failed", value: "FAILED" },
  { label: "Cancelled", value: "CANCELLED" },
];

const METHOD_FILTERS = [
  { label: "All Methods", value: "" },
  { label: "CryptoBot (USDT)", value: "cryptobot" },
  { label: "Vodafone Cash", value: "vodafone_cash" },
  { label: "InstaPay", value: "instapay" },
  { label: "Orange Cash", value: "orange_cash" },
  { label: "Etisalat Cash", value: "etisalat_cash" },
  { label: "WE Pay", value: "we_pay" },
  { label: "Bank Card", value: "card" },
];

export default function DepositsListPage() {
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [methodFilter, setMethodFilter] = useState<string>("");
  const [customerIdInput, setCustomerIdInput] = useState<string>("");
  const [page, setPage] = useState<number>(1);

  const customerIdNum = customerIdInput.trim() ? parseInt(customerIdInput.trim(), 10) : undefined;

  const { data, isLoading, refetch, isFetching } = useQuery({
    queryKey: ["adminDepositsList", statusFilter, methodFilter, customerIdNum, page],
    queryFn: () =>
      getDeposits({
        status: statusFilter || undefined,
        wallet_method: methodFilter || undefined,
        customer_id: isNaN(customerIdNum as number) ? undefined : customerIdNum,
        page,
        page_size: 15,
      }),
  });

  const deposits = data?.items || [];
  const totalPages = data?.total_pages || 1;
  const total = data?.total || 0;

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "PENDING":
        return <Badge variant="warning">Pending</Badge>;
      case "COMPLETED":
        return <Badge variant="success">Completed</Badge>;
      case "FAILED":
        return <Badge variant="danger">Failed</Badge>;
      case "CANCELLED":
        return <Badge variant="neutral">Cancelled</Badge>;
      default:
        return <Badge variant="neutral">{status}</Badge>;
    }
  };

  const formatMethodLabel = (method: string) => {
    switch (method.toLowerCase()) {
      case "cryptobot":
        return "CryptoBot (USDT)";
      case "vodafone_cash":
        return "Vodafone Cash";
      case "instapay":
        return "InstaPay";
      case "orange_cash":
        return "Orange Cash";
      case "etisalat_cash":
        return "Etisalat Cash";
      case "we_pay":
        return "WE Pay";
      case "card":
        return "Bank Card";
      default:
        return method.replace(/_/g, " ");
    }
  };

  const getMethodIcon = (method: string) => {
    switch (method.toLowerCase()) {
      case "cryptobot":
        return <Coins className="w-3.5 h-3.5 text-cyan-400" />;
      case "card":
        return <CreditCard className="w-3.5 h-3.5 text-indigo-400" />;
      case "instapay":
        return <Smartphone className="w-3.5 h-3.5 text-purple-400" />;
      default:
        return <Wallet className="w-3.5 h-3.5 text-emerald-400" />;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2 text-white">
            <ArrowDownToLine className="w-7 h-7 text-indigo-400" />
            Deposit Governance
          </h1>
          <p className="text-slate-400 text-sm mt-1">
            Monitor, track, and manage incoming customer wallet deposits and payment reconciliations.
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          onClick={() => refetch()}
          disabled={isFetching}
          className="flex items-center gap-2"
        >
          <RotateCw className={`w-4 h-4 ${isFetching ? "animate-spin" : ""}`} />
          Refresh
        </Button>
      </div>

      {/* Filters Bar */}
      <div className="bg-slate-900/60 border border-slate-800 rounded-xl p-4 flex flex-wrap items-center gap-4">
        {/* Status Filter */}
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Status</label>
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="bg-slate-800 border border-slate-700 text-slate-200 text-sm rounded-lg px-3 py-2 focus:ring-indigo-500 focus:border-indigo-500"
          >
            {STATUS_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </div>

        {/* Method Filter */}
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Method</label>
          <select
            value={methodFilter}
            onChange={(e) => {
              setMethodFilter(e.target.value);
              setPage(1);
            }}
            className="bg-slate-800 border border-slate-700 text-slate-200 text-sm rounded-lg px-3 py-2 focus:ring-indigo-500 focus:border-indigo-500"
          >
            {METHOD_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </div>

        {/* Customer ID Filter */}
        <div className="flex flex-col gap-1.5 w-44">
          <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Customer ID</label>
          <div className="relative">
            <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
            <Input
              placeholder="e.g. 1024"
              value={customerIdInput}
              onChange={(e) => {
                setCustomerIdInput(e.target.value);
                setPage(1);
              }}
              className="pl-9 bg-slate-800 border-slate-700 text-sm h-9"
            />
          </div>
        </div>

        {/* Results Counter */}
        <div className="ml-auto text-xs text-slate-400 self-end pb-2">
          Found <span className="font-semibold text-white">{total}</span> deposits
        </div>
      </div>

      {/* Deposits Table */}
      <div className="bg-slate-900/60 border border-slate-800 rounded-xl overflow-hidden shadow-xl">
        {isLoading ? (
          <div className="p-6 space-y-4">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-12 w-full bg-slate-800" />
            ))}
          </div>
        ) : deposits.length === 0 ? (
          <EmptyState
            title="No deposits found"
            description="There are currently no customer deposits matching your selected filters."
            icon={<ArrowDownToLine className="w-10 h-10 text-slate-500" />}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm text-slate-300">
              <thead className="bg-slate-950/70 text-xs uppercase text-slate-400 tracking-wider border-b border-slate-800">
                <tr>
                  <th className="py-3.5 px-4 font-semibold">ID / Reference</th>
                  <th className="py-3.5 px-4 font-semibold">Customer</th>
                  <th className="py-3.5 px-4 font-semibold">Amount</th>
                  <th className="py-3.5 px-4 font-semibold">Payment Method</th>
                  <th className="py-3.5 px-4 font-semibold">Status</th>
                  <th className="py-3.5 px-4 font-semibold">Gateway Ref</th>
                  <th className="py-3.5 px-4 font-semibold">Created At</th>
                  <th className="py-3.5 px-4 font-semibold text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {deposits.map((item) => (
                  <tr key={item.id} className="hover:bg-slate-800/40 transition-colors">
                    {/* ID / Reference */}
                    <td className="py-3.5 px-4">
                      <div className="font-mono text-xs text-indigo-400 font-semibold">
                        {item.internal_deposit_id}
                      </div>
                      <div className="text-slate-500 text-xs">#{item.id}</div>
                    </td>

                    {/* Customer */}
                    <td className="py-3.5 px-4">
                      <Link
                        href={`/customers/${item.customer_id}`}
                        className="font-medium text-slate-200 hover:text-indigo-400 transition-colors flex items-center gap-1 group"
                      >
                        <span>Customer #{item.customer_id}</span>
                        <ArrowUpRight className="w-3 h-3 text-slate-500 group-hover:text-indigo-400 opacity-0 group-hover:opacity-100 transition-all" />
                      </Link>
                    </td>

                    {/* Amount */}
                    <td className="py-3.5 px-4 font-mono font-semibold text-white">
                      <div>{formatMoney(item.amount, item.currency)}</div>
                      {item.deposit_amount_crypto && (
                        <div className="text-[11px] text-cyan-400 font-normal">
                          {item.deposit_amount_crypto} {item.crypto_asset || "USDT"}
                          {item.exchange_rate_snapshot && (
                            <span className="text-slate-500 ml-1">(@ {item.exchange_rate_snapshot})</span>
                          )}
                        </div>
                      )}
                    </td>

                    {/* Method & Number */}
                    <td className="py-3.5 px-4">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                        {getMethodIcon(item.wallet_method)}
                        <span>{formatMethodLabel(item.wallet_method)}</span>
                      </div>
                      <div className="font-mono text-xs text-slate-400">
                        {item.wallet_number_last4 ? `**** ${item.wallet_number_last4}` : "—"}
                      </div>
                    </td>

                    {/* Status */}
                    <td className="py-3.5 px-4">{getStatusBadge(item.status)}</td>

                    {/* Gateway Ref */}
                    <td className="py-3.5 px-4">
                      {item.gateway_transaction_id ? (
                        <span className="font-mono text-xs text-slate-300 block truncate max-w-[140px]" title={item.gateway_transaction_id}>
                          {item.gateway_transaction_id}
                        </span>
                      ) : item.gateway_reference ? (
                        <span className="font-mono text-xs text-slate-400 block truncate max-w-[140px]" title={item.gateway_reference}>
                          {item.gateway_reference}
                        </span>
                      ) : (
                        <span className="text-xs text-slate-500 italic">None</span>
                      )}
                    </td>

                    {/* Created At */}
                    <td className="py-3.5 px-4">
                      <div className="text-xs text-slate-300">{formatDate(item.created_at)}</div>
                      <div className="text-[11px] text-slate-500">{formatRelativeTime(item.created_at)}</div>
                    </td>

                    {/* Actions */}
                    <td className="py-3.5 px-4 text-right">
                      <Link href={`/deposits/${item.id}`}>
                        <Button variant="outline" size="sm" className="h-8 px-2.5 text-xs">
                          Details
                        </Button>
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {/* Pagination Footer */}
        {!isLoading && deposits.length > 0 && (
          <div className="p-4 border-t border-slate-800 flex items-center justify-between bg-slate-950/40">
            <div className="text-xs text-slate-400">
              Page <span className="font-semibold text-white">{page}</span> of{" "}
              <span className="font-semibold text-white">{totalPages}</span>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page <= 1}
                className="h-8 px-2"
              >
                <ChevronLeft className="w-4 h-4 mr-1" /> Prev
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page >= totalPages}
                className="h-8 px-2"
              >
                Next <ChevronRight className="w-4 h-4 ml-1" />
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
