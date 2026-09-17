"use client";

import React from "react";
import { useQuery } from "@tanstack/react-query";
import { getLuckEventReconciliation } from "@/lib/api/luckEvents";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { Alert } from "@/components/ui/Alert";
import { formatDate } from "@/lib/utils";
import {
  CheckCircle2,
  XCircle,
  ShieldCheck,
  ShieldAlert,
  RotateCw,
} from "lucide-react";

interface LuckEventReconciliationProps {
  eventId: number;
}

export function LuckEventReconciliation({ eventId }: LuckEventReconciliationProps) {
  const { data, isLoading, isError, refetch, isFetching } = useQuery({
    queryKey: ["luckEventReconciliation", eventId],
    queryFn: () => getLuckEventReconciliation(eventId),
  });

  if (isLoading) {
    return (
      <Card className="bg-slate-900/60 border-slate-800">
        <CardHeader>
          <Skeleton className="h-6 w-48 mb-2" />
          <Skeleton className="h-4 w-72" />
        </CardHeader>
        <CardContent className="space-y-4">
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-20 w-full" />
        </CardContent>
      </Card>
    );
  }

  if (isError || !data) {
    return (
      <Alert variant="error">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span>Failed to load reconciliation diagnostic report.</span>
          </div>
          <Button size="sm" variant="outline" onClick={() => refetch()}>
            Retry
          </Button>
        </div>
      </Alert>
    );
  }

  const isValid = data.is_valid;

  return (
    <div className="space-y-6">
      {/* Header card with overall status */}
      <Card className="bg-slate-900/70 border-slate-800/80 shadow-md">
        <CardHeader className="flex flex-row items-center justify-between pb-3">
          <div>
            <div className="flex items-center gap-2.5">
              <CardTitle className="text-base text-white">
                Ledger & Invariant Reconciliation
              </CardTitle>
              {isValid ? (
                <Badge variant="success" className="gap-1 font-semibold">
                  <ShieldCheck className="w-3.5 h-3.5" />
                  RECONCILED (CLEAN)
                </Badge>
              ) : (
                <Badge variant="danger" className="gap-1 font-semibold animate-pulse">
                  <ShieldAlert className="w-3.5 h-3.5" />
                  DISCREPANCY DETECTED
                </Badge>
              )}
            </div>
            <CardDescription className="text-xs text-slate-400 mt-1">
              Read-only diagnostic audit checking all 5 mathematical and ledger invariants.
            </CardDescription>
          </div>
          <Button
            size="sm"
            variant="outline"
            onClick={() => refetch()}
            disabled={isFetching}
            className="gap-1.5"
          >
            <RotateCw className={`w-3.5 h-3.5 ${isFetching ? "animate-spin" : ""}`} />
            Refresh Diagnostic
          </Button>
        </CardHeader>

        <CardContent className="space-y-4 pt-1">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 p-3.5 rounded-xl bg-slate-950/60 border border-slate-800/60 text-xs">
            <div>
              <span className="text-slate-500 block uppercase tracking-wider text-[10px]">
                Total Attempts Checked
              </span>
              <span className="font-bold text-white text-sm">{data.total_attempts}</span>
            </div>
            <div>
              <span className="text-slate-500 block uppercase tracking-wider text-[10px]">
                Winning Attempts
              </span>
              <span className="font-bold text-emerald-400 text-sm">{data.winning_attempts}</span>
            </div>
            <div>
              <span className="text-slate-500 block uppercase tracking-wider text-[10px]">
                Losing Attempts
              </span>
              <span className="font-bold text-slate-300 text-sm">{data.losing_attempts}</span>
            </div>
            <div>
              <span className="text-slate-500 block uppercase tracking-wider text-[10px]">
                Report Timestamp
              </span>
              <span className="font-medium text-slate-400 text-[11px]">
                {formatDate(data.reconciled_at)}
              </span>
            </div>
          </div>

          {/* Any global errors */}
          {data.errors && data.errors.length > 0 && (
            <div className="space-y-2">
              {data.errors.map((err, idx) => (
                <Alert key={idx} variant="error">
                  <div className="text-xs">{err}</div>
                </Alert>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Invariant Checks List */}
      <div className="space-y-3">
        <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Invariant Verification Breakdown
        </h4>

        <div className="grid grid-cols-1 gap-3">
          {data.checks.map((chk) => (
            <div
              key={chk.invariant_number}
              className={`p-4 rounded-xl border transition-all ${
                chk.passed
                  ? "bg-slate-900/50 border-slate-800/80"
                  : "bg-rose-950/20 border-rose-800/50 shadow-sm shadow-rose-950/30"
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-start gap-3">
                  <div className="mt-0.5">
                    {chk.passed ? (
                      <CheckCircle2 className="w-5 h-5 text-emerald-400" />
                    ) : (
                      <XCircle className="w-5 h-5 text-rose-400" />
                    )}
                  </div>
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-mono px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                        Check #{chk.invariant_number}
                      </span>
                      <h5 className="text-sm font-semibold text-white">{chk.name}</h5>
                    </div>
                    <p className="text-xs text-slate-400 mt-1 leading-relaxed">
                      {chk.details}
                    </p>
                  </div>
                </div>

                <Badge variant={chk.passed ? "success" : "danger"} className="shrink-0 text-[11px]">
                  {chk.passed ? "PASSED" : "FAILED"}
                </Badge>
              </div>

              {!chk.passed && (
                <div className="mt-3 pt-3 border-t border-rose-900/40 grid grid-cols-2 gap-2 text-xs font-mono">
                  <div className="p-2 rounded bg-slate-950/60 text-slate-300">
                    <span className="text-slate-500 block text-[10px]">Expected:</span>
                    {JSON.stringify(chk.expected)}
                  </div>
                  <div className="p-2 rounded bg-rose-950/40 text-rose-200">
                    <span className="text-rose-400 block text-[10px]">Actual:</span>
                    {JSON.stringify(chk.actual)}
                  </div>
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
