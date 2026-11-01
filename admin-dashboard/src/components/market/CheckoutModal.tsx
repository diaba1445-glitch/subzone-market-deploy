"use client";

import React, { useState, useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { MarketProduct, MarketCheckoutResult, CustomerWalletInfo } from "@/types/market";
import {
  checkoutMarket,
  createSupportPurchaseInquiry,
  getCustomerWallet,
  MarketApiError,
  SupportPurchaseInquiryResult,
} from "@/lib/api/market";
import { useTelegram } from "@/context/TelegramContext";
import { ProductCoverImage } from "./ProductCoverImage";
import { getProductCoverUrl } from "@/lib/marketImages";
import { useModalAccessibility } from "@/lib/useModalAccessibility";
import {
  AlertCircle,
  Bitcoin,
  Check,
  CheckCircle2,
  Loader2,
  Lock,
  Smartphone,
  Wallet,
  X,
} from "lucide-react";
import clsx from "clsx";

interface CheckoutModalProps {
  isOpen: boolean;
  onClose: () => void;
  plan: {
    product: MarketProduct;
    quantity: number;
    promocode?: string;
    discountAmount: number;
    finalAmount: number;
    collectedInputs: Record<string, string>;
  } | null;
}

export function CheckoutModal({ isOpen, onClose, plan }: CheckoutModalProps) {
  const router = useRouter();
  const {
    t,
    haptic,
    isRTL,
    currency,
    openTelegramLink,
    formatPrice,
    marketConfig,
  } = useTelegram();

  const [walletMethod, setWalletMethod] = useState<
    "vf_cash" | "or_cash" | "et_cash" | "subzone_wallet" | "cryptobot"
  >(() => {
    if (currency === "USD" && marketConfig?.cryptobot_enabled !== false) {
      return "cryptobot";
    }
    return "subzone_wallet";
  });
  const [walletNumber, setWalletNumber] = useState("");
  const [customerWallet, setCustomerWallet] = useState<CustomerWalletInfo | null>(null);
  const [isWalletLoading, setIsWalletLoading] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [supportInquiry, setSupportInquiry] = useState<SupportPurchaseInquiryResult | null>(null);
  const [creatingSupportInquiry, setCreatingSupportInquiry] = useState(false);
  const [supportInquiryError, setSupportInquiryError] = useState<string | null>(null);
  const submittingRef = useRef(false);

  const requestClose = () => {
    if (loading) return;
    haptic.impact("light");
    onClose();
  };

  const dialogRef = useModalAccessibility<HTMLDivElement>({
    isOpen: isOpen && Boolean(plan),
    onRequestClose: requestClose,
    closeOnEscape: !loading,
  });

  useEffect(() => {
    if (!isOpen) return;

    setError(null);
    setSessionExpired(false);
    if (currency === "USD" && marketConfig?.cryptobot_enabled !== false) {
      setWalletMethod("cryptobot");
    }

    let cancelled = false;
    setIsWalletLoading(true);
    getCustomerWallet()
      .then((wallet) => {
        if (!cancelled) setCustomerWallet(wallet);
      })
      .catch(() => {
        if (!cancelled) setCustomerWallet(null);
      })
      .finally(() => {
        if (!cancelled) setIsWalletLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isOpen, currency, marketConfig?.cryptobot_enabled]);

  useEffect(() => {
    if (!isOpen) return;
    setSupportInquiry(null);
    setSupportInquiryError(null);
  }, [isOpen, currency, plan?.product.id, plan?.quantity]);

  if (!isOpen || !plan) return null;

  const isSubzoneWallet = walletMethod === "subzone_wallet";
  const isCryptoBot = walletMethod === "cryptobot";
  const walletBalance = Number(customerWallet?.balance ?? 0);
  const hasSufficientBalance = isSubzoneWallet ? walletBalance >= plan.finalAmount : true;
  const product = plan.product;
  const supportUrl = marketConfig?.support_url || marketConfig?.support_username;
  const sha7nawyAvailable = marketConfig?.sha7nawy_active ?? (marketConfig?.sha7nawy_enabled !== false);
  const paymentUnavailableForCurrency = marketConfig !== null && (
    currency === "USD"
      ? marketConfig.cryptobot_enabled === false
      : !sha7nawyAvailable
  );

  const subtotal = parseFloat(product.price) * plan.quantity;
  const usdtSubtotal = product.price_usdt ? Number(product.price_usdt) * plan.quantity : null;
  const finalUsdt =
    usdtSubtotal !== null && subtotal > 0
      ? usdtSubtotal * (plan.finalAmount / subtotal)
      : null;
  const supportQuotedTotal = currency === "USD"
    ? finalUsdt ?? plan.finalAmount / (Number(marketConfig?.effective_usd_to_egp_rate) || 50)
    : plan.finalAmount;

  const handleSupportHandoff = async () => {
    if (supportInquiry) {
      const target = supportInquiry.support_url || supportUrl;
      if (target) openTelegramLink(target);
      return;
    }

    setCreatingSupportInquiry(true);
    setSupportInquiryError(null);
    try {
      const inquiry = await createSupportPurchaseInquiry(product.id, plan.quantity, {
        payment_method_unavailable: true,
        currency,
        quoted_total: supportQuotedTotal.toFixed(2),
      });
      setSupportInquiry(inquiry);
      haptic.notification("success");
      if (inquiry.support_url) openTelegramLink(inquiry.support_url);
    } catch (err: unknown) {
      haptic.notification("error");
      setSupportInquiryError(err instanceof Error ? err.message : t("payment_support_error"));
    } finally {
      setCreatingSupportInquiry(false);
    }
  };

  const wallets = [
    {
      id: "subzone_wallet" as const,
      name: "Subzone Wallet",
      name_ar: "محفظة ساب زون",
      icon: Wallet,
      iconClass: "bg-primary/15 text-primary",
    },
    {
      id: "cryptobot" as const,
      name: "CryptoBot (USDT)",
      name_ar: "كريبتو بوت (USDT)",
      icon: Bitcoin,
      iconClass: "bg-primary/15 text-primary",
    },
    {
      id: "vf_cash" as const,
      name: "Vodafone Cash",
      name_ar: "فودافون كاش",
      icon: Smartphone,
      iconClass: "bg-red-500/15 text-red-300",
    },
    {
      id: "or_cash" as const,
      name: "Orange Cash",
      name_ar: "أورانج كاش",
      icon: Smartphone,
      iconClass: "bg-orange-500/15 text-orange-300",
    },
    {
      id: "et_cash" as const,
      name: "Etisalat Cash",
      name_ar: "اتصالات كاش",
      icon: Smartphone,
      iconClass: "bg-emerald-500/15 text-emerald-300",
    },
  ];

  const handleConfirmCheckout = async (event: React.FormEvent) => {
    event.preventDefault();

    // Prevent race-condition double submissions.
    if (submittingRef.current) return;

    if (!isSubzoneWallet && !isCryptoBot) {
      const cleanNumber = walletNumber.replace(/\D/g, "");
      if (cleanNumber.length !== 11) {
        setError(t("wallet_phone_invalid"));
        haptic.notification("error");
        return;
      }
    } else if (isSubzoneWallet && !hasSufficientBalance) {
      setError(t("insufficient_balance"));
      haptic.notification("error");
      return;
    }

    submittingRef.current = true;
    setLoading(true);
    setError(null);
    haptic.impact("medium");

    try {
      const result: MarketCheckoutResult = await checkoutMarket({
        product_id: plan.product.id,
        quantity: plan.quantity,
        wallet_method: walletMethod,
        wallet_number: isSubzoneWallet
          ? "WLLT"
          : isCryptoBot
            ? "CRYPTOBOT"
            : walletNumber.replace(/\D/g, ""),
        promocode: plan.promocode,
        collected_inputs: plan.collectedInputs,
      });

      haptic.notification("success");
      onClose();

      if (result.pay_url) {
        openTelegramLink(result.pay_url);
      }

      router.push(`/market/orders/${result.order_id}`);
    } catch (err: unknown) {
      haptic.notification("error");
      const rawMessage = err instanceof Error ? err.message : "";

      const isSessionExpired =
        (err instanceof MarketApiError && [404, 410].includes(err.status)) ||
        /session|expired|not found|no longer/i.test(rawMessage);

      if (isSessionExpired) {
        setSessionExpired(true);
      } else if (err instanceof MarketApiError && err.status === 0) {
        setError(t("checkout_network_error"));
      } else {
        const looksInternal = /traceback|provider|internal server|sqlstate|stack/i.test(rawMessage);
        setError(
          err instanceof MarketApiError && err.status >= 400 && err.status < 500 && !looksInternal
            ? rawMessage
            : t("checkout_failed")
        );
      }
    } finally {
      setLoading(false);
      submittingRef.current = false;
    }
  };

  return (
    <div
      onClick={requestClose}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-3 sm:p-4"
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="checkout-title"
        tabIndex={-1}
        onClick={(event) => event.stopPropagation()}
        style={{ maxHeight: "90dvh" }}
        className="flex max-h-[90vh] w-full max-w-md flex-col overflow-hidden rounded-[20px] border border-slate-800 bg-[#0d111b] shadow-2xl outline-none"
      >
        <header className="flex shrink-0 items-start justify-between gap-3 border-b border-slate-800/80 p-4">
          <div className="min-w-0">
            <h3 id="checkout-title" className="text-sm font-bold text-white">
              {t("checkout_title")}
            </h3>
            <p className="mt-0.5 truncate text-2xs text-slate-400">
              {plan.product.display_name} · {t("quantity_label")} {plan.quantity}
            </p>
          </div>
          <button
            type="button"
            onClick={requestClose}
            disabled={loading}
            aria-label={t("close")}
            className="-me-1 -mt-1 flex min-h-11 min-w-11 items-center justify-center rounded-full text-slate-400 transition-colors hover:bg-slate-800 hover:text-white disabled:opacity-40"
          >
            <X className="h-5 w-5" />
          </button>
        </header>

        {sessionExpired ? (
          <div className="min-h-0 flex-1 overflow-y-auto p-6 text-center">
            <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-amber-500/15 text-amber-400">
              <AlertCircle className="h-7 w-7" aria-hidden="true" />
            </div>
            <h4 className="mt-4 text-sm font-bold text-white">{t("checkout_session_expired")}</h4>
            <p className="mt-1 text-xs leading-relaxed text-slate-400">
              {t("checkout_session_expired_hint")}
            </p>
            <button
              type="button"
              onClick={onClose}
              className="mt-5 min-h-11 w-full rounded-xl bg-slate-700 text-sm font-bold text-white transition-colors hover:bg-slate-600"
            >
              {t("start_over")}
            </button>
          </div>
        ) : paymentUnavailableForCurrency ? (
          <div className="min-h-0 flex-1 overflow-y-auto p-4">
            <section className="space-y-4 rounded-2xl border border-amber-500/25 bg-amber-500/[0.06] p-4">
              <div className="flex items-start gap-3">
                <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-500/15 text-amber-300">
                  <AlertCircle className="h-5 w-5" aria-hidden="true" />
                </span>
                <div>
                  <h4 className="text-sm font-bold text-white">{t("payment_currency_unavailable")}</h4>
                  <p className="mt-1 text-xs leading-relaxed text-slate-300">{t("payment_support_handoff")}</p>
                </div>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs">
                <div className="font-semibold text-white">{product.display_name}</div>
                <div className="mt-1 text-slate-400">
                  {t("quantity_label")}: {plan.quantity} · {currency}
                </div>
                <div className="mt-1 font-bold text-primary">
                  {t("order_total")}: {formatPrice(plan.finalAmount, finalUsdt)}
                </div>
              </div>

              {supportInquiry && (
                <p className="text-xs font-semibold text-emerald-300">
                  {t("payment_support_reference")}{supportInquiry.reference}
                </p>
              )}
              {supportInquiryError && <p role="alert" className="text-xs text-rose-300">{supportInquiryError}</p>}

              <button
                type="button"
                disabled={creatingSupportInquiry}
                onClick={handleSupportHandoff}
                className="flex min-h-12 w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-sky-500 via-sky-600 to-indigo-600 px-4 text-sm font-extrabold text-white shadow-[0_8px_24px_rgba(56,189,248,0.25)] transition-all active:scale-[0.98] disabled:cursor-wait disabled:opacity-50"
              >
                {creatingSupportInquiry ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : null}
                <span>{supportInquiry ? t("payment_support_continue") : t("payment_support_action")}</span>
              </button>
            </section>
          </div>
        ) : (
          <form onSubmit={handleConfirmCheckout} className="flex min-h-0 flex-1 flex-col">
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain p-4">
              {/* Order summary */}
              <section aria-labelledby="checkout-summary-title" className="rounded-xl border border-slate-800 bg-slate-900/50 p-3">
                <h4
                  id="checkout-summary-title"
                  className="mb-2 text-2xs font-semibold uppercase tracking-wider text-slate-500"
                >
                  {t("checkout_summary")}
                </h4>
                <div className="flex gap-3">
                  <ProductCoverImage
                    src={getProductCoverUrl(product)}
                    alt={product.display_name}
                    label={product.display_name}
                    className="h-14 w-14 shrink-0 rounded-lg border border-slate-800"
                  />
                  <div className="min-w-0 flex-1">
                    <p className="line-clamp-2 text-xs font-semibold leading-snug text-white">
                      {product.display_name}
                    </p>
                    <div className="mt-1 flex items-center justify-between gap-2 text-2xs text-slate-400">
                      <span>
                        {t("quantity_label")} × {plan.quantity}
                      </span>
                      <span className="tabular-nums">
                        {formatPrice(product.price, product.price_usdt)}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="mt-2.5 space-y-1 border-t border-slate-800 pt-2.5 text-2xs">
                  {plan.discountAmount > 0 && (
                    <div className="flex items-center justify-between gap-2 text-emerald-400">
                      <span>
                        {t("promo_applied")}
                        {plan.promocode ? ` · ${plan.promocode}` : ""}
                      </span>
                      <span className="tabular-nums">-{formatPrice(plan.discountAmount)}</span>
                    </div>
                  )}
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-slate-300">{t("order_total")}</span>
                    <span className="text-sm font-bold tabular-nums text-primary">
                      {formatPrice(plan.finalAmount, finalUsdt)}
                    </span>
                  </div>
                  {currency === "USD" && (
                    <p className="text-end text-2xs text-slate-500">
                      {plan.finalAmount.toFixed(2)} {t("currency_egp")}
                    </p>
                  )}
                </div>
              </section>

              <section aria-labelledby="payment-methods-title" className="space-y-2">
                <h4
                  id="payment-methods-title"
                  className="text-2xs font-semibold uppercase tracking-wider text-slate-500"
                >
                  {t("select_payment_method")}
                </h4>
                <div className="grid grid-cols-2 gap-2">
                  {wallets
                    .filter((wallet) => {
                      if (wallet.id === "cryptobot") return marketConfig?.cryptobot_enabled !== false;
                      if (["vf_cash", "or_cash", "et_cash"].includes(wallet.id)) {
                        return sha7nawyAvailable;
                      }
                      return true;
                    })
                    .map((wallet) => {
                      const selected = walletMethod === wallet.id;
                      const Icon = wallet.icon;

                      return (
                        <button
                          key={wallet.id}
                          type="button"
                          onClick={() => {
                            haptic.selection();
                            setWalletMethod(wallet.id);
                            setError(null);
                          }}
                          aria-pressed={selected}
                          className={clsx(
                            "relative flex min-h-[64px] flex-col items-center justify-center gap-1.5 rounded-2xl border p-2 text-center transition-all duration-200 active:scale-95",
                            selected
                              ? "border-indigo-500/60 bg-gradient-to-b from-indigo-500/15 to-purple-500/10 shadow-[0_0_16px_rgba(99,102,241,0.2),inset_0_1px_1px_rgba(255,255,255,0.12)] text-white"
                              : "border-white/[0.08] bg-white/[0.03] text-slate-400 hover:border-white/15 hover:bg-white/[0.06]"
                          )}
                        >
                          {selected && (
                            <Check
                              className="absolute end-1.5 top-1.5 h-3 w-3 text-primary"
                              aria-hidden="true"
                            />
                          )}
                          <span
                            className={clsx(
                              "flex h-7 w-7 items-center justify-center rounded-lg",
                              wallet.iconClass
                            )}
                          >
                            <Icon className="h-4 w-4" aria-hidden="true" />
                          </span>
                          <span className="text-2xs font-semibold leading-tight text-slate-200">
                            {isRTL ? wallet.name_ar : wallet.name}
                          </span>
                        </button>
                      );
                    })}
                </div>
              </section>

              {isSubzoneWallet ? (
                <div className="space-y-2 rounded-2xl border border-indigo-500/30 bg-gradient-to-r from-indigo-500/10 via-purple-500/10 to-transparent p-4 backdrop-blur-xl shadow-inner text-xs">
                  <div className="flex items-center justify-between gap-3">
                    <span className="flex items-center gap-1.5 font-bold text-slate-200">
                      <Wallet className="h-4 w-4 text-indigo-400" aria-hidden="true" />
                      {t("wallet_balance")}
                    </span>
                    <span
                      aria-live="polite"
                      className={clsx(
                        "font-mono text-sm font-extrabold tabular-nums",
                        hasSufficientBalance ? "text-emerald-400" : "text-rose-400"
                      )}
                    >
                      {isWalletLoading ? "…" : formatPrice(walletBalance)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-3 border-t border-indigo-500/20 pt-2 text-2xs text-slate-400">
                    <span>{t("balance_after")}</span>
                    <span className="font-mono tabular-nums">
                      {formatPrice(Math.max(0, walletBalance - plan.finalAmount))}
                    </span>
                  </div>
                  {!hasSufficientBalance && (
                    <p role="alert" className="text-2xs font-medium leading-relaxed text-rose-400">
                      {t("insufficient_balance")}
                    </p>
                  )}
                </div>
              ) : isCryptoBot ? (
                <div className="space-y-2 rounded-xl border border-slate-700 bg-slate-900/50 p-3.5">
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="flex items-center gap-1.5 font-medium text-slate-200">
                      <Bitcoin className="h-4 w-4 text-primary" aria-hidden="true" />
                      {isRTL ? "الدفع عبر CryptoBot" : "CryptoBot USDT payment"}
                    </span>
                    <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-2xs font-bold text-slate-300">
                      USDT
                    </span>
                  </div>
                  <p className="text-2xs leading-relaxed text-slate-400">
                    {isRTL
                      ? "سيتم إنشاء فاتورة دفع وتحويلك إلى بوت CryptoBot الرسمي لإتمام التحويل عبر USDT."
                      : "An invoice will be created and you'll be redirected to the official CryptoBot to complete the USDT transfer."}
                  </p>
                </div>
              ) : (
                <div className="space-y-1.5">
                  <label htmlFor="checkout-wallet-number" className="block text-xs font-medium text-slate-300">
                    {t("wallet_phone_label")} <span className="text-rose-400">*</span>
                  </label>
                  <div className="relative">
                    <Smartphone
                      className="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500"
                      aria-hidden="true"
                    />
                    <input
                      id="checkout-wallet-number"
                      type="tel"
                      inputMode="numeric"
                      autoComplete="tel-national"
                      pattern="[0-9]*"
                      maxLength={11}
                      dir="ltr"
                      placeholder={t("wallet_phone_placeholder")}
                      value={walletNumber}
                      onChange={(event) => {
                        setWalletNumber(event.target.value.replace(/\D/g, ""));
                        setError(null);
                      }}
                      required
                      className="min-h-11 w-full rounded-xl border border-slate-700 bg-slate-950/80 py-2.5 pe-3.5 ps-9 font-mono text-base tracking-wider text-white placeholder:text-slate-600 focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/30 sm:text-sm"
                    />
                  </div>
                  <p className="text-2xs leading-relaxed text-slate-500">
                    {isRTL
                      ? "سيتم إرسال طلب الدفع المباشر إلى هذا الرقم لتأكيده عبر المحفظة."
                      : "The payment authorization prompt will be sent directly to this number."}
                  </p>
                </div>
              )}

              {error && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-xl border border-rose-500/30 bg-rose-500/10 p-2.5 text-xs text-rose-300"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{error}</span>
                </div>
              )}
            </div>

            <footer className="shrink-0 border-t border-white/[0.08] bg-[#070a13]/90 backdrop-blur-2xl p-4 pb-[max(1rem,env(safe-area-inset-bottom))]">
              <div className="mb-3 flex items-center justify-between gap-3">
                <span className="text-xs font-semibold text-slate-400">{t("order_total")}</span>
                <span className="text-xl font-extrabold tabular-nums text-white">
                  {formatPrice(plan.finalAmount, finalUsdt)}
                </span>
              </div>
              <button
                type="submit"
                disabled={loading || (isSubzoneWallet && !hasSufficientBalance)}
                aria-busy={loading}
                className="flex min-h-12 w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-indigo-500 via-indigo-600 to-purple-600 hover:from-indigo-400 hover:to-purple-500 px-4 text-sm font-extrabold text-white shadow-[0_8px_24px_rgba(99,102,241,0.35)] transition-all active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-40"
              >
                {loading ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    <span>
                      {isCryptoBot
                        ? isRTL
                          ? "جاري إنشاء الفاتورة..."
                          : "Creating invoice..."
                        : t("paying_securely")}
                    </span>
                  </>
                ) : isCryptoBot ? (
                  <>
                    <Lock className="h-4 w-4" aria-hidden="true" />
                    <span>{isRTL ? "الدفع عبر CryptoBot (USDT)" : "Pay with CryptoBot (USDT)"}</span>
                  </>
                ) : isSubzoneWallet ? (
                  <>
                    <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                    <span>
                      {isRTL ? "الدفع من محفظة ساب زون" : "Pay from Subzone Wallet"}
                    </span>
                  </>
                ) : (
                  <>
                    <Lock className="h-4 w-4" aria-hidden="true" />
                    <span>{t("confirm_payment_btn")}</span>
                  </>
                )}
              </button>

              <p className="mt-2 flex items-start gap-1.5 text-2xs leading-relaxed text-slate-500">
                <Lock className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                {t("secure_checkout_note")}
              </p>

              {supportUrl && (
                <button
                  type="button"
                  onClick={() => openTelegramLink(supportUrl)}
                  className="mt-1 flex min-h-10 w-full items-center justify-center text-2xs font-medium text-slate-400 transition-colors hover:text-white"
                >
                  {t("need_help")}
                </button>
              )}
            </footer>
          </form>
        )}
      </div>
    </div>
  );
}
