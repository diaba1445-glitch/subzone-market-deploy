"use client";

import React, { useState, useEffect } from "react";
import { updateGiveawayCooldowns } from "@/lib/api/giveaways";
import { AdminGiveawayDetail } from "@/types/models";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Alert } from "@/components/ui/Alert";
import { Clock, Zap, Check, AlertTriangle, Sparkles } from "lucide-react";

interface EditCooldownsDialogProps {
  isOpen: boolean;
  onClose: () => void;
  giveawayId: number;
  currentFreeSeconds: number;
  currentBonusSeconds: number;
  onSuccess: (updated: AdminGiveawayDetail) => void;
}

const FREE_PRESETS = [
  { label: "15 min", seconds: 900 },
  { label: "30 min", seconds: 1800 },
  { label: "60 min (Default)", seconds: 3600 },
  { label: "2 hours", seconds: 7200 },
  { label: "6 hours", seconds: 21600 },
  { label: "24 hours", seconds: 86400 },
];

const BONUS_PRESETS = [
  { label: "0 (Instant)", seconds: 0 },
  { label: "1 min", seconds: 60 },
  { label: "5 min (Default)", seconds: 300 },
  { label: "10 min", seconds: 600 },
  { label: "30 min", seconds: 1800 },
  { label: "60 min", seconds: 3600 },
];

