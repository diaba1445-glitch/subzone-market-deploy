"use client";

import React, { useState } from "react";
import { useAuth } from "@/context/AuthContext";
import {
  LuckEventDetail,
  LuckEventCreateRequest,
  LuckEventPatchRequest,
  createLuckEvent,
  patchLuckEvent,
  getLuckEvent,
} from "@/lib/api/luckEvents";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Alert } from "@/components/ui/Alert";
import { ApiError } from "@/types/api";
import {
  AlertTriangle,
  Coins,
  Calendar,
  Lock,
  RefreshCw,
} from "lucide-react";

interface LuckEventFormProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: (event: LuckEventDetail) => void;
  initialData?: LuckEventDetail | null;
}

// Helper to format ISO to datetime-local input string
function toDateTimeLocal(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  const offsetMs = d.getTimezoneOffset() * 60000;
  const local = new Date(d.getTime() - offsetMs);
  return local.toISOString().slice(0, 16);
}

// Helper to format datetime-local input string to ISO UTC
function toIsoUtc(localVal: string): string | null {
  if (!localVal) return null;
  const d = new Date(localVal);
  if (isNaN(d.getTime())) return null;
  return d.toISOString();
}

function LuckEventFormContent({
  onClose,
  onSuccess,
  initialData,
}: {
  onClose: () => void;
  onSuccess: (event: LuckEventDetail) => void;
  initialData?: LuckEventDetail | null;
}) {
  const { user } = useAuth();
  const isSuperadmin = user?.role === "superadmin";

  const isEdit = Boolean(initialData);
  const hasAttempts = initialData?.has_attempts ?? false;

  // Initialize state directly from props (No cascading renders in useEffect)
  const [name, setName] = useState(initialData?.name || "");
  const [description, setDescription] = useState(initialData?.description || "");
  const [ticketCost, setTicketCost] = useState(
    initialData?.ticket_cost ? String(initialData.ticket_cost) : "5"
  );
  const [prizeAmount, setPrizeAmount] = useState(
    initialData?.prize_amount ? String(initialData.prize_amount) : "50.00"
  );
  const [budgetCap, setBudgetCap] = useState(
    initialData?.budget_cap ? String(initialData.budget_cap) : "500.00"
  );
  const [probabilityBps, setProbabilityBps] = useState(
    initialData?.win_probability_basis_points
      ? String(initialData.win_probability_basis_points)
      : "1000"
  );
  const [maxWinners, setMaxWinners] = useState<string>(
    initialData?.max_winners ? String(initialData.max_winners) : ""
  );
  const [startsAt, setStartsAt] = useState(toDateTimeLocal(initialData?.starts_at));
  const [endsAt, setEndsAt] = useState(toDateTimeLocal(initialData?.ends_at));

  // Concurrency Token
  const [concurrencyToken, setConcurrencyToken] = useState<string>(
    initialData?.updated_at || ""
  );

  // Error & Status State
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [isStaleToken, setIsStaleToken] = useState(false);

  // Handle Refreshing Concurrency Token while preserving user inputs
  const handleRefreshToken = async () => {
    if (!initialData) return;
    try {
      const fresh = await getLuckEvent(initialData.id);
      setConcurrencyToken(fresh.updated_at);
      setIsStaleToken(false);
      setErrorMsg(null);
    } catch {
      setErrorMsg("Failed to refresh event concurrency token. Please retry.");
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setIsStaleToken(false);

    // GAP-06: Client-side date cross-validation
    if (startsAt && endsAt) {
      const startMs = new Date(startsAt).getTime();
      const endMs = new Date(endsAt).getTime();
      if (!isNaN(startMs) && !isNaN(endMs) && endMs <= startMs) {
        setErrorMsg("End date must be after the start date.");
        return;
      }
    }

    setIsSubmitting(true);

    try {
      if (isEdit && initialData) {
        const patchPayload: LuckEventPatchRequest = {
          expected_updated_at: concurrencyToken,
          name: name.trim(),
          description: description.trim() || null,
        };

        if (isSuperadmin) {
          if (!hasAttempts) {
            patchPayload.ticket_cost = Number(ticketCost);
            patchPayload.prize_amount = prizeAmount;
            patchPayload.win_probability_basis_points = Number(probabilityBps);
            patchPayload.starts_at = toIsoUtc(startsAt);
          }
          patchPayload.budget_cap = budgetCap;
          patchPayload.max_winners = maxWinners ? Number(maxWinners) : null;
          patchPayload.ends_at = toIsoUtc(endsAt);
        }

        const updated = await patchLuckEvent(initialData.id, patchPayload);
        onSuccess(updated);
        onClose();
      } else {
        const createPayload: LuckEventCreateRequest = {
          name: name.trim(),
          ticket_cost: Number(ticketCost),
          prize_amount: prizeAmount,
          budget_cap: budgetCap,
          win_probability_basis_points: Number(probabilityBps),
          currency: "EGP",
          max_winners: maxWinners ? Number(maxWinners) : null,
          starts_at: toIsoUtc(startsAt),
          ends_at: toIsoUtc(endsAt),
          description: description.trim() || null,
        };

        const created = await createLuckEvent(createPayload);
        onSuccess(created);
        onClose();
      }
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        if (
          err.status === 409 &&
          (err.code === "LUCK_EVENT_CONCURRENT_MODIFICATION" ||
            err.message.includes("Concurrent modification"))
        ) {
          setIsStaleToken(true);
          setErrorMsg(
            "Concurrent modification detected! Another admin or transaction updated this event. Your local unsaved edits have been preserved below. Click 'Refresh Concurrency Token' to sync and re-submit."
          );
        } else {
          setErrorMsg(err.message || "Failed to save luck event.");
        }
      } else {
        setErrorMsg("An unexpected network or server error occurred.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <Dialog
      isOpen={true}
      onClose={() => {
        if (!isSubmitting) onClose();
      }}
      title={isEdit ? `Edit Luck Event: ${initialData?.name}` : "Create New Luck Event"}
      description={
        isEdit
          ? "Update luck event configuration. Financial fields require Superadmin role and follow attempt immutability rules."
          : "Configure a new luck event. Initial currency is strictly EGP."
      }
      size="lg"
      footer={
        <div className="flex items-center justify-between w-full">
          {isStaleToken ? (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={handleRefreshToken}
              className="gap-1.5 text-indigo-300"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              Refresh Concurrency Token
            </Button>
          ) : (
            <div />
          )}
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={isSubmitting}
              onClick={onClose}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              isLoading={isSubmitting}
              onClick={handleSubmit}
            >
              {isEdit ? "Save Changes" : "Create Event"}
            </Button>
          </div>
        </div>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-4 py-2">
        {errorMsg && (
          <Alert variant={isStaleToken ? "warning" : "error"}>
            <div className="text-xs">{errorMsg}</div>
          </Alert>
        )}

        {/* Basic Fields */}
        <div className="grid grid-cols-1 gap-4">
          <div>
            <label className="block text-xs font-semibold text-slate-300 mb-1">
              Event Name <span className="text-rose-400">*</span>
            </label>
            <Input
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Ramadan Grand Prize Draw"
            />
          </div>

          <div>
            <label className="block text-xs font-semibold text-slate-300 mb-1">
              Description (Optional)
            </label>
            <textarea
              className="w-full rounded-lg bg-slate-950/60 border border-slate-800 p-2.5 text-xs text-white placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-indigo-500 transition-colors resize-none"
              rows={2}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Brief explanation shown to administrators and customers"
            />
          </div>
        </div>

        {/* Financial Configuration Section */}
        <div className="p-3.5 rounded-xl bg-slate-950/40 border border-slate-800/80 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-indigo-400 flex items-center gap-1.5">
              <Coins className="w-3.5 h-3.5" />
              Financial & Probability Rules
            </span>
            {hasAttempts && (
              <span className="text-[11px] text-amber-400 flex items-center gap-1">
                <Lock className="w-3 h-3" /> Attempts recorded: initial financial rules locked
              </span>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">
                Ticket Cost <span className="text-rose-400">*</span>
              </label>
              <Input
                type="number"
                min="1"
                required
                disabled={!isSuperadmin || (isEdit && hasAttempts)}
                value={ticketCost}
                onChange={(e) => setTicketCost(e.target.value)}
              />
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">
                Prize Amount (EGP) <span className="text-rose-400">*</span>
              </label>
              <Input
                type="number"
                step="0.01"
                min="0.01"
                required
                disabled={!isSuperadmin || (isEdit && hasAttempts)}
                value={prizeAmount}
                onChange={(e) => setPrizeAmount(e.target.value)}
              />
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">
                Budget Cap (EGP) <span className="text-rose-400">*</span>
              </label>
              <Input
                type="number"
                step="0.01"
                min="0.01"
                required
                disabled={!isSuperadmin}
                value={budgetCap}
                onChange={(e) => setBudgetCap(e.target.value)}
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">
                Win Probability (Basis Points: 1-10000) <span className="text-rose-400">*</span>
              </label>
              <div className="flex items-center gap-2">
                <Input
                  type="number"
                  min="1"
                  max="10000"
                  required
                  disabled={!isSuperadmin || (isEdit && hasAttempts)}
                  value={probabilityBps}
                  onChange={(e) => setProbabilityBps(e.target.value)}
                />
                <span className="text-xs font-mono text-indigo-400 shrink-0">
                  ={(Number(probabilityBps) / 100).toFixed(2)}%
                </span>
              </div>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">
                Max Winners (Optional Cap)
              </label>
              <Input
                type="number"
                min="1"
                placeholder="Unlimited"
                disabled={!isSuperadmin}
                value={maxWinners}
                onChange={(e) => setMaxWinners(e.target.value)}
              />
            </div>
          </div>
        </div>

        {/* Time Windows */}
        <div className="p-3.5 rounded-xl bg-slate-950/40 border border-slate-800/80 space-y-3">
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
            <Calendar className="w-3.5 h-3.5" />
            Time Schedule (Optional)
          </span>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">
                Starts At (Local Time)
              </label>
              <Input
                type="datetime-local"
                disabled={!isSuperadmin || (isEdit && hasAttempts)}
                value={startsAt}
                onChange={(e) => setStartsAt(e.target.value)}
              />
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">
                Ends At (Local Time)
              </label>
              <Input
                type="datetime-local"
                disabled={!isSuperadmin}
                value={endsAt}
                onChange={(e) => setEndsAt(e.target.value)}
              />
            </div>
          </div>
        </div>
      </form>
    </Dialog>
  );
}

export function LuckEventForm({
  isOpen,
  onClose,
  onSuccess,
  initialData,
}: LuckEventFormProps) {
  if (!isOpen) return null;

  return (
    <LuckEventFormContent
      key={initialData ? `edit-${initialData.id}-${initialData.updated_at}` : "create"}
      onClose={onClose}
      onSuccess={onSuccess}
      initialData={initialData}
    />
  );
}
