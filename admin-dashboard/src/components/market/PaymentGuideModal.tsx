"use client";

import React from "react";
import { X, Wallet, HelpCircle, CheckCircle, ExternalLink, ShieldCheck, ArrowRight, ArrowLeft } from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";

interface PaymentGuideModalProps {
  isOpen: boolean;
  onClose: () => void;
  supportUrl?: string;
}

export function PaymentGuideModal({
  isOpen,
  onClose,
  supportUrl = "https://t.me/SubZone_Support",
}: PaymentGuideModalProps) {
  const { t, isRTL, openTelegramLink } = useTelegram();

  if (!isOpen) return null;

  const handleSupportClick = () => {
    openTelegramLink(supportUrl);
  };

  const steps = isRTL
    ? [
        {
          num: "1",
          title: "اختر اشتراكك والكمية",
          desc: "تصفح باقات الذكاء الاصطناعي والتصميم واختر المدة المناسبة لك.",
        },
        {
          num: "2",
          title: "أدخل رقم محفظتك الإلكترونية",
          desc: "اكتب رقم محفظتك (فودافون كاش، أورنج، اتصالات، أو وي كاش) المكون من 11 رقماً.",
        },
        {
          num: "3",
          title: "تحويل المبلغ المحدد",
          desc: "ستظهر لك شاشة الدفع بالرقم المطلوب التحويل إليه والمبلغ الدقيق. قم بالتحويل من محفظتك.",
        },
        {
          num: "4",
          title: "التسليم الفوري التلقائي",
          desc: "يقوم النظام بالتحقق الآلي وتسليم كود التفعيل أو رابط الدعوة فوراً في التطبيق وتليجرام!",
        },
      ]
    : [
        {
          num: "1",
          title: "Choose Subscription & Tier",
          desc: "Select your desired AI or productivity service and subscription duration.",
        },
        {
          num: "2",
          title: "Enter Wallet Phone Number",
          desc: "Provide your 11-digit wallet number (Vodafone, Orange, Etisalat, or WE Cash).",
        },
        {
          num: "3",
          title: "Transfer the Exact Amount",
          desc: "Transfer the specified order amount to the provided merchant number via your wallet app.",
        },
        {
          num: "4",
          title: "Instant Automatic Delivery",
          desc: "Our automated engine verifies the transfer and instantly delivers credentials or invitation link!",
        },
      ];

  const ArrowIcon = isRTL ? ArrowLeft : ArrowRight;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm animate-fadeIn"
      dir={isRTL ? "rtl" : "ltr"}
    >
      <div className="relative w-full max-w-md max-h-[90vh] overflow-y-auto rounded-3xl bg-slate-900 border border-white/10 p-6 shadow-2xl text-white">
        {/* Ambient Top Glow */}
        <div className="absolute -top-12 left-1/2 -translate-x-1/2 w-48 h-24 bg-primary/20 blur-3xl pointer-events-none rounded-full" />

        {/* Close Button */}
        <button
          onClick={onClose}
          className="absolute top-4 right-4 p-2 rounded-full text-slate-400 hover:text-white bg-slate-800/60 hover:bg-slate-800 transition"
          aria-label="Close"
        >
          <X className="w-4 h-4" />
        </button>

        {/* Header */}
        <div className="flex items-center gap-3 mb-6">
          <div className="w-12 h-12 rounded-2xl bg-primary/20 border border-primary/30 flex items-center justify-center text-primary">
            <Wallet className="w-6 h-6" />
          </div>
          <div>
            <h3 className="font-bold text-lg text-white">
              {t("payment_guide_title")}
            </h3>
            <p className="text-xs text-slate-400">
              {isRTL ? "دليل الدفع السريع والآمن" : "Fast & Secure Payment Guide"}
            </p>
          </div>
        </div>

        {/* Supported Wallets Badges */}
        <div className="mb-6">
          <p className="text-xs font-semibold text-slate-400 mb-2">
            {isRTL ? "المحافظ المدعومة:" : "Supported Wallets:"}
          </p>
          <div className="grid grid-cols-2 gap-2 text-xs">
            <div className="flex items-center gap-2 p-2.5 rounded-xl bg-red-500/10 border border-red-500/20 text-red-200">
              <span className="w-2 h-2 rounded-full bg-red-500" />
              <span className="font-medium">Vodafone Cash</span>
            </div>
            <div className="flex items-center gap-2 p-2.5 rounded-xl bg-orange-500/10 border border-orange-500/20 text-orange-200">
              <span className="w-2 h-2 rounded-full bg-orange-500" />
              <span className="font-medium">Orange Cash</span>
            </div>
            <div className="flex items-center gap-2 p-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/20 text-emerald-200">
              <span className="w-2 h-2 rounded-full bg-emerald-500" />
              <span className="font-medium">Etisalat Cash</span>
            </div>
            <div className="flex items-center gap-2 p-2.5 rounded-xl bg-purple-500/10 border border-purple-500/20 text-purple-200">
              <span className="w-2 h-2 rounded-full bg-purple-500" />
              <span className="font-medium">WE Pay / InstaPay</span>
            </div>
          </div>
        </div>

        {/* Steps */}
        <div className="space-y-3 mb-6">
          <p className="text-xs font-semibold text-slate-400">
            {isRTL ? "خطوات الشراء والتفعيل:" : "Order & Delivery Steps:"}
          </p>
          {steps.map((step) => (
            <div
              key={step.num}
              className="flex items-start gap-3 p-3 rounded-2xl bg-slate-800/40 border border-white/5"
            >
              <div className="w-6 h-6 rounded-full bg-primary/20 text-primary text-xs font-bold flex items-center justify-center shrink-0 mt-0.5">
                {step.num}
              </div>
              <div className="text-xs">
                <div className="font-semibold text-white mb-0.5">
                  {step.title}
                </div>
                <div className="text-slate-400 leading-relaxed">
                  {step.desc}
                </div>
              </div>
            </div>
          ))}
        </div>

        {/* Safe Guarantee Callout */}
        <div className="flex items-center gap-2.5 p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/20 text-emerald-300 text-xs mb-6">
          <ShieldCheck className="w-4 h-4 shrink-0 text-emerald-400" />
          <span>
            {isRTL
              ? "ضمان استرداد كامل وتسليم فوري خلال دقائق مع متابعة مباشرة."
              : "100% money-back guarantee with instant delivery & active order tracking."}
          </span>
        </div>

        {/* Direct Support Button */}
        <button
          onClick={handleSupportClick}
          className="w-full py-3 px-4 rounded-xl bg-primary hover:bg-primary/90 text-primary-foreground font-bold text-sm shadow-lg shadow-primary/25 active:scale-[0.98] transition flex items-center justify-center gap-2"
        >
          <HelpCircle className="w-4 h-4" />
          <span>{t("need_help")} (@SubZone_Support)</span>
          <ExternalLink className="w-4 h-4 opacity-75" />
        </button>
      </div>
    </div>
  );
}
