"use client";

import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Sparkles,
  Ticket,
  Trophy,
  Gift,
  Loader2,
  AlertCircle,
  X,
  Play,
  RotateCcw,
  History,
  ChevronLeft,
  ChevronRight,
  CheckCircle2,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import {
  getMarketLuckEvents,
  getCustomerTicketBalance,
  playMarketLuckEvent,
  getLuckAttemptHistory,
} from "@/lib/api/market";
import {
  LuckEventListItem,
  LuckPlayResponse,
  CustomerTicketBalanceResponse,
  LuckAttemptHistoryItem,
  LuckAttemptHistoryResponse,
} from "@/types/market";

function generateAttemptId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

/** Map event status to a human-readable badge label */
function statusLabel(status: string, isRTL: boolean): string {
  switch (status) {
    case "ACTIVE":
      return isRTL ? "نشط" : "Active";
    case "COMPLETED":
      return isRTL ? "منتهي" : "Completed";
    case "EXHAUSTED":
      return isRTL ? "نفدت الجوائز" : "Prizes Exhausted";
    case "PAUSED":
      return isRTL ? "متوقف مؤقتاً" : "Paused";
    default:
      return status;
  }
}

/** Returns true only when players can actually submit a play */
function isPlayable(status: string): boolean {
  return status === "ACTIVE";
}