export function EditCooldownsDialog({
  isOpen,
  onClose,
  giveawayId,
  currentFreeSeconds,
  currentBonusSeconds,
  onSuccess,
}: EditCooldownsDialogProps) {
  const [freeMins, setFreeMins] = useState<number>(Math.round((currentFreeSeconds || 3600) / 60));
  const [bonusMins, setBonusMins] = useState<number>(Math.round((currentBonusSeconds ?? 300) / 60));
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (isOpen) {
      setFreeMins(Math.max(1, Math.round((currentFreeSeconds || 3600) / 60)));
      setBonusMins(Math.max(0, Math.round((currentBonusSeconds ?? 300) / 60)));
      setErrorMsg(null);
    }
  }, [isOpen, currentFreeSeconds, currentBonusSeconds]);

  if (!isOpen) return null;

  // Validation
  const freeSeconds = freeMins * 60;
  const bonusSeconds = bonusMins * 60;
  const isFreeValid = freeSeconds >= 60 && freeSeconds <= 86400;
  const isBonusValid = bonusSeconds >= 0 && bonusSeconds <= 3600;
  const isValid = isFreeValid && isBonusValid;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isValid) return;

    try {
      setIsSubmitting(true);
      setErrorMsg(null);
      const updated = await updateGiveawayCooldowns(giveawayId, {
        cooldown_seconds: freeSeconds,
        bonus_cooldown_seconds: bonusSeconds,
      });
      onSuccess(updated);
      onClose();
    } catch (err: any) {
      setErrorMsg(err?.message || "Failed to update giveaway cooldowns.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const formatPreviewTime = (minutes: number) => {
    if (minutes <= 0) return "Instant (00:00)";
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    if (h > 0 && m > 0) return `${h}h ${m}m:00`;
    if (h > 0) return `${h}h 00m:00`;
    return `${m.toString().padStart(2, "0")}:00`;
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title="Edit Campaign Cooldown Timers"
      description="Configure independent cooldown periods for free scheduled turns and bonus referral tickets."
      size="lg"
      footer={
        <div className="flex items-center justify-end gap-3 w-full">
          <Button variant="outline" size="sm" onClick={onClose} disabled={isSubmitting}>
            Cancel
          </Button>
          <Button
            variant="primary"
            size="sm"
            onClick={handleSubmit}
            disabled={!isValid || isSubmitting}
            className="bg-amber-500 hover:bg-amber-600 text-slate-950 font-bold"
          >
            {isSubmitting ? "Saving Cooldowns..." : "Save Cooldowns"}
          </Button>
        </div>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-6">
        {errorMsg && (
          <Alert variant="error" title="Update Failed">
            {errorMsg}
          </Alert>
        )}

        {/* 1. Free Turn Cooldown */}
        <div className="space-y-2.5 p-4 rounded-2xl bg-slate-950/60 border border-slate-800">
          <div className="flex items-center justify-between">
            <label className="text-xs font-bold text-slate-200 flex items-center gap-2">
              <Clock className="w-4 h-4 text-amber-400" />
              <span>Free Turn Cooldown (Scheduled Turn)</span>
            </label>
            <span className="text-xs font-mono text-amber-400 font-bold">
              {freeMins} min ({freeSeconds.toLocaleString()}s)
            </span>
          </div>
          <p className="text-[11px] text-slate-400">
            Waiting period required after a player uses their free daily turn. Range: 1 min to 24 hours (86,400s).
          </p>

          {/* Quick Presets */}
          <div className="flex flex-wrap gap-1.5 pt-1">
            {FREE_PRESETS.map((p) => {
              const pMins = p.seconds / 60;
              const isSelected = freeMins === pMins;
              return (
                <button
                  type="button"
                  key={p.seconds}
                  onClick={() => setFreeMins(pMins)}
                  className={`px-2.5 py-1 rounded-lg text-xs font-medium transition border ${
                    isSelected
                      ? "bg-amber-500/20 text-amber-300 border-amber-500/40 shadow-sm"
                      : "bg-slate-900 text-slate-400 border-slate-800 hover:text-white"
                  }`}
                >
                  {p.label}
                </button>
              );
            })}
          </div>

          {/* Numeric Input */}
          <div className="pt-1">
            <div className="flex items-center gap-2">
              <input
                type="number"
                min={1}
                max={1440}
                value={freeMins}
                onChange={(e) => setFreeMins(Number(e.target.value))}
                className="w-32 px-3 py-1.5 rounded-xl bg-slate-900 border border-slate-700 text-white text-xs font-mono focus:outline-none focus:border-amber-400"
              />
              <span className="text-xs text-slate-400">minutes</span>
            </div>
            {!isFreeValid && (
              <p className="text-[11px] text-rose-400 mt-1">Must be between 1 and 1440 minutes (24h).</p>
            )}
          </div>
        </div>

        {/* 2. Bonus Ticket Cooldown */}
        <div className="space-y-2.5 p-4 rounded-2xl bg-slate-950/60 border border-slate-800">
          <div className="flex items-center justify-between">
            <label className="text-xs font-bold text-slate-200 flex items-center gap-2">
              <Zap className="w-4 h-4 text-indigo-400" />
              <span>Bonus Ticket Cooldown (Pacing Guard)</span>
            </label>
            <span className="text-xs font-mono text-indigo-400 font-bold">
              {bonusMins === 0 ? "Instant (0s)" : `${bonusMins} min (${bonusSeconds}s)`}
            </span>
          </div>
          <p className="text-[11px] text-slate-400">
            Pacing delay enforced between consecutive bonus ticket uses to prevent automated rapid-fire board sweeps. Range: 0 to 60 min (3,600s).
          </p>

          {/* Quick Presets */}
          <div className="flex flex-wrap gap-1.5 pt-1">
            {BONUS_PRESETS.map((p) => {
              const pMins = p.seconds / 60;
              const isSelected = bonusMins === pMins;
              return (
                <button
                  type="button"
                  key={p.seconds}
                  onClick={() => setBonusMins(pMins)}
                  className={`px-2.5 py-1 rounded-lg text-xs font-medium transition border ${
                    isSelected
                      ? "bg-indigo-500/20 text-indigo-300 border-indigo-500/40 shadow-sm"
                      : "bg-slate-900 text-slate-400 border-slate-800 hover:text-white"
                  }`}
                >
                  {p.label}
                </button>
              );
            })}
          </div>

          {/* Numeric Input */}
          <div className="pt-1">
            <div className="flex items-center gap-2">
              <input
                type="number"
                min={0}
                max={60}
                value={bonusMins}
                onChange={(e) => setBonusMins(Number(e.target.value))}
                className="w-32 px-3 py-1.5 rounded-xl bg-slate-900 border border-slate-700 text-white text-xs font-mono focus:outline-none focus:border-indigo-400"
              />
              <span className="text-xs text-slate-400">minutes</span>
            </div>
            {!isBonusValid && (
              <p className="text-[11px] text-rose-400 mt-1">Must be between 0 and 60 minutes.</p>
            )}
          </div>
        </div>

        {/* Live Player Experience Preview */}
        <div className="p-4 rounded-2xl bg-gradient-to-br from-slate-900 via-slate-900/80 to-slate-950 border border-white/10 shadow-inner space-y-2">
          <div className="flex items-center gap-2 text-xs font-bold text-slate-300">
            <Sparkles className="w-3.5 h-3.5 text-amber-400" />
            <span>Live Player Timer Preview</span>
          </div>
          <div className="grid grid-cols-2 gap-3 pt-1">
            <div className="p-2.5 rounded-xl bg-slate-950/80 border border-slate-800">
              <span className="text-[10px] text-slate-400 block font-medium">Free Turn Countdown</span>
              <span className="font-mono font-bold text-sm text-amber-300 tracking-wider">
                {formatPreviewTime(freeMins)}
              </span>
            </div>
            <div className="p-2.5 rounded-xl bg-slate-950/80 border border-slate-800">
              <span className="text-[10px] text-slate-400 block font-medium">Bonus Ticket Delay</span>
              <span className="font-mono font-bold text-sm text-indigo-300 tracking-wider">
                {formatPreviewTime(bonusMins)}
              </span>
            </div>
          </div>
          <p className="text-[11px] text-slate-400/90 leading-relaxed pt-1">
            🛡️ <strong>Independent Timers</strong>: When players use bonus tickets, the Free Turn timer continues ticking down uninterrupted in the background.
          </p>
        </div>
      </form>
    </Dialog>
  );
}
