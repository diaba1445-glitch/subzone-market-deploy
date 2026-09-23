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
  Share2,
  Copy,
  Check,
  Zap,
} from "lucide-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTelegram } from "@/context/TelegramContext";
import { safeCopyToClipboard } from "@/lib/clipboard";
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
import { GiveawayCelebration } from "@/components/market/GiveawayCelebration";

export default function GiveawaysPage() {
  const queryClient = useQueryClient();
  const { t, isRTL, haptic, isReady, user, openTelegramLink } = useTelegram();
  const [giveaways, setGiveaways] = useState<MarketGiveaway[]>([]);
  const [selectedGiveaway, setSelectedGiveaway] = useState<MarketGiveawayDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [pickingTicket, setPickingTicket] = useState<number | null>(null);
  const [pickResult, setPickResult] = useState<GiveawayPickResult | null>(null);
  const [freeCooldownSeconds, setFreeCooldownSeconds] = useState<number>(0);
  const [bonusCooldownSeconds, setBonusCooldownSeconds] = useState<number>(0);
  const [isRedeemOpen, setIsRedeemOpen] = useState(false);
  const [showCelebration, setShowCelebration] = useState(false);
  const [imgError, setImgError] = useState(false);
  const [copied, setCopied] = useState(false);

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
        // Check for ?id=<id> parameter in search params
        let targetItem = list[0];
        if (typeof window !== "undefined") {
          const urlParams = new URLSearchParams(window.location.search);
          const rawId = urlParams.get("id");
          if (rawId && !isNaN(Number(rawId))) {
            const matched = list.find((g) => g.id === Number(rawId));
            if (matched) {
              targetItem = matched;
            }
          }
        }

        try {
          const detail = await getMarketGiveawayDetail(targetItem.id);
          setSelectedGiveaway(detail);
          setFreeCooldownSeconds(detail.remaining_free_cooldown_seconds ?? detail.remaining_cooldown_seconds ?? 0);
          setBonusCooldownSeconds(detail.remaining_bonus_cooldown_seconds ?? 0);
          setImgError(false);
        } catch (detailErr) {
          console.error("Failed to load giveaway detail for target:", detailErr);
          if (targetItem.id !== list[0].id) {
            const fallbackDetail = await getMarketGiveawayDetail(list[0].id);
            setSelectedGiveaway(fallbackDetail);
            setFreeCooldownSeconds(fallbackDetail.remaining_free_cooldown_seconds ?? fallbackDetail.remaining_cooldown_seconds ?? 0);
            setBonusCooldownSeconds(fallbackDetail.remaining_bonus_cooldown_seconds ?? 0);
            setImgError(false);
          }
        }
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

  // Live countdown timer for Free Turn cooldown
  useEffect(() => {
    if (freeCooldownSeconds <= 0) return;
    const interval = setInterval(() => {
      setFreeCooldownSeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(interval);
  }, [freeCooldownSeconds]);

  // Live countdown timer for Bonus Ticket cooldown
  useEffect(() => {
    if (bonusCooldownSeconds <= 0) return;
    const interval = setInterval(() => {
      setBonusCooldownSeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(interval);
  }, [bonusCooldownSeconds]);

  const handleSelectGiveaway = async (g: MarketGiveaway) => {
    try {
      haptic.selection();
      setLoading(true);
      const detail = await getMarketGiveawayDetail(g.id);
      setSelectedGiveaway(detail);
      setFreeCooldownSeconds(detail.remaining_free_cooldown_seconds ?? detail.remaining_cooldown_seconds ?? 0);
      setBonusCooldownSeconds(detail.remaining_bonus_cooldown_seconds ?? 0);
      setPickResult(null);
      setImgError(false);
    } catch (err) {
      console.error("Failed to load giveaway detail:", err);
    } finally {
      setLoading(false);
    }
  };

  const referralLink = user?.id ? `https://t.me/SubZonemarket_bot?start=ref_${user.id}` : "";

  const handleCopyLink = () => {
    if (!referralLink) return;
    haptic.notification("success");
    safeCopyToClipboard(referralLink);
    setCopied(true);
    setTimeout(() => setCopied(false), 2500);
  };

  const handleShareTelegram = () => {
    if (!referralLink) return;
    haptic.impact("medium");
    const shareText = encodeURIComponent(
      isRTL
        ? "🎁 سحب مجاني على اشتراكات بريميوم في متجر ساب زون! اختر رقمك المحظوظ الآن:"
        : "🎁 Free Giveaway for premium subscriptions on SubZone! Pick your lucky number now:"
    );
    const shareUrl = `https://t.me/share/url?url=${encodeURIComponent(referralLink)}&text=${shareText}`;
    openTelegramLink(shareUrl);
  };

  const isFreeReady = freeCooldownSeconds <= 0;
  const isBonusReady = giveawayTickets > 0 && bonusCooldownSeconds <= 0;
  const canPick = isFreeReady || isBonusReady;

  const handlePickTicket = async (ticketNumber: number) => {
    if (!selectedGiveaway || pickingTicket !== null) return;
    if (!canPick) {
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
        setShowCelebration(true);
      } else if (res.type === "LOSS") {
        haptic.notification("warning");
        if (res.remaining_free_cooldown_seconds !== undefined) {
          setFreeCooldownSeconds(res.remaining_free_cooldown_seconds);
        } else if (res.attempt_type === "FREE") {
          setFreeCooldownSeconds(res.cooldown_seconds || selectedGiveaway.cooldown_seconds || 3600);
        }
        if (res.remaining_bonus_cooldown_seconds !== undefined) {
          setBonusCooldownSeconds(res.remaining_bonus_cooldown_seconds);
        } else if (res.attempt_type === "BONUS") {
          setBonusCooldownSeconds(res.bonus_cooldown_seconds ?? selectedGiveaway.bonus_cooldown_seconds ?? 300);
        }
      } else {
        haptic.notification("error");
      }

      // Refresh giveaway details to mark ticket as claimed & update ticket count
      const updated = await getMarketGiveawayDetail(selectedGiveaway.id);
      setSelectedGiveaway(updated);
      queryClient.invalidateQueries({ queryKey: ["market", "referrals", "boxes"] });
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

  const activeCooldownSeconds = !canPick
    ? giveawayTickets > 0 && bonusCooldownSeconds > 0
      ? bonusCooldownSeconds
      : freeCooldownSeconds
    : 0;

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
            <button
              onClick={() => {
                haptic.impact("light");
                setIsRedeemOpen(true);
              }}
              className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-amber-500/10 hover:bg-amber-500/20 border border-amber-500/20 text-amber-300 text-xs font-bold shadow-inner transition cursor-pointer"
              title={isRTL ? "تذاكر السحب المتاحة" : "Available giveaway tickets"}
            >
              <Ticket className="w-3.5 h-3.5" />
              <span>{giveawayTickets} {isRTL ? "تذكرة" : "Tickets"}</span>
            </button>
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
                  {!imgError && selectedGiveaway.prize_image_url ? (
                    <img
                      src={selectedGiveaway.prize_image_url}
                      alt={selectedGiveaway.prize_name}
                      className="w-full h-full object-cover"
                      onError={() => setImgError(true)}
                    />
                  ) : (
                    <div className="w-full h-full bg-gradient-to-tr from-amber-500/20 via-orange-500/20 to-amber-500/10 flex items-center justify-center text-amber-400">
                      <Gift className="w-8 h-8" />
                    </div>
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

              {/* Independent Cooldown Banners */}
              {!isFreeReady && !selectedGiveaway.is_winner && (
                <div
                  className={`mt-3.5 p-3 rounded-2xl border text-xs flex items-center gap-2.5 ${
                    isBonusReady
                      ? "bg-indigo-500/10 border-indigo-500/20 text-indigo-200"
                      : bonusCooldownSeconds > 0 && giveawayTickets > 0
                      ? "bg-purple-500/10 border-purple-500/20 text-purple-200"
                      : "bg-amber-500/10 border-amber-500/20 text-amber-300"
                  }`}
                >
                  {giveawayTickets > 0 ? (
                    <Zap className="w-5 h-5 shrink-0 text-indigo-400" />
                  ) : (
                    <Clock className="w-5 h-5 shrink-0 text-amber-400 animate-pulse" />
                  )}
                  <div className="flex-1">
                    {isBonusReady ? (
                      <div>
                        <span className="font-semibold block text-indigo-300">
                          {isRTL
                            ? `تذكرة إضافية جاهزة للمشاركة الفورية!`
                            : `Bonus ticket ready to use now!`}
                        </span>
                        <span className="text-[11px] text-indigo-400/80">
                          {isRTL
                            ? `الفرصة المجانية القادمة بعد (${formatTime(freeCooldownSeconds)}) — اضغط على أي رقم للمشاركة.`
                            : `Next free turn in (${formatTime(freeCooldownSeconds)}) — tap any number to pick now.`}
                        </span>
                      </div>
                    ) : bonusCooldownSeconds > 0 && giveawayTickets > 0 ? (
                      <div>
                        <span className="font-semibold block text-purple-300">
                          {isRTL
                            ? `انتظار التذكرة الإضافية (${formatTime(bonusCooldownSeconds)})`
                            : `Bonus ticket cooldown: ready in (${formatTime(bonusCooldownSeconds)})`}
                        </span>
                        <span className="text-[11px] text-purple-400/80">
                          {isRTL
                            ? `الفرصة المجانية بعد (${formatTime(freeCooldownSeconds)}) (مؤقت غير متأثر).`
                            : `Free turn in (${formatTime(freeCooldownSeconds)}) (uninterrupted timer).`}
                        </span>
                      </div>
                    ) : (
                      <div>
                        <span className="font-semibold block">{t("cooldown_wait")}</span>
                        <span className="font-mono font-bold text-sm tracking-widest text-amber-200">
                          {formatTime(freeCooldownSeconds)}
                        </span>
                      </div>
                    )}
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
                        : giveawayTickets > 0
                        ? (isRTL ? "حظ أوفر! لديك تذاكر إضافية للمحاولة فوراً" : "Hard luck! You have tickets to try again now")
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

            {/* Real-time Player Status Strip */}
            <div className="p-3.5 rounded-2xl bg-slate-900/90 border border-white/5 flex items-center justify-between gap-3 text-xs shadow-inner">
              <div className="flex items-center gap-2.5 min-w-0">
                <span className="relative flex h-2.5 w-2.5 shrink-0">
                  <span
                    className={`animate-ping absolute inline-flex h-full w-full rounded-full opacity-75 ${
                      canPick ? "bg-emerald-400" : "bg-amber-400"
                    }`}
                  />
                  <span
                    className={`relative inline-flex rounded-full h-2.5 w-2.5 ${
                      canPick ? "bg-emerald-500" : "bg-amber-500"
                    }`}
                  />
                </span>
                <p className="font-semibold text-slate-200 truncate">
                  {isFreeReady
                    ? isRTL
                      ? "محاولتك المجانية جاهزة الآن! اختر رقمك المحظوظ"
                      : "1 Free Pick Available! Tap any open number to test luck"
                    : isBonusReady
                    ? isRTL
                      ? `لديك ${giveawayTickets} تذكرة إضافية جاهزة للمشاركة الفورية!`
                      : `You have ${giveawayTickets} bonus ticket(s) ready for instant picks!`
                    : giveawayTickets > 0 && bonusCooldownSeconds > 0
                    ? isRTL
                      ? `انتظار التذكرة (${formatTime(bonusCooldownSeconds)}) • الفرصة المجانية (${formatTime(freeCooldownSeconds)})`
                      : `Bonus ticket delay (${formatTime(bonusCooldownSeconds)}) • Free turn (${formatTime(freeCooldownSeconds)})`
                    : isRTL
                    ? `فترة انتظار (${formatTime(freeCooldownSeconds)}) — احصل على تذاكر للتخطي`
                    : `Cooldown (${formatTime(freeCooldownSeconds)}) — invite friends for instant tickets`}
                </p>
              </div>

              {!canPick && giveawayTickets === 0 && (
                <button
                  onClick={() => {
                    haptic.impact("light");
                    setIsRedeemOpen(true);
                  }}
                  className="text-amber-400 hover:text-amber-300 font-bold underline shrink-0 text-[11px]"
                >
                  {isRTL ? "إدخال كود" : "Redeem Code"}
                </button>
              )}
            </div>

            {/* Interactive Number Matrix (5 Columns) */}
            <div className="rounded-3xl bg-slate-900/60 border border-white/5 p-4 shadow-xl">
              <div className="flex items-center justify-between mb-3.5 flex-wrap gap-2">
                <h3 className="text-xs font-bold text-slate-300 flex items-center gap-2 flex-wrap">
                  <Sparkles className="w-3.5 h-3.5 text-amber-400" />
                  <span>{t("pick_number")} (🎟️ 01 - {totalTickets.toString().padStart(2, "0")})</span>
                  {activeCooldownSeconds > 0 && (
                    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-amber-500/15 border border-amber-500/30 text-amber-300 font-mono text-xs font-bold animate-pulse">
                      <Clock className="w-3 h-3 text-amber-400" />
                      <span>{formatTime(activeCooldownSeconds)}</span>
                    </span>
                  )}
                </h3>
                <span className="text-[11px] text-slate-500">
                  {activeCooldownSeconds > 0
                    ? isRTL
                      ? "فترة انتظار نشطة"
                      : "Cooldown active"
                    : isRTL
                    ? "اضغط على أي رقم متاح"
                    : "Tap an open number"}
                </span>
              </div>

              <div className="grid grid-cols-5 gap-2.5">
                {Array.from({ length: totalTickets }, (_, i) => i + 1).map((num) => {
                  const isClaimed = claimedSet.has(num);
                  const isCurrentPicking = pickingTicket === num;
                  const isLocked = !canPick || isClaimed || selectedGiveaway.is_winner;

                  return (
                    <button
                      key={num}
                      onClick={() => !isLocked && handlePickTicket(num)}
                      disabled={isLocked || pickingTicket !== null}
                      className={`relative aspect-[1/1] sm:aspect-[1.1/1] rounded-2xl text-xs font-mono font-bold flex flex-col items-center justify-center p-2 transition-all ${
                        isClaimed
                          ? "bg-slate-950/40 text-slate-600 border border-white/[0.02] cursor-not-allowed opacity-40 line-through"
                          : isLocked
                          ? "bg-slate-900/80 text-slate-500 border border-white/5 cursor-not-allowed opacity-60"
                          : "bg-gradient-to-b from-slate-800 to-slate-900 hover:from-amber-500/20 hover:to-orange-500/20 border border-white/10 hover:border-amber-400/50 text-white hover:text-amber-300 active:scale-95 shadow-md"
                      }`}
                    >
                      {isCurrentPicking ? (
                        <RefreshCw className="w-4 h-4 animate-spin text-amber-400" />
                      ) : isClaimed ? (
                        <>
                          <span className="text-sm">#{num.toString().padStart(2, "0")}</span>
                          <span className="text-[9px] font-sans font-semibold text-slate-600 mt-1 flex items-center gap-0.5">
                            <Lock className="w-2.5 h-2.5" />
                            {isRTL ? "محجوز" : "TAKEN"}
                          </span>
                        </>
                      ) : (
                        <>
                          <span className="text-sm tracking-tight">#{num.toString().padStart(2, "0")}</span>
                          <span className="text-[9px] font-sans font-semibold text-amber-400/80 mt-1">
                            {isRTL ? "متاح" : "OPEN"}
                          </span>
                        </>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Referral / Earn Extra Tickets Card */}
            <div className="relative overflow-hidden rounded-3xl bg-gradient-to-br from-indigo-950/30 via-slate-900 to-slate-950 p-4 border border-indigo-500/20 shadow-xl">
              <div className="flex items-start gap-3 mb-3">
                <div className="w-10 h-10 rounded-2xl bg-indigo-500/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400 shrink-0">
                  <Share2 className="w-5 h-5" />
                </div>
                <div className="flex-1 min-w-0">
                  <h4 className="font-bold text-white text-sm">
                    {isRTL ? "احصل على تذاكر إضافية مجاناً" : "Get Free Instant Tickets"}
                  </h4>
                  <p className="text-xs text-slate-400 mt-0.5 leading-relaxed">
                    {isRTL
                      ? "شارك رابط دعوتك مع أصدقائك واحصل على تذكرة سحب فورية لتخطي فترة الانتظار والمشاركة مجدداً!"
                      : "Invite friends to join SubZone and receive instant tickets to bypass cooldowns and pick again!"}
                  </p>
                </div>
              </div>

              {referralLink && (
                <div className="flex items-center gap-2 pt-1">
                  <button
                    onClick={handleShareTelegram}
                    className="flex-1 flex items-center justify-center gap-1.5 py-2.5 px-3 rounded-xl bg-gradient-to-r from-primary to-indigo-600 hover:from-primary/90 hover:to-indigo-500 text-white font-bold text-xs shadow-md shadow-primary/20 transition active:scale-[0.98]"
                  >
                    <Share2 className="w-3.5 h-3.5" />
                    <span>{isRTL ? "مشاركة عبر تيليجرام" : "Share on Telegram"}</span>
                  </button>

                  <button
                    onClick={handleCopyLink}
                    className="flex items-center justify-center gap-1.5 py-2.5 px-3 rounded-xl bg-slate-800 hover:bg-slate-700 border border-white/10 text-slate-200 font-bold text-xs transition active:scale-[0.98]"
                  >
                    {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                    <span>{copied ? (isRTL ? "تم النسخ" : "Copied!") : (isRTL ? "نسخ الرابط" : "Copy Link")}</span>
                  </button>
                </div>
              )}
            </div>

            {/* How Giveaways Work (3-Step Guide) */}
            <div className="rounded-3xl bg-slate-900/40 border border-white/5 p-4 text-xs space-y-3">
              <h4 className="font-bold text-slate-300 flex items-center gap-2">
                <HelpCircle className="w-4 h-4 text-amber-400" />
                <span>{isRTL ? "كيف تعمل السحوبات والهدايا؟" : "How Giveaways Work"}</span>
              </h4>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-1">
                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 space-y-1">
                  <span className="font-bold text-amber-300 flex items-center gap-1">
                    <span>1.</span>
                    <span>{isRTL ? "اختر رقمك" : "Pick a Number"}</span>
                  </span>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    {isRTL
                      ? "لكل لاعب محاولة مجانية دورية كل ساعة لاختيار أي رقم مفتوح في السحب."
                      : "Every player gets 1 free pick every cycle to test their luck on any open number."}
                  </p>
                </div>

                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 space-y-1">
                  <span className="font-bold text-emerald-300 flex items-center gap-1">
                    <span>2.</span>
                    <span>{isRTL ? "فوز فوري" : "Instant Win"}</span>
                  </span>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    {isRTL
                      ? "إذا كان رقمك مطابقاً لتذكرة فائزة، تُضاف بيانات الاشتراك لحسابك فوراً في قسم طلباتي!"
                      : "If your ticket hits a pre-selected winning number, credentials appear immediately in Orders!"}
                  </p>
                </div>

                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 space-y-1">
                  <span className="font-bold text-indigo-300 flex items-center gap-1">
                    <span>3.</span>
                    <span>{isRTL ? "تخطَّ الانتظار" : "Skip Cooldown"}</span>
                  </span>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    {isRTL
                      ? "استخدم تذاكر الإحالة أو أدخل أكواد الهدايا لتخطي فترة الانتظار والمشاركة مجدداً فوراً."
                      : "Use bonus tickets or redeem gift promo codes to skip cooldowns and play right away."}
                  </p>
                </div>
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

      {/* Giveaway Winner Celebration */}
      {showCelebration && (
        <GiveawayCelebration onComplete={() => setShowCelebration(false)} />
      )}
    </div>
  );
}
