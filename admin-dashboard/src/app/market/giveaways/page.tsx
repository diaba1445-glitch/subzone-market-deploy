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
import { formatCount } from "@/lib/plural";
import { getIntlLocale } from "@/lib/intl";

export default function GiveawaysPage() {
  const queryClient = useQueryClient();
  const { t, isRTL, haptic, isReady, user, openTelegramLink, lang } = useTelegram();
  const locale = getIntlLocale(lang);
  const ticketForms = isRTL
    ? { zero: "تذكرة", one: "تذكرة", two: "تذكرتان", few: "تذاكر", many: "تذكرة", other: "تذكرة" }
    : { one: "ticket", other: "tickets" };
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
      <div className="relative overflow-hidden rounded-2xl border border-amber-500/25 bg-amber-500/[0.04] p-5">
        <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-amber-400 text-slate-950">
              <Trophy className="h-6 w-6" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <h1 className="flex flex-wrap items-center gap-2 text-xl font-bold tracking-tight text-white">
                <span>{t("giveaways_title")}</span>
                <span className="inline-flex items-center rounded-full border border-amber-500/30 bg-amber-500/15 px-2 py-0.5 text-2xs font-bold text-amber-300">
                  <Flame className="h-3 w-3 me-0.5" aria-hidden="true" />
                  {isRTL ? "مجاني" : "Free"}
                </span>
              </h1>
              <p className="mt-0.5 text-xs text-slate-400">{t("giveaways_subtitle")}</p>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <span className="flex min-h-11 items-center gap-1.5 rounded-xl border border-amber-500/20 bg-amber-500/10 px-3 text-xs font-bold text-amber-300">
              <Ticket className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{formatCount(locale, giveawayTickets, ticketForms)}</span>
            </span>
            <button
              type="button"
              onClick={() => {
                haptic.impact("light");
                setIsRedeemOpen(true);
              }}
              className="flex min-h-11 items-center gap-1.5 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 text-xs font-bold text-amber-300 transition-colors hover:bg-amber-500/20"
            >
              <Tag className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{isRTL ? "استخدام كود" : "Redeem code"}</span>
            </button>
          </div>
        </div>

        {/* Giveaway Selector Pills if multiple */}
        {giveaways.length > 1 && (
          <div className="no-scrollbar flex items-center gap-2 overflow-x-auto py-1">
            {giveaways.map((g) => {
              const active = selectedGiveaway?.id === g.id;
              return (
                <button
                  type="button"
                  key={g.id}
                  onClick={() => handleSelectGiveaway(g)}
                  aria-pressed={active}
                  className={`min-h-11 shrink-0 rounded-xl border px-3.5 text-xs font-semibold transition-colors ${
                    active
                      ? "border-primary bg-primary text-primary-foreground"
                      : "border-white/5 bg-slate-900/80 text-slate-400 hover:text-white"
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
            <div className="relative overflow-hidden rounded-3xl bg-slate-900/80 border border-white/10 p-4">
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
                    <div className="flex h-full w-full items-center justify-center bg-amber-500/10 text-amber-400">
                      <Gift className="w-8 h-8" />
                    </div>
                  )}
                </div>

                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="text-2xs uppercase font-black tracking-wider px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">
                      {isRTL ? "سحب نشط" : "LIVE GIVEAWAY"}
                    </span>
                    <span className="text-2xs text-slate-400">
                      {t("win_chance")}: <strong className="text-amber-300">{selectedGiveaway.win_probability_percent}%</strong>
                    </span>
                  </div>

                  <h2 className="text-base font-bold text-white truncate">
                    {selectedGiveaway.prize_name}
                  </h2>

                  <div className="flex items-center gap-3 text-xs text-slate-400 mt-1">
                    <span>
                      {formatCount(
                        locale,
                        selectedGiveaway.winner_count,
                        isRTL
                          ? { zero: "فائز", one: "فائز", two: "فائزان", few: "فائزين", many: "فائزاً", other: "فائز" }
                          : { one: "winner", other: "winners" }
                      )}
                    </span>
                    <span aria-hidden="true">•</span>
                    <span>
                      {claimedSet.size} / {totalTickets} {isRTL ? "محجوز" : "claimed"}
                    </span>
                  </div>
                </div>
              </div>

              {/* Status / Alert Banners */}
              {selectedGiveaway.is_winner && (
                <div className="mt-3.5 flex items-center gap-2.5 rounded-xl border border-emerald-500/25 bg-emerald-500/10 p-3 text-xs text-emerald-300">
                  <Trophy className="w-5 h-5 shrink-0 text-emerald-400" />
                  <div className="flex-1">
                    <p className="font-bold">{t("congrats_win")}</p>
                    <Link
                      href="/market/orders"
                      className="underline text-2xs text-emerald-200 mt-0.5 inline-block"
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
                      ? "bg-primary/10 border-primary/20 text-primary"
                      : "bg-amber-500/10 border-amber-500/20 text-amber-300"
                  }`}
                >
                  {giveawayTickets > 0 ? (
                    <Zap className="h-5 w-5 shrink-0 text-primary" aria-hidden="true" />
                  ) : (
                    <Clock className="h-5 w-5 shrink-0 text-amber-400" aria-hidden="true" />
                  )}
                  <div className="flex-1">
                    {isBonusReady ? (
                      <div>
                        <span className="font-semibold block text-primary">
                          {isRTL
                            ? `تذكرة إضافية جاهزة للمشاركة الفورية!`
                            : `Bonus ticket ready to use now!`}
                        </span>
                        <span className="text-2xs text-primary/80">
                          {isRTL
                            ? `الفرصة المجانية القادمة بعد (${formatTime(freeCooldownSeconds)}) — اضغط على أي رقم للمشاركة.`
                            : `Next free turn in (${formatTime(freeCooldownSeconds)}) — tap any number to pick now.`}
                        </span>
                      </div>
                    ) : bonusCooldownSeconds > 0 && giveawayTickets > 0 ? (
                      <div>
                        <span className="font-semibold block text-amber-300">
                          {isRTL
                            ? `انتظار التذكرة الإضافية (${formatTime(bonusCooldownSeconds)})`
                            : `Bonus ticket cooldown: ready in (${formatTime(bonusCooldownSeconds)})`}
                        </span>
                        <span className="text-2xs text-amber-400/80">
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
                className={`p-4 rounded-2xl border text-xs  ${
                  pickResult.type === "WIN"
                    ? "bg-emerald-500/15 border-emerald-500/30 text-emerald-200"
                    : "bg-slate-900 border-amber-500/30 text-amber-300"
                }`}
              >
                <div className="flex items-center gap-3">
                  {pickResult.type === "WIN" ? (
                    <Trophy className="w-6 h-6 text-emerald-400 shrink-0" />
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
            <div className="flex items-center justify-between gap-3 rounded-2xl border border-white/5 bg-slate-900/90 p-3.5 text-xs">
              <div className="flex items-center gap-2.5 min-w-0">
                <span
                  className={`h-2.5 w-2.5 shrink-0 rounded-full ${
                    canPick ? "bg-emerald-500" : "bg-amber-500"
                  }`}
                  aria-hidden="true"
                />
                <p className="truncate font-semibold text-slate-200">
                  {isFreeReady
                    ? isRTL
                      ? "محاولتك المجانية جاهزة الآن! اختر رقمك المحظوظ"
                      : "One free pick available. Tap any open number to try your luck."
                    : isBonusReady
                    ? isRTL
                      ? `لديك ${formatCount(locale, giveawayTickets, ticketForms)} إضافية جاهزة للمشاركة الفورية!`
                      : `You have ${formatCount(locale, giveawayTickets, {
                          one: "bonus ticket",
                          other: "bonus tickets",
                        })} ready for instant picks!`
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
                  className="min-h-11 shrink-0 text-2xs font-bold text-amber-400 underline hover:text-amber-300"
                >
                  {isRTL ? "إدخال كود" : "Redeem Code"}
                </button>
              )}
            </div>

            {/* Interactive Number Matrix (5 Columns) */}
            <div className="rounded-2xl border border-white/5 bg-slate-900/60 p-3.5">
              <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2">
                <h3 className="flex flex-wrap items-center gap-2 text-xs font-bold text-slate-300">
                  <Sparkles className="h-3.5 w-3.5 text-amber-400" aria-hidden="true" />
                  <span>
                    {t("pick_number")} (01 - {totalTickets.toString().padStart(2, "0")})
                  </span>
                  {activeCooldownSeconds > 0 && (
                    <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/30 bg-amber-500/15 px-2.5 py-0.5 font-mono text-xs font-bold text-amber-300">
                      <Clock className="h-3 w-3 text-amber-400" aria-hidden="true" />
                      <span>{formatTime(activeCooldownSeconds)}</span>
                    </span>
                  )}
                </h3>
                <span className="text-2xs text-slate-500">
                  {activeCooldownSeconds > 0
                    ? isRTL
                      ? "فترة انتظار نشطة"
                      : "Cooldown active"
                    : isRTL
                    ? "اضغط على أي رقم متاح"
                    : "Tap an open number"}
                </span>
              </div>

              <div className="grid grid-cols-5 gap-2">
                {Array.from({ length: totalTickets }, (_, i) => i + 1).map((num) => {
                  const isClaimed = claimedSet.has(num);
                  const isCurrentPicking = pickingTicket === num;
                  const isLocked = !canPick || isClaimed || selectedGiveaway.is_winner;

                  return (
                    <button
                      type="button"
                      key={num}
                      onClick={() => !isLocked && handlePickTicket(num)}
                      disabled={isLocked || pickingTicket !== null}
                      aria-label={`${isRTL ? "رقم التذكرة" : "Ticket number"} ${num} — ${
                        isClaimed
                          ? isRTL
                            ? "محجوز"
                            : "taken"
                          : isLocked
                            ? isRTL
                              ? "غير متاح"
                              : "unavailable"
                            : isRTL
                              ? "متاح"
                              : "available"
                      }`}
                      className={`relative flex aspect-square flex-col items-center justify-center rounded-xl p-2 font-mono text-xs font-bold transition-colors sm:aspect-[1.1/1] ${
                        isClaimed
                          ? "bg-slate-950/40 text-slate-600 border border-white/[0.02] cursor-not-allowed opacity-40 line-through"
                          : isLocked
                          ? "bg-slate-900/80 text-slate-500 border border-white/5 cursor-not-allowed opacity-60"
                          : "border border-white/10 bg-slate-800 text-white hover:border-amber-400/50 hover:bg-amber-500/10 hover:text-amber-300 active:scale-95"
                      }`}
                    >
                      {isCurrentPicking ? (
                        <RefreshCw className="w-4 h-4 animate-spin text-amber-400" />
                      ) : isClaimed ? (
                        <>
                          <span className="text-sm">#{num.toString().padStart(2, "0")}</span>
                          <span className="text-2xs font-sans font-semibold text-slate-600 mt-1 flex items-center gap-0.5">
                            <Lock className="w-2.5 h-2.5" />
                            {isRTL ? "محجوز" : "TAKEN"}
                          </span>
                        </>
                      ) : (
                        <>
                          <span className="text-sm tracking-tight">#{num.toString().padStart(2, "0")}</span>
                          <span className="text-2xs font-sans font-semibold text-amber-400/80 mt-1">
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
            <div className="relative overflow-hidden rounded-2xl border border-slate-800 bg-surface-raised p-4">
              <div className="flex items-start gap-3 mb-3">
                <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
                  <Share2 className="h-5 w-5" aria-hidden="true" />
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
                    type="button"
                    onClick={handleShareTelegram}
                    className="flex min-h-11 flex-1 items-center justify-center gap-1.5 rounded-xl bg-primary px-3 text-xs font-bold text-primary-foreground transition-colors hover:bg-primary-hover active:scale-[0.98]"
                  >
                    <Share2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{isRTL ? "مشاركة عبر تيليجرام" : "Share on Telegram"}</span>
                  </button>

                  <button
                    type="button"
                    onClick={handleCopyLink}
                    className="flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-slate-800 px-3 text-xs font-bold text-slate-200 transition-colors hover:bg-slate-700 active:scale-[0.98]"
                  >
                    {copied ? (
                      <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    )}
                    <span>{copied ? (isRTL ? "تم النسخ" : "Copied!") : (isRTL ? "نسخ الرابط" : "Copy link")}</span>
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
                  <p className="text-2xs text-slate-400 leading-relaxed">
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
                  <p className="text-2xs text-slate-400 leading-relaxed">
                    {isRTL
                      ? "إذا كان رقمك مطابقاً لتذكرة فائزة، تُضاف بيانات الاشتراك لحسابك فوراً في قسم طلباتي!"
                      : "If your ticket hits a pre-selected winning number, credentials appear immediately in Orders!"}
                  </p>
                </div>

                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 space-y-1">
                  <span className="font-bold text-primary flex items-center gap-1">
                    <span>3.</span>
                    <span>{isRTL ? "تخطَّ الانتظار" : "Skip Cooldown"}</span>
                  </span>
                  <p className="text-2xs text-slate-400 leading-relaxed">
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
