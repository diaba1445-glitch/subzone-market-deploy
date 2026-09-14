"use client";

import React, { useState, useEffect } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { executeCampaignDraw, CampaignItem } from "@/lib/api/campaigns";
import { ApiError } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import {
  Trophy,
  Sparkles,
  ShieldCheck,
  CheckCircle2,
  Lock,
  Radio,
  Package,
  Gift,
  ArrowRight,
} from "lucide-react";

export interface RaffleDrawModalProps {
  isOpen: boolean;
  onClose: () => void;
  campaign: CampaignItem;
  onSuccess: () => void;
}

export function RaffleDrawModal({
  isOpen,
  onClose,
  campaign,
  onSuccess,
}: RaffleDrawModalProps) {
  const queryClient = useQueryClient();

  const [drawState, setDrawState] = useState<"IDLE" | "DRAWING_BACKEND" | "ANIMATING_REVEAL" | "COMPLETED">("IDLE");
  const [revealedWinners, setRevealedWinners] = useState<any[]>([]);
  const [currentRevealingIndex, setCurrentRevealingIndex] = useState<number>(-1);
  const [drawResult, setDrawResult] = useState<any | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [customSeed, setCustomSeed] = useState("");

  const drawMutation = useMutation({
    mutationFn: () => executeCampaignDraw(campaign.id, customSeed || undefined),
    onSuccess: (data) => {
      // Backend has determined and persisted the winners with cryptographic secret
      setDrawResult(data);
      setDrawState("ANIMATING_REVEAL");
      setCurrentRevealingIndex(0);
    },
    onError: (err: ApiError) => {
      setErrorMessage(err.message || "Failed to execute raffle draw.");
      setDrawState("IDLE");
    },
  });

  // Step-by-step suspense animation revealing winners
  useEffect(() => {
    if (drawState === "ANIMATING_REVEAL" && drawResult?.winners) {
      if (currentRevealingIndex < drawResult.winners.length) {
        const timer = setTimeout(() => {
          setRevealedWinners((prev) => [...prev, drawResult.winners[currentRevealingIndex]]);
          setCurrentRevealingIndex((prev) => prev + 1);
        }, 1400); // 1.4s per winner suspense
        return () => clearTimeout(timer);
      } else {
        setDrawState("COMPLETED");
        queryClient.invalidateQueries({ queryKey: ["campaigns"] });
        onSuccess();
      }
    }
  }, [drawState, currentRevealingIndex, drawResult, queryClient, onSuccess]);

  const handleStartDraw = () => {
    setErrorMessage(null);
    setRevealedWinners([]);
    setCurrentRevealingIndex(-1);
    setDrawState("DRAWING_BACKEND");
    drawMutation.mutate();
  };

  const resetModal = () => {
    setDrawState("IDLE");
    setRevealedWinners([]);
    setCurrentRevealingIndex(-1);
    setDrawResult(null);
    setErrorMessage(null);
    onClose();
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={resetModal}
      title="Raffle Draw Arena 🏆"
      size="lg"
    >
      <div className="space-y-6">
        {errorMessage && <Alert variant="error">{errorMessage}</Alert>}

        {/* Header / Campaign info */}
        <div className="bg-slate-900/60 border border-slate-800 rounded-xl p-4 flex items-center justify-between">
          <div>
            <div className="text-xs text-indigo-400 font-semibold uppercase tracking-wider">
              Official Weighted Draw
            </div>
            <h3 className="text-base font-bold text-white mt-0.5">{campaign.title}</h3>
            <div className="text-xs text-slate-400 mt-1 flex items-center gap-3">
              <span>🎟️ Total Tickets: <b>{campaign.stats?.total_tickets ?? 0}</b></span>
              <span>👥 Participants: <b>{campaign.stats?.participants_count ?? 0}</b></span>
            </div>
          </div>
          <div className="text-right">
            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold bg-indigo-500/10 text-indigo-300 border border-indigo-500/30">
              <ShieldCheck className="w-3.5 h-3.5" />
              CSPRNG Audit Verified
            </span>
          </div>
        </div>

        {/* Stage 1: IDLE - Confirmation before launch */}
        {drawState === "IDLE" && (
          <div className="bg-slate-950 border border-slate-800 rounded-2xl p-6 text-center space-y-4">
            <div className="w-16 h-16 rounded-full bg-indigo-600/20 border border-indigo-500/40 text-indigo-400 flex items-center justify-center mx-auto shadow-[0_0_30px_rgba(99,102,241,0.25)] animate-pulse">
              <Trophy className="w-8 h-8" />
            </div>

            <div className="max-w-md mx-auto">
              <h4 className="text-base font-bold text-white">Ready to Execute Fair Weighted Draw?</h4>
              <p className="text-xs text-slate-400 mt-1">
                The raffle engine will freeze the eligible participant pool, generate a 256-bit cryptographic commit/reveal secret, select winners proportionally to their ticket weight, and queue automatic Telegram notifications.
              </p>
            </div>

            <div className="max-w-xs mx-auto text-left">
              <label className="block text-[11px] text-slate-400 mb-1">
                Optional Audit Seed / Public Entropy (Leave blank for CSPRNG)
              </label>
              <input
                type="text"
                value={customSeed}
                onChange={(e) => setCustomSeed(e.target.value)}
                placeholder="e.g. Bitcoin Block #912344 Hash"
                className="w-full bg-slate-900 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-white placeholder-slate-600 focus:outline-none focus:border-indigo-500"
              />
            </div>

            <div className="pt-2">
              <Button
                variant="primary"
                size="lg"
                onClick={handleStartDraw}
                className="px-8 py-3 bg-gradient-to-r from-indigo-600 via-purple-600 to-indigo-500 hover:from-indigo-500 hover:to-purple-500 shadow-lg shadow-indigo-600/30 font-bold"
              >
                <Sparkles className="w-5 h-5 mr-2" />
                Launch Live Raffle Draw
              </Button>
            </div>
          </div>
        )}

        {/* Stage 2: DRAWING_BACKEND - Running commit/reveal */}
        {drawState === "DRAWING_BACKEND" && (
          <div className="bg-slate-950 border border-indigo-500/30 rounded-2xl p-8 text-center space-y-4">
            <div className="w-16 h-16 rounded-full border-4 border-indigo-500/20 border-t-indigo-500 animate-spin mx-auto" />
            <div>
              <h4 className="text-sm font-bold text-white">Generating Cryptographic Commit & Random Selection...</h4>
              <p className="text-xs text-slate-400 mt-1">
                Calculating cumulative interval weights, hashing snapshot, and selecting winners...
              </p>
            </div>
          </div>
        )}

        {/* Stage 3 & 4: ANIMATING_REVEAL & COMPLETED */}
        {(drawState === "ANIMATING_REVEAL" || drawState === "COMPLETED") && (
          <div className="space-y-4">
            <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider flex items-center justify-between">
              <span>Revealing Winners ({revealedWinners.length} / {drawResult?.winners?.length || 0})</span>
              {drawState === "ANIMATING_REVEAL" && (
                <span className="text-indigo-400 flex items-center gap-1.5 animate-pulse">
                  <Radio className="w-3.5 h-3.5 text-red-500" />
                  Live Suspense Reveal...
                </span>
              )}
            </div>

            {/* Revealed Winners List */}
            <div className="space-y-3 max-h-80 overflow-y-auto pr-1">
              {revealedWinners.map((winner, idx) => (
                <div
                  key={idx}
                  className="bg-gradient-to-r from-slate-900 via-indigo-950/30 to-slate-900 border border-indigo-500/40 rounded-xl p-4 flex items-center justify-between shadow-[0_0_20px_rgba(99,102,241,0.15)] animate-in fade-in zoom-in-95 duration-500"
                >
                  <div className="flex items-center gap-3.5">
                    <div className="w-10 h-10 rounded-full bg-gradient-to-tr from-amber-500 to-yellow-300 text-slate-950 font-black text-sm flex items-center justify-center shadow-md">
                      #{idx + 1}
                    </div>

                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-bold text-white">
                          {winner.username ? `@${winner.username}` : winner.first_name || `User #${winner.user_id}`}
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
                      <div className="text-xs text-amber-300 font-medium mt-0.5 flex items-center gap-1.5">
                        <Gift className="w-3.5 h-3.5 text-amber-400" />
                        <span>Won: <b>{winner.prize_title}</b></span>
                      </div>
                    </div>
                  </div>

                  <div className="text-right text-xs">
                    <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-emerald-500/10 text-emerald-300 border border-emerald-500/30 font-semibold">
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      Pending Claim
                    </span>
                  </div>
                </div>
              ))}
            </div>

            {/* Cryptographic Audit Trail */}
            {drawState === "COMPLETED" && drawResult && (
              <div className="bg-slate-950 border border-slate-800 rounded-xl p-4 space-y-2.5 text-xs">
                <div className="flex items-center gap-2 text-indigo-400 font-semibold border-b border-slate-800 pb-2">
                  <Lock className="w-3.5 h-3.5" />
                  <span>Fairness & Audit Trail Verification</span>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-[11px] font-mono">
                  <div className="bg-slate-900/70 p-2 rounded border border-slate-800">
                    <span className="text-slate-400 block">Commit Hash:</span>
                    <span className="text-indigo-300 break-all">{drawResult.commit_hash}</span>
                  </div>
                  <div className="bg-slate-900/70 p-2 rounded border border-slate-800">
                    <span className="text-slate-400 block">Revealed Secret:</span>
                    <span className="text-emerald-300 break-all">{drawResult.revealed_secret}</span>
                  </div>
                  <div className="bg-slate-900/70 p-2 rounded border border-slate-800">
                    <span className="text-slate-400 block">Snapshot Hash:</span>
                    <span className="text-slate-300 break-all">{drawResult.snapshot_hash}</span>
                  </div>
                  <div className="bg-slate-900/70 p-2 rounded border border-slate-800">
                    <span className="text-slate-400 block">Algorithm:</span>
                    <span className="text-slate-300">{drawResult.algorithm_version}</span>
                  </div>
                </div>

                <div className="text-[11px] text-emerald-400/90 pt-1 flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                  <span>Idempotent Telegram winner notifications have been successfully queued in the outbox!</span>
                </div>
              </div>
            )}
          </div>
        )}

        {/* Footer */}
        <div className="flex items-center justify-end gap-3 pt-4 border-t border-slate-800">
          <Button
            variant="secondary"
            onClick={resetModal}
            disabled={drawState === "DRAWING_BACKEND" || drawState === "ANIMATING_REVEAL"}
          >
            {drawState === "COMPLETED" ? "Close Arena" : "Cancel"}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
