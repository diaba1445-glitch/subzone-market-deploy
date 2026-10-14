"use client";

import React, { useState, useEffect } from "react";
import { MarketProduct, MarketProductDetail } from "@/types/market";
import { getMarketProductDetails, validatePromocode } from "@/lib/api/market";
import { useTelegram } from "@/context/TelegramContext";
import { ProductDescription } from "./ProductDescription";
import { getProductCoverUrl } from "@/lib/marketImages";
import {
  X,
  Zap,
  Users,
  Clock,
  ShieldCheck,
  CheckCircle2,
  AlertCircle,
  Plus,
  Minus,
  Tag,
  ArrowRight,
  ArrowLeft,
  Loader2,
} from "lucide-react";
import clsx from "clsx";

function formatDisplayPrice(val: string | number | null | undefined): string {
  if (val === null || val === undefined) return "0";
  const num = parseFloat(String(val));
  if (isNaN(num)) return "0";
  return num % 1 === 0 ? num.toFixed(0) : num.toFixed(2);
}

interface ProductDrawerProps {
  product: MarketProduct | null;
  isOpen: boolean;
  onClose: () => void;
  onProceedToCheckout: (plan: {
    product: MarketProduct;
    quantity: number;
    promocode?: string;
    discountAmount: number;
    finalAmount: number;
    collectedInputs: Record<string, string>;
  }) => void;
}

