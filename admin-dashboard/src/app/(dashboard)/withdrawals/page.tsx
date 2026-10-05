"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getWithdrawals } from "@/lib/api/withdrawals";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Skeleton } from "@/components/ui/Skeleton";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  Banknote,
  Search,
  RotateCw,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Clock,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  ArrowUpRight,
} from "lucide-react";

const STATUS_FILTERS = [
  { label: "All Statuses", value: "" },
  { label: "Requested", value: "REQUESTED" },
  { label: "Approved", value: "APPROVED" },
  { label: "Processing", value: "PROCESSING" },
  { label: "Paid", value: "PAID" },
  { label: "Rejected", value: "REJECTED" },
  { label: "Failed", value: "FAILED" },
  { label: "Cancelled", value: "CANCELLED" },
];

const DESTINATION_FILTERS = [
  { label: "All Destinations", value: "" },
  { label: "Mobile Wallet (Cash)", value: "vodafone_cash" },
  { label: "InstaPay", value: "instapay" },
  { label: "Bank Account", value: "bank_account" },
];

export default function WithdrawalsListPage() {
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [destinationFilter, setDestinationFilter] = useState<string>("");
  const [customerIdInput, setCustomerIdInput] = useState<string>("");
  const [page, setPage] = useState<number>(1);

  const customerIdNum = customerIdInput.trim() ? parseInt(customerIdInput.trim(), 10) : undefined;

  const { data, isLoading, refetch, isFetching } = useQuery({
    queryKey: ["adminWithdrawalsList", statusFilter, destinationFilter, customerIdNum, page],
    queryFn: () =>
      getWithdrawals({
        status: statusFilter || undefined,
        destination_type: destinationFilter || undefined,
        customer_id: isNaN(customerIdNum as number) ? undefined : customerIdNum,
        page,
        page_size: 15,
      }),
  });

  const withdrawals = data?.items || [];
  const totalPages = data?.total_pages || 1;
  const total = data?.total || 0;

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "REQUESTED":
        return <Badge variant="warning">Requested</Badge>;
      case "APPROVED":
        return <Badge variant="info">Approved</Badge>;
      case "PROCESSING":
        return <Badge variant="info">Processing</Badge>;
      case "PAID":
        return <Badge variant="success">Paid</Badge>;
      case "REJECTED":
        return <Badge variant="danger">Rejected</Badge>;
      case "FAILED":
        return <Badge variant="danger">Failed</Badge>;
      case "CANCELLED":
        return <Badge variant="neutral">Cancelled</Badge>;
      default:
        return <Badge variant="neutral">{status}</Badge>;
    }
  };

  const formatDestinationType = (type: string) => {
    switch (type) {
      case "vodafone_cash":
        return "Mobile Wallet (Cash)";
      case "instapay":
        return "InstaPay";
      case "bank_account":
        return "Bank Account";
      default:
        return type;
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2 text-white">
            <Banknote className="w-7 h-7 text-emerald-400" />
            Withdrawal Governance
          </h1>
          <p className="text-slate-400 text-sm mt-1">
            Review, claim, dispatch, and settle customer EGP wallet withdrawal requests.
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
            className="bg-slate-800 border border-slate-700 text-slate-200 text-sm rounded-lg px-3 py-2 focus:ring-emerald-500 focus:border-emerald-500"
          >
            {STATUS_FILTERS.map((f) => (
              <option key={f.value} value={f.value}>
                {f.label}
              </option>
            ))}
          </select>
        </div>

        {/* Destination Type Filter */}
        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Destination</label>
          <select
            value={destinationFilter}
            onChange={(e) => {
              setDestinationFilter(e.target.value);
              setPage(1);
            }}
            className="bg-slate-800 border border-slate-700 text-slate-200 text-sm rounded-lg px-3 py-2 focus:ring-emerald-500 focus:border-emerald-500"
          >
            {DESTINATION_FILTERS.map((f) => (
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
          Found <span className="font-semibold text-white">{total}</span> requests
        </div>
      </div>

      {/* Withdrawals Table */}
      <div className="bg-slate-900/60 border border-slate-800 rounded-xl overflow-hidden">
        {isLoading ? (
          <div className="p-6 space-y-4">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-12 w-full bg-slate-800" />
            ))}
          </div>
        ) : withdrawals.length === 0 ? (
          <EmptyState
            title="No withdrawal requests found"
            description="There are currently no withdrawal requests matching your selected filters."
            icon={<Banknote className="w-10 h-10 text-slate-500" />}
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm text-slate-300">
              <thead className="bg-slate-950/70 text-xs uppercase text-slate-400 tracking-wider border-b border-slate-800">
                <tr>
                  <th className="py-3.5 px-4 font-semibold">ID / Ref</th>
                  <th className="py-3.5 px-4 font-semibold">Customer</th>
                  <th className="py-3.5 px-4 font-semibold">Amount</th>
                  <th className="py-3.5 px-4 font-semibold">Destination</th>
                  <th className="py-3.5 px-4 font-semibold">Status</th>
                  <th className="py-3.5 px-4 font-semibold">Claim Status</th>
                  <th className="py-3.5 px-4 font-semibold">Created At</th>
                  <th className="py-3.5 px-4 font-semibold text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {withdrawals.map((item) => (
                  <tr key={item.id} className="hover:bg-slate-800/40 transition-colors">
                    <td className="py-3.5 px-4">
                      <div className="font-mono text-xs text-emerald-400 font-semibold">
                        {item.internal_withdrawal_id}
                      </div>
                      <div className="text-slate-500 text-xs">#{item.id}</div>
                    </td>
                    <td className="py-3.5 px-4 font-medium text-white">
                      Customer #{item.customer_id}
                    </td>
                    <td className="py-3.5 px-4 font-mono font-semibold text-white">
                      {parseFloat(String(item.amount)).toLocaleString("en-US", {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2,
                      })}{" "}
                      <span className="text-xs text-slate-400 font-normal">{item.currency}</span>
                    </td>
                    <td className="py-3.5 px-4">
                      <div className="text-xs font-semibold text-slate-200">
                        {formatDestinationType(item.destination_type)}
                      </div>
                      <div className="font-mono text-xs text-slate-400">
                        {item.destination_account}
                      </div>
                    </td>
                    <td className="py-3.5 px-4">{getStatusBadge(item.status)}</td>
                    <td className="py-3.5 px-4">
                      {item.status === "PROCESSING" ? (
                        item.is_claim_stale ? (
                          <span className="inline-flex items-center gap-1 text-xs text-amber-400 font-medium">
                            <AlertTriangle className="w-3.5 h-3.5" /> Stale (Expired)
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-xs text-blue-400 font-medium">
                            <Clock className="w-3.5 h-3.5" /> Admin #{item.processing_claimed_by_admin_id} (Gen {item.claim_generation})
                          </span>
                        )
                      ) : (
                        <span className="text-slate-500 text-xs">—</span>
                      )}
                    </td>
                    <td className="py-3.5 px-4 text-xs text-slate-400">
                      {new Date(item.created_at).toLocaleDateString("en-GB", {
                        day: "2-digit",
                        month: "short",
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </td>
                    <td className="py-3.5 px-4 text-right">
                      <Link href={`/withdrawals/${item.id}`}>
                        <Button variant="ghost" size="sm" className="h-8 px-2.5 text-xs text-emerald-400 hover:text-emerald-300">
                          Inspect <ArrowUpRight className="w-3.5 h-3.5 ml-1" />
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
        {totalPages > 1 && (
          <div className="p-4 border-t border-slate-800 flex items-center justify-between">
            <span className="text-xs text-slate-400">
              Page {page} of {totalPages}
            </span>
            <div className="flex gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page <= 1}
              >
                <ChevronLeft className="w-4 h-4 mr-1" /> Prev
              </Button>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page >= totalPages}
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
