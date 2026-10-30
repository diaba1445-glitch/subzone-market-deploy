"use client";

import React, { useEffect, useId, useRef, useState } from "react";
import { MarketProduct, MarketProductDetail } from "@/types/market";
import {
  createSupportPurchaseInquiry,
  getMarketProductDetails,
  SupportPurchaseInquiryResult,
  validatePromocode,
} from "@/lib/api/market";
import { useTelegram } from "@/context/TelegramContext";
import { ProductDescription } from "./ProductDescription";
import { ProductCoverImage } from "./ProductCoverImage";
import { getProductCoverUrl } from "@/lib/marketImages";
import { useModalAccessibility } from "@/lib/useModalAccessibility";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Clock,
  Loader2,
  Minus,
  Plus,
  Tag,
  Users,
  X,
  Zap,
} from "lucide-react";
import clsx from "clsx";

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
  const { t, isRTL, haptic, formatPrice, marketConfig, openTelegramLink } = useTelegram();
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
  const [supportInquiry, setSupportInquiry] = useState<SupportPurchaseInquiryResult | null>(null);
  const [creatingSupportInquiry, setCreatingSupportInquiry] = useState(false);
  const [supportInquiryError, setSupportInquiryError] = useState<string | null>(null);

  const [isRendered, setIsRendered] = useState(isOpen);
  const [isClosing, setIsClosing] = useState(false);
  const closeTimerRef = useRef<number | null>(null);
  const titleId = useId();

  const [prevIsOpen, setPrevIsOpen] = useState(isOpen);
  if (prevIsOpen !== isOpen) {
    setPrevIsOpen(isOpen);
    if (isOpen) {
      setIsRendered(true);
      setIsClosing(false);
    } else if (isRendered) {
      setIsClosing(true);
    }
  }

  useEffect(() => {
    if (isClosing) {
      const timer = window.setTimeout(() => {
        setIsRendered(false);
        setIsClosing(false);
      }, 240);
      return () => window.clearTimeout(timer);
    }
  }, [isClosing]);

  const handleClose = () => {
    haptic.impact("light");
    setIsClosing(true);
    if (closeTimerRef.current) window.clearTimeout(closeTimerRef.current);
    closeTimerRef.current = window.setTimeout(() => {
      onClose();
    }, 220);
  };

  const dialogRef = useModalAccessibility<HTMLDivElement>({
    isOpen: isRendered,
    onRequestClose: handleClose,
  });

  const [prevProduct, setPrevProduct] = useState(product);
  if (product !== prevProduct) {
    setPrevProduct(product);
    setQuantity(1);
    setPromoCode("");
    setAppliedPromo(null);
    setPromoError(null);
    setInputs({});
    setInputErrors({});
    setSupportInquiry(null);
    setCreatingSupportInquiry(false);
    setSupportInquiryError(null);
    setDetails(null);
    setLoadingDetails(true);
  }

  useEffect(() => {
    if (!product || !isOpen) return;

    let cancelled = false;

    getMarketProductDetails(product.id)
      .then((data) => {
        if (!cancelled) setDetails(data);
      })
      .catch(() => {
        if (!cancelled) setDetails(null);
      })
      .finally(() => {
        if (!cancelled) setLoadingDetails(false);
      });

    return () => {
      cancelled = true;
    };
  }, [product, isOpen]);

  if (!isRendered || !product) return null;

  const unitPrice = parseFloat(product.price);
  const subtotal = unitPrice * quantity;
  const discount = appliedPromo ? appliedPromo.discount : 0;
  const total = Math.max(0, subtotal - discount);
  const totalUsdt = product.price_usdt
    ? Number(product.price_usdt) * quantity -
      (subtotal > 0 ? (discount / subtotal) * (Number(product.price_usdt) * quantity) : 0)
    : null;

  const configuredMaxQuantity = marketConfig?.max_product_quantity ?? 10;
  const maxQuantity = Math.min(
    10,
    Math.max(1, product.available_quantity || 1),
    Math.max(1, configuredMaxQuantity),
  );
  const isInvite = product.is_team_invite || details?.is_team_invite;
  // The product list can be stale after an admin changes its purchase mode.
  // Prefer the freshly fetched detail response when choosing the checkout flow.
  const isSupportAssisted = (details?.purchase_mode ?? product.purchase_mode) === "SUPPORT_ASSISTED";
  const supportPurchaseStatus = details?.support_purchase_status ?? product.support_purchase_status;
  const isSupportSoldOut = isSupportAssisted && supportPurchaseStatus === "SOLD_OUT";
  const inStock = isSupportAssisted
    ? !isSupportSoldOut
    : Boolean(product.in_stock && product.available_quantity > 0);
  const NextArrow = isRTL ? ArrowLeft : ArrowRight;
  const supportUrl = marketConfig?.support_url || marketConfig?.support_username;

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
        setPromoError(res.message || t("promo_invalid_code"));
      }
    } catch {
      haptic.notification("error");
      setAppliedPromo(null);
      setPromoError(t("promo_validation_failed"));
    } finally {
      setValidatingPromo(false);
    }
  };

  const handleProceed = () => {
    const errors: Record<string, string> = {};
    if (details?.required_inputs) {
      for (const req of details.required_inputs) {
        const value = inputs[req.field]?.trim();
        if (req.required && !value) {
          errors[req.field] = t("field_required");
        } else if (req.type === "email" && value && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)) {
          errors[req.field] = t("invalid_email");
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

  const handleSupportPurchase = async () => {
    if (supportInquiry) {
      const target = supportInquiry.support_url || supportUrl;
      if (target) openTelegramLink(target);
      return;
    }

    setCreatingSupportInquiry(true);
    setSupportInquiryError(null);
    try {
      const inquiry = await createSupportPurchaseInquiry(product.id, quantity);
      setSupportInquiry(inquiry);
      haptic.notification("success");
      if (inquiry.support_url) openTelegramLink(inquiry.support_url);
    } catch {
      haptic.notification("error");
      setSupportInquiryError(t("support_purchase_error"));
    } finally {
      setCreatingSupportInquiry(false);
    }
  };

  return (
    <div
      onClick={handleClose}
      className={clsx(
        "fixed inset-0 z-50 flex items-end justify-center bg-black/75 sm:items-center sm:p-4",
        isClosing ? "animate-backdrop-out" : "animate-backdrop-in"
      )}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onClick={(event) => event.stopPropagation()}
        style={{ maxHeight: "92dvh" }}
        className={clsx(
          "flex max-h-[92vh] w-full max-w-lg flex-col overflow-hidden rounded-t-[28px] border-t border-white/[0.12] bg-[#090d16] shadow-2xl outline-none sm:rounded-[24px] sm:border sm:border-white/[0.12]",
          isClosing ? "animate-drawer-out" : "animate-drawer-in"
        )}
      >
        <header className="flex items-start justify-between gap-3 border-b border-white/[0.08] bg-[#0b0f1a]/80 backdrop-blur-md p-4">
          <div className="min-w-0 flex-1">
            <h2
              id={titleId}
              dir="auto"
              className="line-clamp-2 text-start text-base font-bold leading-snug tracking-tight text-white"
            >
              {product.display_name}
            </h2>
            <div className="mt-1.5 flex flex-wrap items-baseline gap-x-2 gap-y-1">
              {isSupportAssisted && (
                <span className="basis-full text-2xs font-semibold text-sky-300">
                  {t("support_price_estimate")}
                </span>
              )}
              <span className="text-lg font-extrabold text-white">
                {formatPrice(product.price, product.price_usdt)}
              </span>
              {!isSupportAssisted && product.original_price && parseFloat(product.original_price) > 0 && (
                <span className="text-xs text-slate-500 line-through">
                  {formatPrice(product.original_price)}
                </span>
              )}
              {product.duration && (
                <span dir="auto" className="inline-flex items-center gap-1 text-2xs font-medium text-indigo-300">
                  <Clock className="h-3 w-3" />
                  {product.duration}
                </span>
              )}
            </div>
            <p dir="auto" className="mt-1 truncate text-start text-2xs font-semibold uppercase tracking-wider text-slate-400">
              {product.category_name || t("market_title")}
            </p>
          </div>
          <button
            type="button"
            onClick={handleClose}
            aria-label={t("close")}
            className="-me-1 -mt-1 flex h-9 w-9 items-center justify-center rounded-full text-slate-400 transition-colors hover:bg-white/[0.08] hover:text-white"
          >
            <X className="h-5 w-5" />
          </button>
        </header>

        <div className="flex-1 space-y-4 overflow-y-auto overscroll-contain p-4 text-sm">
          {/* 16:9 matches the cover artwork, so object-cover no longer crops it */}
          <div className="relative aspect-video w-full overflow-hidden rounded-2xl border border-white/[0.1] shadow-lg shadow-black/40">
            <ProductCoverImage
              src={getProductCoverUrl(product)}
              alt={product.display_name}
              label={product.display_name}
              loading="eager"
              className="h-full w-full"
            />
            <div className="pointer-events-none absolute inset-x-0 bottom-0 h-1/3 bg-gradient-to-t from-[#090d16]/70 to-transparent" aria-hidden="true" />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <span
              className={clsx(
                "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-2xs font-semibold backdrop-blur-md",
                isSupportAssisted
                  ? "border-sky-500/30 bg-sky-500/15 text-sky-300"
                  : isInvite
                  ? "border-amber-500/30 bg-amber-500/15 text-amber-300"
                  : "border-primary/30 bg-primary/15 text-indigo-300"
              )}
            >
              {isSupportAssisted ? <Users className="h-3.5 w-3.5" /> : isInvite ? <Users className="h-3.5 w-3.5" /> : <Zap className="h-3.5 w-3.5" />}
              {isSupportAssisted ? t("support_purchase_method") : isInvite ? t("team_invite") : t("instant_delivery")}
            </span>
            {(() => {
              if (isSupportAssisted) {
                if (isSupportSoldOut) {
                  return (
                    <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/30 bg-rose-500/15 px-2.5 py-1 text-2xs font-semibold text-rose-300 backdrop-blur-md">
                      {t("support_purchase_sold_out")}
                    </span>
                  );
                }
                return (
                  <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/30 bg-sky-500/15 px-2.5 py-1 text-2xs font-semibold text-sky-300 backdrop-blur-md">
                    {t("support_purchase_available")}
                  </span>
                );
              }
              const qty = product.available_quantity ?? 0;
              if (!inStock || qty <= 0) {
                return (
                  <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/30 bg-rose-500/15 px-2.5 py-1 text-2xs font-semibold text-rose-300 backdrop-blur-md">
                    <span className="h-1.5 w-1.5 rounded-full bg-rose-400" aria-hidden="true" />
                    {t("out_of_stock")}
                  </span>
                );
              }
              if (qty <= 5) {
                return (
                  <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/35 bg-amber-500/15 px-2.5 py-1 text-2xs font-semibold text-amber-300 backdrop-blur-md">
                    <span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" aria-hidden="true" />
                    {qty} {isRTL ? "متبقي" : "left"}
                  </span>
                );
              }
              if (qty <= 15) {
                return (
                  <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/30 bg-sky-500/15 px-2.5 py-1 text-2xs font-semibold text-[#4a9eff] backdrop-blur-md">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#3b82f6]" aria-hidden="true" />
                    {qty} {isRTL ? "متبقي" : "left"}
                  </span>
                );
              }
              return (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/15 px-2.5 py-1 text-2xs font-semibold text-emerald-300 backdrop-blur-md">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
                  {qty} {isRTL ? "متوفر" : "stock"}
                </span>
              );
            })()}
          </div>

          {loadingDetails && (
            <div role="status" className="flex items-center gap-2 text-xs text-slate-400">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              {t("loading_details")}
            </div>
          )}

          {product.description && <ProductDescription rawDescription={product.description} />}

          {isSupportAssisted && (
            <div className="rounded-xl border border-sky-500/25 bg-sky-500/[0.08] p-3 text-xs leading-relaxed text-sky-100">
              {t("support_purchase_confirm")}
            </div>
          )}

          {!isSupportAssisted && details?.required_inputs && details.required_inputs.length > 0 && (
            <section className="space-y-3 rounded-2xl border border-white/[0.08] bg-white/[0.03] p-3.5 backdrop-blur-md">
              {details.required_inputs.map((req) => {
                const fieldId = `required-${req.field}`;
                const value = inputs[req.field] || "";
                const error = inputErrors[req.field];

                return (
                  <div key={req.field} className="space-y-1.5">
                    <label htmlFor={fieldId} className="block text-xs font-semibold text-slate-200">
                      {req.label} {req.required && <span className="text-rose-400">*</span>}
                    </label>
                    <input
                      id={fieldId}
                      type={req.type === "email" ? "email" : "text"}
                      inputMode={req.type === "email" ? "email" : "text"}
                      placeholder={req.placeholder || ""}
                      value={value}
                      onChange={(event) => {
                        const nextValue = event.target.value;
                        setInputs((prev) => ({ ...prev, [req.field]: nextValue }));
                        if (inputErrors[req.field]) {
                          setInputErrors((prev) => ({ ...prev, [req.field]: "" }));
                        }
                      }}
                      aria-invalid={Boolean(error)}
                      aria-describedby={error ? `${fieldId}-error` : undefined}
                      className={clsx(
                        "h-11 w-full rounded-xl border bg-white/[0.04] px-3.5 py-2.5 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:ring-2",
                        error
                          ? "border-rose-500 focus:ring-rose-500/40"
                          : "border-white/[0.08] focus:border-primary focus:ring-primary/30"
                      )}
                    />
                    {req.description && (
                      <p className="text-2xs leading-relaxed text-slate-400">{req.description}</p>
                    )}
                    {error && (
                      <p
                        id={`${fieldId}-error`}
                        role="alert"
                        className="flex items-center gap-1 text-2xs text-rose-400"
                      >
                        <AlertCircle className="h-3 w-3 shrink-0" />
                        {error}
                      </p>
                    )}
                  </div>
                );
              })}
            </section>
          )}

          <section className="rounded-2xl border border-white/[0.08] bg-white/[0.03] backdrop-blur-md">
            <div className="flex items-center justify-between gap-3 p-3.5">
              <span id="drawer-quantity" className="text-sm font-semibold text-slate-200">
                {t("quantity_label")}
              </span>
              <div
                role="group"
                aria-labelledby="drawer-quantity"
                className="flex items-center gap-2"
              >
                <button
                  type="button"
                  onClick={() => {
                    haptic.impact("light");
                    setQuantity((value) => Math.max(1, value - 1));
                  }}
                  disabled={quantity <= 1}
                  aria-label={t("decrease_quantity")}
                  className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.06] text-slate-200 transition-colors hover:bg-white/[0.1] disabled:cursor-not-allowed disabled:opacity-30"
                >
                  <Minus className="h-4 w-4" />
                </button>
                <span
                  aria-live="polite"
                  className="w-6 text-center text-sm font-bold text-white tabular-nums"
                >
                  {quantity}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    haptic.impact("light");
                    setQuantity((value) => Math.min(maxQuantity, value + 1));
                  }}
                  disabled={quantity >= maxQuantity}
                  aria-label={t("increase_quantity")}
                  className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.06] text-slate-200 transition-colors hover:bg-white/[0.1] disabled:cursor-not-allowed disabled:opacity-30"
                >
                  <Plus className="h-4 w-4" />
                </button>
              </div>
            </div>

            {!isSupportAssisted && <div className="space-y-2 border-t border-white/[0.06] p-3.5">
              <label htmlFor="drawer-promo" className="block text-xs font-semibold text-slate-300">
                {t("promocode_label")}
              </label>
              <div className="flex gap-2">
                <div className="relative min-w-0 flex-1">
                  <Tag className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                  <input
                    id="drawer-promo"
                    type="text"
                    autoCapitalize="characters"
                    autoComplete="off"
                    placeholder={t("promocode_placeholder")}
                    value={promoCode}
                    onChange={(event) => setPromoCode(event.target.value.toUpperCase())}
                    className="h-10 w-full rounded-xl border border-white/[0.08] bg-white/[0.04] py-2 pe-3 ps-9 font-mono text-sm uppercase tracking-wider text-white placeholder:normal-case placeholder:tracking-normal placeholder:text-slate-500 focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/30"
                  />
                </div>
                <button
                  type="button"
                  onClick={handleApplyPromo}
                  disabled={validatingPromo || !promoCode.trim()}
                  className="inline-flex h-10 items-center justify-center gap-1.5 rounded-xl border border-white/[0.08] bg-white/[0.08] px-3.5 text-xs font-semibold text-white transition-colors hover:bg-white/[0.12] disabled:opacity-40"
                >
                  {validatingPromo ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  ) : (
                    t("apply_code")
                  )}
                </button>
              </div>
              {appliedPromo && (
                <div
                  role="status"
                  className="flex items-start gap-1.5 rounded-lg border border-emerald-500/25 bg-emerald-500/10 p-2 text-2xs text-emerald-300"
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    {appliedPromo.message} (-{formatPrice(appliedPromo.discount)})
                  </span>
                </div>
              )}
              {promoError && (
                <div
                  role="alert"
                  className="flex items-start gap-1.5 rounded-lg border border-rose-500/25 bg-rose-500/10 p-2 text-2xs text-rose-300"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{promoError}</span>
                </div>
              )}
            </div>}

            {!isSupportAssisted && <div className="space-y-1.5 border-t border-white/[0.06] p-3.5 text-xs text-slate-400">
              {product.original_price && parseFloat(product.original_price) > 0 && (
                <div className="flex justify-between gap-3">
                  <span>{t("original_price")}</span>
                  <span className="line-through text-slate-500">
                    {formatPrice(parseFloat(product.original_price) * quantity)}
                  </span>
                </div>
              )}
              <div className="flex justify-between gap-3">
                <span>{t("subtotal")}</span>
                <span>
                  {formatPrice(
                    subtotal,
                    product.price_usdt ? Number(product.price_usdt) * quantity : null
                  )}
                </span>
              </div>
              {discount > 0 && (
                <div className="flex justify-between gap-3 text-emerald-400">
                  <span>{t("discount")}</span>
                  <span>-{formatPrice(discount)}</span>
                </div>
              )}
            </div>}
          </section>
        </div>

        <footer className="safe-area-bottom border-t border-white/[0.08] bg-[#070a12]/95 backdrop-blur-xl p-4">
          {!isSupportAssisted && <div className="mb-3 flex items-center justify-between gap-3">
            <span className="text-xs font-semibold text-slate-400">{t("total_amount")}</span>
            <span className="text-xl font-extrabold text-white tabular-nums">{formatPrice(total, totalUsdt)}</span>
          </div>}
          {isSupportAssisted ? (
            <>
              {supportInquiry && (
                <p role="status" className="mb-2 text-center text-xs font-medium text-emerald-300">
                  {t("support_purchase_created")} · {t("support_purchase_reference")}: {supportInquiry.reference}
                </p>
              )}
              {supportInquiryError && <p role="alert" className="mb-2 text-center text-xs text-rose-300">{supportInquiryError}</p>}
              <button
                type="button"
                disabled={creatingSupportInquiry || (!supportInquiry && !inStock)}
                onClick={handleSupportPurchase}
                className="flex h-12 w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-sky-500 via-sky-600 to-indigo-600 px-4 text-sm font-extrabold text-white shadow-[0_8px_24px_rgba(56,189,248,0.25)] transition-all active:scale-[0.98] disabled:cursor-wait disabled:opacity-50"
              >
                {creatingSupportInquiry ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : null}
                <span>{isSupportSoldOut ? t("support_purchase_sold_out") : supportInquiry ? t("support_purchase_continue") : t("support_purchase_action")}</span>
                {!creatingSupportInquiry && !isSupportSoldOut && <NextArrow className="h-4 w-4" aria-hidden="true" />}
              </button>
            </>
          ) : (
          <button
            type="button"
            disabled={!inStock}
            onClick={handleProceed}
            className="flex h-12 w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-indigo-500 via-indigo-600 to-purple-600 hover:from-indigo-400 hover:to-purple-500 px-4 text-sm font-extrabold text-white shadow-[0_8px_24px_rgba(99,102,241,0.35)] transition-all active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40"
          >
            <span>{!inStock ? t("out_of_stock") : t("proceed_to_payment")}</span>
            {inStock && <NextArrow className="h-4 w-4" aria-hidden="true" />}
          </button>
          )}
          {!isSupportAssisted && supportUrl && (
            <button
              type="button"
              onClick={() => openTelegramLink(supportUrl)}
              className="mt-1 flex h-9 w-full items-center justify-center text-xs font-medium text-slate-400 transition-colors hover:text-white"
            >
              {t("need_help")}
            </button>
          )}
        </footer>
      </div>
    </div>
  );
}
