"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getCampaignWinners,
  updateWinnerClaimStatus,
  CampaignItem,
  CampaignWinnerItem,
} from "@/lib/api/campaigns";
import { ApiError } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import {
  Trophy,
  Gift,
  CheckCircle2,
  PhoneCall,
  XCircle,
  Clock,
  Send,
  MessageSquare,
  Edit2,
  Save,
  Package,
} from "lucide-react";

export interface CampaignWinnersModalProps {
  isOpen: boolean;
  onClose: () => void;
  campaign: CampaignItem;
}

export function CampaignWinnersModal({
  isOpen,
  onClose,
  campaign,
}: CampaignWinnersModalProps) {
  const queryClient = useQueryClient();

  const [editingNotesWinnerId, setEditingNotesWinnerId] = useState<number | null>(null);
  const [notesText, setNotesText] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);

  const { data: winners = [], isLoading, refetch } = useQuery({
    queryKey: ["campaign-winners", campaign.id],
    queryFn: () => getCampaignWinners(campaign.id),
    enabled: isOpen,
  });

  const statusMutation = useMutation({
    mutationFn: ({
      winnerId,
      status,
      adminNotes,
    }: {
      winnerId: number;
      status: "PENDING_CLAIM" | "CONTACTED" | "CLAIMED" | "CANCELLED";
      adminNotes?: string | null;
    }) => updateWinnerClaimStatus(winnerId, status, adminNotes),
    onSuccess: () => {
      refetch();
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      setEditingNotesWinnerId(null);
    },
    onError: (err: ApiError) => {
      setActionError(err.message || "Failed to update claim status.");
    },
  });

  const handleStatusChange = (
    winnerId: number,
    targetStatus: "PENDING_CLAIM" | "CONTACTED" | "CLAIMED" | "CANCELLED",
    existingNotes?: string | null
  ) => {
    setActionError(null);
    statusMutation.mutate({
      winnerId,
      status: targetStatus,
      adminNotes: existingNotes,
    });
  };

  const handleSaveNotes = (winner: CampaignWinnerItem) => {
    setActionError(null);
    statusMutation.mutate({
      winnerId: winner.id,
      status: winner.fulfillment_status,
      adminNotes: notesText,
    });
  };

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "CLAIMED":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-500/10 text-emerald-300 border border-emerald-500/30">
            <CheckCircle2 className="w-3.5 h-3.5" />
            Claimed
          </span>
        );
      case "CONTACTED":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-blue-500/10 text-blue-300 border border-blue-500/30">
            <PhoneCall className="w-3.5 h-3.5" />
            Contacted Support
          </span>
        );
      case "CANCELLED":
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-red-500/10 text-red-300 border border-red-500/30">
            <XCircle className="w-3.5 h-3.5" />
            Cancelled
          </span>
        );
      case "PENDING_CLAIM":
      default:
        return (
          <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-amber-500/10 text-amber-300 border border-amber-500/30">
            <Clock className="w-3.5 h-3.5" />
            Pending Claim
          </span>
        );
    }
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title={`Winners & Support Claims — ${campaign.title}`}
      size="xl"
    >
      <div className="space-y-4">
        {actionError && <Alert variant="error">{actionError}</Alert>}

        {/* Info header */}
        <div className="p-3 bg-slate-900/60 border border-slate-800 rounded-xl flex items-center justify-between text-xs">
          <div className="flex items-center gap-2 text-slate-300">
            <Trophy className="w-4 h-4 text-amber-400" />
            <span>Total Winners Selected: <b>{winners.length}</b></span>
          </div>
          <div className="text-slate-400">
            Manual Support Claim Lifecycle: <b className="text-indigo-400">PENDING → CONTACTED → CLAIMED</b>
          </div>
        </div>

        {/* Winners table */}
        {isLoading ? (
          <div className="p-8 text-center text-xs text-slate-400">Loading winners...</div>
        ) : winners.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-400 bg-slate-950/50 rounded-xl border border-slate-800">
            No winners recorded for this campaign yet. Execute the draw when the campaign ends.
          </div>
        ) : (
          <div className="space-y-3 max-h-[500px] overflow-y-auto pr-1">
            {winners.map((winner) => (
              <div
                key={winner.id}
                className="bg-slate-950 border border-slate-800 rounded-xl p-4 space-y-3 transition-colors hover:border-slate-700"
              >
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
                  <div className="flex items-center gap-3">
                    {winner.prize_image_url ? (
                      <img
                        src={winner.prize_image_url}
                        alt={winner.prize_title}
                        className="w-12 h-12 rounded-lg object-cover border border-slate-700"
                      />
                    ) : (
                      <div className="w-12 h-12 rounded-lg bg-indigo-950/40 border border-indigo-500/30 flex items-center justify-center text-indigo-400">
                        <Gift className="w-6 h-6" />
                      </div>
                    )}

                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-bold text-white">
                          {winner.username ? `@${winner.username}` : winner.first_name || `User #${winner.user_id}`}
                        </span>
                        <span className="text-[10px] bg-slate-800 text-slate-300 px-1.5 py-0.5 rounded font-mono">
                          TG ID: {winner.telegram_user_id || "N/A"}
                        </span>
                        {winner.claim_reference && (
                          <span className="text-[10px] bg-amber-500/20 text-amber-300 border border-amber-500/40 px-2 py-0.5 rounded font-mono font-bold tracking-wider">
                            Ref: {winner.claim_reference}
                          </span>
                        )}
                        <span className="text-[10px] bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 px-1.5 py-0.5 rounded font-mono">
                          Ticket #{winner.winning_ticket_number}
                        </span>
                      </div>
                      <div className="text-xs text-amber-300 font-medium mt-0.5">
                        Won Prize: <b>{winner.prize_title}</b>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-3">
                    {getStatusBadge(winner.fulfillment_status)}

                    <div className="text-right text-[11px] text-slate-400">
                      <div className="flex items-center gap-1">
                        <Send className="w-3 h-3 text-slate-500" />
                        <span>Notified: </span>
                        <b className={winner.notification_status === "SENT" ? "text-emerald-400" : "text-amber-400"}>
                          {winner.notification_status}
                        </b>
                      </div>
                      {winner.claimed_at && (
                        <div className="text-slate-500 text-[10px]">
                          Claimed: {new Date(winner.claimed_at).toLocaleDateString()}
                        </div>
                      )}
                    </div>
                  </div>
                </div>

                {/* Claim Actions & Notes */}
                <div className="flex flex-col md:flex-row items-start md:items-center justify-between gap-3 pt-1 text-xs">
                  {/* Status update buttons */}
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <span className="text-slate-500 text-[11px] mr-1">Actions:</span>

                    {winner.fulfillment_status !== "CONTACTED" && winner.fulfillment_status !== "CLAIMED" && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => handleStatusChange(winner.id, "CONTACTED", winner.admin_notes)}
                        disabled={statusMutation.isPending}
                        className="text-[11px] h-7 px-2.5 bg-blue-900/20 text-blue-300 border-blue-700/40 hover:bg-blue-900/40"
                      >
                        <PhoneCall className="w-3 h-3 mr-1" />
                        Mark Contacted
                      </Button>
                    )}

                    {winner.fulfillment_status !== "CLAIMED" && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => handleStatusChange(winner.id, "CLAIMED", winner.admin_notes)}
                        disabled={statusMutation.isPending}
                        className="text-[11px] h-7 px-2.5 bg-emerald-900/20 text-emerald-300 border-emerald-700/40 hover:bg-emerald-900/40"
                      >
                        <CheckCircle2 className="w-3 h-3 mr-1" />
                        Mark Claimed
                      </Button>
                    )}

                    {winner.fulfillment_status !== "CANCELLED" && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => handleStatusChange(winner.id, "CANCELLED", winner.admin_notes)}
                        disabled={statusMutation.isPending}
                        className="text-[11px] h-7 px-2.5 bg-red-900/20 text-red-400 border-red-700/40 hover:bg-red-900/40"
                      >
                        <XCircle className="w-3 h-3 mr-1" />
                        Cancel Claim
                      </Button>
                    )}

                    {winner.fulfillment_status === "CLAIMED" && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => handleStatusChange(winner.id, "PENDING_CLAIM", winner.admin_notes)}
                        disabled={statusMutation.isPending}
                        className="text-[11px] h-7 px-2 text-slate-400"
                      >
                        Reset to Pending
                      </Button>
                    )}
                  </div>

                  {/* Admin notes view / edit */}
                  <div className="flex-1 max-w-sm w-full">
                    {editingNotesWinnerId === winner.id ? (
                      <div className="flex items-center gap-1.5">
                        <input
                          type="text"
                          value={notesText}
                          onChange={(e) => setNotesText(e.target.value)}
                          placeholder="Internal support notes..."
                          className="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-indigo-500"
                          autoFocus
                        />
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={() => handleSaveNotes(winner)}
                          disabled={statusMutation.isPending}
                          className="h-7 px-2"
                        >
                          <Save className="w-3 h-3" />
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => setEditingNotesWinnerId(null)}
                          className="h-7 px-2"
                        >
                          ✕
                        </Button>
                      </div>
                    ) : (
                      <div
                        className="flex items-center justify-between bg-slate-900/80 px-2.5 py-1 rounded border border-slate-800 cursor-pointer hover:border-slate-700 transition-colors"
                        onClick={() => {
                          setEditingNotesWinnerId(winner.id);
                          setNotesText(winner.admin_notes || "");
                        }}
                      >
                        <span className="text-[11px] text-slate-400 truncate">
                          {winner.admin_notes ? `Note: ${winner.admin_notes}` : "Add internal note..."}
                        </span>
                        <Edit2 className="w-3 h-3 text-slate-500 shrink-0 ml-1.5" />
                      </div>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Footer */}
        <div className="flex items-center justify-end pt-4 border-t border-slate-800">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
