"use client";

import React, { useState } from "react";
import { useAuth } from "@/context/AuthContext";
import {
  LuckEventDetail,
  activateLuckEvent,
  pauseLuckEvent,
  resumeLuckEvent,
  completeLuckEvent,
  archiveLuckEvent,
} from "@/lib/api/luckEvents";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { ApiError } from "@/types/api";
import {
  Play,
  Pause,
  CheckCircle2,
  Archive,
  AlertTriangle,
  RotateCcw,
} from "lucide-react";

interface LuckEventLifecycleActionsProps {
  event: LuckEventDetail;
  onSuccess: () => void;
}

type ActionType = "activate" | "pause" | "resume" | "complete" | "archive" | null;

export function LuckEventLifecycleActions({ event, onSuccess }: LuckEventLifecycleActionsProps) {
  const { user } = useAuth();
  const isSuperadmin = user?.role === "superadmin";

  const [confirmAction, setConfirmAction] = useState<ActionType>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const status = event.status;

  const handleAction = async () => {
    if (!confirmAction) return;
    setIsSubmitting(true);
    setErrorMsg(null);

    try {
      if (confirmAction === "activate") {
        await activateLuckEvent(event.id);
      } else if (confirmAction === "pause") {
        await pauseLuckEvent(event.id);
      } else if (confirmAction === "resume") {
        await resumeLuckEvent(event.id);
      } else if (confirmAction === "complete") {
        await completeLuckEvent(event.id);
      } else if (confirmAction === "archive") {
        await archiveLuckEvent(event.id);
      }

      setConfirmAction(null);
      onSuccess();
    } catch (err: unknown) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message || "Failed to update event lifecycle.");
      } else {
        setErrorMsg("An unexpected error occurred.");
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const getActionConfig = (action: ActionType) => {
    switch (action) {
      case "activate":
        return {
          title: "Activate Luck Event",
          description:
            "Activating this event makes it live for customer participation. The backend will verify EGP currency, time-window validity, and run an atomic reconciliation gate before activating.",
          confirmText: "Activate Now",
          variant: "primary" as const,
        };
      case "pause":
        return {
          title: "Pause Luck Event (Emergency Brake)",
          description:
            "Pausing this event immediately halts customer plays and ticket burns. You can resume it later.",
          confirmText: "Pause Event",
          variant: "danger" as const,
        };
      case "resume":
        return {
          title: "Resume Luck Event",
          description:
            "Resuming will run an atomic reconciliation check under the lock and return the event to ACTIVE status.",
          confirmText: "Resume Event",
          variant: "primary" as const,
        };
      case "complete":
        return {
          title: "Complete Luck Event",
          description:
            "Completing marks this event as concluded. No further customer participation is permitted. This is a terminal state.",
          confirmText: "Mark Completed",
          variant: "secondary" as const,
        };
      case "archive":
        return {
          title: "Archive Luck Event",
          description:
            "Archiving permanently locks and retires this event from customer visibility. Note: Reconciliation is bypassed upon archival.",
          confirmText: "Archive Event",
          variant: "danger" as const,
        };
      default:
        return {
          title: "",
          description: "",
          confirmText: "",
          variant: "primary" as const,
        };
    }
  };

  const currentConfig = getActionConfig(confirmAction);

  return (
    <div className="flex flex-wrap items-center gap-2">
      {/* DRAFT -> Activate (Superadmin only) */}
      {status === "DRAFT" && isSuperadmin && (
        <Button
          size="sm"
          variant="primary"
          onClick={() => {
            setErrorMsg(null);
            setConfirmAction("activate");
          }}
          className="gap-1.5"
        >
          <Play className="w-3.5 h-3.5" />
          Activate Event
        </Button>
      )}

      {/* ACTIVE -> Pause (Any active admin) */}
      {status === "ACTIVE" && (
        <Button
          size="sm"
          variant="danger"
          onClick={() => {
            setErrorMsg(null);
            setConfirmAction("pause");
          }}
          className="gap-1.5"
        >
          <Pause className="w-3.5 h-3.5" />
          Pause (Emergency)
        </Button>
      )}

      {/* PAUSED -> Resume (Superadmin only) */}
      {status === "PAUSED" && isSuperadmin && (
        <Button
          size="sm"
          variant="primary"
          onClick={() => {
            setErrorMsg(null);
            setConfirmAction("resume");
          }}
          className="gap-1.5"
        >
          <RotateCcw className="w-3.5 h-3.5" />
          Resume Event
        </Button>
      )}

      {/* ACTIVE, PAUSED, EXHAUSTED -> Complete (Superadmin only) */}
      {["ACTIVE", "PAUSED", "EXHAUSTED"].includes(status) && isSuperadmin && (
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            setErrorMsg(null);
            setConfirmAction("complete");
          }}
          className="gap-1.5 text-slate-300 hover:text-white"
        >
          <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
          Complete
        </Button>
      )}

      {/* ACTIVE, PAUSED, EXHAUSTED, COMPLETED -> Archive (Superadmin only) */}
      {["ACTIVE", "PAUSED", "EXHAUSTED", "COMPLETED"].includes(status) && isSuperadmin && (
        <Button
          size="sm"
          variant="ghost"
          onClick={() => {
            setErrorMsg(null);
            setConfirmAction("archive");
          }}
          className="gap-1.5 text-rose-400 hover:text-rose-300 hover:bg-rose-950/30"
        >
          <Archive className="w-3.5 h-3.5" />
          Archive
        </Button>
      )}

      {/* Confirmation Dialog */}
      <Dialog
        isOpen={confirmAction !== null}
        onClose={() => {
          if (!isSubmitting) setConfirmAction(null);
        }}
        title={currentConfig.title}
        description={currentConfig.description}
        footer={
          <div className="flex items-center justify-end gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={isSubmitting}
              onClick={() => setConfirmAction(null)}
            >
              Cancel
            </Button>
            <Button
              variant={currentConfig.variant}
              size="sm"
              isLoading={isSubmitting}
              onClick={handleAction}
            >
              {currentConfig.confirmText}
            </Button>
          </div>
        }
      >
        <div className="space-y-3 py-2">
          {errorMsg && (
            <Alert variant="error">
              <div className="text-xs">{errorMsg}</div>
            </Alert>
          )}
          <p className="text-sm text-slate-300">
            Event: <span className="font-semibold text-white">{event.name}</span> (ID: #{event.id})
          </p>
          <p className="text-xs text-slate-400">
            Current Status: <span className="font-mono uppercase text-indigo-300">{event.status}</span>
          </p>
        </div>
      </Dialog>
    </div>
  );
}