export function ProductDrawer({
  product,
  isOpen,
  onClose,
  onProceedToCheckout,
}: ProductDrawerProps) {
  const { t, isRTL, haptic, formatPrice } = useTelegram();
  const [details, setDetails] = useState<MarketProductDetail | null>(null);
  const [loadingDetails, setLoadingDetails] = useState(false);
  const [quantity, setQuantity] = useState(1);
  const [promoCode, setPromoCode] = useState("");
  const [validatingPromo, setValidatingPromo] = useState(false);
  const [appliedPromo, setAppliedPromo] = useState<{
    code: string;
    discount: number;
    message: string;
  } | null>(null);
  const [promoError, setPromoError] = useState<string | null>(null);
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [inputErrors, setInputErrors] = useState<Record<string, string>>({});

  // Animation lifecycle
  const [isRendered, setIsRendered] = useState(isOpen);
  const [isClosing, setIsClosing] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);

  useEffect(() => {
    if (isOpen) {
      setIsRendered(true);
      setIsClosing(false);
      setImageFailed(false);
    } else if (isRendered) {
      setIsClosing(true);
      const timer = setTimeout(() => {
        setIsRendered(false);
        setIsClosing(false);
      }, 240);
      return () => clearTimeout(timer);
    }
  }, [isOpen, isRendered]);

  const handleClose = () => {
    haptic.impact("light");
    setIsClosing(true);
    setTimeout(() => {
      onClose();
    }, 220);
  };

  useEffect(() => {
    if (product && isOpen) {
      setQuantity(1);
      setPromoCode("");
      setAppliedPromo(null);
      setPromoError(null);
      setInputs({});
      setInputErrors({});
      setImageFailed(false);
      setLoadingDetails(true);

      getMarketProductDetails(product.id)
        .then((data) => setDetails(data))
        .catch(() => setDetails(null))
        .finally(() => setLoadingDetails(false));
    }
  }, [product, isOpen]);

  if (!isRendered || !product) return null;

  const unitPrice = parseFloat(product.price);
  const subtotal = unitPrice * quantity;
  const discount = appliedPromo ? appliedPromo.discount : 0;
  const total = Math.max(0, subtotal - discount);

  const handleApplyPromo = async () => {
    if (!promoCode.trim()) return;
    haptic.impact("light");
    setValidatingPromo(true);
    setPromoError(null);

    try {
      const res = await validatePromocode(promoCode.trim(), product.id, quantity);
      if (res.valid) {
        haptic.notification("success");
        setAppliedPromo({
          code: promoCode.trim().toUpperCase(),
          discount: parseFloat(res.discount_amount),
          message: res.message,
        });
        setPromoError(null);
      } else {
        haptic.notification("error");
        setAppliedPromo(null);
        setPromoError(res.message || "Invalid promo code");
      }
    } catch (err: any) {
      haptic.notification("error");
      setAppliedPromo(null);
      setPromoError(err.message || "Could not validate code");
    } finally {
      setValidatingPromo(false);
    }
  };

  const handleProceed = () => {
    // Validate required inputs
    const errors: Record<string, string> = {};
    if (details?.required_inputs) {
      for (const req of details.required_inputs) {
        const val = inputs[req.field]?.trim();
        if (req.required && !val) {
          errors[req.field] = `${req.label} is required`;
        } else if (req.type === "email" && val && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(val)) {
          errors[req.field] = "Please enter a valid email address";
        }
      }
    }

    if (Object.keys(errors).length > 0) {
      haptic.notification("error");
      setInputErrors(errors);
      return;
    }

    haptic.impact("medium");
    onProceedToCheckout({
      product,
      quantity,
      promocode: appliedPromo?.code,
      discountAmount: discount,
      finalAmount: total,
      collectedInputs: inputs,
    });
  };

  const isInvite = product.is_team_invite || details?.is_team_invite;
  const NextArrow = isRTL ? ArrowLeft : ArrowRight;

  return (
    <div
      onClick={handleClose}
      className={clsx(
        "fixed inset-0 z-50 flex items-end sm:items-center justify-center p-0 sm:p-4 bg-black/75 backdrop-blur-md transition-opacity select-none",
        isClosing ? "animate-backdrop-out" : "animate-backdrop-in"
      )}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className={clsx(
          "w-full max-w-lg bg-[#0d121f] border-t sm:border border-slate-800/90 rounded-t-3xl sm:rounded-2xl max-h-[92vh] flex flex-col shadow-2xl overflow-hidden",
          isClosing ? "animate-drawer-out" : "animate-drawer-in"
        )}
      >
        {/* Mobile Drag Indicator Pill */}
        <div className="pt-2 sm:hidden flex justify-center bg-[#101727]/80">
          <div className="w-12 h-1.5 rounded-full bg-slate-700/60" />
        </div>

        {/* Header */}
        <div className="flex items-center justify-between p-4 border-b border-slate-800/80 bg-[#101727]/80 animate-content-reveal">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-indigo-500/10 border border-indigo-500/30 flex items-center justify-center text-indigo-400 font-bold text-sm">
              {product.display_name.slice(0, 2).toUpperCase()}
            </div>
            <div>
              <h2 className="font-bold text-base text-white tracking-tight line-clamp-1">
                {product.display_name}
              </h2>
              <p className="text-xs text-slate-400">
                {product.category_name || t("market_title")}
              </p>
            </div>
          </div>
          <button
            onClick={handleClose}
            className="p-2 rounded-full hover:bg-slate-800 text-slate-400 hover:text-white transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="p-4 overflow-y-auto space-y-4 text-sm">
          {/* Top Banner Cover Image */}
          <div className="relative w-full h-36 rounded-2xl overflow-hidden bg-slate-900 border border-slate-800/80 shadow-inner animate-content-reveal [animation-delay:60ms]">
            {!imageFailed ? (
              <img
                src={getProductCoverUrl(product)}
                alt={product.display_name}
                className="w-full h-full object-cover"
                onError={() => setImageFailed(true)}
              />
            ) : (
              <div className="w-full h-full flex flex-col items-center justify-center bg-gradient-to-br from-indigo-950/70 via-slate-900 to-slate-950 p-4 text-center">
                <div className="w-10 h-10 rounded-xl bg-indigo-500/20 border border-indigo-500/30 flex items-center justify-center text-indigo-400 font-bold text-base mb-1 shadow-inner">
                  {product.display_name.slice(0, 2).toUpperCase()}
                </div>
                <span className="text-xs font-semibold text-slate-300">
                  {product.display_name}
                </span>
              </div>
            )}
            <div className="absolute inset-0 bg-gradient-to-t from-[#0d121f] via-[#0d121f]/30 to-transparent pointer-events-none" />
            <div className="absolute bottom-3 left-3 right-3 flex items-center justify-between">
              <span className="text-[11px] font-mono uppercase tracking-wider text-slate-300 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-lg border border-white/10">
                {product.category_name || "Digital Product"}
              </span>
              <div className="flex items-center gap-1.5 flex-wrap justify-end">
                <span className="text-xs font-bold text-white bg-indigo-600/90 backdrop-blur-md px-2.5 py-1 rounded-lg shadow-sm">
                  {formatPrice(product.price, product.price_usdt)}
                </span>
                {product.original_price && parseFloat(product.original_price) > 0 && (
                  <span className="text-xs text-slate-400 line-through bg-black/60 backdrop-blur-md px-2 py-1 rounded-lg border border-white/10 font-mono">
                    {formatPrice(product.original_price)}
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* Badges Bar */}
          <div className="flex flex-wrap items-center gap-2 animate-content-reveal [animation-delay:100ms]">
            {product.duration && (
              <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium bg-slate-800/80 text-slate-300 border border-slate-700/60">
                <Clock className="w-3.5 h-3.5 text-indigo-400" />
                {product.duration}
              </span>
            )}
            <span
              className={clsx(
                "inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium border",
                isInvite
                  ? "bg-amber-500/10 text-amber-300 border-amber-500/20"
                  : "bg-emerald-500/10 text-emerald-300 border-emerald-500/20"
              )}
            >
              {isInvite ? (
                <>
                  <Users className="w-3.5 h-3.5" />
                  {t("team_invite")}
                </>
              ) : (
                <>
                  <Zap className="w-3.5 h-3.5" />
                  {t("instant_delivery")}
                </>
              )}
            </span>
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium bg-indigo-500/10 text-indigo-300 border border-indigo-500/20">
              <ShieldCheck className="w-3.5 h-3.5" />
              100% Guaranteed
            </span>
            <span
              className={clsx(
                "inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-medium border",
                product.in_stock && product.available_quantity > 0
                  ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/20"
                  : "bg-rose-500/10 text-rose-300 border-rose-500/20"
              )}
            >
              <span
                className={clsx(
                  "w-1.5 h-1.5 rounded-full",
                  product.in_stock && product.available_quantity > 0
                    ? "bg-emerald-400 animate-pulse"
                    : "bg-rose-400"
                )}
              />
              <span>
                {product.in_stock && product.available_quantity > 0
                  ? product.available_quantity <= 10
                    ? `${product.available_quantity} ${isRTL ? "متبقي" : "left"}`
                    : `${product.available_quantity} ${isRTL ? "متوفر" : "in stock"}`
                  : isRTL
                  ? "نفد المخزون"
                  : "Out of stock"}
              </span>
            </span>
          </div>

          {/* Structured & Clean Product Description */}
          {product.description && (
            <ProductDescription rawDescription={product.description} />
          )}

          {/* Required Inputs for Team Invite */}
          {details?.required_inputs && details.required_inputs.length > 0 && (
            <div className="space-y-2 bg-[#121929]/80 p-3.5 rounded-xl border border-indigo-500/20">
              <label className="block text-xs font-semibold text-indigo-300">
                {t("buyer_email_label")} *
              </label>
              <input
                type="email"
                placeholder="yourname@gmail.com"
                value={inputs["email"] || ""}
                onChange={(e) => {
                  setInputs({ ...inputs, email: e.target.value });
                  if (inputErrors["email"]) {
                    setInputErrors({ ...inputErrors, email: "" });
                  }
                }}
                className={clsx(
                  "w-full px-3.5 py-2.5 bg-slate-950/80 border rounded-xl text-white placeholder-slate-500 text-xs focus:outline-none transition-all",
                  inputErrors["email"]
                    ? "border-rose-500 ring-1 ring-rose-500"
                    : "border-slate-700 focus:border-indigo-500"
                )}
              />
              {inputErrors["email"] && (
                <p className="text-[11px] text-rose-400 flex items-center gap-1 mt-1">
                  <AlertCircle className="w-3 h-3" />
                  {inputErrors["email"]}
                </p>
              )}
              <p className="text-[11px] text-slate-400 leading-tight">
                {t("buyer_email_desc")}
              </p>
            </div>
          )}

          {/* Quantity Stepper */}
          <div className="flex items-center justify-between p-3 bg-slate-900/80 rounded-xl border border-slate-800/80">
            <span className="font-medium text-slate-300">{t("quantity_label")}</span>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => {
                  haptic.impact("light");
                  setQuantity((q) => Math.max(1, q - 1));
                }}
                disabled={quantity <= 1}
                className="w-8 h-8 rounded-lg bg-slate-800 text-slate-200 flex items-center justify-center disabled:opacity-30 disabled:cursor-not-allowed hover:bg-slate-700 active:scale-95 transition-all"
              >
                <Minus className="w-4 h-4" />
              </button>
              <span className="font-bold text-white w-6 text-center text-base">
                {quantity}
              </span>
              <button
                type="button"
                onClick={() => {
                  haptic.impact("light");
                  const maxQty = Math.min(10, Math.max(1, product.available_quantity || 1));
                  setQuantity((q) => Math.min(maxQty, q + 1));
                }}
                disabled={quantity >= Math.min(10, Math.max(1, product.available_quantity || 1))}
                className="w-8 h-8 rounded-lg bg-slate-800 text-slate-200 flex items-center justify-center disabled:opacity-30 disabled:cursor-not-allowed hover:bg-slate-700 active:scale-95 transition-all"
              >
                <Plus className="w-4 h-4" />
              </button>
            </div>
          </div>

          {/* Promo Code Input */}
          <div className="space-y-1.5">
            <label className="block text-xs font-medium text-slate-400">
              {t("promocode_label")}
            </label>
            <div className="flex gap-2">
              <div className="relative flex-1">
                <Tag className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-500" />
                <input
                  type="text"
                  placeholder={t("promocode_placeholder")}
                  value={promoCode}
                  onChange={(e) => setPromoCode(e.target.value.toUpperCase())}
                  className="w-full pl-9 pr-3 py-2 bg-slate-900 border border-slate-700 rounded-xl text-white placeholder-slate-500 text-xs uppercase font-mono tracking-wider focus:outline-none focus:border-indigo-500 transition-colors"
                />
              </div>
              <button
                type="button"
                onClick={handleApplyPromo}
                disabled={validatingPromo || !promoCode.trim()}
                className="px-4 py-2 bg-slate-800 hover:bg-slate-700 active:scale-95 disabled:opacity-40 text-xs font-semibold rounded-xl text-white transition-all flex items-center gap-1.5"
              >
                {validatingPromo ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  t("apply_code")
                )}
              </button>
            </div>
            {appliedPromo && (
              <div className="flex items-center gap-1.5 text-xs text-emerald-400 bg-emerald-500/10 border border-emerald-500/20 p-2 rounded-lg mt-1">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                <span>
                  {appliedPromo.message} (-{appliedPromo.discount.toFixed(2)}{" "}
                  {t("currency_egp")})
                </span>
              </div>
            )}
            {promoError && (
              <div className="flex items-center gap-1.5 text-xs text-rose-400 bg-rose-500/10 border border-rose-500/20 p-2 rounded-lg mt-1">
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{promoError}</span>
              </div>
            )}
          </div>

          {/* Pricing Summary */}
          <div className="p-3.5 bg-slate-900/80 rounded-xl border border-slate-800/90 space-y-2 animate-content-reveal [animation-delay:140ms]">
            {product.original_price && parseFloat(product.original_price) > 0 && (
              <div className="flex justify-between text-xs text-slate-400">
                <span>{isRTL ? "السعر قبل الخصم" : "Original Price"}</span>
                <span className="line-through text-slate-500 font-mono">
                  {formatPrice(parseFloat(product.original_price) * quantity)}
                </span>
              </div>
            )}
            <div className="flex justify-between text-xs text-slate-400">
              <span>{t("subtotal")}</span>
              <span>
                {formatPrice(subtotal, product.price_usdt ? Number(product.price_usdt) * quantity : null)}
              </span>
            </div>
            {discount > 0 && (
              <div className="flex justify-between text-xs text-emerald-400">
                <span>{t("discount")}</span>
                <span>
                  -{formatPrice(discount)}
                </span>
              </div>
            )}
            <div className="pt-2 border-t border-slate-800 flex justify-between items-center">
              <span className="font-bold text-white text-sm">
                {t("total_amount")}
              </span>
              <span className="font-extrabold text-indigo-400 text-lg">
                {formatPrice(total, product.price_usdt ? (Number(product.price_usdt) * quantity) - (subtotal > 0 ? (discount / subtotal) * (Number(product.price_usdt) * quantity) : 0) : null)}
              </span>
            </div>
          </div>
        </div>

        {/* Footer Action */}
        <div className="p-4 border-t border-slate-800/80 bg-[#101727]/90 safe-area-bottom animate-content-reveal [animation-delay:180ms]">
          <button
            type="button"
            disabled={!product.in_stock || product.available_quantity <= 0}
            onClick={handleProceed}
            className="w-full py-3.5 px-4 rounded-xl bg-gradient-to-r from-indigo-600 via-indigo-500 to-purple-600 hover:from-indigo-500 hover:to-purple-500 text-white font-bold text-sm shadow-lg shadow-indigo-500/25 active:scale-[0.99] transition-all flex items-center justify-center gap-2 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <span>
              {!product.in_stock || product.available_quantity <= 0
                ? isRTL
                  ? "نفد المخزون"
                  : "Out of stock"
                : t("proceed_to_payment")}
            </span>
            <NextArrow className="w-4 h-4" />
          </button>
        </div>
      </div>
    </div>
  );
}
