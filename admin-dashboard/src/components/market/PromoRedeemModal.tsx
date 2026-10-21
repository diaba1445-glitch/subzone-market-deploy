"use client";

import React, { useState } from "react";
import { Gift, CheckCircle2, AlertCircle, X, Sparkles, Loader2 } from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { redeemStandalonePromoCode } from "@/lib/api/market";
import { PromoRedeemResult } from "@/types/market";
import { useModalAccessibility } from "@/lib/useModalAccessibility";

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

  const handleClose = () => {
    setCode("");
    setError(null);
    setResult(null);
    onClose();
  };

  const modalRef = useModalAccessibility<HTMLDivElement>({
    isOpen,
    onRequestClose: handleClose,
    closeOnEscape: !loading,
  });

  if (!isOpen) return null;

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
    } catch (err: unknown) {
      haptic.notification("error");
      const msg =
        err && typeof err === "object" && "message" in err && typeof (err as { message: unknown }).message === "string"
          ? (err as { message: string }).message
          : isRTL
            ? "حدث خطأ أثناء استرداد الكود"
            : "An error occurred while redeeming code";
      setError(msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
      dir={isRTL ? "rtl" : "ltr"}
    >
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="promo-redeem-title"
        tabIndex={-1}
        className="relative w-full max-w-sm overflow-hidden rounded-2xl border border-white/10 bg-surface-raised p-6 text-white outline-none"
      >
        {/* Close Button */}
        <button
          type="button"
          onClick={handleClose}
          className="absolute end-4 top-4 flex h-11 w-11 items-center justify-center rounded-xl border border-white/5 bg-slate-800/60 text-slate-400 transition-colors hover:bg-slate-800 hover:text-white"
          aria-label={isRTL ? "إغلاق" : "Close"}
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>

        {!result ? (
          <div>
            <div className="flex items-center gap-3 mb-4">
              <div className="flex h-12 w-12 items-center justify-center rounded-xl border border-amber-500/30 bg-amber-500/10 text-amber-300">
                <Gift className="h-6 w-6" aria-hidden="true" />
              </div>
              <div>
                <h3 id="promo-redeem-title" className="text-lg font-bold text-white">
                  {t("redeem_promo_title")}
                </h3>
                <p className="text-xs text-slate-400">
                  {isRTL ? "أدخل كود الهدية أو القسيمة" : "Enter voucher or gift code"}
                </p>
              </div>
            </div>

            <p id="promo-redeem-description" className="mb-5 rounded-xl border border-white/5 bg-slate-800/40 p-3 text-xs leading-relaxed text-slate-300">
              {t("redeem_promo_desc")}
            </p>

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label htmlFor="promo-code" className="sr-only">
                  {isRTL ? "كود الهدية أو القسيمة" : "Voucher or gift code"}
                </label>
                <input
                  id="promo-code"
                  type="text"
                  value={code}
                  onChange={(e) => setCode(e.target.value.toUpperCase())}
                  placeholder={isRTL ? "مثال: TRIAL02" : "e.g. TRIAL02"}
                  aria-describedby="promo-redeem-description"
                  autoComplete="off"
                  autoCapitalize="characters"
                  className="w-full rounded-xl border border-white/10 bg-slate-950/80 px-4 py-3 text-center font-mono text-base font-bold uppercase tracking-widest text-white transition placeholder:text-slate-600 focus:border-amber-400/80 focus:outline-none focus:ring-2 focus:ring-amber-400/20"
                  disabled={loading}
                />
              </div>

              {error && (
                <div role="alert" className="flex items-center gap-2 rounded-xl border border-rose-500/20 bg-rose-500/10 p-3 text-xs text-rose-300">
                  <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
                  <span>{error}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={loading || !code.trim()}
                className="flex min-h-12 w-full items-center justify-center gap-2 rounded-xl bg-amber-400 px-4 text-sm font-bold text-slate-950 transition-colors hover:bg-amber-300 disabled:pointer-events-none disabled:opacity-50"
              >
                {loading ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    <span>{isRTL ? "جاري التحقق..." : "Validating..."}</span>
                  </>
                ) : (
                  <>
                    <Sparkles className="h-4 w-4" aria-hidden="true" />
                    <span>{t("redeem_btn")}</span>
                  </>
                )}
              </button>
            </form>
          </div>
        ) : (
          <div className="space-y-4 py-2 text-center">
            <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
              <CheckCircle2 className="h-8 w-8" aria-hidden="true" />
            </div>

            <div>
              <h3 className="text-lg font-bold text-emerald-300">
                {t("redeem_success")}
              </h3>
              <p className="mt-2 whitespace-pre-line rounded-xl border border-white/5 bg-slate-800/60 p-3 text-xs text-slate-300">
                {result.message}
              </p>
            </div>

            <button
              type="button"
              onClick={handleClose}
              className="min-h-11 w-full rounded-xl bg-slate-800 px-4 text-xs font-semibold text-white transition-colors hover:bg-slate-700"
            >
              {isRTL ? "إغلاق ومتابعة" : "Close and continue"}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
