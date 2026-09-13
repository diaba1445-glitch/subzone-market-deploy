"use client";

import React, { useState } from "react";
import { Gift, CheckCircle2, AlertCircle, X, Sparkles, Loader2 } from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { redeemStandalonePromoCode } from "@/lib/api/market";
import { PromoRedeemResult } from "@/types/market";

interface PromoRedeemModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess?: (result: PromoRedeemResult) => void;
}

export function PromoRedeemModal({ isOpen, onClose, onSuccess }: PromoRedeemModalProps) {
  const { t, isRTL, haptic } = useTelegram();
  const [code, setCode] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<PromoRedeemResult | null>(null);

  if (!isOpen) return null;

  const handleClose = () => {
    setCode("");
    setError(null);
    setResult(null);
    onClose();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanCode = code.trim().toUpperCase();
    if (!cleanCode) return;

    setLoading(true);
    setError(null);
    haptic.impact("medium");

    try {
      const res = await redeemStandalonePromoCode(cleanCode);
      if (res.ok) {
        haptic.notification("success");
        setResult(res);
        if (onSuccess) {
          onSuccess(res);
        }
      } else {
        haptic.notification("error");
        setError(res.message || (isRTL ? "فشل استرداد الكود" : "Failed to redeem code"));
      }
    } catch (err: any) {
      haptic.notification("error");
      setError(err?.message || (isRTL ? "حدث خطأ أثناء استرداد الكود" : "An error occurred while redeeming code"));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/70 backdrop-blur-sm animate-fadeIn"
      dir={isRTL ? "rtl" : "ltr"}
    >
      <div className="relative w-full max-w-sm rounded-3xl bg-slate-900 border border-white/10 p-6 shadow-2xl text-white overflow-hidden">
        {/* Ambient Top Glow */}
        <div className="absolute -top-12 left-1/2 -translate-x-1/2 w-48 h-24 bg-primary/25 blur-3xl pointer-events-none rounded-full" />

        {/* Close Button */}
        <button
          onClick={handleClose}
          className="absolute top-4 right-4 p-2 rounded-full text-slate-400 hover:text-white bg-slate-800/60 hover:bg-slate-800 transition"
          aria-label="Close"
        >
          <X className="w-4 h-4" />
        </button>

        {!result ? (
          <div>
            <div className="flex items-center gap-3 mb-4">
              <div className="w-12 h-12 rounded-2xl bg-gradient-to-tr from-amber-500/20 to-orange-500/20 border border-amber-500/30 flex items-center justify-center text-amber-400">
                <Gift className="w-6 h-6" />
              </div>
              <div>
                <h3 className="font-bold text-lg text-white">
                  {t("redeem_promo_title")}
                </h3>
                <p className="text-xs text-slate-400">
                  {isRTL ? "أدخل كود الهدية أو القسيمة" : "Enter voucher or gift code"}
                </p>
              </div>
            </div>

            <p className="text-xs text-slate-300 mb-5 leading-relaxed bg-slate-800/40 p-3 rounded-xl border border-white/5">
              {t("redeem_promo_desc")}
            </p>

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <input
                  type="text"
                  value={code}
                  onChange={(e) => setCode(e.target.value.toUpperCase())}
                  placeholder="e.g. TRIAL02 / GIFT50"
                  className="w-full text-center tracking-widest uppercase font-mono font-bold text-base py-3 px-4 rounded-xl bg-slate-950/80 border border-white/10 text-white placeholder:text-slate-600 focus:outline-none focus:border-amber-400/80 focus:ring-2 focus:ring-amber-400/20 transition"
                  autoFocus
                  disabled={loading}
                />
              </div>

              {error && (
                <div className="flex items-center gap-2 p-3 rounded-xl bg-rose-500/10 border border-rose-500/20 text-rose-300 text-xs animate-shake">
                  <AlertCircle className="w-4 h-4 shrink-0 text-rose-400" />
                  <span>{error}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={loading || !code.trim()}
                className="w-full py-3 px-4 rounded-xl bg-gradient-to-r from-amber-500 to-orange-600 hover:from-amber-400 hover:to-orange-500 text-slate-950 font-bold text-sm shadow-lg shadow-amber-500/20 active:scale-[0.98] transition disabled:opacity-50 disabled:pointer-events-none flex items-center justify-center gap-2"
              >
                {loading ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    <span>{isRTL ? "جاري التحقق..." : "Validating..."}</span>
                  </>
                ) : (
                  <>
                    <Sparkles className="w-4 h-4" />
                    <span>{t("redeem_btn")}</span>
                  </>
                )}
              </button>
            </form>
          </div>
        ) : (
          <div className="text-center py-2 space-y-4">
            <div className="w-16 h-16 mx-auto rounded-full bg-emerald-500/20 border border-emerald-500/30 flex items-center justify-center text-emerald-400 animate-bounce">
              <CheckCircle2 className="w-8 h-8" />
            </div>

            <div>
              <h3 className="font-bold text-lg text-emerald-300">
                {t("redeem_success")}
              </h3>
              <p className="text-xs text-slate-300 mt-2 bg-slate-800/60 p-3 rounded-xl border border-white/5 whitespace-pre-line">
                {result.message}
              </p>
            </div>

            <button
              onClick={handleClose}
              className="w-full py-2.5 px-4 rounded-xl bg-slate-800 hover:bg-slate-700 text-white font-semibold text-xs transition"
            >
              {isRTL ? "إغلاق ومتابعة" : "Close & Continue"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
