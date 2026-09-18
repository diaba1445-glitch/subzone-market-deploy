"use client";

import React, { useEffect, useState, useCallback } from "react";
import Image from "next/image";
import Link from "next/link";
import {
  Gift,
  Trophy,
  Sparkles,
  Clock,
  CheckCircle2,
  AlertCircle,
  HelpCircle,
  RefreshCw,
  Lock,
  ChevronRight,
  Flame,
  Tag,
  Ticket,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTelegram } from "@/context/TelegramContext";
import {
  getMarketGiveaways,
  getMarketGiveawayDetail,
  pickGiveawayTicket,
  getLuckyBoxes,
} from "@/lib/api/market";
import {
  MarketGiveaway,
  MarketGiveawayDetail,
  GiveawayPickResult,
} from "@/types/market";
import { PromoRedeemModal } from "@/components/market/PromoRedeemModal";
import { EventsSubNav } from "@/components/market/EventsSubNav";

export default function GiveawaysPage() {
  const { t, isRTL, haptic, isReady } = useTelegram();
  const [giveaways, setGiveaways] = useState<MarketGiveaway[]>([]);
  const [selectedGiveaway, setSelectedGiveaway] = useState<MarketGiveawayDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [pickingTicket, setPickingTicket] = useState<number | null>(null);
  const [pickResult, setPickResult] = useState<GiveawayPickResult | null>(null);
  const [cooldownSeconds, setCooldownSeconds] = useState<number>(0);
  const [isRedeemOpen, setIsRedeemOpen] = useState(false);

  const { data: boxesInfo } = useQuery({
    queryKey: ["market", "referrals", "boxes"],
    queryFn: getLuckyBoxes,
    enabled: isReady,
  });

  const giveawayTickets = boxesInfo?.available_giveaway_tickets ?? (selectedGiveaway?.available_chances ?? 0);

  const loadGiveaways = useCallback(async () => {
    try {
      setLoading(true);
      const list = await getMarketGiveaways();
      setGiveaways(list);
      if (list.length > 0) {
        // Load details for first giveaway
        const detail = await getMarketGiveawayDetail(list[0].id);
        setSelectedGiveaway(detail);
        setCooldownSeconds(detail.remaining_cooldown_seconds || 0);
      } else {
        setSelectedGiveaway(null);
      }
    } catch (err) {
      console.error("Failed to load giveaways:", err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!isReady) return; // Fix CRASH-5: wait for auth
    loadGiveaways();
  }, [loadGiveaways, isReady]);

  // Live countdown timer for cooldown
  useEffect(() => {
    if (cooldownSeconds <= 0) return;
    const interval = setInterval(() => {
      setCooldownSeconds((prev) => {
        if (prev <= 1) {
          clearInterval(interval);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [cooldownSeconds]);

  const handleSelectGiveaway = async (g: MarketGiveaway) => {
    try {
      haptic.selection();
      setLoading(true);
      const detail = await getMarketGiveawayDetail(g.id);
      setSelectedGiveaway(detail);
      setCooldownSeconds(detail.remaining_cooldown_seconds || 0);
      setPickResult(null);
    } catch (err) {
      console.error("Failed to load giveaway detail:", err);
    } finally {
      setLoading(false);
    }
  };

  const handlePickTicket = async (ticketNumber: number) => {
    if (!selectedGiveaway || pickingTicket !== null) return;
    if (cooldownSeconds > 0) {
      haptic.notification("warning");
      return;
    }

    try {
      setPickingTicket(ticketNumber);
      haptic.impact("medium");

      const res = await pickGiveawayTicket(selectedGiveaway.id, ticketNumber);
      setPickResult(res);

      if (res.type === "WIN") {
        haptic.notification("success");
      } else if (res.type === "LOSS") {
        haptic.notification("warning");
        setCooldownSeconds(res.remaining_cooldown_seconds || 3600);
      } else {
        haptic.notification("error");
      }

      // Refresh giveaway details to mark ticket as claimed
      const updated = await getMarketGiveawayDetail(selectedGiveaway.id);
      setSelectedGiveaway(updated);
    } catch (err: any) {
      haptic.notification("error");
      console.error("Failed to pick ticket:", err);
    } finally {
      setPickingTicket(null);
    }
  };

  const formatTime = (secs: number) => {
    const m = Math.floor(secs / 60);
    const s = secs % 60;
    return `${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}`;
  };

  const totalTickets = selectedGiveaway?.ticket_count || 50;
  const claimedSet = new Set(selectedGiveaway?.claimed_ticket_numbers || []);

  return (
    <div className="space-y-4 pb-12" dir={isRTL ? "rtl" : "ltr"}>
      <EventsSubNav />

      {/* Header Banner Card */}
      <div className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-[#1e1710] via-slate-900 to-slate-950 p-5 border border-amber-500/20 shadow-xl shadow-amber-950/10">
        <div className="absolute top-0 right-1/4 w-72 h-44 bg-amber-500/10 blur-3xl pointer-events-none rounded-full" />

        <div className="flex items-center justify-between gap-4 mb-4">
          <div className="flex items-center gap-3">
            <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-amber-500 to-orange-500 flex items-center justify-center text-slate-950 font-black shadow-lg shadow-orange-500/20">
              <Trophy className="w-6 h-6" />
            </div>
            <div>
              <h1 className="text-xl font-black tracking-tight text-white flex items-center gap-2">
                <span>{t("giveaways_title")}</span>
                <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/30">
                  <Flame className="w-3 h-3 me-0.5" />
                  FREE
                </span>
              </h1>
              <p className="text-xs text-slate-400">
                {t("giveaways_subtitle")}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs font-bold shadow-inner">
              <Ticket className="w-3.5 h-3.5" />
              <span>{giveawayTickets}</span>
            </div>
            <button
              onClick={() => {
                haptic.impact("light");
                setIsRedeemOpen(true);
              }}
              className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-amber-500/10 hover:bg-amber-500/20 border border-amber-500/30 text-amber-300 text-xs font-bold transition shadow-sm"
            >
              <Tag className="w-3.5 h-3.5" />
              <span>{isRTL ? "كود هدية" : "Redeem Code"}</span>
            </button>
          </div>
        </div>

        {/* Giveaway Selector Pills if multiple */}
        {giveaways.length > 1 && (
          <div className="flex items-center gap-2 overflow-x-auto no-scrollbar py-1">
            {giveaways.map((g) => {
              const active = selectedGiveaway?.id === g.id;
              return (
                <button
                  key={g.id}
                  onClick={() => handleSelectGiveaway(g)}
                  className={`shrink-0 px-3.5 py-1.5 rounded-xl text-xs font-semibold transition border ${
                    active
                      ? "bg-primary text-primary-foreground border-primary shadow-md shadow-primary/20"
                      : "bg-slate-900/80 text-slate-400 border-white/5 hover:text-white"
                  }`}
                >
                  {g.name}
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="space-y-4">
        {loading && !selectedGiveaway ? (
          <div className="flex flex-col items-center justify-center py-20 text-slate-500 gap-3">
            <RefreshCw className="w-8 h-8 animate-spin text-primary" />
            <p className="text-xs">{isRTL ? "جاري تحميل السحوبات..." : "Loading giveaways..."}</p>
          </div>
        ) : !selectedGiveaway ? (
          <div className="text-center py-16 px-4 bg-slate-900/50 rounded-3xl border border-white/5">
            <Gift className="w-12 h-12 mx-auto text-amber-400 mb-3" />
            {giveawayTickets > 0 && (
              <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs font-bold mb-3">
                <Ticket className="w-3.5 h-3.5" />
                <span>
                  {isRTL
                    ? `لديك ${giveawayTickets} تذكرة سحب محفوظة`
                    : `You have ${giveawayTickets} saved giveaway tickets`}
                </span>
              </div>
            )}
            <h3 className="font-bold text-slate-200 text-sm mb-1">
              {isRTL ? "لا توجد سحوبات نشطة الآن" : "No active giveaways right now"}
            </h3>
            <p className="text-xs text-slate-400 max-w-xs mx-auto mb-4 leading-relaxed">
              {giveawayTickets > 0
                ? isRTL
                  ? "تذاكرك محفوظة بأمان في حسابك، وسيتم إطلاق سحوبات على جوائز واشتراكات قريباً لتتمكن من استخدامها!"
                  : "Your tickets are safely saved and ready to use once new giveaways launch soon!"
                : isRTL
                ? "تابعنا قريباً، سيتم إطلاق سحوبات على اشتراكات ChatGPT و Canva والمزيد!"
                : "Check back soon! New giveaways for ChatGPT, Canva & more will be live."}
            </p>
          </div>
        ) : (
          <>
            {/* Active Prize Hero Card */}
            <div className="relative overflow-hidden rounded-3xl bg-slate-900/80 border border-white/10 p-4 shadow-xl">
              <div className="flex gap-3.5 items-center">
                <div className="relative w-16 h-16 rounded-2xl overflow-hidden bg-slate-800 border border-white/10 shrink-0 flex items-center justify-center">
                  {selectedGiveaway.prize_image_url ? (
                    <Image
                      src={selectedGiveaway.prize_image_url}
                      alt={selectedGiveaway.prize_name}
                      fill
                      className="object-cover"
                    />
                  ) : (
                    <Gift className="w-8 h-8 text-amber-400" />
                  )}
                </div>

                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="text-[10px] uppercase font-black tracking-wider px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">
                      {isRTL ? "سحب نشط" : "LIVE GIVEAWAY"}
                    </span>
                    <span className="text-[11px] text-slate-400">
                      {t("win_chance")}: <strong className="text-amber-300">{selectedGiveaway.win_probability_percent}%</strong>
                    </span>
                  </div>

                  <h2 className="text-base font-bold text-white truncate">
                    {selectedGiveaway.prize_name}
                  </h2>

                  <div className="flex items-center gap-3 text-xs text-slate-400 mt-1">
                    <span>
                      {selectedGiveaway.winner_count} {t("winners_count")}
                    </span>
                    <span>•</span>
                    <span>
                      {claimedSet.size} / {totalTickets} {isRTL ? "تذكرة محجوزة" : "claimed"}
                    </span>
                  </div>
                </div>
              </div>

              {/* Status / Alert Banners */}
              {selectedGiveaway.is_winner && (
                <div className="mt-3.5 p-3 rounded-2xl bg-gradient-to-r from-emerald-500/20 to-teal-500/20 border border-emerald-500/30 text-emerald-300 text-xs flex items-center gap-2.5">
                  <Trophy className="w-5 h-5 shrink-0 text-emerald-400" />
                  <div className="flex-1">
                    <p className="font-bold">{t("congrats_win")}</p>
                    <Link
                      href="/market/orders"
                      className="underline text-[11px] text-emerald-200 mt-0.5 inline-block"
                    >
                      {isRTL ? "عرض بيانات الجائزة في قائمة الطلبات ←" : "View prize credentials in Orders →"}
                    </Link>
                  </div>
                </div>
              )}

              {cooldownSeconds > 0 && !selectedGiveaway.is_winner && (
                <div className="mt-3.5 p-3 rounded-2xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs flex items-center gap-2.5">
                  <Clock className="w-5 h-5 shrink-0 text-amber-400 animate-pulse" />
                  <div>
                    <span className="font-semibold block">{t("cooldown_wait")}</span>
                    <span className="font-mono font-bold text-sm tracking-widest text-amber-200">
                      {formatTime(cooldownSeconds)}
                    </span>
                  </div>
                </div>
              )}
            </div>

            {/* Win / Loss Result Toast / Banner */}
            {pickResult && (
              <div
                className={`p-4 rounded-2xl border text-xs shadow-lg animate-scaleIn ${
                  pickResult.type === "WIN"
                    ? "bg-emerald-500/15 border-emerald-500/30 text-emerald-200"
                    : "bg-slate-900 border-amber-500/30 text-amber-300"
                }`}
              >
                <div className="flex items-center gap-3">
                  {pickResult.type === "WIN" ? (
                    <Trophy className="w-6 h-6 text-emerald-400 shrink-0 animate-bounce" />
                  ) : (
                    <Clock className="w-6 h-6 text-amber-400 shrink-0" />
                  )}
                  <div className="flex-1">
                    <p className="font-bold text-sm">
                      {pickResult.type === "WIN"
                        ? t("congrats_win")
                        : t("try_again_luck")}
                    </p>
                    <p className="text-slate-400 text-xs mt-0.5 leading-relaxed">
                      {pickResult.message}
                    </p>
                    {pickResult.type === "WIN" && (
                      <Link
                        href="/market/orders"
                        className="inline-flex items-center gap-1 mt-2 text-xs font-bold text-emerald-400 underline"
                      >
                        {isRTL ? "استلم جائزتك فوراً من هنا" : "Claim credentials here"}
                        <ChevronRight className="w-3.5 h-3.5" />
                      </Link>
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* Interactive Number Matrix */}
            <div className="rounded-3xl bg-slate-900/60 border border-white/5 p-4">
              <div className="flex items-center justify-between mb-3">
                <h3 className="text-xs font-bold text-slate-300 flex items-center gap-2">
                  <Sparkles className="w-3.5 h-3.5 text-amber-400" />
                  <span>{t("pick_number")} (01 - {totalTickets.toString().padStart(2, "0")})</span>
                </h3>
                <span className="text-[11px] text-slate-500">
                  {isRTL ? "اضغط على أي رقم متاح للتجربة" : "Tap an open number to pick"}
                </span>
              </div>

              <div className="grid grid-cols-5 sm:grid-cols-6 md:grid-cols-10 gap-2">
                {Array.from({ length: totalTickets }, (_, i) => i + 1).map((num) => {
                  const isClaimed = claimedSet.has(num);
                  const isCurrentPicking = pickingTicket === num;
                  const isLocked = cooldownSeconds > 0 || isClaimed || selectedGiveaway.is_winner;

                  return (
                    <button
                      key={num}
                      onClick={() => !isLocked && handlePickTicket(num)}
                      disabled={isLocked || pickingTicket !== null}
                      className={`relative aspect-square rounded-xl text-xs font-mono font-bold flex flex-col items-center justify-center transition-all ${
                        isClaimed
                          ? "bg-slate-950/40 text-slate-600 border border-white/[0.02] cursor-not-allowed line-through"
                          : isLocked
                          ? "bg-slate-900/80 text-slate-500 border border-white/5 cursor-not-allowed opacity-60"
                          : "bg-gradient-to-b from-slate-800 to-slate-900 hover:from-amber-500/20 hover:to-orange-500/20 border border-white/10 hover:border-amber-400/50 text-white hover:text-amber-300 active:scale-95 shadow-sm"
                      }`}
                    >
                      {isCurrentPicking ? (
                        <RefreshCw className="w-3.5 h-3.5 animate-spin text-amber-400" />
                      ) : isClaimed ? (
                        <>
                          <span>#{num.toString().padStart(2, "0")}</span>
                          <Lock className="w-2.5 h-2.5 text-slate-600 mt-0.5" />
                        </>
                      ) : (
                        <span>#{num.toString().padStart(2, "0")}</span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          </>
        )}
      </div>

      {/* Promo Code Redeem Modal */}
      <PromoRedeemModal
        isOpen={isRedeemOpen}
        onClose={() => setIsRedeemOpen(false)}
        onSuccess={() => {
          loadGiveaways();
        }}
      />
    </div>
  );
}
