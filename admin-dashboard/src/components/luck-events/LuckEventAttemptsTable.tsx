"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@/context/AuthContext";
import { getLuckEventAttempts } from "@/lib/api/luckEvents";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Skeleton } from "@/components/ui/Skeleton";
import { EmptyState } from "@/components/ui/EmptyState";
import { formatDate } from "@/lib/utils";
import {
  ChevronLeft,
  ChevronRight,
  Trophy,
  XCircle,
  Copy,
  Check,
  Dices,
} from "lucide-react";

interface LuckEventAttemptsTableProps {
  eventId: number;
}

export function LuckEventAttemptsTable({ eventId }: LuckEventAttemptsTableProps) {
  const { user } = useAuth();
  const isSuperadmin = user?.role === "superadmin";

  const [page, setPage] = useState(1);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const { data, isLoading, refetch } = useQuery({
    queryKey: ["luckEventAttempts", eventId, page],
    queryFn: () => getLuckEventAttempts(eventId, { page, page_size: 15 }),
  });

  const handleCopy = (text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(text);
    setTimeout(() => setCopiedId(null), 2000);
  };

  const attempts = data?.items || [];
  const totalPages = data?.total_pages || 1;
  const totalAttempts = data?.total || 0;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-sm font-semibold text-white">Event Play History</h3>
          <p className="text-xs text-slate-400">
            Total attempts recorded: {totalAttempts.toLocaleString()}
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => refetch()}>
          Refresh
        </Button>
      </div>

      <div className="rounded-xl border border-slate-800/80 bg-slate-900/60 overflow-hidden shadow-md">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs text-slate-300">
            <thead className="bg-slate-950/80 text-slate-400 font-semibold uppercase tracking-wider border-b border-slate-800/80">
              <tr>
                <th className="py-3 px-4">Attempt ID</th>
                <th className="py-3 px-4">Customer ID</th>
                <th className="py-3 px-4">Outcome</th>
                <th className="py-3 px-4">Tickets Burned</th>
                <th className="py-3 px-4">Prize Credited</th>
                {isSuperadmin && (
                  <>
                    <th className="py-3 px-4">
                      <span className="flex items-center gap-1 text-indigo-400">
                        <Dices className="w-3.5 h-3.5" />
                        RNG Roll
                      </span>
                    </th>
                    <th className="py-3 px-4">Threshold</th>
                  </>
                )}
                <th className="py-3 px-4 text-right">Timestamp</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 font-medium">
              {isLoading ? (
                [...Array(5)].map((_, i) => (
                  <tr key={i}>
                    <td colSpan={isSuperadmin ? 8 : 6} className="py-3 px-4">
                      <Skeleton className="h-5 w-full" />
                    </td>
                  </tr>
                ))
              ) : attempts.length === 0 ? (
                <tr>
                  <td colSpan={isSuperadmin ? 8 : 6} className="py-8 text-center">
                    <EmptyState
                      title="No attempts recorded"
                      description="No customers have participated in this event yet."
                    />
                  </td>
                </tr>
              ) : (
                attempts.map((att) => (
                  <tr key={att.id} className="hover:bg-slate-800/40 transition-colors">
                    <td className="py-3 px-4 font-mono text-slate-300">
                      <div className="flex items-center gap-1.5">
                        <span className="truncate max-w-[140px]" title={att.attempt_id}>
                          {att.attempt_id}
                        </span>
                        <button
                          onClick={() => handleCopy(att.attempt_id)}
                          className="text-slate-500 hover:text-slate-300 transition-colors p-0.5"
                          title="Copy attempt ID"
                        >
                          {copiedId === att.attempt_id ? (
                            <Check className="w-3 h-3 text-emerald-400" />
                          ) : (
                            <Copy className="w-3 h-3" />
                          )}
                        </button>
                      </div>
                    </td>
                    <td className="py-3 px-4 text-slate-200">
                      <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-slate-800 text-slate-300 font-mono text-[11px]">
                        #{att.customer_id}
                      </span>
                    </td>
                    <td className="py-3 px-4">
                      {att.is_win ? (
                        <Badge variant="success" className="gap-1 font-semibold">
                          <Trophy className="w-3 h-3" />
                          WIN
                        </Badge>
                      ) : (
                        <Badge variant="neutral" className="gap-1 text-slate-400">
                          <XCircle className="w-3 h-3" />
                          LOSS
                        </Badge>
                      )}
                    </td>
                    <td className="py-3 px-4 text-amber-400 font-semibold">
                      {att.tickets_burned}
                    </td>
                    <td className="py-3 px-4 font-semibold text-emerald-400">
                      {att.is_win ? `${Number(att.prize_credited).toLocaleString()} ${att.currency}` : "—"}
                    </td>
                    {isSuperadmin && (
                      <>
                        <td className="py-3 px-4 font-mono text-indigo-300">
                          {att.rng_roll !== null && att.rng_roll !== undefined ? (
                            <span className="px-1.5 py-0.5 rounded bg-indigo-950/60 border border-indigo-800/60">
                              {att.rng_roll}
                            </span>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                        <td className="py-3 px-4 font-mono text-slate-400">
                          {att.threshold !== null && att.threshold !== undefined ? (
                            <span>&le; {att.threshold}</span>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                      </>
                    )}
                    <td className="py-3 px-4 text-right text-slate-400 whitespace-nowrap">
                      {formatDate(att.created_at)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="flex items-center justify-between px-4 py-3 border-t border-slate-800/80 bg-slate-950/50">
            <span className="text-xs text-slate-400">
              Page {page} of {totalPages}
            </span>
            <div className="flex items-center gap-1">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                <ChevronLeft className="w-3.5 h-3.5" />
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                <ChevronRight className="w-3.5 h-3.5" />
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
