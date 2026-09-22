import React, { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Gift, Trophy, HelpCircle, LayoutGrid } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTelegram } from "@/context/TelegramContext";
import { getCustomerTicketBalance, getLuckyBoxes } from "@/lib/api/market";
import { RewardsGuideModal } from "@/components/market/RewardsGuideModal";
import clsx from "clsx";

export function EventsSubNav() {
  const pathname = usePathname();
  const { isRTL, haptic, isReady } = useTelegram();
  const [isGuideOpen, setIsGuideOpen] = useState(false);

  const isGiveawaysActive = pathname.startsWith("/market/giveaways");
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

  const luckTickets = ticketBalance?.available_tickets ?? 0;
  const giveawayTickets = boxesInfo?.available_giveaway_tickets ?? 0;

  return (
    <>
      <div className="w-full max-w-lg mx-auto mb-4 px-1" dir={isRTL ? "rtl" : "ltr"}>
        <div className="flex items-center gap-1 p-1 bg-slate-900/90 backdrop-blur-md rounded-2xl border border-white/10 shadow-lg shadow-black/20">
          {/* All Events Hub Link */}
          <Link
            href="/market/events"
            onClick={() => haptic.selection()}
            className="flex items-center gap-1.5 py-2 px-2.5 rounded-xl text-xs font-bold text-slate-300 hover:text-white hover:bg-white/10 transition-colors shrink-0 border border-slate-700/60 bg-slate-800/40"
            title={isRTL ? "الفعاليات" : "All Events"}
            aria-label={isRTL ? "الفعاليات" : "All Events"}
          >
            <LayoutGrid className="w-3.5 h-3.5 text-sky-400" />
            <span className="text-[11px] font-bold">{isRTL ? "الفعاليات" : "All Events"}</span>
          </Link>
          {/* Giveaways Tab */}
          <Link
            href="/market/giveaways"
            onClick={() => haptic.selection()}
            className={clsx(
              "flex-1 flex items-center justify-center gap-2 py-2.5 px-3 rounded-xl text-xs font-bold transition-all duration-200",
              isGiveawaysActive
                ? "bg-gradient-to-r from-amber-500/20 via-orange-500/20 to-amber-500/10 text-amber-300 border border-amber-500/30 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            )}
          >
            <Gift className={clsx("w-4 h-4", isGiveawaysActive ? "text-amber-400" : "text-slate-400")} />
            <span>{isRTL ? "السحوبات المجانية" : "Giveaways"}</span>
            {giveawayTickets > 0 && (
              <span className="px-1.5 py-0.5 rounded-full text-[10px] font-black bg-amber-500/30 text-amber-200 border border-amber-500/40">
                {giveawayTickets}
              </span>
            )}
          </Link>

          {/* Luck Arena Tab */}
          <Link
            href="/market/luck"
            onClick={() => haptic.selection()}
            className={clsx(
              "flex-1 flex items-center justify-center gap-2 py-2.5 px-3 rounded-xl text-xs font-bold transition-all duration-200",
              isLuckActive
                ? "bg-gradient-to-r from-purple-500/20 via-indigo-500/20 to-purple-500/10 text-purple-300 border border-purple-500/30 shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            )}
          >
            <Trophy className={clsx("w-4 h-4", isLuckActive ? "text-purple-400" : "text-slate-400")} />
            <span>{isRTL ? "حلبة الحظ" : "Luck Arena"}</span>
            {luckTickets > 0 && (
              <span className="px-1.5 py-0.5 rounded-full text-[10px] font-black bg-purple-500/30 text-purple-200 border border-purple-500/40">
                {luckTickets}
              </span>
            )}
          </Link>

          {/* Guide / How it Works Button */}
          <button
            type="button"
            onClick={() => {
              haptic.impact("light");
              setIsGuideOpen(true);
            }}
            className="p-2.5 rounded-xl text-slate-400 hover:text-amber-300 hover:bg-white/5 transition flex items-center justify-center shrink-0"
            title={isRTL ? "كيف تعمل الفعاليات والمكافآت؟" : "How it works"}
            aria-label={isRTL ? "كيف تعمل الفعاليات" : "How it works"}
          >
            <HelpCircle className="w-4 h-4" />
          </button>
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
