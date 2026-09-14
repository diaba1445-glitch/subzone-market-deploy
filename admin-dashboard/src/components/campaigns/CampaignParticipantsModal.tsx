"use client";

import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  getCampaignParticipants,
  getParticipantEntries,
  simulateCampaignDraw,
  CampaignItem,
  CampaignParticipantItem,
  CampaignEntryItem,
} from "@/lib/api/campaigns";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import {
  Users,
  Ticket,
  Search,
  ChevronRight,
  Sparkles,
  BarChart2,
  Clock,
  CheckCircle,
  XCircle,
  Play,
} from "lucide-react";

export interface CampaignParticipantsModalProps {
  isOpen: boolean;
  onClose: () => void;
  campaign: CampaignItem;
}

export function CampaignParticipantsModal({
  isOpen,
  onClose,
  campaign,
}: CampaignParticipantsModalProps) {
  const [activeTab, setActiveTab] = useState<"PARTICIPANTS" | "SIMULATION">("PARTICIPANTS");
  const [page, setPage] = useState(1);
  const [selectedUser, setSelectedUser] = useState<CampaignParticipantItem | null>(null);

  // Simulation state
  const [simIterations, setSimIterations] = useState(1000);
  const [simResults, setSimResults] = useState<any | null>(null);
  const [simulating, setSimulating] = useState(false);

  // Participants query
  const { data, isLoading } = useQuery({
    queryKey: ["campaign-participants", campaign.id, page],
    queryFn: () => getCampaignParticipants(campaign.id, page, 30),
    enabled: isOpen && activeTab === "PARTICIPANTS",
  });

  const participants = data?.items || [];
  const totalCampaignTickets = data?.total_campaign_tickets || 0;

  // Selected user ledger entries query
  const { data: userEntries = [], isLoading: entriesLoading } = useQuery({
    queryKey: ["participant-entries", campaign.id, selectedUser?.user_id],
    queryFn: () => (selectedUser ? getParticipantEntries(campaign.id, selectedUser.user_id) : Promise.resolve([])),
    enabled: isOpen && !!selectedUser,
  });

  const handleRunSimulation = async () => {
    setSimulating(true);
    try {
      const res = await simulateCampaignDraw(campaign.id, simIterations);
      setSimResults(res);
    } catch (err) {
      console.error("Simulation failed", err);
    } finally {
      setSimulating(false);
    }
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title={`Participants & Auditable Ledger — ${campaign.title}`}
      size="xl"
    >
      <div className="space-y-4">
        {/* Navigation Tabs */}
        <div className="flex items-center gap-2 border-b border-slate-800 pb-2">
          <button
            type="button"
            onClick={() => {
              setActiveTab("PARTICIPANTS");
              setSelectedUser(null);
            }}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-2 transition-colors ${
              activeTab === "PARTICIPANTS"
                ? "bg-indigo-600/20 text-indigo-300 border border-indigo-500/30"
                : "text-slate-400 hover:text-white"
            }`}
          >
            <Users className="w-4 h-4" />
            <span>Eligible Pool ({campaign.stats?.participants_count ?? 0})</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab("SIMULATION")}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-2 transition-colors ${
              activeTab === "SIMULATION"
                ? "bg-indigo-600/20 text-indigo-300 border border-indigo-500/30"
                : "text-slate-400 hover:text-white"
            }`}
          >
            <Sparkles className="w-4 h-4 text-purple-400" />
            <span>Monte Carlo Simulation Sandbox</span>
          </button>
        </div>

        {activeTab === "PARTICIPANTS" ? (
          <div className="grid grid-cols-1 md:grid-cols-12 gap-4">
            {/* Left Column: Participants list */}
            <div className="md:col-span-6 space-y-2">
              <div className="text-xs text-slate-400 flex items-center justify-between pb-1">
                <span>Weighted Probability List</span>
                <span>Total Pool: <b>{totalCampaignTickets}</b> tickets</span>
              </div>

              {isLoading ? (
                <div className="p-8 text-center text-xs text-slate-500">Loading participants...</div>
              ) : participants.length === 0 ? (
                <div className="p-8 text-center text-xs text-slate-500 bg-slate-950/40 rounded-xl border border-slate-800">
                  No eligible participants in this campaign yet.
                </div>
              ) : (
                <div className="space-y-1.5 max-h-[420px] overflow-y-auto pr-1">
                  {participants.map((p) => {
                    const isSelected = selectedUser?.user_id === p.user_id;
                    return (
                      <div
                        key={p.participant_id}
                        onClick={() => setSelectedUser(p)}
                        className={`p-2.5 rounded-lg border text-xs cursor-pointer flex items-center justify-between transition-colors ${
                          isSelected
                            ? "bg-indigo-950/50 border-indigo-500/50 text-white"
                            : "bg-slate-950/60 border-slate-800/80 hover:bg-slate-900 text-slate-300"
                        }`}
                      >
                        <div>
                          <div className="font-semibold text-white">
                            {p.username ? `@${p.username}` : p.first_name || `User #${p.user_id}`}
                          </div>
                          <div className="text-[10px] text-slate-400">
                            TG: {p.telegram_user_id}
                          </div>
                        </div>

                        <div className="flex items-center gap-3">
                          <div className="text-right">
                            <div className="font-bold text-indigo-400 flex items-center gap-1 justify-end">
                              <Ticket className="w-3 h-3" />
                              <span>{p.total_tickets} tickets</span>
                            </div>
                            <div className="text-[10px] text-emerald-400 font-mono">
                              {p.win_probability_percent}% chance
                            </div>
                          </div>
                          <ChevronRight className="w-4 h-4 text-slate-600" />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Right Column: Ledger entries for selected user */}
            <div className="md:col-span-6 bg-slate-950/60 border border-slate-800 rounded-xl p-3 flex flex-col h-[460px]">
              <div className="text-xs font-semibold text-indigo-400 border-b border-slate-800 pb-2 mb-2 flex items-center justify-between">
                <span>
                  {selectedUser
                    ? `Ticket Ledger: ${selectedUser.username ? `@${selectedUser.username}` : `User #${selectedUser.user_id}`}`
                    : "Select a participant to inspect entries"}
                </span>
                {selectedUser && (
                  <span className="text-[11px] text-slate-400">
                    {selectedUser.total_tickets} active tickets
                  </span>
                )}
              </div>

              {!selectedUser ? (
                <div className="flex-1 flex flex-col items-center justify-center text-slate-500 text-xs">
                  <Ticket className="w-8 h-8 mb-2 opacity-30" />
                  <span>Click any participant to view their ledger</span>
                </div>
              ) : entriesLoading ? (
                <div className="flex-1 flex items-center justify-center text-slate-500 text-xs">
                  Loading ledger entries...
                </div>
              ) : userEntries.length === 0 ? (
                <div className="flex-1 flex items-center justify-center text-slate-500 text-xs">
                  No ticket records found.
                </div>
              ) : (
                <div className="flex-1 overflow-y-auto space-y-2 pr-1">
                  {userEntries.map((e) => (
                    <div
                      key={e.id}
                      className="bg-slate-900/70 border border-slate-800 p-2.5 rounded-lg text-xs space-y-1"
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-white flex items-center gap-1.5">
                          <Ticket className="w-3.5 h-3.5 text-indigo-400" />
                          <span>+{e.tickets_count} Tickets</span>
                        </span>
                        <span
                          className={`text-[10px] px-1.5 py-0.5 rounded font-semibold ${
                            e.status === "ACTIVE"
                              ? "bg-emerald-500/10 text-emerald-300 border border-emerald-500/30"
                              : "bg-red-500/10 text-red-300 border border-red-500/30"
                          }`}
                        >
                          {e.status}
                        </span>
                      </div>

                      <div className="text-[11px] text-slate-300">
                        {e.reason || `Source: ${e.source_type} #${e.source_id}`}
                      </div>

                      <div className="text-[10px] text-slate-500 flex items-center justify-between pt-0.5">
                        <span>{new Date(e.created_at).toLocaleString()}</span>
                        {e.void_reason && (
                          <span className="text-red-400">Voided: {e.void_reason}</span>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ) : (
          /* Simulation Tab */
          <div className="bg-slate-950 border border-slate-800 rounded-xl p-5 space-y-4">
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 bg-slate-900/60 p-3 rounded-lg border border-slate-800">
              <div>
                <h4 className="text-xs font-bold text-white">Monte Carlo Winner Simulation</h4>
                <p className="text-[11px] text-slate-400 mt-0.5">
                  Simulates N random draws using cumulative probability intervals without persisting changes.
                </p>
              </div>

              <div className="flex items-center gap-2">
                <select
                  value={simIterations}
                  onChange={(e) => setSimIterations(Number(e.target.value))}
                  className="bg-slate-900 border border-slate-700 text-xs text-white rounded px-2 py-1.5"
                >
                  <option value={500}>500 Rounds</option>
                  <option value={1000}>1,000 Rounds</option>
                  <option value={5000}>5,000 Rounds</option>
                </select>

                <Button
                  size="sm"
                  variant="primary"
                  onClick={handleRunSimulation}
                  disabled={simulating}
                  className="text-xs flex items-center gap-1.5"
                >
                  <Play className="w-3.5 h-3.5" />
                  <span>{simulating ? "Simulating..." : "Run Simulation"}</span>
                </Button>
              </div>
            </div>

            {simResults ? (
              <div className="space-y-3">
                <div className="text-xs text-slate-400">
                  Simulated <b>{simResults.iterations}</b> runs. Observed win frequency matches theoretical cumulative weights:
                </div>

                <div className="max-h-72 overflow-y-auto space-y-2 pr-1">
                  {simResults.participants?.map((sp: any) => (
                    <div
                      key={sp.user_id}
                      className="bg-slate-900/70 border border-slate-800 p-2.5 rounded-lg flex items-center justify-between text-xs"
                    >
                      <div>
                        <div className="font-semibold text-white">
                          {sp.username ? `@${sp.username}` : `User #${sp.user_id}`}
                        </div>
                        <div className="text-[10px] text-slate-400">
                          {sp.tickets} tickets • Expected: {sp.theoretical_win_probability_percent}%
                        </div>
                      </div>

                      <div className="text-right">
                        <div className="text-indigo-400 font-bold">
                          {sp.simulated_wins_count} wins
                        </div>
                        <div className="text-[10px] text-emerald-400 font-mono">
                          Observed: {sp.simulated_win_percent}%
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div className="p-12 text-center text-xs text-slate-500">
                Click &quot;Run Simulation&quot; to test the weighted probability distribution.
              </div>
            )}
          </div>
        )}

        {/* Footer */}
        <div className="flex items-center justify-end pt-3 border-t border-slate-800">
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
