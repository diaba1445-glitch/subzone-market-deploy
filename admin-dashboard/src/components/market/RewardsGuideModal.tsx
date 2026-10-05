"use client";

import React, { useState } from "react";
import {
  X,
  Gift,
  Ticket,
  Trophy,
  Users,
  Sparkles,
  CheckCircle2,
  Clock,
  ShieldCheck,
  ChevronRight,
  ChevronLeft,
  Flame,
  Coins,
  ArrowRight,
} from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import clsx from "clsx";

interface RewardsGuideModalProps {
  isOpen: boolean;
  onClose: () => void;
  defaultTopic?: "boxes" | "giveaways" | "luck" | "referral";
}

export function RewardsGuideModal({
  isOpen,
  onClose,
  defaultTopic = "boxes",
}: RewardsGuideModalProps) {
  const { isRTL, haptic } = useTelegram();
  const [activeTopic, setActiveTopic] = useState<"boxes" | "giveaways" | "luck" | "referral">(defaultTopic);

  if (!isOpen) return null;

  const topics = [
    {
      id: "boxes" as const,
      label: isRTL ? "صناديق الحظ" : "Mystery Boxes",
      icon: Gift,
      color: "amber",
    },
    {
      id: "giveaways" as const,
      label: isRTL ? "السحوبات" : "Giveaways",
      icon: Ticket,
      color: "orange",
    },
    {
      id: "luck" as const,
      label: isRTL ? "حلبة الحظ" : "Luck Arena",
      icon: Trophy,
      color: "purple",
    },
    {
      id: "referral" as const,
      label: isRTL ? "نظام الإحالة" : "Referrals",
      icon: Users,
      color: "indigo",
    },
  ];

  return (
    <div className="fixed inset-0 z-50 flex items-end sm:items-center justify-center p-0 sm:p-4 bg-black/80 backdrop-blur-md animate-fadeIn" dir={isRTL ? "rtl" : "ltr"}>
      <div className="relative w-full max-w-lg max-h-[90vh] flex flex-col rounded-t-3xl sm:rounded-3xl bg-slate-900 border border-white/10 shadow-2xl overflow-hidden animate-scaleUp">
        {/* Modal Header */}
        <div className="p-4 border-b border-white/10 flex items-center justify-between bg-slate-950/60 shrink-0">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-primary/20 border border-primary/30 flex items-center justify-center text-primary">
              <Sparkles className="w-5 h-5" />
            </div>
            <div>
              <h3 className="font-extrabold text-sm text-white">
                {isRTL ? "دليل المكافآت والفعاليات" : "Rewards & Games Guide"}
              </h3>
              <p className="text-[11px] text-slate-400">
                {isRTL ? "تعرف على كيفية الربح واستخدام التذاكر والصناديق" : "How to earn & play with boxes, tickets & cash events"}
              </p>
            </div>
          </div>

          <button
            onClick={() => {
              haptic.impact("light");
              onClose();
            }}
            className="p-2 rounded-xl text-slate-400 hover:text-white bg-slate-800/60 hover:bg-slate-800 transition"
            aria-label="Close"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Topic Selector Tabs */}
        <div className="flex items-center gap-1.5 p-2 bg-slate-950/40 border-b border-white/5 overflow-x-auto no-scrollbar shrink-0">
          {topics.map((t) => {
            const Icon = t.icon;
            const isActive = activeTopic === t.id;
            return (
              <button
                key={t.id}
                onClick={() => {
                  haptic.selection();
                  setActiveTopic(t.id);
                }}
                className={clsx(
                  "flex-1 min-w-[95px] flex items-center justify-center gap-1.5 py-2 px-2.5 rounded-xl text-xs font-bold transition-all shrink-0",
                  isActive
                    ? "bg-gradient-to-r from-primary/25 to-primary/10 text-primary border border-primary/30 shadow-sm"
                    : "text-slate-400 hover:text-slate-200 bg-slate-900/60 border border-white/5"
                )}
              >
                <Icon className="w-3.5 h-3.5" />
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>

        {/* Modal Scrollable Content */}
        <div className="p-4 space-y-4 overflow-y-auto max-h-[calc(90vh-140px)]">
          {/* ========================================================= */}
          {/* 1. MYSTERY BOXES                                          */}
          {/* ========================================================= */}
          {activeTopic === "boxes" && (
            <div className="space-y-3.5 animate-fadeIn">
              <div className="p-4 rounded-2xl bg-gradient-to-br from-amber-500/15 via-slate-900 to-slate-950 border border-amber-500/30">
                <div className="flex items-center gap-2 mb-1.5">
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-black bg-amber-500/20 text-amber-300 border border-amber-500/30">
                    {isRTL ? "مكافآت الإحالة الفورية" : "REFERRAL REWARD"}
                  </span>
                </div>
                <h4 className="text-base font-extrabold text-white">
                  {isRTL ? "صناديق الحظ (Lucky Mystery Boxes)" : "Lucky Mystery Boxes"}
                </h4>
                <p className="text-xs text-slate-300 mt-1 leading-relaxed">
                  {isRTL
                    ? "صناديق حظ تفاعلية تفتحها بنفسك لتكشف عن اشتراكات رقمية مجانية وجوائز حصرية!"
                    : "Interactive mystery boxes you unbox to reveal free digital subscriptions and exclusive prizes!"}
                </p>
              </div>

              {/* Tiers Breakdown */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div className="p-3.5 rounded-2xl bg-slate-950/70 border border-slate-700/50 space-y-1.5">
                  <div className="flex items-center gap-2 text-slate-200 font-bold text-xs">
                    <span className="text-base">🥈</span>
                    <span>{isRTL ? "الصندوق الفضي (Silver Box)" : "Silver Mystery Box"}</span>
                  </div>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    {isRTL
                      ? "• تكسبه فور انضمام أي صديق عبر رابط دعوتك الخاص.\n• اختر 1 من 3 صناديق لكشف جائزتك فوراً."
                      : "• Earned immediately when a friend joins via your invite link.\n• Pick 1 of 3 boxes to reveal your prize instantly."}
                  </p>
                </div>

                <div className="p-3.5 rounded-2xl bg-slate-950/70 border border-amber-500/40 space-y-1.5">
                  <div className="flex items-center gap-2 text-amber-300 font-bold text-xs">
                    <span className="text-base">🥇</span>
                    <span>{isRTL ? "الصندوق الذهبي (Gold Box)" : "Gold Mystery Box"}</span>
                  </div>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    {isRTL
                      ? "• تكسبه عند إتمام صديقك أول طلب شراء في المتجر.\n• يحتوي على اشتراكات وجوائز أعلى قيمة."
                      : "• Earned when your invited friend completes their first purchase.\n• Contains higher-tier subscriptions and valuable prizes."}
                  </p>
                </div>
              </div>

              {/* Delivery info */}
              <div className="p-3 rounded-2xl bg-slate-950/40 border border-white/5 flex items-start gap-2.5 text-xs text-slate-300">
                <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                <div>
                  <span className="font-bold block text-white">
                    {isRTL ? "استلام الجوائز:" : "Prize Delivery:"}
                  </span>
                  <span className="text-[11px] text-slate-400">
                    {isRTL
                      ? "الجوائز الفائزة يتم إنشاؤها تلقائياً كطلب مجاني بقيمة 0 جنيه مع بيانات الحساب في قائمة طلباتي."
                      : "Winning prizes are automatically created as a 0-cost order with account credentials delivered in Orders."}
                  </span>
                </div>
              </div>
            </div>
          )}

          {/* ========================================================= */}
          {/* 2. GIVEAWAY SYSTEM                                        */}
          {/* ========================================================= */}
          {activeTopic === "giveaways" && (
            <div className="space-y-3.5 animate-fadeIn">
              <div className="p-4 rounded-2xl bg-gradient-to-br from-orange-500/15 via-slate-900 to-slate-950 border border-orange-500/30">
                <div className="flex items-center gap-2 mb-1.5">
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-black bg-orange-500/20 text-orange-300 border border-orange-500/30">
                    {isRTL ? "سحوبات الأرقام المحظوظة" : "LUCKY NUMBER RAFFLE"}
                  </span>
                </div>
                <h4 className="text-base font-extrabold text-white">
                  {isRTL ? "نظام السحوبات المجانية (Giveaways)" : "Free Giveaway System"}
                </h4>
                <p className="text-xs text-slate-300 mt-1 leading-relaxed">
                  {isRTL
                    ? "سحوبات على اشتراكات ChatGPT و Canva والمنتجات الرقمية باختيار أرقامك المحظوظة من 01 إلى 50."
                    : "Raffle campaigns on ChatGPT, Canva and premium digital subscriptions by picking numbers from 01 to 50."}
                </p>
              </div>

              {/* How it works steps */}
              <div className="space-y-2">
                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 flex items-start gap-2.5 text-xs">
                  <div className="w-6 h-6 rounded-lg bg-orange-500/20 text-orange-300 font-black flex items-center justify-center text-xs shrink-0">
                    1
                  </div>
                  <div>
                    <span className="font-bold text-white block">
                      {isRTL ? "كسب تذاكر السحب (Ticket Chances)" : "Earn Free Ticket Chances"}
                    </span>
                    <span className="text-[11px] text-slate-400">
                      {isRTL
                        ? "تحصل أنت وصديقك على تذكرة سحب مجانية عند الانضمام برابط الإحالة، أو عبر أكواد الهدايا الترويجية."
                        : "Both you and your friend earn 1 free giveaway ticket when joining via an invite link, or from promo codes."}
                    </span>
                  </div>
                </div>

                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 flex items-start gap-2.5 text-xs">
                  <div className="w-6 h-6 rounded-lg bg-orange-500/20 text-orange-300 font-black flex items-center justify-center text-xs shrink-0">
                    2
                  </div>
                  <div>
                    <span className="font-bold text-white block">
                      {isRTL ? "اختيار الرقم المحظوظ (#01 - #50)" : "Pick a Lucky Number (#01 - #50)"}
                    </span>
                    <span className="text-[11px] text-slate-400">
                      {isRTL
                        ? "ادخل صفحة السحب واضغط على أي رقم متاح. الأرقام المحجوزة تصبح مغلقة للجميع لضمان النزاهة."
                        : "Enter the giveaway and tap any available number. Claimed numbers lock for everyone to ensure absolute fairness."}
                    </span>
                  </div>
                </div>

                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 flex items-start gap-2.5 text-xs">
                  <div className="w-6 h-6 rounded-lg bg-orange-500/20 text-orange-300 font-black flex items-center justify-center text-xs shrink-0">
                    3
                  </div>
                  <div>
                    <span className="font-bold text-white block">
                      {isRTL ? "فترة التهدئة (Cooldown)" : "Fairness Cooldown Timer"}
                    </span>
                    <span className="text-[11px] text-slate-400">
                      {isRTL
                        ? "في حال لم يكن الرقم فائزاً، ينتظر العميل فترة تهدئة مؤقتة (ساعة واحدة) قبل المحاولة برقم آخر."
                        : "If the picked number is not a winning ticket, a 1-hour cooldown activates before attempting with another number."}
                    </span>
                  </div>
                </div>
              </div>

              <div className="p-3 rounded-2xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs flex items-center gap-2">
                <Clock className="w-4 h-4 shrink-0 text-amber-400" />
                <span>
                  {isRTL
                    ? "تذاكرك لا تنتهي، وتظل محفوظة في حسابك لاستخدامها في أي سحب جديد فور إطلاقه!"
                    : "Your tickets never expire and stay saved in your account for any upcoming giveaway!"}
                </span>
              </div>
            </div>
          )}

          {/* ========================================================= */}
          {/* 3. LUCK ARENA                                             */}
          {/* ========================================================= */}
          {activeTopic === "luck" && (
            <div className="space-y-3.5 animate-fadeIn">
              <div className="p-4 rounded-2xl bg-gradient-to-br from-purple-500/15 via-slate-900 to-slate-950 border border-purple-500/30">
                <div className="flex items-center gap-2 mb-1.5">
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-black bg-purple-500/20 text-purple-300 border border-purple-500/30">
                    {isRTL ? "جوائز كاش فورية" : "INSTANT CASH PRIZES"}
                  </span>
                </div>
                <h4 className="text-base font-extrabold text-white">
                  {isRTL ? "حلبة الحظ (Luck Arena)" : "Luck Arena Engine"}
                </h4>
                <p className="text-xs text-slate-300 mt-1 leading-relaxed">
                  {isRTL
                    ? "نظام ألعاب الحظ المباشرة بضغطة زر للفوز بجوائز نقدية كاش تُودع فوراً في محفظتك الإلكترونية!"
                    : "Instant-play probability lottery where cash prizes are deposited directly into your digital wallet in seconds!"}
                </p>
              </div>

              {/* Highlights */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div className="p-3.5 rounded-2xl bg-slate-950/70 border border-purple-500/20 space-y-1.5">
                  <div className="flex items-center gap-2 text-purple-300 font-bold text-xs">
                    <Coins className="w-4 h-4 text-emerald-400" />
                    <span>{isRTL ? "كاش فوري بالمحفظة" : "Instant Wallet Cash"}</span>
                  </div>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    {isRTL
                      ? "الجائزة ليست قسيمة أو خصم، بل رصيد مالي حقيقي (EGP) يضاف فوراً لمحفظتك للشراء أو السحب عبر المحافظ الإلكترونية."
                      : "Prizes are real cash balances added directly to your wallet to buy products or withdraw via Mobile Wallets (Vodafone, Orange, Etisalat, WE)."}
                  </p>
                </div>

                <div className="p-3.5 rounded-2xl bg-slate-950/70 border border-purple-500/20 space-y-1.5">
                  <div className="flex items-center gap-2 text-purple-300 font-bold text-xs">
                    <ShieldCheck className="w-4 h-4 text-purple-400" />
                    <span>{isRTL ? "سحب مشفر وعادل" : "Cryptographic Fair Play"}</span>
                  </div>
                  <p className="text-[11px] text-slate-400 leading-relaxed">
                    {isRTL
                      ? "السحب يتم عشوائياً بواسطة خوارزمية مشفرة آمنة (CSPRNG) تضمن العدالة لجميع المشاركين."
                      : "Outcomes are rolled using secure cryptographic randomness (CSPRNG) with transparent mathematical odds."}
                  </p>
                </div>
              </div>

              {/* How to get tickets */}
              <div className="p-3 rounded-2xl bg-slate-950/40 border border-white/5 flex items-start gap-2.5 text-xs text-slate-300">
                <Ticket className="w-4 h-4 text-purple-400 shrink-0 mt-0.5" />
                <div>
                  <span className="font-bold block text-white">
                    {isRTL ? "كيف أحصل على تذاكر حلبة الحظ؟" : "How to get Luck Event Tickets?"}
                  </span>
                  <span className="text-[11px] text-slate-400">
                    {isRTL
                      ? "تمنح تذاكر الفعاليات كمكافآت مع عمليات إيداع المحفظة، عروض المتجر الخاصة، والمناسبات الاحتفالية."
                      : "Awarded as loyalty perks with wallet deposits, promotional store drops, and seasonal festival events."}
                  </span>
                </div>
              </div>
            </div>
          )}

          {/* ========================================================= */}
          {/* 4. REFERRAL SYSTEM                                        */}
          {/* ========================================================= */}
          {activeTopic === "referral" && (
            <div className="space-y-3.5 animate-fadeIn">
              <div className="p-4 rounded-2xl bg-gradient-to-br from-indigo-500/15 via-slate-900 to-slate-950 border border-indigo-500/30">
                <div className="flex items-center gap-2 mb-1.5">
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-black bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">
                    {isRTL ? "برنامج المكافآت والشراكة" : "PARTNER PROGRAM"}
                  </span>
                </div>
                <h4 className="text-base font-extrabold text-white">
                  {isRTL ? "برنامج إحالة ودعوة الأصدقاء" : "Referral & Invite Program"}
                </h4>
                <p className="text-xs text-slate-300 mt-1 leading-relaxed">
                  {isRTL
                    ? "شارك رابط دعوتك الفريد مع أصدقائك واكسب جوائز مستمرة مع كل صديق ينضم ويشتري من ساب زون!"
                    : "Share your personal invite link with friends and earn rewards every time a friend joins and shops!"}
                </p>
              </div>

              {/* Rules & Milestones */}
              <div className="space-y-2 text-xs">
                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 space-y-1">
                  <div className="flex items-center gap-2 text-indigo-300 font-bold">
                    <span>1. عند انضمام صديقك (Friend Joins):</span>
                  </div>
                  <p className="text-[11px] text-slate-400">
                    {isRTL
                      ? "يحصل كلاكما فوراً على 1 تذكرة سحب مجانية (Global Giveaway Ticket) للمشاركة في سحوبات المتجر."
                      : "Both you and your friend immediately earn 1 Global Giveaway Ticket for store raffles."}
                  </p>
                </div>

                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 space-y-1">
                  <div className="flex items-center gap-2 text-amber-300 font-bold">
                    <span>2. عند أول عملية شراء لصديقك (First Purchase):</span>
                  </div>
                  <p className="text-[11px] text-slate-400">
                    {isRTL
                      ? "تفتح الصندوق الذهبي (Gold Mystery Box) الذي يحتوي على جوائز واشتراكات أعلى قيمة!"
                      : "You unlock exclusive Gold Mystery Boxes packed with high-value digital subscriptions!"}
                  </p>
                </div>

                <div className="p-3 rounded-2xl bg-slate-950/60 border border-white/5 space-y-1">
                  <div className="flex items-center gap-2 text-emerald-300 font-bold">
                    <ShieldCheck className="w-4 h-4 text-emerald-400" />
                    <span>{isRTL ? "حماية النزاهة ومنع التكرار:" : "Anti-Abuse Protection:"}</span>
                  </div>
                  <p className="text-[11px] text-slate-400">
                    {isRTL
                      ? "تحتسب الإحالة مرة واحدة لكل مستخدم تيليجرام حقيقي. حذف البوت وإعادة تشغيله لن يمنح تذاكر مكررة."
                      : "Referrals count once per unique Telegram user. Deleting and restarting the bot does not duplicate rewards."}
                  </p>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <div className="p-3 border-t border-white/10 bg-slate-950/80 shrink-0 text-center">
          <button
            onClick={() => {
              haptic.impact("light");
              onClose();
            }}
            className="w-full py-2.5 px-4 rounded-xl bg-slate-800 hover:bg-slate-700 font-bold text-white text-xs transition"
          >
            {isRTL ? "فهمت ذلك، إغلاق" : "Got it, close"}
          </button>
        </div>
      </div>
    </div>
  );
}
