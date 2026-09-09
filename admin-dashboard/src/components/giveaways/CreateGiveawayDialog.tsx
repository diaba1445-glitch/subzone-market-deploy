"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { createGiveaway, CreateGiveawayPayload } from "@/lib/api/giveaways";
import { getProducts } from "@/lib/api/products";
import { ApiError } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Gift, ShieldCheck, Package, MessageSquareText } from "lucide-react";

export interface CreateGiveawayDialogProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: () => void;
}

export function CreateGiveawayDialog({
  isOpen,
  onClose,
  onSuccess,
}: CreateGiveawayDialogProps) {
  const queryClient = useQueryClient();

  const [name, setName] = useState("");
  const [prizeType, setPrizeType] = useState<"PRODUCT" | "CUSTOM_MESSAGE">("PRODUCT");
  const [productId, setProductId] = useState<number | undefined>(undefined);
  const [winnerMessage, setWinnerMessage] = useState("");
  const [autoBroadcastWinners, setAutoBroadcastWinners] = useState<boolean>(true);
  const [ticketCount, setTicketCount] = useState<number>(100);
  const [winnerCount, setWinnerCount] = useState<number>(1);
  const [description, setDescription] = useState("");
  const [startsAt, setStartsAt] = useState("");
  const [endsAt, setEndsAt] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  // Fetch available products
  const { data: productsData } = useQuery({
    queryKey: ["products", "giveaway-picker"],
    queryFn: () => getProducts({ page_size: 100, is_active: true }),
    enabled: isOpen,
  });
  const products = productsData?.items ?? [];

  const createMutation = useMutation({
    mutationFn: (payload: CreateGiveawayPayload) => createGiveaway(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["giveaways"] });
      onSuccess();
      onClose();
      resetForm();
    },
    onError: (err: ApiError) => {
      setFormError(err.message || "Failed to create giveaway campaign.");
    },
  });

  const resetForm = () => {
    setName("");
    setPrizeType("PRODUCT");
    setProductId(undefined);
    setWinnerMessage("");
    setAutoBroadcastWinners(true);
    setTicketCount(100);
    setWinnerCount(1);
    setDescription("");
    setStartsAt("");
    setEndsAt("");
    setFormError(null);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);

    const trimmedName = name.trim();
    if (!trimmedName) {
      setFormError("Campaign name is required.");
      return;
    }

    if (prizeType === "PRODUCT") {
      if (!productId) {
        setFormError("Please select a prize product from the catalog.");
        return;
      }
    } else {
      if (!winnerMessage.trim()) {
        setFormError("Winner message is required for custom message giveaway.");
        return;
      }
    }

    if (ticketCount < 1 || ticketCount > 1000000) {
      setFormError("Ticket count must be between 1 and 1,000,000.");
      return;
    }

    if (winnerCount < 1 || winnerCount > 1000) {
      setFormError("Winner count must be between 1 and 1,000.");
      return;
    }

    if (winnerCount > ticketCount) {
      setFormError("Winner count cannot exceed total ticket count.");
      return;
    }

    createMutation.mutate({
      name: trimmedName,
      prize_type: prizeType,
      product_id: prizeType === "PRODUCT" ? productId : null,
      winner_message: prizeType === "CUSTOM_MESSAGE" ? winnerMessage.trim() : null,
      auto_broadcast_winners: autoBroadcastWinners,
      ticket_count: ticketCount,
      winner_count: winnerCount,
      description: description.trim() ? description.trim() : undefined,
      starts_at: startsAt ? new Date(startsAt).toISOString() : undefined,
      ends_at: endsAt ? new Date(endsAt).toISOString() : undefined,
    });
  };

  if (!isOpen) return null;

  return (
    <Dialog
      isOpen={isOpen}
      onClose={() => !createMutation.isPending && onClose()}
      title="Create Giveaway Campaign"
      description="Initialize a ticket-based giveaway campaign with cryptographically pre-selected winners."
      size="lg"
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {formError && (
          <Alert variant="error" title="Validation Error">
            {formError}
          </Alert>
        )}

        {/* Cryptographic Pre-selection Notice */}
        <div className="p-3 bg-slate-950/80 rounded-xl border border-slate-800 text-xs text-slate-300 flex items-start gap-2.5">
          <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
          <div className="space-y-0.5">
            <span className="font-semibold text-white">Cryptographic Winner Pre-Selection</span>
            <p className="text-[11px] text-slate-400 leading-relaxed">
              Upon campaign creation, winning ticket IDs are generated using secure random distribution.
              No manual drawing or reroll operations are permitted by the domain.
            </p>
          </div>
        </div>

        {/* Campaign Name */}
        <Input
          label="Campaign Name *"
          placeholder="e.g., Summer Nitro Celebration Giveaway"
          value={name}
          disabled={createMutation.isPending}
          onChange={(e) => setName(e.target.value)}
          required
        />

        {/* Prize Type Option Selector */}
        <div>
          <label className="block text-xs font-medium text-slate-300 mb-1.5">
            Prize Type Option <span className="text-rose-400">*</span>
          </label>
          <div className="grid grid-cols-2 gap-2 p-1 bg-slate-950/80 border border-slate-800 rounded-xl">
            <button
              type="button"
              onClick={() => setPrizeType("PRODUCT")}
              disabled={createMutation.isPending}
              className={`flex items-center justify-center gap-2 py-2 px-3 rounded-lg text-xs font-medium transition-all ${
                prizeType === "PRODUCT"
                  ? "bg-emerald-500/15 border border-emerald-500/30 text-emerald-400 shadow-sm"
                  : "text-slate-400 hover:text-slate-200 border border-transparent"
              }`}
            >
              <Package className="w-3.5 h-3.5" />
              <span>Catalog Product</span>
            </button>
            <button
              type="button"
              onClick={() => setPrizeType("CUSTOM_MESSAGE")}
              disabled={createMutation.isPending}
              className={`flex items-center justify-center gap-2 py-2 px-3 rounded-lg text-xs font-medium transition-all ${
                prizeType === "CUSTOM_MESSAGE"
                  ? "bg-amber-500/15 border border-amber-500/30 text-amber-400 shadow-sm"
                  : "text-slate-400 hover:text-slate-200 border border-transparent"
              }`}
            >
              <MessageSquareText className="w-3.5 h-3.5" />
              <span>Winner Message (No Product)</span>
            </button>
          </div>
        </div>

        {/* Conditional Prize Input */}
        {prizeType === "PRODUCT" ? (
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Prize Product <span className="text-rose-400">*</span>
            </label>
            <select
              value={productId ?? ""}
              onChange={(e) => setProductId(e.target.value ? Number(e.target.value) : undefined)}
              disabled={createMutation.isPending}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              required
            >
              <option value="">Select a catalog product...</option>
              {products.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} (#{p.id})
                </option>
              ))}
            </select>
            <p className="mt-1 text-[11px] text-slate-400">
              When a user wins, an automated zero-cost order will be dispatched to supplier for fulfillment.
            </p>
          </div>
        ) : (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label htmlFor="gw-winner-message" className="block text-xs font-medium text-slate-300">
                Winner Message & Claim Instructions <span className="text-rose-400">*</span>
              </label>
              <span className="text-[10px] text-slate-500">{winnerMessage.length}/2000</span>
            </div>
            <textarea
              id="gw-winner-message"
              rows={4}
              value={winnerMessage}
              onChange={(e) => setWinnerMessage(e.target.value)}
              disabled={createMutation.isPending}
              placeholder="e.g., Congratulations! You won a 3-month Discord Nitro gift. Claim your prize here: https://discord.gift/example or contact @SubZoneSupport."
              className="w-full px-3.5 py-2.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-amber-500 transition-colors"
              required
            />
            <p className="text-[11px] text-slate-400">
              Delivered directly and exclusively to winners in Telegram upon picking a winning ticket (no product order created).
            </p>
          </div>
        )}

        {/* Tickets & Winners Numbers */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <Input
            label="Total Tickets Count *"
            type="number"
            min={1}
            max={1000000}
            value={ticketCount}
            disabled={createMutation.isPending}
            onChange={(e) => setTicketCount(Number(e.target.value))}
            helperText="Total participation tickets in campaign pool (1 - 1,000,000)"
            required
          />

          <Input
            label="Winning Tickets Count *"
            type="number"
            min={1}
            max={1000}
            value={winnerCount}
            disabled={createMutation.isPending}
            onChange={(e) => setWinnerCount(Number(e.target.value))}
            helperText="Number of prize-winning tickets (1 - 1,000)"
            required
          />
        </div>

        {/* Schedule Dates */}
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Scheduled Start (Optional)
            </label>
            <input
              type="datetime-local"
              value={startsAt}
              onChange={(e) => setStartsAt(e.target.value)}
              disabled={createMutation.isPending}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
            />
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1.5">
              Scheduled End (Optional)
            </label>
            <input
              type="datetime-local"
              value={endsAt}
              onChange={(e) => setEndsAt(e.target.value)}
              disabled={createMutation.isPending}
              className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
            />
          </div>
        </div>

        {/* Mass Broadcast Toggle */}
        <div className="flex items-center justify-between p-3.5 bg-slate-900/60 border border-slate-800/80 rounded-xl">
          <div className="space-y-0.5">
            <label htmlFor="gw-auto-broadcast" className="text-xs font-semibold text-slate-200 cursor-pointer flex items-center gap-1.5">
              <span>📢 Mass Broadcast Winner Announcements</span>
            </label>
            <p className="text-[11px] text-slate-400">
              Automatically send a direct message (DM) to all bot users when any ticket wins.
            </p>
          </div>
          <input
            id="gw-auto-broadcast"
            type="checkbox"
            checked={autoBroadcastWinners}
            onChange={(e) => setAutoBroadcastWinners(e.target.checked)}
            disabled={createMutation.isPending}
            className="w-4 h-4 rounded border-slate-700 bg-slate-950 text-emerald-500 focus:ring-emerald-500/20 cursor-pointer"
          />
        </div>

        {/* Description Textarea */}
        <div className="space-y-1.5">
          <label htmlFor="gw-description" className="block text-xs font-medium text-slate-300">
            Campaign Description (Optional)
          </label>
          <textarea
            id="gw-description"
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            disabled={createMutation.isPending}
            placeholder="Details or rules for the giveaway..."
            className="w-full px-3.5 py-2.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors"
          />
        </div>

        {/* Submit Actions */}
        <div className="flex items-center justify-end gap-3 pt-3 border-t border-slate-800">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={createMutation.isPending}
            onClick={onClose}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            variant="primary"
            size="sm"
            disabled={
              createMutation.isPending ||
              !name.trim() ||
              (prizeType === "PRODUCT" ? !productId : !winnerMessage.trim())
            }
            isLoading={createMutation.isPending}
          >
            <Gift className="w-3.5 h-3.5 mr-1.5" />
            <span>Create Campaign</span>
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
