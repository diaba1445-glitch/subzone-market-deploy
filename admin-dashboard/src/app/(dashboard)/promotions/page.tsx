"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { getPromotions, updatePromotions, resetPromotions } from "@/lib/api/promotions";
import { AdminPromotionsResponse } from "@/types/models";
import { ApiError } from "@/lib/api/client";
import { formatDate } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  Megaphone,
  Edit3,
  RotateCcw,
  RefreshCw,
  CheckCircle2,
  Clock,
  Sparkles,
  Send,
} from "lucide-react";

export default function PromotionsPage() {
  const queryClient = useQueryClient();

  // Dialog state
  const [isEditOpen, setIsEditOpen] = useState(false);
  const [isResetConfirmOpen, setIsResetConfirmOpen] = useState(false);
  const [editText, setEditText] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);

  // Fetch promotions banner
  const {
    data: promo,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useQuery<AdminPromotionsResponse>({
    queryKey: ["promotions"],
    queryFn: getPromotions,
  });

  // Update promotion mutation
  const updateMutation = useMutation({
    mutationFn: (text: string) => updatePromotions(text),
    onSuccess: (updated) => {
      queryClient.setQueryData(["promotions"], updated);
      setIsEditOpen(false);
      setSuccessNotice("Promotion banner updated and broadcasted to Telegram.");
      setTimeout(() => setSuccessNotice(null), 5000);
    },
    onError: (err: ApiError) => {
      setFormError(err.message || "Failed to update promotion text.");
    },
  });

  // Reset promotion mutation
  const resetMutation = useMutation({
    mutationFn: resetPromotions,
    onSuccess: (resetData) => {
      queryClient.setQueryData(["promotions"], resetData);
      setIsResetConfirmOpen(false);
      setSuccessNotice("Promotion banner reverted to default announcement.");
      setTimeout(() => setSuccessNotice(null), 5000);
    },
    onError: (err: ApiError) => {
      setFormError(err.message || "Failed to reset promotion text.");
    },
  });

  const handleOpenEdit = () => {
    setEditText(promo?.text || "");
    setFormError(null);
    setIsEditOpen(true);
  };

  const handleSaveEdit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    const trimmed = editText.trim();
    if (!trimmed) {
      setFormError("Promotion banner text cannot be empty or whitespace.");
      return;
    }
    if (promo?.max_length && trimmed.length > promo.max_length) {
      setFormError(`Promotion banner text cannot exceed ${promo.max_length} characters.`);
      return;
    }
    updateMutation.mutate(trimmed);
  };

  const handleConfirmReset = () => {
    resetMutation.mutate();
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-bold text-white tracking-tight">Promotions Banner</h1>
            {promo && (
              <Badge variant={promo.is_customized ? "info" : "neutral"} className="text-xs">
                {promo.is_customized ? "Custom Banner Active" : "Default Banner Active"}
              </Badge>
            )}
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Manage the active store promotions announcement broadcasted to Telegram bot customers.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            className="h-9 px-3 text-slate-300 hover:text-white"
            title="Refresh Banner"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isFetching ? "animate-spin text-emerald-400" : ""}`} />
            <span>Refresh</span>
          </Button>

          {promo && (
            <Button
              variant="primary"
              size="sm"
              onClick={handleOpenEdit}
              className="h-9 px-3 text-xs"
            >
              <Edit3 className="w-3.5 h-3.5 mr-1.5" />
              <span>Edit Banner</span>
            </Button>
          )}
        </div>
      </div>

      {/* Success Notification */}
      {successNotice && (
        <Alert variant="success" title="Announcement Updated">
          {successNotice}
        </Alert>
      )}

      {/* Query Error Notice */}
      {isError && (
        <Alert variant="error" title="Failed to Retrieve Promotions">
          {(error as Error)?.message || "An operational error occurred while loading promotions."}
        </Alert>
      )}

      {/* Domain Scope Notice */}
      <Alert variant="info" title="Promotions Announcement Engine">
        This banner is delivered directly to customers interacting with the Telegram storefront bot.
        Subzone operates a dedicated announcement broadcast engine and does not utilize coupon or promo code discounts.
      </Alert>

      {/* Main Promotion Card */}
      {isLoading ? (
        <Card className="p-6 bg-slate-900/80 border-slate-800 space-y-4">
          <Skeleton className="h-6 w-48 rounded-lg" />
          <Skeleton className="h-32 w-full rounded-xl" />
          <div className="flex gap-3">
            <Skeleton className="h-9 w-28 rounded-lg" />
            <Skeleton className="h-9 w-28 rounded-lg" />
          </div>
        </Card>
      ) : promo ? (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Active Banner Display */}
          <Card className="lg:col-span-2 border-slate-800 bg-slate-900/90 shadow-xl overflow-hidden">
            <CardHeader className="border-b border-slate-800/80 bg-slate-950/40">
              <div className="flex items-center justify-between">
                <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                  <Megaphone className="w-4 h-4 text-emerald-400" />
                  <span>Current Telegram Announcement</span>
                </CardTitle>
                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-slate-400 font-mono">
                    {promo.text.length} / {promo.max_length} characters
                  </span>
                </div>
              </div>
              <CardDescription className="text-xs text-slate-400">
                Live text broadcasted in the bot when customers view active sales & promotions.
              </CardDescription>
            </CardHeader>

            <CardContent className="p-5 space-y-4">
              {/* Telegram Preview Bubble */}
              <div className="rounded-xl border border-slate-800 bg-slate-950/80 p-4 shadow-inner relative">
                <div className="flex items-center gap-2 mb-2 pb-2 border-b border-slate-800/60 text-[11px] text-slate-400">
                  <Send className="w-3.5 h-3.5 text-cyan-400" />
                  <span className="font-semibold text-slate-300">Telegram Storefront Message</span>
                  <span className="ml-auto text-[10px] text-slate-500">Live Preview</span>
                </div>
                <div className="text-xs text-slate-200 whitespace-pre-wrap leading-relaxed font-sans">
                  {promo.text}
                </div>
              </div>

              {/* Action Buttons */}
              <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
                <div className="flex items-center gap-2 text-xs text-slate-400">
                  <Clock className="w-3.5 h-3.5 text-slate-500" />
                  <span>Last Updated: {promo.updated_at ? formatDate(promo.updated_at) : "System Default"}</span>
                </div>

                <div className="flex items-center gap-2">
                  {promo.is_customized && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setIsResetConfirmOpen(true)}
                      className="h-8 px-2.5 text-xs text-amber-400 hover:text-amber-300 hover:bg-amber-950/20 border-amber-900/40"
                    >
                      <RotateCcw className="w-3.5 h-3.5 mr-1.5" />
                      <span>Reset to Default</span>
                    </Button>
                  )}

                  <Button
                    variant="primary"
                    size="sm"
                    onClick={handleOpenEdit}
                    className="h-8 px-3 text-xs"
                  >
                    <Edit3 className="w-3.5 h-3.5 mr-1.5" />
                    <span>Edit Announcement</span>
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Configuration Summary Card */}
          <Card className="border-slate-800 bg-slate-900/80">
            <CardHeader className="border-b border-slate-800/80">
              <CardTitle className="text-sm font-semibold text-slate-100 flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-cyan-400" />
                <span>Banner Status</span>
              </CardTitle>
            </CardHeader>
            <CardContent className="p-5 space-y-4 text-xs">
              <div className="space-y-3">
                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Status Mode</span>
                  <span className="text-slate-200 font-semibold flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                    {promo.is_customized ? "Customized Announcement" : "Default Canonical Banner"}
                  </span>
                </div>

                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Max Character Limit</span>
                  <span className="text-slate-200 font-mono font-semibold">{promo.max_length} characters</span>
                </div>

                <div className="p-3 bg-slate-950/60 rounded-xl border border-slate-800">
                  <span className="text-[10px] text-slate-400 uppercase font-medium block mb-1">Channel Distribution</span>
                  <span className="text-slate-200">Telegram Customer Bot</span>
                </div>
              </div>

              <p className="text-[11px] text-slate-500 leading-normal pt-1">
                Updates are immediate. When customers invoke the promotions command in the bot, the current text is transmitted.
              </p>
            </CardContent>
          </Card>
        </div>
      ) : null}

      {/* Edit Promotion Dialog */}
      <Dialog
        isOpen={isEditOpen}
        onClose={() => !updateMutation.isPending && setIsEditOpen(false)}
        title="Edit Promotion Announcement"
        description="Update the promotional text displayed to customers in the Telegram storefront."
        size="lg"
      >
        <form onSubmit={handleSaveEdit} className="space-y-4">
          {formError && (
            <Alert variant="error" title="Validation Error">
              {formError}
            </Alert>
          )}

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label htmlFor="promo-textarea" className="block text-xs font-medium text-slate-300">
                Announcement Text <span className="text-rose-400">*</span>
              </label>
              <span className={`text-[11px] font-mono ${editText.length > (promo?.max_length || 4000) ? "text-rose-400 font-bold" : "text-slate-400"}`}>
                {editText.length} / {promo?.max_length || 4000}
              </span>
            </div>
            <textarea
              id="promo-textarea"
              rows={8}
              value={editText}
              onChange={(e) => setEditText(e.target.value)}
              disabled={updateMutation.isPending}
              placeholder="Enter active promotion announcement..."
              className="w-full px-3.5 py-2.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors font-sans"
            />
          </div>

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={updateMutation.isPending}
              onClick={() => setIsEditOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={updateMutation.isPending || !editText.trim()}
              isLoading={updateMutation.isPending}
            >
              Save & Broadcast
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Reset Confirmation Dialog */}
      <Dialog
        isOpen={isResetConfirmOpen}
        onClose={() => !resetMutation.isPending && setIsResetConfirmOpen(false)}
        title="Revert to Default Banner"
        description="Are you sure you want to reset the promotions announcement to the default system text?"
        size="sm"
      >
        <div className="space-y-4">
          {formError && (
            <Alert variant="error" title="Error">
              {formError}
            </Alert>
          )}

          <p className="text-xs text-slate-300">
            This will overwrite the current custom announcement and restore the canonical default promotion text across all customer Telegram sessions.
          </p>

          <div className="flex items-center justify-end gap-3 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={resetMutation.isPending}
              onClick={() => setIsResetConfirmOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={resetMutation.isPending}
              isLoading={resetMutation.isPending}
              onClick={handleConfirmReset}
            >
              Confirm Reset
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
