import React, { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Gift, Trophy, HelpCircle, ChevronLeft, ChevronRight, Sparkles } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTelegram } from "@/context/TelegramContext";
import {
  getCustomerTicketBalance,
  getLuckyBoxes,
  getMarketActiveCampaign,
} from "@/lib/api/market";
import { RewardsGuideModal } from "@/components/market/RewardsGuideModal";
import clsx from "clsx";

export function EventsSubNav() {
  const pathname = usePathname();
  const { isRTL, haptic, isReady } = useTelegram();
  const [isGuideOpen, setIsGuideOpen] = useState(false);

  const isGiveawaysActive = pathname.startsWith("/market/giveaways");
  const isCampaignsActive = pathname.startsWith("/market/campaigns");
  const isLuckActive = pathname.startsWith("/market/luck");

  const { data: ticketBalance } = useQuery({
    queryKey: ["market", "tickets", "balance"],
    queryFn: getCustomerTicketBalance,
    enabled: isReady,
  });

  const { data: boxesInfo } = useQuery({
    queryKey: ["market", "referrals", "boxes"],
    queryFn: getLuckyBoxes,
    enabled: isReady,
  });

  const { data: activeCampaignData } = useQuery({
    queryKey: ["market", "campaigns", "active"],
    queryFn: getMarketActiveCampaign,
    enabled: isReady,
  });

  const luckTickets = ticketBalance?.available_tickets ?? 0;
  const giveawayTickets = boxesInfo?.available_giveaway_tickets ?? 0;
  const campaignTickets = activeCampaignData?.campaign?.user_tickets ?? 0;

  const BackIcon = isRTL ? ChevronRight : ChevronLeft;

  return (
    <>
      <div className="w-full max-w-lg mx-auto mb-3 space-y-2" dir={isRTL ? "rtl" : "ltr"}>
        {/* Top Action Row: Back to Hub + Guide */}
        <div className="flex items-center justify-between px-0.5">
          <Link
            href="/market/events"
            onClick={() => haptic.selection()}
            className="inline-flex items-center gap-1.5 py-1.5 px-3 rounded-xl bg-slate-900/90 hover:bg-slate-800 text-slate-300 hover:text-white border border-white/10 text-xs font-bold transition shadow-sm active:scale-95"
            title={isRTL ? "الرجوع لمركز الفعاليات" : "Back to All Events"}
            aria-label={isRTL ? "الرجوع لمركز الفعاليات" : "Back to All Events"}
          >
            <BackIcon className="w-4 h-4 text-sky-400 shrink-0" />
            <span>{isRTL ? "كل الفعاليات" : "All Events"}</span>
          </Link>

          <button
            type="button"
            onClick={() => {
              haptic.impact("light");
              setIsGuideOpen(true);
            }}
            className="inline-flex items-center gap-1.5 py-1.5 px-3 rounded-xl bg-slate-900/90 hover:bg-slate-800 text-slate-400 hover:text-amber-300 border border-white/10 text-xs font-semibold transition shadow-sm active:scale-95"
            title={isRTL ? "كيف تعمل الفعاليات؟" : "How it works"}
            aria-label={isRTL ? "كيف تعمل الفعاليات؟" : "How it works"}
          >
            <HelpCircle className="w-4 h-4 text-amber-400 shrink-0" />
            <span>{isRTL ? "دليل الفعاليات" : "Guide"}</span>
          </button>
        </div>

        {/* 3-Segment Event Switcher */}
        <div className="grid grid-cols-3 gap-1 p-1 bg-slate-900/90 backdrop-blur-md rounded-2xl border border-white/10 shadow-lg shadow-black/20">
          {/* Giveaways Tab */}
          <Link
            href="/market/giveaways"
            onClick={() => haptic.selection()}
            className={clsx(
              "flex items-center justify-center gap-1.5 py-2 px-2 rounded-xl text-[11px] sm:text-xs font-bold whitespace-nowrap transition-all duration-200",
              isGiveawaysActive
                ? "bg-gradient-to-r from-amber-500/20 via-orange-500/20 to-amber-500/10 text-amber-300 border border-amber-500/30 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            )}
          >
            <Gift className={clsx("w-3.5 h-3.5 shrink-0", isGiveawaysActive ? "text-amber-400" : "text-slate-400")} />
            <span>{isRTL ? "السحوبات" : "Giveaways"}</span>
            {giveawayTickets > 0 && (
              <span className="px-1.5 py-0.2 rounded-full text-[9px] font-black bg-amber-500/30 text-amber-200 border border-amber-500/40 shrink-0">
                {giveawayTickets}
              </span>
            )}
          </Link>

          {/* Campaigns Tab */}
          <Link
            href="/market/campaigns"
            onClick={() => haptic.selection()}
            className={clsx(
              "flex items-center justify-center gap-1.5 py-2 px-2 rounded-xl text-[11px] sm:text-xs font-bold whitespace-nowrap transition-all duration-200",
              isCampaignsActive
                ? "bg-gradient-to-r from-emerald-500/20 via-teal-500/20 to-emerald-500/10 text-emerald-300 border border-emerald-500/30 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            )}
          >
            <Sparkles className={clsx("w-3.5 h-3.5 shrink-0", isCampaignsActive ? "text-emerald-400" : "text-slate-400")} />
            <span>{isRTL ? "الحملات" : "Campaigns"}</span>
            {campaignTickets > 0 && (
              <span className="px-1.5 py-0.2 rounded-full text-[9px] font-black bg-emerald-500/30 text-emerald-200 border border-emerald-500/40 shrink-0">
                {campaignTickets}
              </span>
            )}
          </Link>

          {/* Luck Arena Tab */}
          <Link
            href="/market/luck"
            onClick={() => haptic.selection()}
            className={clsx(
              "flex items-center justify-center gap-1.5 py-2 px-2 rounded-xl text-[11px] sm:text-xs font-bold whitespace-nowrap transition-all duration-200",
              isLuckActive
                ? "bg-gradient-to-r from-purple-500/20 via-indigo-500/20 to-purple-500/10 text-purple-300 border border-purple-500/30 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            )}
          >
            <Trophy className={clsx("w-3.5 h-3.5 shrink-0", isLuckActive ? "text-purple-400" : "text-slate-400")} />
            <span>{isRTL ? "ساحة الحظ" : "Luck Arena"}</span>
            {luckTickets > 0 && (
              <span className="px-1.5 py-0.2 rounded-full text-[9px] font-black bg-purple-500/30 text-purple-200 border border-purple-500/40 shrink-0">
                {luckTickets}
              </span>
            )}
          </Link>
        </div>
      </div>

      {/* Rewards & Games Guide Modal */}
      <RewardsGuideModal
        isOpen={isGuideOpen}
        onClose={() => setIsGuideOpen(false)}
        defaultTopic={isGiveawaysActive ? "giveaways" : "luck"}
      />
    </>
  );
}
