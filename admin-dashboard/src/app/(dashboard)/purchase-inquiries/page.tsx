"use client";

import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatDate } from "@/lib/utils";
import {
  getSupportPurchaseInquiries,
  SupportPurchaseStatus,
  updateSupportPurchaseInquiry,
} from "@/lib/api/supportPurchases";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { Headset, Package, RefreshCw, Save, UserRound } from "lucide-react";

const statuses: Array<{ value: SupportPurchaseStatus | ""; label: string }> = [
  { value: "", label: "All requests" },
  { value: "NEW", label: "New" },
  { value: "IN_PROGRESS", label: "In progress" },
  { value: "COMPLETED", label: "Completed" },
  { value: "CANCELLED", label: "Cancelled" },
];

const statusOptions = statuses.filter((item) => item.value) as Array<{
  value: SupportPurchaseStatus;
  label: string;
}>;
const PAGE_SIZE = 20;

function statusVariant(status: SupportPurchaseStatus): "success" | "warning" | "danger" | "default" {
  if (status === "COMPLETED") return "success";
  if (status === "NEW") return "warning";
  if (status === "CANCELLED") return "danger";
  return "default";
}

export default function PurchaseInquiriesPage() {
  const [statusFilter, setStatusFilter] = useState<SupportPurchaseStatus | "">("");
  const [page, setPage] = useState(0);
  const [editedStatuses, setEditedStatuses] = useState<Record<number, SupportPurchaseStatus>>({});
  const [editedNotes, setEditedNotes] = useState<Record<number, string>>({});
  const queryClient = useQueryClient();

  const inquiriesQuery = useQuery({
    queryKey: ["supportPurchaseInquiries", statusFilter, page],
    queryFn: () => getSupportPurchaseInquiries(statusFilter, page * PAGE_SIZE, PAGE_SIZE),
    refetchInterval: 30000,
  });

  const updateMutation = useMutation({
    mutationFn: ({
      id,
      status,
      admin_note,
    }: {
      id: number;
      status: SupportPurchaseStatus;
      admin_note: string | null;
    }) => updateSupportPurchaseInquiry(id, { status, admin_note }),
    onSuccess: (updated) => {
      setEditedStatuses((current) => {
        const next = { ...current };
        delete next[updated.id];
        return next;
      });
      setEditedNotes((current) => {
        const next = { ...current };
        delete next[updated.id];
        return next;
      });
      queryClient.invalidateQueries({ queryKey: ["supportPurchaseInquiries"] });
    },
  });

  const inquiries = inquiriesQuery.data?.items ?? [];

  return (
    <div className="space-y-6 p-4 md:p-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <Headset className="h-5 w-5 text-indigo-400" />
            <h1 className="text-xl font-bold text-white">Support Purchase Requests</h1>
          </div>
          <p className="mt-1 text-sm text-slate-400">
            Confirm each request with the customer, arrange payment, and record manual delivery here.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            aria-label="Filter purchase requests by status"
            value={statusFilter}
            onChange={(event) => {
              setStatusFilter(event.target.value as SupportPurchaseStatus | "");
              setPage(0);
            }}
            className="h-10 rounded-xl border border-slate-700 bg-slate-950 px-3 text-sm text-slate-200 focus:border-indigo-500 focus:outline-none"
          >
            {statuses.map((item) => (
              <option key={item.value || "all"} value={item.value}>{item.label}</option>
            ))}
          </select>
          <Button variant="secondary" onClick={() => inquiriesQuery.refetch()} disabled={inquiriesQuery.isFetching}>
            <RefreshCw className={`mr-2 h-4 w-4 ${inquiriesQuery.isFetching ? "animate-spin" : ""}`} />
            Refresh
          </Button>
        </div>
      </div>

      {updateMutation.isError && <Alert variant="error">Couldn't save this request. Please try again.</Alert>}

      {inquiriesQuery.isLoading ? (
        <Card className="p-8 text-center text-sm text-slate-400">Loading requests…</Card>
      ) : inquiriesQuery.isError ? (
        <Card className="p-8 text-center text-sm text-rose-300">Couldn't load support purchase requests.</Card>
      ) : inquiries.length === 0 ? (
        <Card className="p-10 text-center">
          <Headset className="mx-auto h-8 w-8 text-slate-600" />
          <p className="mt-3 font-semibold text-slate-200">No requests found</p>
          <p className="mt-1 text-sm text-slate-500">New support purchases will appear here.</p>
        </Card>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-slate-500">
              Showing {page * PAGE_SIZE + 1}–{page * PAGE_SIZE + inquiries.length} of {inquiriesQuery.data?.total ?? 0} requests
            </p>
            {(page > 0 || page * PAGE_SIZE + inquiries.length < (inquiriesQuery.data?.total ?? 0)) && (
              <div className="flex items-center gap-2">
                <Button variant="secondary" disabled={page === 0} onClick={() => setPage((current) => Math.max(0, current - 1))}>
                  Previous
                </Button>
                <Button
                  variant="secondary"
                  disabled={page * PAGE_SIZE + inquiries.length >= (inquiriesQuery.data?.total ?? 0)}
                  onClick={() => setPage((current) => current + 1)}
                >
                  Next
                </Button>
              </div>
            )}
          </div>
          {inquiries.map((inquiry) => {
            const status = editedStatuses[inquiry.id] ?? inquiry.status;
            const note = editedNotes[inquiry.id] ?? inquiry.admin_note ?? "";
            const customerName = [inquiry.customer_first_name, inquiry.customer_last_name]
              .filter(Boolean)
              .join(" ");
            const isDirty = status !== inquiry.status || note !== (inquiry.admin_note ?? "");

            return (
              <Card key={inquiry.id} className="border-slate-800 bg-slate-900/70 p-4 md:p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-sm font-bold text-indigo-300">{inquiry.reference}</span>
                      <Badge variant={statusVariant(inquiry.status)}>{inquiry.status.replaceAll("_", " ")}</Badge>
                      <span className="text-xs text-slate-500">{formatDate(inquiry.created_at)}</span>
                    </div>
                    <div className="mt-3 flex items-center gap-2 text-sm font-semibold text-white">
                      <Package className="h-4 w-4 text-slate-400" />
                      {inquiry.product_name}
                      <span className="text-xs font-normal text-slate-400">× {inquiry.quantity}</span>
                    </div>
                    <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-400">
                      <span className="inline-flex items-center gap-1.5">
                        <UserRound className="h-3.5 w-3.5" />
                        {customerName || "Customer"}{inquiry.customer_username ? ` (@${inquiry.customer_username})` : ""}
                      </span>
                      <span>Telegram ID: {inquiry.customer_telegram_id}</span>
                      {inquiry.support_conversation_id && <span>Support conversation #{inquiry.support_conversation_id}</span>}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <select
                      aria-label={`Status for ${inquiry.reference}`}
                      value={status}
                      onChange={(event) => setEditedStatuses((current) => ({
                        ...current,
                        [inquiry.id]: event.target.value as SupportPurchaseStatus,
                      }))}
                      className="h-9 rounded-lg border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-200 focus:border-indigo-500 focus:outline-none"
                    >
                      {statusOptions.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                    </select>
                  </div>
                </div>

                <div className="mt-4 flex flex-col gap-3 md:flex-row md:items-end">
                  <label className="min-w-0 flex-1 text-xs font-medium text-slate-300">
                    Staff note · include confirmed price, payment reference, and delivery details
                    <textarea
                      value={note}
                      onChange={(event) => setEditedNotes((current) => ({ ...current, [inquiry.id]: event.target.value }))}
                      rows={2}
                      maxLength={4000}
                      placeholder="Record the quote, payment confirmation, and what support delivered…"
                      className="mt-1.5 w-full resize-y rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-slate-100 placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                  <Button
                    disabled={!isDirty || updateMutation.isPending}
                    onClick={() => updateMutation.mutate({
                      id: inquiry.id,
                      status,
                      admin_note: note.trim() || null,
                    })}
                  >
                    <Save className="mr-2 h-4 w-4" /> Save
                  </Button>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
