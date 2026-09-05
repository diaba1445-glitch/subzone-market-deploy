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
import { Gift, ShieldCheck } from "lucide-react";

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
  const [productId, setProductId] = useState<number | undefined>(undefined);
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
    setProductId(undefined);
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

    if (!productId) {
      setFormError("Please select a prize product from the catalog.");
      return;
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
      product_id: productId,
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

        {/* Prize Product Picker */}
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
        </div>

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

        {/* Description Textarea */}
        <div className="space-y-1.5">
          <label htmlFor="gw-description" className="block text-xs font-medium text-slate-300">
            Campaign Description (Optional)
          </label>
          <textarea
            id="gw-description"
            rows={3}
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
            disabled={createMutation.isPending || !name.trim() || !productId}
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
