"use client";

import React from "react";
import Image from "next/image";
import {
  X,
  Sparkles,
  Trophy,
  Ticket,
  Calendar,
  Gift,
  CheckCircle2,
  Clock,
  AlertCircle,
} from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTelegram } from "@/context/TelegramContext";
import { getMarketCampaignDetail } from "@/lib/api/market";
import { CustomerCampaignDetail } from "@/types/market";
import clsx from "clsx";

interface CampaignDetailModalProps {
  isOpen: boolean;
  onClose: () => void;
  campaignId: number | null;
}

export function CampaignDetailModal({
  isOpen,
  onClose,
  campaignId,
}: CampaignDetailModalProps) {
  const { isRTL, haptic, isReady } = useTelegram();

  const { data: campaign, isLoading, isError } = useQuery<CustomerCampaignDetail>({
    queryKey: ["market", "campaigns", "detail", campaignId],
    queryFn: () => getMarketCampaignDetail(campaignId!),
    enabled: isReady && isOpen && campaignId !== null,
  });

  if (!isOpen || campaignId === null) return null;

  const formatDate = (dateStr?: string) => {
    if (!dateStr) return "";
    try {
      const d = new Date(dateStr);
      return d.toLocaleDateString(isRTL ? "ar-EG" : "en-US", {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
    } catch {
      return dateStr;
    }
  };

  const getStatusBadge = (status: string) => {
    switch (status) {
      case "ACTIVE":
        return {
          label: isRTL ? "حملة نشطة" : "Active Campaign",
          cls: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
          pulse: true,
        };
      case "DRAWN":
        return {
          label: isRTL ? "مكتملة ومسحوبة" : "Drawn & Completed",
          cls: "bg-purple-500/20 text-purple-300 border-purple-500/40",
          pulse: false,
        };
      case "DRAWING":
        return {
          label: isRTL ? "جاري إجراء السحب" : "Drawing in Progress",
          cls: "bg-amber-500/20 text-amber-300 border-amber-500/40",
          pulse: true,
        };
      case "ENDED":
        return {
          label: isRTL ? "منتهية" : "Ended",
          cls: "bg-slate-500/20 text-slate-300 border-slate-500/40",
          pulse: false,
        };
      case "CANCELLED":
        return {
          label: isRTL ? "ملغاة" : "Cancelled",
          cls: "bg-red-500/20 text-red-300 border-red-500/40",
          pulse: false,
        };
      default:
        return {
          label: status,
          cls: "bg-slate-800 text-slate-300 border-white/10",
          pulse: false,
        };
    }
  };

  const statusBadge = campaign ? getStatusBadge(campaign.status) : null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4 bg-black/80 backdrop-blur-md animate-fade-in overflow-y-auto"
      dir={isRTL ? "rtl" : "ltr"}
      onClick={() => {
        haptic.impact("light");
        onClose();
      }}
    >
      <div
        className="relative w-full max-w-lg my-auto rounded-3xl bg-slate-900 border border-white/15 p-5 sm:p-6 shadow-2xl text-slate-100 space-y-5 overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Ambient Top Glow */}
        <div className="pointer-events-none absolute -top-16 -right-16 w-48 h-48 bg-emerald-500/15 rounded-full blur-3xl" />
        <div className="pointer-events-none absolute -bottom-16 -left-16 w-48 h-48 bg-teal-600/15 rounded-full blur-3xl" />

        {/* Header Row */}
        <div className="flex items-center justify-between gap-3 relative z-10">
          <div className="flex items-center gap-2.5">
            <div className="w-10 h-10 rounded-2xl bg-gradient-to-br from-emerald-500/20 to-teal-500/20 text-emerald-400 border border-emerald-500/30 flex items-center justify-center shadow-inner shrink-0">
              <Sparkles className="w-5 h-5" />
            </div>
            <div>
              <span className="text-[10px] font-bold text-emerald-400 tracking-wider uppercase">
                {isRTL ? "تفاصيل الحملة" : "Campaign Details"}
              </span>
              <h2 className="text-base sm:text-lg font-black text-white leading-tight">
                {isLoading ? (isRTL ? "جاري التحميل..." : "Loading...") : campaign?.title}
              </h2>
            </div>
          </div>

          <button
            type="button"
            onClick={() => {
              haptic.impact("light");
              onClose();
            }}
            className="p-2 rounded-xl bg-white/5 hover:bg-white/10 text-slate-400 hover:text-white transition shrink-0"
            aria-label="Close"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Loading Skeleton */}
        {isLoading && (
          <div className="space-y-4 py-4 relative z-10">
            <div className="h-20 bg-slate-800/60 rounded-2xl animate-pulse" />
            <div className="h-28 bg-slate-800/60 rounded-2xl animate-pulse" />
            <div className="h-32 bg-slate-800/60 rounded-2xl animate-pulse" />
          </div>
        )}

        {/* Error State */}
        {isError && (
          <div className="p-4 rounded-2xl bg-red-500/10 border border-red-500/20 text-red-300 text-xs text-center space-y-2 relative z-10">
            <AlertCircle className="w-6 h-6 text-red-400 mx-auto" />
            <p>{isRTL ? "تعذر تحميل تفاصيل الحملة." : "Failed to load campaign details."}</p>
          </div>
        )}

        {/* Content Body */}
        {campaign && (
          <div className="space-y-4 max-h-[70vh] overflow-y-auto pr-1 relative z-10 text-xs">
            {/* Banner Image if available */}
            {campaign.banner_image_url && (
              <div className="relative w-full h-36 rounded-2xl overflow-hidden border border-white/10 bg-slate-950">
                <Image
                  src={campaign.banner_image_url}
                  alt={campaign.title}
                  fill
                  className="object-cover"
                  unoptimized
                />
              </div>
            )}

            {/* Status & Timing Bar */}
            <div className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-2xl bg-slate-800/70 border border-white/5">
              <div className="flex items-center gap-2">
                <Calendar className="w-4 h-4 text-slate-400 shrink-0" />
                <span className="text-[11px] text-slate-300 font-medium">
                  {formatDate(campaign.starts_at)} — {formatDate(campaign.ends_at)}
                </span>
              </div>

              {statusBadge && (
                <span
                  className={clsx(
                    "px-2.5 py-0.5 rounded-full text-[10px] font-bold border flex items-center gap-1.5",
                    statusBadge.cls
                  )}
                >
                  {statusBadge.pulse && (
                    <span className="w-1.5 h-1.5 rounded-full bg-current animate-pulse" />
                  )}
                  <span>{statusBadge.label}</span>
                </span>
              )}
            </div>

            {/* Description */}
            {campaign.description && (
              <p className="text-slate-300 leading-relaxed bg-slate-800/40 p-3 rounded-2xl border border-white/5">
                {campaign.description}
              </p>
            )}

            {/* User Ticket Stats Box */}
            <div className="p-3.5 rounded-2xl bg-gradient-to-br from-emerald-950/40 via-slate-800/80 to-teal-950/30 border border-emerald-500/30 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-slate-300 font-bold flex items-center gap-1.5">
                  <Ticket className="w-4 h-4 text-emerald-400" />
                  <span>{isRTL ? "تذاكرك في هذه الحملة" : "Your Tickets"}</span>
                </span>
                <span className="px-2.5 py-0.5 rounded-full text-xs font-black bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">
                  {campaign.user_tickets}{" "}
                  {isRTL ? "تذكرة" : campaign.user_tickets === 1 ? "Ticket" : "Tickets"}
                </span>
              </div>

              <div className="grid grid-cols-2 gap-2 pt-1 border-t border-white/5 text-[11px]">
                <div className="bg-slate-900/60 p-2 rounded-xl">
                  <span className="text-slate-400 block text-[10px]">
                    {isRTL ? "نسبة الفوز التقديرية" : "Pool Share"}
                  </span>
                  <span className="font-black text-emerald-300 text-xs">
                    {campaign.ticket_share_percent}%
                  </span>
                </div>
                <div className="bg-slate-900/60 p-2 rounded-xl">
                  <span className="text-slate-400 block text-[10px]">
                    {isRTL ? "إجمالي تذاكر الحملة" : "Total Pool Tickets"}
                  </span>
                  <span className="font-black text-white text-xs">
                    {campaign.total_campaign_tickets}
                  </span>
                </div>
              </div>
            </div>

            {/* Authoritative Draw Result / Won Prize Banner */}
            {campaign.result === "WON" && campaign.won_prize && (
              <div className="p-4 rounded-2xl bg-gradient-to-r from-amber-500/20 via-emerald-500/20 to-amber-500/10 border border-amber-500/40 space-y-2.5 shadow-lg shadow-amber-500/10">
                <div className="flex items-center gap-2 text-amber-300 font-black text-sm">
                  <Trophy className="w-5 h-5 text-amber-400 shrink-0" />
                  <span>{isRTL ? "تهانينا! لقد فزت في هذا السحب! 🎉" : "Congratulations! You Won! 🎉"}</span>
                </div>

                <div className="bg-slate-900/80 p-3 rounded-xl border border-white/10 space-y-1.5 text-[11px]">
                  <div className="flex items-center justify-between">
                    <span className="text-slate-400">{isRTL ? "الجائزة:" : "Prize:"}</span>
                    <span className="font-bold text-white text-xs">
                      {campaign.won_prize.prize_title}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-slate-400">{isRTL ? "رقم التذكرة الفائزة:" : "Winning Ticket #:"}</span>
                    <span className="font-mono font-bold text-emerald-300">
                      #{campaign.won_prize.winning_ticket_number}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-slate-400">{isRTL ? "رمز المطالبة:" : "Claim Reference:"}</span>
                    <span className="font-mono font-black text-amber-300 bg-amber-500/10 px-2 py-0.5 rounded border border-amber-500/30">
                      {campaign.won_prize.claim_reference}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-slate-400">{isRTL ? "حالة الاستلام:" : "Claim Status:"}</span>
                    <span className="font-bold text-slate-200">
                      {campaign.won_prize.fulfillment_status === "DELIVERED"
                        ? isRTL ? "تم التسليم بنجاح" : "Delivered"
                        : campaign.won_prize.fulfillment_status === "CLAIMED"
                        ? isRTL ? "تم تأكيد المطالبة" : "Claimed"
                        : isRTL ? "بانتظار الاستلام" : "Pending Claim"}
                    </span>
                  </div>
                </div>
              </div>
            )}

            {campaign.result === "NOT_WINNER" && (
              <div className="p-3 rounded-2xl bg-slate-800/80 border border-white/10 flex items-center gap-2.5 text-slate-300">
                <AlertCircle className="w-4 h-4 text-slate-400 shrink-0" />
                <span>
                  {isRTL
                    ? "لم يحالفك الحظ في هذا السحب. حظاً أوفر في الحملات القادمة!"
                    : "Not a winning entry in this draw. Better luck in the next campaign!"}
                </span>
              </div>
            )}

            {campaign.result === "NOT_DRAWN_NO_RESULT" && campaign.status !== "ACTIVE" && (
              <div className="p-3 rounded-2xl bg-amber-500/10 border border-amber-500/20 flex items-center gap-2.5 text-amber-300">
                <Clock className="w-4 h-4 text-amber-400 shrink-0" />
                <span>
                  {isRTL
                    ? "السحب الرسمي لم يُنفذ بعد لهذه الحملة."
                    : "The official draw has not yet been executed for this campaign."}
                </span>
              </div>
            )}

            {/* Prizes Tier Breakdown */}
            {campaign.prizes && campaign.prizes.length > 0 && (
              <div className="space-y-2 pt-1">
                <h3 className="font-bold text-slate-200 text-xs flex items-center gap-1.5">
                  <Gift className="w-4 h-4 text-amber-400" />
                  <span>{isRTL ? "جوائز السحب" : "Raffle Prizes"}</span>
                </h3>

                <div className="space-y-2">
                  {campaign.prizes.map((p) => (
                    <div
                      key={p.rank}
                      className="p-3 rounded-2xl bg-slate-800/60 border border-white/5 flex items-center justify-between gap-3"
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        <span className="w-7 h-7 rounded-xl bg-amber-500/20 text-amber-300 border border-amber-500/30 flex items-center justify-center font-black text-xs shrink-0">
                          #{p.rank}
                        </span>
                        <div className="min-w-0">
                          <h4 className="font-bold text-white text-xs truncate">
                            {p.prize_title}
                          </h4>
                          {p.prize_description && (
                            <p className="text-[10px] text-slate-400 line-clamp-1">
                              {p.prize_description}
                            </p>
                          )}
                        </div>
                      </div>

                      <span className="text-[10px] font-bold text-slate-300 bg-slate-900/80 px-2 py-1 rounded-xl border border-white/5 shrink-0">
                        {p.winner_count} {isRTL ? "فائز" : p.winner_count > 1 ? "Winners" : "Winner"}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Qualification Rules */}
            {campaign.rules && campaign.rules.length > 0 && (
              <div className="space-y-2 pt-1">
                <h3 className="font-bold text-slate-200 text-xs flex items-center gap-1.5">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                  <span>{isRTL ? "شروط الحصول على التذاكر" : "Qualification Rules"}</span>
                </h3>

                <div className="space-y-1.5">
                  {campaign.rules.map((r, idx) => {
                    let ruleLabel = r.rule_type;
                    if (r.rule_type === "ANY_PURCHASE") {
                      ruleLabel = isRTL ? "أي طلب شراء مكتمل" : "Any fulfilled purchase";
                    } else if (r.rule_type === "MIN_SPEND") {
                      ruleLabel = isRTL
                        ? `طلب بمبلغ لا يقل عن ${r.min_order_amount} ج.م`
                        : `Order minimum spend ≥ ${r.min_order_amount} EGP`;
                    } else if (r.rule_type === "REFERRAL_JOIN") {
                      ruleLabel = isRTL ? "انضمام صديق عبر رابطك" : "Friend joins via your invite link";
                    } else if (r.rule_type === "REFERRAL_PURCHASE") {
                      ruleLabel = isRTL ? "إتمام صديق مدعو لأول طلب شراء" : "Invited friend completes first purchase";
                    }

                    return (
                      <div
                        key={idx}
                        className="p-2.5 rounded-xl bg-slate-800/40 border border-white/5 flex items-center justify-between text-[11px]"
                      >
                        <span className="text-slate-300">{ruleLabel}</span>
                        <span className="font-bold text-emerald-300 shrink-0">
                          +{r.tickets_awarded} {isRTL ? "تذكرة" : "Tickets"}
                        </span>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