export function LuckArenaView() {
  const { isRTL, haptic, isReady } = useTelegram();
  const queryClient = useQueryClient();

  // Tab: "events" | "history"
  const [activeTab, setActiveTab] = useState<"events" | "history">("events");
  const [historyPage, setHistoryPage] = useState(1);

  const { data: events = [], isLoading: eventsLoading, isError } = useQuery<LuckEventListItem[]>({
    queryKey: ["market", "luck-events"],
    queryFn: getMarketLuckEvents,
    enabled: isReady,
  });

  const { data: ticketBalance } = useQuery<CustomerTicketBalanceResponse>({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
    enabled: isReady,
  });

  // GAP-14: Luck attempt history — only loaded when history tab is active
  const { data: historyData, isLoading: historyLoading } = useQuery<LuckAttemptHistoryResponse>({
    queryKey: ["market", "luck-events", "attempts", { page: historyPage }],
    queryFn: () => getLuckAttemptHistory(historyPage, 15),
    enabled: isReady && activeTab === "history",
  });

  const availableTickets = ticketBalance?.available_tickets ?? 0;

  // Selected event for playing
  const [selectedEvent, setSelectedEvent] = useState<LuckEventListItem | null>(null);
  const [attemptId, setAttemptId] = useState<string>(() => generateAttemptId());
  const [isPlaying, setIsPlaying] = useState(false);
  const [playResult, setPlayResult] = useState<LuckPlayResponse | null>(null);
  const [playError, setPlayError] = useState<string | null>(null);
  const [wheelSpinning, setWheelSpinning] = useState(false);

  const handleOpenPlay = (event: LuckEventListItem) => {
    // GAP-10: only allow opening play modal for ACTIVE events
    if (!isPlayable(event.status)) return;
    setSelectedEvent(event);
    setAttemptId(generateAttemptId()); // Fresh attempt ID per session
    setPlayResult(null);
    setPlayError(null);
    setWheelSpinning(false);
    haptic.selection();
  };

  const handleClosePlay = () => {
    setSelectedEvent(null);
    setPlayResult(null);
    setPlayError(null);
    setWheelSpinning(false);
  };

  const handleExecutePlay = async () => {
    if (!selectedEvent) return;
    if (availableTickets < selectedEvent.ticket_cost) {
      setPlayError(
        isRTL
          ? `أنت بحاجة إلى ${selectedEvent.ticket_cost} تذكرة للمشاركة (لديك ${availableTickets})`
          : `You need ${selectedEvent.ticket_cost} tickets to play (you have ${availableTickets})`
      );
      return;
    }

    setIsPlaying(true);
    setPlayError(null);
    haptic.impact("medium");

    // Check prefers-reduced-motion
    const prefersReducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (!prefersReducedMotion) {
      setWheelSpinning(true);
    }

    try {
      // Server is the sole authority for outcome
      const res = await playMarketLuckEvent(selectedEvent.id, {
        attempt_id: attemptId, // Preserved across retries!
        tickets_to_spend: selectedEvent.ticket_cost,
        currency: "EGP",
      });

      if (!prefersReducedMotion) {
        // Allow brief 1.5s visual animation before displaying authoritative result
        await new Promise((resolve) => setTimeout(resolve, 1500));
      }

      setPlayResult(res);

      if (res.is_win) {
        haptic.notification("success");
      } else {
        haptic.notification("warning");
      }

      // Invalidate relevant caches
      queryClient.invalidateQueries({ queryKey: ["market", "tickets", "balance"] });
      queryClient.invalidateQueries({ queryKey: ["market", "tickets", "history"] });
      queryClient.invalidateQueries({ queryKey: ["market", "wallet"] });
      queryClient.invalidateQueries({ queryKey: ["market", "wallet", "history"] });
      queryClient.invalidateQueries({ queryKey: ["market", "luck-events"] });
      // GAP-14: Invalidate history so it refreshes when user switches tab
      queryClient.invalidateQueries({ queryKey: ["market", "luck-events", "attempts"] });
    } catch (err: unknown) {
      haptic.notification("error");

      // GAP-10: if event expired/completed in the meantime, refresh event list
      const isExpiredError =
        err instanceof Error &&
        (err.message.toLowerCase().includes("completed") ||
          err.message.toLowerCase().includes("exhausted") ||
          err.message.toLowerCase().includes("expired") ||
          err.message.toLowerCase().includes("not active"));
      if (isExpiredError) {
        queryClient.invalidateQueries({ queryKey: ["market", "luck-events"] });
        setPlayError(
          isRTL
            ? "انتهت هذه الفعالية أو نفدت جوائزها. جاري التحديث..."
            : "This event has ended or prizes are exhausted. Refreshing..."
        );
        handleClosePlay();
      } else {
        setPlayError(
          err instanceof Error
            ? err.message
            : isRTL
            ? "فشلت المحاولة، يرجى إعادة المحاولة"
            : "Play attempt failed, please retry"
        );
      }
    } finally {
      setIsPlaying(false);
      setWheelSpinning(false);
    }
  };

  const historyTotalPages = historyData?.total_pages ?? 1;

  return (
    <div className="space-y-4" dir={isRTL ? "rtl" : "ltr"}>
      {/* Header Banner */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-r from-purple-900/60 via-indigo-900/40 to-blue-900/50 border border-purple-500/30 p-5 shadow-xl">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="w-12 h-12 rounded-2xl bg-purple-500/20 border border-purple-500/30 flex items-center justify-center text-purple-400">
              <Trophy className="w-6 h-6" />
            </div>
            <div>
              <h3 className="font-bold text-base text-white">
                {isRTL ? "ساحة سحوبات الحظ | Luck Arena" : "Luck Arena"}
              </h3>
              <p className="text-xs text-slate-300">
                {isRTL ? "استخدم تذاكرك للفوز بجوائز نقدية فورية!" : "Use tickets to win instant cash prizes!"}
              </p>
            </div>
          </div>

          <div className="px-3 py-1.5 rounded-2xl bg-amber-500/20 border border-amber-500/30 text-right rtl:text-left">
            <span className="block text-[10px] text-amber-300 font-semibold">
              {isRTL ? "تذاكر" : "Tickets"}
            </span>
            <span className="text-sm font-black text-amber-400 flex items-center gap-1 justify-end">
              <Ticket className="w-3.5 h-3.5" />
              {availableTickets}
            </span>
          </div>
        </div>
      </div>

      {/* Tab Switcher: Events / History (GAP-14) */}
      <div className="grid grid-cols-2 gap-1 p-1 bg-slate-900/60 rounded-2xl border border-white/5">
        <button
          type="button"
          onClick={() => { setActiveTab("events"); haptic.selection(); }}
          className={`py-2 px-3 rounded-xl text-xs font-bold transition min-h-[40px] flex items-center justify-center gap-1.5 ${
            activeTab === "events"
              ? "bg-slate-800 text-white shadow"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <Sparkles className="w-3.5 h-3.5" />
          {isRTL ? "السحوبات" : "Events"}
        </button>
        <button
          type="button"
          onClick={() => { setActiveTab("history"); haptic.selection(); }}
          className={`py-2 px-3 rounded-xl text-xs font-bold transition min-h-[40px] flex items-center justify-center gap-1.5 ${
            activeTab === "history"
              ? "bg-slate-800 text-white shadow"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <History className="w-3.5 h-3.5" />
          {isRTL ? "تاريخ مشاركاتي" : "My History"}
        </button>
      </div>

      {/* Events Tab */}
      {activeTab === "events" && (
        <>
          {eventsLoading ? (
            <div className="space-y-3">
              {[1, 2].map((i) => (
                <div key={i} className="h-32 bg-slate-900/60 rounded-3xl animate-pulse" />
              ))}
            </div>
          ) : isError ? (
            <div className="p-6 rounded-3xl bg-slate-900/60 border border-white/5 text-center text-xs text-rose-400">
              {isRTL ? "تعذر تحميل فعاليات الحظ" : "Failed to load Luck Events"}
            </div>
          ) : events.length === 0 ? (
            <div className="p-8 rounded-3xl bg-slate-900/40 border border-white/5 text-center text-xs text-slate-400">
              {isRTL ? "لا توجد سحوبات حظ نشطة حالياً. ترقبوا قريباً!" : "No active Luck Events at the moment. Stay tuned!"}
            </div>
          ) : (
            <div className="grid gap-3">
              {events.map((event: LuckEventListItem) => {
                const canAfford = availableTickets >= event.ticket_cost;
                // GAP-10: disable play for non-ACTIVE events
                const playable = isPlayable(event.status);
                const btnEnabled = playable && canAfford;
                return (
                  <div
                    key={event.id}
                    className="relative overflow-hidden rounded-3xl bg-slate-900/80 border border-white/10 p-5 shadow-lg flex flex-col justify-between hover:border-purple-500/30 transition"
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2 mb-2">
                        <div>
                          <span
                            className={`inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold border mb-1 ${
                              playable
                                ? "bg-purple-500/20 text-purple-400 border-purple-500/30"
                                : "bg-slate-700/60 text-slate-400 border-slate-600/30"
                            }`}
                          >
                            {statusLabel(event.status, isRTL)}
                          </span>
                          <h4 className="font-bold text-base text-white">{event.name}</h4>
                        </div>

                        <div className="flex items-center gap-1 text-xs font-bold text-amber-400 bg-amber-500/10 px-2.5 py-1 rounded-xl border border-amber-500/20">
                          <Ticket className="w-3.5 h-3.5" />
                          <span>{event.ticket_cost}</span>
                          <span className="text-[10px] font-normal text-slate-400">
                            {isRTL ? "تذكرة" : "tickets"}
                          </span>
                        </div>
                      </div>

                      <div className="flex items-center gap-4 text-xs text-slate-400 my-3">
                        <div className="flex items-center gap-1">
                          <Gift className="w-3.5 h-3.5 text-blue-400" />
                          <span>
                            {isRTL ? "الجوائز المتبقية:" : "Remaining Prizes:"}{" "}
                            <b className="text-white">{event.remaining_prizes_count}</b>
                          </span>
                        </div>
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={() => handleOpenPlay(event)}
                      disabled={!btnEnabled}
                      className={`w-full py-3 px-4 rounded-2xl font-bold text-xs transition flex items-center justify-center gap-2 min-h-[44px] ${
                        btnEnabled
                          ? "bg-gradient-to-r from-purple-600 to-indigo-600 hover:from-purple-500 hover:to-indigo-500 text-white shadow-lg shadow-purple-600/25"
                          : "bg-slate-800 text-slate-400 border border-white/5 cursor-not-allowed"
                      }`}
                    >
                      <Sparkles className="w-4 h-4" />
                      <span>
                        {!playable
                          ? isRTL
                            ? statusLabel(event.status, isRTL)
                            : statusLabel(event.status, isRTL)
                          : !canAfford
                          ? isRTL
                            ? "تذاكر غير كافية"
                            : "Insufficient Tickets"
                          : isRTL
                          ? `العب الآن (${event.ticket_cost} تذكرة)`
                          : `Play Now (${event.ticket_cost} Tickets)`}
                      </span>
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      {/* History Tab (GAP-14) */}
      {activeTab === "history" && (
        <div className="space-y-2">
          {historyLoading ? (
            <div className="space-y-2">
              {[1, 2, 3].map((i) => (
                <div key={i} className="h-14 bg-slate-900/60 rounded-2xl animate-pulse" />
              ))}
            </div>
          ) : !historyData || historyData.items.length === 0 ? (
            <div className="p-8 rounded-3xl bg-slate-900/40 border border-white/5 text-center">
              <History className="w-8 h-8 text-slate-600 mx-auto mb-2" />
              <p className="text-xs text-slate-400">
                {isRTL
                  ? "لم تشارك في أي سحب بعد.\nستظهر مشاركاتك السابقة هنا."
                  : "No Luck plays yet.\nYour previous plays will appear here."}
              </p>
            </div>
          ) : (
            <>
              {historyData.items.map((item: LuckAttemptHistoryItem) => (
                <div
                  key={item.attempt_id}
                  className="p-3.5 rounded-2xl bg-slate-900/70 border border-white/5 flex items-center justify-between"
                >
                  <div className="flex items-center gap-2.5">
                    <div
                      className={`w-8 h-8 rounded-xl flex items-center justify-center ${
                        item.is_win
                          ? "bg-emerald-500/20 text-emerald-400"
                          : "bg-slate-700/60 text-slate-400"
                      }`}
                    >
                      {item.is_win ? (
                        <Trophy className="w-4 h-4" />
                      ) : (
                        <Gift className="w-4 h-4" />
                      )}
                    </div>
                    <div>
                      <span className="block text-xs font-semibold text-white">
                        {item.event_name ||
                          (isRTL ? "سحب الحظ" : "Luck Event")}
                      </span>
                      <span className="block text-[10px] text-slate-400 font-mono">
                        {new Date(item.created_at).toLocaleDateString(
                          isRTL ? "ar-EG" : "en-US",
                          {
                            month: "short",
                            day: "numeric",
                            hour: "2-digit",
                            minute: "2-digit",
                          }
                        )}
                      </span>
                    </div>
                  </div>

                  <div className="text-right rtl:text-left">
                    <span
                      className={`text-sm font-bold ${
                        item.is_win ? "text-emerald-400" : "text-slate-400"
                      }`}
                    >
                      {item.is_win
                        ? `+${Number(item.prize_credited).toFixed(2)} ${item.currency}`
                        : isRTL
                        ? "لا جائزة"
                        : "No Prize"}
                    </span>
                    <span className="block text-[10px] text-slate-500 font-mono">
                      -{item.tickets_burned} {isRTL ? "تذكرة" : "tickets"}
                    </span>
                  </div>
                </div>
              ))}

              {/* Pagination */}
              {historyTotalPages > 1 && (
                <div className="flex items-center justify-between pt-2">
                  <button
                    type="button"
                    disabled={historyPage <= 1}
                    onClick={() => { setHistoryPage((p) => Math.max(1, p - 1)); haptic.selection(); }}
                    className="p-2 rounded-xl bg-slate-800 text-slate-300 hover:text-white disabled:opacity-30 transition"
                  >
                    {isRTL ? <ChevronRight className="w-4 h-4" /> : <ChevronLeft className="w-4 h-4" />}
                  </button>
                  <span className="text-xs text-slate-400 font-mono">
                    {historyPage} / {historyTotalPages}
                  </span>
                  <button
                    type="button"
                    disabled={historyPage >= historyTotalPages}
                    onClick={() => { setHistoryPage((p) => Math.min(historyTotalPages, p + 1)); haptic.selection(); }}
                    className="p-2 rounded-xl bg-slate-800 text-slate-300 hover:text-white disabled:opacity-30 transition"
                  >
                    {isRTL ? <ChevronLeft className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* Play Modal */}
      {selectedEvent && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-md animate-fadeIn">
          <div className="relative w-full max-w-sm rounded-3xl bg-slate-900 border border-purple-500/30 p-6 shadow-2xl text-white text-center">
            <button
              onClick={handleClosePlay}
              disabled={isPlaying}
              className="absolute top-4 right-4 p-2 rounded-full text-slate-400 hover:text-white bg-slate-800/60 hover:bg-slate-800 transition"
              aria-label="Close"
            >
              <X className="w-4 h-4" />
            </button>

            {!playResult ? (
              <div className="space-y-4 pt-2">
                <div className="w-20 h-20 mx-auto rounded-full bg-purple-500/20 border-2 border-purple-500/40 flex items-center justify-center text-purple-400 shadow-xl shadow-purple-500/20">
                  {wheelSpinning ? (
                    <RotateCcw className="w-10 h-10 animate-spin text-purple-300" />
                  ) : (
                    <Sparkles className="w-10 h-10 text-amber-400" />
                  )}
                </div>

                <div>
                  <h3 className="font-bold text-lg text-white">{selectedEvent.name}</h3>
                  <p className="text-xs text-slate-400 mt-1">
                    {isRTL
                      ? `تكلفة المحاولة: ${selectedEvent.ticket_cost} تذكرة`
                      : `Cost per attempt: ${selectedEvent.ticket_cost} tickets`}
                  </p>
                </div>

                {playError && (
                  <div className="p-3 rounded-2xl bg-rose-500/10 border border-rose-500/20 text-rose-400 text-xs flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 shrink-0" />
                    <span>{playError}</span>
                  </div>
                )}

                <button
                  type="button"
                  onClick={handleExecutePlay}
                  disabled={isPlaying || availableTickets < selectedEvent.ticket_cost}
                  className="w-full py-3.5 px-4 rounded-2xl bg-gradient-to-r from-purple-600 to-indigo-600 hover:from-purple-500 hover:to-indigo-500 font-bold text-white text-sm transition shadow-xl shadow-purple-600/30 disabled:opacity-50 min-h-[44px] flex items-center justify-center gap-2"
                >
                  {isPlaying ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      <span>{isRTL ? "جاري السحب..." : "Drawing..."}</span>
                    </>
                  ) : (
                    <span>{isRTL ? "ابدأ السحب الآن!" : "Spin / Play Now!"}</span>
                  )}
                </button>
              </div>
            ) : (
              <div className="space-y-4 py-2 animate-scaleUp">
                {playResult.is_win ? (
                  <>
                    <div className="w-20 h-20 mx-auto rounded-full bg-emerald-500/20 border-2 border-emerald-500/40 flex items-center justify-center text-emerald-400 shadow-xl shadow-emerald-500/20">
                      <Trophy className="w-10 h-10" />
                    </div>
                    <div>
                      <span className="text-xs font-bold text-amber-400 uppercase tracking-wider">
                        {isRTL ? "تهانينا! فوز محقق!" : "Congratulations! WINNER!"}
                      </span>
                      <h3 className="text-2xl font-black text-white mt-1">
                        +{playResult.prize_amount} {playResult.currency}
                      </h3>
                      <p className="text-xs text-slate-300 mt-2 bg-emerald-500/10 p-3 rounded-2xl border border-emerald-500/20">
                        {isRTL
                          ? "تمت إضافة مبلغ الجائزة مباشرة إلى رصيد محفظتك المتاح!"
                          : "Prize amount has been credited directly to your wallet balance!"}
                      </p>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="w-20 h-20 mx-auto rounded-full bg-slate-800 border-2 border-white/10 flex items-center justify-center text-slate-400">
                      <Gift className="w-10 h-10" />
                    </div>
                    <div>
                      <h3 className="text-lg font-bold text-white">
                        {isRTL ? "حظ أوفر في المرة القادمة!" : "Better luck next time!"}
                      </h3>
                      <p className="text-xs text-slate-400 mt-1">
                        {isRTL
                          ? "لم يحالفك الحظ هذه المرة، حاول مجدداً مع تذاكر أخرى."
                          : "No prize won this time. Try again with your remaining tickets!"}
                      </p>
                    </div>
                  </>
                )}

                <button
                  type="button"
                  onClick={handleClosePlay}
                  className="w-full py-3 px-4 rounded-2xl bg-primary hover:bg-primary-hover font-bold text-white text-xs transition min-h-[44px]"
                >
                  {isRTL ? "حسناً، متابعة" : "Done / Continue"}
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
