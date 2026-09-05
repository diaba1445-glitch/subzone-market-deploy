"use client";

import React, { useState } from "react";
import { patchGiveawayLifecycle } from "@/lib/api/giveaways";
import { ApiError } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { AlertTriangle } from "lucide-react";

export type GiveawayActionType = "activate" | "schedule" | "pause" | "resume" | "cancel" | "end";

export interface GiveawayActionDialogProps {
  isOpen: boolean;
  onClose: () => void;
  giveawayId: number;
  giveawayName: string;
  currentStatus: string;
  action: GiveawayActionType | null;
  onSuccess: () => void;
  refetchGiveaway: () => Promise<unknown>;
}

export function GiveawayActionDialog({
  isOpen,
  onClose,
  giveawayId,
  giveawayName,
  currentStatus,
  action,
  onSuccess,
  refetchGiveaway,
}: GiveawayActionDialogProps) {
  const [scheduleStartsAt, setScheduleStartsAt] = useState<string>("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);

  if (!isOpen || !action) return null;

  const actionConfigs: Record<
    GiveawayActionType,
    { title: string; description: string; buttonText: string; isDestructive: boolean }
  > = {
    activate: {
      title: "Activate Giveaway Campaign",
      description: "Launch this giveaway immediately, allowing Telegram users to draw tickets.",
      buttonText: "Activate Now",
      isDestructive: false,
    },
    schedule: {
      title: "Schedule Giveaway Start",
      description: "Set a future activation timestamp for this campaign.",
      buttonText: "Schedule Campaign",
      isDestructive: false,
    },
    pause: {
      title: "Pause Giveaway Campaign",
      description: "Temporarily prevent users from drawing tickets. Campaign can be resumed at any time.",
      buttonText: "Pause Campaign",
      isDestructive: false,
    },
    resume: {
      title: "Resume Giveaway Campaign",
      description: "Re-enable ticket drawing for this paused giveaway.",
      buttonText: "Resume Campaign",
      isDestructive: false,
    },
    cancel: {
      title: "Cancel Giveaway Campaign",
      description: "Permanently cancel this campaign. Any unclaimed prizes will become unavailable.",
      buttonText: "Confirm Cancellation",
      isDestructive: true,
    },
    end: {
      title: "End Giveaway Campaign",
      description: "Conclude this giveaway campaign immediately. No further tickets can be drawn.",
      buttonText: "End Campaign",
      isDestructive: true,
    },
  };

  const config = actionConfigs[action];

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);
    setConflictMessage(null);

    if (action === "schedule" && !scheduleStartsAt) {
      setErrorMessage("A scheduled start datetime is required.");
      return;
    }

    setIsSubmitting(true);
    try {
      await patchGiveawayLifecycle(giveawayId, {
        action,
        starts_at: action === "schedule" && scheduleStartsAt ? new Date(scheduleStartsAt).toISOString() : undefined,
      });

      onSuccess();
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflictMessage(
          "Action rejected. The giveaway lifecycle state has changed concurrently. The latest state has been loaded."
        );
        await refetchGiveaway();
      } else if (err instanceof ApiError) {
        setErrorMessage(err.message || "Failed to execute lifecycle action.");
      } else {
        setErrorMessage((err as Error)?.message || "An unexpected error occurred.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={() => !isSubmitting && onClose()}
      title={config.title}
      description={config.description}
      size="md"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {conflictMessage && (
          <Alert variant="warning" title="State Conflict Detected">
            {conflictMessage}
          </Alert>
        )}

        {errorMessage && (
          <Alert variant="error" title="Action Denied">
            {errorMessage}
          </Alert>
        )}

        {/* Campaign Identification Banner */}
        <div className="p-3.5 bg-slate-950/70 rounded-xl border border-slate-800 space-y-1.5 text-xs">
          <div className="flex items-center justify-between">
            <span className="text-slate-400 font-medium">Campaign:</span>
            <span className="text-white font-semibold">{giveawayName}</span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-slate-400 font-medium">Current Status:</span>
            <Badge variant="neutral" className="font-mono text-[11px]">
              {currentStatus}
            </Badge>
          </div>
        </div>

        {/* Schedule DateTime Input */}
        {action === "schedule" && (
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Scheduled Start Date & Time (UTC) <span className="text-rose-400">*</span>
            </label>
            <input
              type="datetime-local"
              value={scheduleStartsAt}
              onChange={(e) => setScheduleStartsAt(e.target.value)}
              disabled={isSubmitting}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              required
            />
          </div>
        )}

        {/* Warning for destructive actions */}
        {config.isDestructive && (
          <div className="p-3 bg-rose-950/20 border border-rose-900/40 rounded-xl flex items-start gap-2.5 text-xs text-rose-300">
            <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
            <span>This action is terminal and cannot be undone once executed.</span>
          </div>
        )}

        {/* Buttons */}
        <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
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
            type="submit"
            variant={config.isDestructive ? "danger" : "primary"}
            size="sm"
            disabled={isSubmitting}
            isLoading={isSubmitting}
          >
            {config.buttonText}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
