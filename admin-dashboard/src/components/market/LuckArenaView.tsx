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
  RotateCcw,
  History,
  ChevronLeft,
  ChevronRight,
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
import { useModalAccessibility } from "@/lib/useModalAccessibility";
import { getIntlLocale } from "@/lib/intl";
import { formatCount } from "@/lib/plural";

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
  const { isRTL, haptic, isReady, lang } = useTelegram();
  const queryClient = useQueryClient();
  const locale = getIntlLocale(lang);

  // Tab: "events" | "history"
  const [activeTab, setActiveTab] = useState<"events" | "history">("events");
  const [historyPage, setHistoryPage] = useState(1);

  const {
    data: events = [],
    isLoading: eventsLoading,
    isError: eventsError,
    refetch: refetchEvents,
  } = useQuery<LuckEventListItem[]>({
    queryKey: ["market", "luck-events"],
    queryFn: getMarketLuckEvents,
    enabled: isReady,
  });

  const {
    data: ticketBalance,
    isError: ticketBalanceError,
    refetch: refetchTicketBalance,
  } = useQuery<CustomerTicketBalanceResponse>({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
    enabled: isReady,
  });

  // GAP-14: Luck attempt history — only loaded when history tab is active
  const {
    data: historyData,
    isLoading: historyLoading,
    isError: historyError,
    refetch: refetchHistory,
  } = useQuery<LuckAttemptHistoryResponse>({
    queryKey: ["market", "luck-events", "attempts", { page: historyPage }],
    queryFn: () => getLuckAttemptHistory(historyPage, 15),
    enabled: isReady && activeTab === "history",
  });

  const availableTickets = ticketBalance?.available_tickets ?? 0;
  const ticketForms = isRTL
    ? { zero: "تذكرة", one: "تذكرة", two: "تذكرتان", few: "تذاكر", many: "تذكرة", other: "تذكرة" }
    : { one: "ticket", other: "tickets" };
  const formatNumber = (value: number) =>
    new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(
      Number.isFinite(value) ? value : 0
    );
  const formatAmount = (value: number, currency = "EGP") => {
    try {
      return new Intl.NumberFormat(locale, {
        style: "currency",
        currency,
        maximumFractionDigits: 2,
      }).format(Number.isFinite(value) ? value : 0);
    } catch {
      return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(value)} ${currency}`;
    }
  };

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
          isRTL
            ? "تعذر إتمام المحاولة. يرجى مراجعة سجل التذاكر قبل إعادة المحاولة."
            : "The attempt could not be completed. Please check your ticket history before trying again."
        );
      }
    } finally {
      setIsPlaying(false);
      setWheelSpinning(false);
    }
  };

  const playModalRef = useModalAccessibility<HTMLDivElement>({
    isOpen: Boolean(selectedEvent),
    onRequestClose: handleClosePlay,
    closeOnEscape: !isPlaying,
  });

  const historyTotalPages = historyData?.total_pages ?? 1;

  return (
    <div className="space-y-4" dir={isRTL ? "rtl" : "ltr"}>
      {/* Header Banner */}
      <div className="relative overflow-hidden rounded-2xl border border-white/10 bg-surface-raised p-5">
        <div className="flex items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
              <Trophy className="h-6 w-6" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <h3 className="text-base font-bold text-white">
                {isRTL ? "ساحة الحظ" : "Luck Arena"}
              </h3>
              <p className="mt-0.5 text-xs text-slate-400">
                {isRTL ? "استخدم تذاكرك للفوز بجوائز نقدية فورية." : "Use tickets to win instant cash prizes."}
              </p>
            </div>
          </div>

          <div className="shrink-0 rounded-xl border border-amber-500/25 bg-amber-500/10 px-3 py-1.5 text-end">
            <span className="block text-2xs font-semibold text-amber-300">
              {isRTL ? "رصيد التذاكر" : "Ticket balance"}
            </span>
            <span className="flex items-center justify-end gap-1 text-sm font-bold tabular-nums text-amber-300">
              <Ticket className="h-3.5 w-3.5" aria-hidden="true" />
              {ticketBalanceError ? "—" : formatNumber(availableTickets)}
            </span>
          </div>
        </div>
      </div>

      {/* Tab Switcher: Events / History (GAP-14) */}
      <div className="grid grid-cols-2 gap-1 rounded-2xl border border-white/5 bg-slate-900/60 p-1">
        <button
          type="button"
          onClick={() => { setActiveTab("events"); haptic.selection(); }}
          aria-pressed={activeTab === "events"}
          className={`flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-3 text-xs font-bold transition-colors ${
            activeTab === "events"
              ? "bg-primary text-primary-foreground"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
          {isRTL ? "السحوبات" : "Events"}
        </button>
        <button
          type="button"
          onClick={() => { setActiveTab("history"); haptic.selection(); }}
          aria-pressed={activeTab === "history"}
          className={`flex min-h-11 items-center justify-center gap-1.5 rounded-xl px-3 text-xs font-bold transition-colors ${
            activeTab === "history"
              ? "bg-primary text-primary-foreground"
              : "text-slate-400 hover:text-white"
          }`}
        >
          <History className="h-3.5 w-3.5" aria-hidden="true" />
          {isRTL ? "سجل المشاركات" : "My history"}
        </button>
      </div>

      {ticketBalanceError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-2xl border border-rose-500/25 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-300"
        >
          <span className="flex items-center gap-1.5">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            {isRTL ? "تعذر تحميل رصيد التذاكر." : "Could not load your ticket balance."}
          </span>
          <button
            type="button"
            onClick={() => refetchTicketBalance()}
            className="min-h-9 shrink-0 rounded-lg bg-rose-500/20 px-2.5 font-semibold text-rose-200 hover:bg-rose-500/30"
          >
            {isRTL ? "إعادة المحاولة" : "Retry"}
          </button>
        </div>
      )}

      {/* Events Tab */}
      {activeTab === "events" && (
        <>
          {eventsLoading ? (
            <div role="status" aria-label={isRTL ? "جاري تحميل الفعاليات" : "Loading events"} className="space-y-3">
              {[1, 2].map((i) => (
                <div key={i} aria-hidden="true" className="h-32 animate-pulse rounded-2xl bg-slate-900/60" />
              ))}
            </div>
          ) : eventsError ? (
            <div className="flex flex-col items-center gap-2.5 rounded-2xl border border-rose-500/20 bg-slate-900/40 p-6 text-center">
              <AlertCircle className="h-7 w-7 text-rose-400" aria-hidden="true" />
              <p className="text-xs text-slate-300">
                {isRTL ? "تعذر تحميل فعاليات الحظ." : "Could not load Luck events."}
              </p>
              <button
                type="button"
                onClick={() => refetchEvents()}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground hover:bg-primary-hover"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                {isRTL ? "إعادة المحاولة" : "Retry"}
              </button>
            </div>
          ) : events.length === 0 ? (
            <div className="rounded-2xl border border-white/5 bg-slate-900/40 p-8 text-center text-xs text-slate-400">
              {isRTL ? "لا توجد سحوبات حظ نشطة حالياً. ترقبوا قريباً!" : "No active Luck events at the moment. Check back soon."}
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
                    className="flex flex-col justify-between rounded-2xl border border-white/10 bg-surface-raised p-5 transition-colors hover:border-white/20"
                  >
                    <div>
                      <div className="mb-2 flex items-start justify-between gap-2">
                        <div>
                          <span
                            className={`mb-1 inline-flex items-center rounded-full border px-2 py-0.5 text-2xs font-bold ${
                              playable
                                ? "border-primary/25 bg-primary/10 text-primary"
                                : "border-slate-600/30 bg-slate-700/60 text-slate-400"
                            }`}
                          >
                            {statusLabel(event.status, isRTL)}
                          </span>
                          <h4 className="text-base font-bold text-white">{event.name}</h4>
                        </div>

                        <div className="flex items-center gap-1 rounded-xl border border-amber-500/20 bg-amber-500/10 px-2.5 py-1 text-xs font-bold text-amber-300">
                          <Ticket className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{formatCount(locale, event.ticket_cost, ticketForms)}</span>
                        </div>
                      </div>

                      <div className="my-3 flex items-center gap-4 text-xs text-slate-400">
                        <div className="flex items-center gap-1">
                          <Gift className="h-3.5 w-3.5 text-amber-300" aria-hidden="true" />
                          <span>
                            {isRTL ? "الجوائز المتبقية:" : "Remaining prizes:"}{" "}
                            <b className="text-white">{formatNumber(event.remaining_prizes_count)}</b>
                          </span>
                        </div>
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={() => handleOpenPlay(event)}
                      disabled={!btnEnabled}
                      className={`flex min-h-11 w-full items-center justify-center gap-2 rounded-xl px-4 text-xs font-bold transition-colors ${
                        btnEnabled
                          ? "bg-primary text-primary-foreground hover:bg-primary-hover"
                          : "cursor-not-allowed border border-white/5 bg-slate-800 text-slate-400"
                      }`}
                    >
                      <Sparkles className="h-4 w-4" aria-hidden="true" />
                      <span>
                        {!playable
                          ? statusLabel(event.status, isRTL)
                          : !canAfford
                            ? isRTL
                              ? "تذاكر غير كافية"
                              : "Insufficient tickets"
                            : isRTL
                              ? `العب الآن (${formatCount(locale, event.ticket_cost, ticketForms)})`
                              : `Play now (${formatCount(locale, event.ticket_cost, ticketForms)})`}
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
            <div role="status" aria-label={isRTL ? "جاري تحميل السجل" : "Loading history"} className="space-y-2">
              {[1, 2, 3].map((i) => (
                <div key={i} aria-hidden="true" className="h-14 animate-pulse rounded-2xl bg-slate-900/60" />
              ))}
            </div>
          ) : historyError ? (
            <div className="flex flex-col items-center gap-2.5 rounded-2xl border border-rose-500/20 bg-slate-900/40 p-6 text-center">
              <AlertCircle className="h-7 w-7 text-rose-400" aria-hidden="true" />
              <p className="text-xs text-slate-300">
                {isRTL ? "تعذر تحميل سجل المشاركات." : "Could not load your play history."}
              </p>
              <button
                type="button"
                onClick={() => refetchHistory()}
                className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground hover:bg-primary-hover"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                {isRTL ? "إعادة المحاولة" : "Retry"}
              </button>
            </div>
          ) : !historyData || historyData.items.length === 0 ? (
            <div className="rounded-2xl border border-white/5 bg-slate-900/40 p-8 text-center">
              <History className="mx-auto mb-2 h-8 w-8 text-slate-600" aria-hidden="true" />
              <p className="whitespace-pre-line text-xs text-slate-400">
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
                  className="flex items-center justify-between rounded-2xl border border-white/5 bg-slate-900/70 p-3.5"
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    <div
                      className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${
                        item.is_win
                          ? "bg-emerald-500/15 text-emerald-400"
                          : "bg-slate-700/60 text-slate-400"
                      }`}
                    >
                      {item.is_win ? (
                        <Trophy className="h-4 w-4" aria-hidden="true" />
                      ) : (
                        <Gift className="h-4 w-4" aria-hidden="true" />
                      )}
                    </div>
                    <div className="min-w-0">
                      <span className="block truncate text-xs font-semibold text-white">
                        {item.event_name ||
                          (isRTL ? "سحب الحظ" : "Luck Event")}
                      </span>
                      <span className="block text-2xs text-slate-400">
                        {new Date(item.created_at).toLocaleString(locale, {
                          month: "short",
                          day: "numeric",
                          hour: "2-digit",
                          minute: "2-digit",
                        })}
                      </span>
                    </div>
                  </div>

                  <div className="shrink-0 text-end">
                    <span
                      className={`block text-sm font-bold tabular-nums ${
                        item.is_win ? "text-emerald-400" : "text-slate-400"
                      }`}
                    >
                      {item.is_win
                        ? `+${formatAmount(Number(item.prize_credited ?? 0), item.currency || "EGP")}`
                        : isRTL
                          ? "لا جائزة"
                          : "No prize"}
                    </span>
                    <span className="mt-0.5 block font-mono text-2xs text-slate-500">
                      -{formatCount(locale, item.tickets_burned, ticketForms)}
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
                    aria-label={isRTL ? "الصفحة السابقة" : "Previous page"}
                    onClick={() => { setHistoryPage((p) => Math.max(1, p - 1)); haptic.selection(); }}
                    className="flex h-11 w-11 items-center justify-center rounded-xl border border-white/5 bg-slate-800 text-slate-300 transition-colors hover:text-white disabled:opacity-30"
                  >
                    {isRTL ? <ChevronRight className="h-4 w-4" aria-hidden="true" /> : <ChevronLeft className="h-4 w-4" aria-hidden="true" />}
                  </button>
                  <span className="font-mono text-xs text-slate-400">
                    {historyPage} / {historyTotalPages}
                  </span>
                  <button
                    type="button"
                    disabled={historyPage >= historyTotalPages}
                    aria-label={isRTL ? "الصفحة التالية" : "Next page"}
                    onClick={() => { setHistoryPage((p) => Math.min(historyTotalPages, p + 1)); haptic.selection(); }}
                    className="flex h-11 w-11 items-center justify-center rounded-xl border border-white/5 bg-slate-800 text-slate-300 transition-colors hover:text-white disabled:opacity-30"
                  >
                    {isRTL ? <ChevronLeft className="h-4 w-4" aria-hidden="true" /> : <ChevronRight className="h-4 w-4" aria-hidden="true" />}
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* Play Modal */}
      {selectedEvent && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4">
          <div
            ref={playModalRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="luck-play-title"
            tabIndex={-1}
            className="relative max-h-[90dvh] w-full max-w-sm overflow-y-auto rounded-2xl border border-white/10 bg-surface-raised p-6 text-center text-white outline-none"
          >
            <button
              type="button"
              onClick={handleClosePlay}
              disabled={isPlaying}
              className="absolute end-4 top-4 flex h-11 w-11 items-center justify-center rounded-xl border border-white/5 bg-slate-800/60 text-slate-400 transition-colors hover:bg-slate-800 hover:text-white disabled:opacity-40"
              aria-label={isRTL ? "إغلاق" : "Close"}
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>

            {!playResult ? (
              <div className="space-y-4 pt-2">
                <div className="mx-auto flex h-20 w-20 items-center justify-center rounded-full border border-primary/25 bg-primary/10 text-primary">
                  {wheelSpinning ? (
                    <RotateCcw className="h-10 w-10 animate-spin" aria-hidden="true" />
                  ) : (
                    <Sparkles className="h-10 w-10 text-amber-400" aria-hidden="true" />
                  )}
                </div>

                <div>
                  <h3 id="luck-play-title" className="text-lg font-bold text-white">
                    {selectedEvent.name}
                  </h3>
                  <p className="mt-1 text-xs text-slate-400">
                    {isRTL
                      ? `تكلفة المحاولة: ${formatCount(locale, selectedEvent.ticket_cost, ticketForms)}`
                      : `Cost per attempt: ${formatCount(locale, selectedEvent.ticket_cost, ticketForms)}`}
                  </p>
                </div>

                {playError && (
                  <div
                    role="alert"
                    className="flex items-center gap-2 rounded-xl border border-rose-500/20 bg-rose-500/10 p-3 text-xs text-rose-300"
                  >
                    <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{playError}</span>
                  </div>
                )}

                <button
                  type="button"
                  onClick={handleExecutePlay}
                  disabled={isPlaying || availableTickets < selectedEvent.ticket_cost}
                  className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-primary px-4 text-sm font-bold text-primary-foreground transition-colors hover:bg-primary-hover disabled:opacity-50"
                >
                  {isPlaying ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                      <span>{isRTL ? "جاري السحب..." : "Drawing..."}</span>
                    </>
                  ) : (
                    <span>{isRTL ? "ابدأ السحب الآن" : "Play now"}</span>
                  )}
                </button>
              </div>
            ) : (
              <div className="space-y-4 py-2">
                {playResult.is_win ? (
                  <>
                    <div className="mx-auto flex h-20 w-20 items-center justify-center rounded-full border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
                      <Trophy className="h-10 w-10" aria-hidden="true" />
                    </div>
                    <div>
                      <span className="text-xs font-bold uppercase tracking-wider text-amber-400">
                        {isRTL ? "تهانينا، لقد فزت" : "Congratulations, you won"}
                      </span>
                      <h3 id="luck-play-title" className="mt-1 text-2xl font-bold tabular-nums text-white">
                        +{formatAmount(Number(playResult.prize_amount ?? 0), playResult.currency || "EGP")}
                      </h3>
                      <p className="mt-2 rounded-xl border border-emerald-500/20 bg-emerald-500/10 p-3 text-xs text-slate-300">
                        {isRTL
                          ? "تمت إضافة مبلغ الجائزة مباشرة إلى رصيد محفظتك المتاح."
                          : "The prize was credited directly to your available wallet balance."}
                      </p>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="mx-auto flex h-20 w-20 items-center justify-center rounded-full border border-white/10 bg-slate-800 text-slate-400">
                      <Gift className="h-10 w-10" aria-hidden="true" />
                    </div>
                    <div>
                      <h3 id="luck-play-title" className="text-lg font-bold text-white">
                        {isRTL ? "حظ أوفر في المرة القادمة" : "Better luck next time"}
                      </h3>
                      <p className="mt-1 text-xs text-slate-400">
                        {isRTL
                          ? "لم يحالفك الحظ هذه المرة. يمكنك المحاولة مجدداً بتذاكر أخرى."
                          : "No prize this time. You can try again with more tickets."}
                      </p>
                    </div>
                  </>
                )}

                <button
                  type="button"
                  onClick={handleClosePlay}
                  className="min-h-12 w-full rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground transition-colors hover:bg-primary-hover"
                >
                  {isRTL ? "حسناً، متابعة" : "Done"}
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
