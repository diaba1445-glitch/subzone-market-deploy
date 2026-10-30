"use client";

import React, { useState, useEffect, useMemo } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { getCustomerWallet, getMarketCategories, getMarketProducts } from "@/lib/api/market";
import { CustomerWalletInfo, MarketCategory, MarketProduct } from "@/types/market";
import { useTelegram } from "@/context/TelegramContext";
import { ProductDrawer } from "@/components/market/ProductDrawer";
import { CheckoutModal } from "@/components/market/CheckoutModal";
import { ProductCoverImage } from "@/components/market/ProductCoverImage";
import { getProductCoverUrl } from "@/lib/marketImages";
import { formatCount } from "@/lib/plural";
import { getIntlLocale } from "@/lib/intl";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  ChevronRight,
  RotateCcw,
  Search,
  ShoppingBag,
  Sparkles,
} from "lucide-react";
import clsx from "clsx";
import { PaymentGuideModal } from "@/components/market/PaymentGuideModal";

export default function MarketHomePage() {
  const {
    t,
    user,
    isRTL,
    haptic,
    lang,
    setLang,
    currency,
    setCurrency,
    formatPrice,
    isReady,
  } = useTelegram();

  const { data: wallet } = useQuery<CustomerWalletInfo>({
    queryKey: ["market", "wallet"],
    queryFn: getCustomerWallet,
    enabled: isReady,
  });

  const [categories, setCategories] = useState<MarketCategory[]>([]);
  const [products, setProducts] = useState<MarketProduct[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [selectedCategory, setSelectedCategory] = useState<number | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [avatarFailed, setAvatarFailed] = useState(false);

  const [drawerProduct, setDrawerProduct] = useState<MarketProduct | null>(null);
  const [isDrawerOpen, setIsDrawerOpen] = useState(false);
  const [isPaymentGuideOpen] = useState(false);
  const [checkoutPlan, setCheckoutPlan] = useState<{
    product: MarketProduct;
    quantity: number;
    promocode?: string;
    discountAmount: number;
    finalAmount: number;
    collectedInputs: Record<string, string>;
  } | null>(null);
  const [isCheckoutOpen, setIsCheckoutOpen] = useState(false);

  useEffect(() => {
    if (!isReady) return;

    let cancelled = false;

    async function loadCatalog() {
      try {
        setLoading(true);
        setLoadError(false);
        const [cats, prods] = await Promise.all([
          getMarketCategories(),
          getMarketProducts(),
        ]);
        if (cancelled) return;
        setCategories(cats);
        setProducts(prods);
      } catch (err) {
        console.error("Failed to load marketplace catalog:", err);
        if (!cancelled) setLoadError(true);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    loadCatalog();

    return () => {
      cancelled = true;
    };
  }, [isReady, reloadToken]);

  // Auto-open the product drawer from a deep link or Telegram start parameter.
  const hasAutoOpenedRef = React.useRef(false);
  useEffect(() => {
    if (!products.length || loading || hasAutoOpenedRef.current) return;
    if (typeof window === "undefined") return;

    try {
      const urlParams = new URLSearchParams(window.location.search);
      let targetIdRaw =
        urlParams.get("product_id") ||
        urlParams.get("product") ||
        urlParams.get("prod") ||
        urlParams.get("tgWebAppStartParam") ||
        urlParams.get("start_param");

      if (!targetIdRaw) {
        const tg = (
          window as unknown as {
            Telegram?: { WebApp?: { initDataUnsafe?: { start_param?: string } } };
          }
        ).Telegram?.WebApp;
        targetIdRaw = tg?.initDataUnsafe?.start_param ?? null;
      }

      if (targetIdRaw) {
        const cleanIdStr = targetIdRaw.replace(/^(prod_|product_)/i, "");
        const targetId = parseInt(cleanIdStr, 10);
        if (!isNaN(targetId) && targetId > 0) {
          const found = products.find((product) => product.id === targetId);
          if (found) {
            hasAutoOpenedRef.current = true;
            queueMicrotask(() => {
              setDrawerProduct(found);
              setIsDrawerOpen(true);
            });
          }
        }
      }
    } catch (err) {
      console.warn("Failed to auto-open product from deep link:", err);
    }
  }, [products, loading]);

  const filteredProducts = useMemo(() => {
    const list = products.filter((product) => {
      const matchCategory =
        selectedCategory === null || product.category_id === selectedCategory;
      const term = searchQuery.toLowerCase().trim();
      const matchSearch =
        !term ||
        product.display_name.toLowerCase().includes(term) ||
        (product.description && product.description.toLowerCase().includes(term)) ||
        (product.category_name && product.category_name.toLowerCase().includes(term));
      return matchCategory && matchSearch;
    });

    // Stably demote sold-out products while preserving display order.
    return [...list].sort((a, b) => {
      const aInStock = a.in_stock && a.available_quantity > 0 ? 0 : 1;
      const bInStock = b.in_stock && b.available_quantity > 0 ? 0 : 1;
      return aInStock - bInStock;
    });
  }, [products, selectedCategory, searchQuery]);

  const featuredProducts = useMemo(
    () => products.filter((product) =>
      product.is_featured &&
      product.in_stock &&
      product.available_quantity > 0 &&
      (product.purchase_mode !== "SUPPORT_ASSISTED" || product.support_purchase_status === "AVAILABLE")
    ),
    [products]
  );

  const [currentSlide, setCurrentSlide] = useState(0);
  const activeSlide =
    featuredProducts.length > 0 ? currentSlide % featuredProducts.length : 0;
  const [isPaused, setIsPaused] = useState(false);
  const [prefersReducedMotion, setPrefersReducedMotion] = useState(false);
  const touchStartXRef = React.useRef<number | null>(null);

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mediaQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setPrefersReducedMotion(mediaQuery.matches);
    update();
    mediaQuery.addEventListener?.("change", update);
    return () => mediaQuery.removeEventListener?.("change", update);
  }, []);

  useEffect(() => {
    if (featuredProducts.length <= 1 || isPaused || prefersReducedMotion) {
      return;
    }
    const interval = window.setInterval(() => {
      setCurrentSlide((previous) => (previous + 1) % featuredProducts.length);
    }, 4200);
    return () => window.clearInterval(interval);
  }, [featuredProducts.length, isPaused, prefersReducedMotion]);

  const handleTouchStart = (event: React.TouchEvent) => {
    touchStartXRef.current = event.touches[0].clientX;
    setIsPaused(true);
  };

  const handleTouchEnd = (event: React.TouchEvent) => {
    if (touchStartXRef.current !== null && featuredProducts.length > 0) {
      const diff = touchStartXRef.current - event.changedTouches[0].clientX;
      if (Math.abs(diff) > 40) {
        haptic.selection();
        if (diff > 0) {
          setCurrentSlide((previous) => (previous + 1) % featuredProducts.length);
        } else {
          setCurrentSlide(
            (previous) => (previous - 1 + featuredProducts.length) % featuredProducts.length
          );
        }
      }
    }
    touchStartXRef.current = null;
    setIsPaused(false);
  };

  const handleTouchCancel = () => {
    touchStartXRef.current = null;
    setIsPaused(false);
  };

  const handleOpenProduct = (product: MarketProduct) => {
    haptic.selection();
    setDrawerProduct(product);
    setIsDrawerOpen(true);
  };

  const handleProceedToCheckout = (plan: {
    product: MarketProduct;
    quantity: number;
    promocode?: string;
    discountAmount: number;
    finalAmount: number;
    collectedInputs: Record<string, string>;
  }) => {
    setIsDrawerOpen(false);
    setCheckoutPlan(plan);
    setIsCheckoutOpen(true);
  };

  const NextArrow = isRTL ? ArrowLeft : ArrowRight;
  const productCount = formatCount(
    getIntlLocale(lang),
    filteredProducts.length,
    isRTL
      ? { zero: "منتج", one: "منتج", two: "منتجان", few: "منتجات", many: "منتجاً", other: "منتج" }
      : { one: "item", other: "items" }
  );

  const userGreeting = user?.first_name
    ? `${user.first_name} 👋`
    : user?.username
      ? `@${user.username} 👋`
      : user?.id
        ? `ID: ${user.id} 👋`
        : t("market_subtitle");

  const userInitial = (user?.first_name || user?.username || "")[0]?.toUpperCase();

  return (
    <div className="space-y-4">
      <header className="flex items-center justify-between gap-2 py-1">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="relative shrink-0">
            {user?.photo_url && !avatarFailed ? (
              <div className="h-9 w-9 overflow-hidden rounded-2xl border border-white/15 bg-slate-900 shadow-[0_0_12px_rgba(99,102,241,0.3)]">
                <img
                  src={user.photo_url}
                  alt={user?.first_name || (isRTL ? "صورة الحساب" : "Profile")}
                  className="h-full w-full object-cover"
                  onError={() => setAvatarFailed(true)}
                />
              </div>
            ) : (
              <div className="flex h-9 w-9 select-none items-center justify-center rounded-2xl bg-gradient-to-br from-indigo-500 via-purple-600 to-pink-500 text-sm font-black text-white shadow-[0_0_16px_rgba(99,102,241,0.4)] border border-white/20">
                {userInitial ? userInitial : <Sparkles className="h-4 w-4" />}
              </div>
            )}
            {user?.is_premium && (
              <span
                aria-label={isRTL ? "حساب مميز" : "Premium account"}
                className="absolute -end-1 -top-1 flex h-3.5 w-3.5 items-center justify-center rounded-full bg-amber-500 text-[10px] font-bold leading-none text-slate-950 ring-2 ring-[#07090e]"
              >
                ★
              </span>
            )}
          </div>
          <div className="min-w-0">
            <h1 className="truncate text-sm font-extrabold tracking-tight text-white">
              {userGreeting}
            </h1>
            <p className="mt-0.5 truncate text-[10px] font-black uppercase tracking-[0.18em] bg-gradient-to-r from-indigo-400 via-purple-400 to-pink-400 bg-clip-text text-transparent">
              SubZone Store
            </p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          <Link
            href="/market/wallet"
            onClick={() => haptic.selection()}
            aria-label={isRTL ? "المحفظة والرصيد" : "Wallet and Balance"}
            className="flex h-8 items-center gap-1.5 rounded-full border border-white/10 bg-[#161a29] px-3 font-mono text-xs font-bold text-white transition-all hover:bg-white/[0.1] hover:border-white/20 active:scale-95 shadow-sm"
          >
            <span className="text-sm">👛</span>
            <span className="tabular-nums tracking-tight">{formatPrice(wallet?.balance ?? 0)}</span>
          </Link>

          <button
            type="button"
            onClick={() => {
              haptic.selection();
              setLang(lang === "ar" ? "en" : "ar");
            }}
            aria-label={lang === "ar" ? "Switch to English" : "التبديل إلى العربية"}
            className="flex h-8 items-center justify-center rounded-full border border-white/10 bg-white/[0.05] px-2.5 font-mono text-2xs font-bold uppercase text-slate-300 transition-all hover:bg-white/[0.1] hover:text-white active:scale-95 shadow-sm"
          >
            {lang === "ar" ? "EN" : "عربي"}
          </button>

          <button
            type="button"
            onClick={() => {
              haptic.selection();
              setCurrency(currency === "EGP" ? "USD" : "EGP");
            }}
            aria-label={
              currency === "EGP"
                ? isRTL
                  ? "التبديل إلى الدولار"
                  : "Switch to US dollars"
                : isRTL
                  ? "التبديل إلى الجنيه المصري"
                  : "Switch to Egyptian pounds"
            }
            className="flex h-8 items-center justify-center rounded-full border border-white/10 bg-white/[0.05] px-2.5 font-mono text-2xs font-bold uppercase text-slate-300 transition-all hover:bg-white/[0.1] hover:text-white active:scale-95 shadow-sm"
          >
            {currency}
          </button>
        </div>
      </header>

      {/* Categories & Compact Search Row */}
      <div className="flex items-center gap-1.5">
        <div
          role="group"
          aria-label={isRTL ? "تصفية حسب القسم" : "Filter by category"}
          className="no-scrollbar flex min-w-0 flex-1 items-center gap-1.5 overflow-x-auto py-0.5 text-xs font-medium"
        >
          <button
            type="button"
            onClick={() => {
              haptic.selection();
              setSelectedCategory(null);
            }}
            aria-pressed={selectedCategory === null}
            className={clsx(
              "flex h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-3 transition-all active:scale-95 text-xs",
              selectedCategory === null
                ? "bg-gradient-to-r from-primary to-primary-hover font-bold text-white shadow-md shadow-primary/25 border border-primary/30"
                : "border border-white/[0.07] bg-white/[0.04] text-slate-300 hover:bg-white/[0.08] hover:text-white"
            )}
          >
            <span>{t("all_categories")}</span>
            <span
              className={clsx(
                "rounded-full px-1.5 py-0.5 text-2xs font-semibold",
                selectedCategory === null
                  ? "bg-white/20 text-white"
                  : "bg-white/[0.06] text-slate-400"
              )}
            >
              {products.length}
            </span>
          </button>
          {categories.map((category) => {
            const isSelected = selectedCategory === category.id;
            return (
              <button
                key={category.id}
                type="button"
                onClick={() => {
                  haptic.selection();
                  setSelectedCategory(category.id);
                }}
                aria-pressed={isSelected}
                className={clsx(
                  "flex h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-3 transition-all active:scale-95 text-xs",
                  isSelected
                    ? "bg-gradient-to-r from-primary to-primary-hover font-bold text-white shadow-md shadow-primary/25 border border-primary/30"
                    : "border border-white/[0.07] bg-white/[0.04] text-slate-300 hover:bg-white/[0.08] hover:text-white"
                )}
              >
                <span>{category.name}</span>
                {category.products_count > 0 && (
                  <span
                    className={clsx(
                      "rounded-full px-1.5 py-0.5 text-2xs font-semibold",
                      isSelected
                        ? "bg-white/20 text-white"
                        : "bg-white/[0.06] text-slate-400"
                    )}
                  >
                    {category.products_count}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        {/* Compact Search Box Placed in Category Row */}
        <div
          className={clsx(
            "relative shrink-0 transition-all duration-300",
            searchQuery
              ? "w-40 sm:w-52"
              : "w-28 sm:w-36 focus-within:w-40 sm:focus-within:w-52"
          )}
        >
          <label htmlFor="catalog-search" className="sr-only">
            {isRTL ? "بحث" : "Search"}
          </label>
          <Search
            className="pointer-events-none absolute start-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400"
            aria-hidden="true"
          />
          <input
            id="catalog-search"
            type="search"
            value={searchQuery}
            onChange={(event) => setSearchQuery(event.target.value)}
            placeholder={isRTL ? "بحث..." : "Search..."}
            className="h-9 w-full rounded-xl border border-white/[0.08] bg-white/[0.04] backdrop-blur-md py-1.5 pe-7 ps-8 text-xs text-white placeholder:text-slate-400 focus:border-blue-500/60 focus:bg-white/[0.08] focus:outline-none focus:ring-2 focus:ring-blue-500/20 transition-all shadow-sm"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => {
                haptic.selection();
                setSearchQuery("");
              }}
              aria-label={isRTL ? "مسح البحث" : "Clear search"}
              className="absolute end-1 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-lg text-xs text-slate-400 transition-colors hover:text-white"
            >
              ✕
            </button>
          )}
        </div>
      </div>

      {!searchQuery && selectedCategory === null && featuredProducts.length > 0 && (
        <section
          aria-roledescription="carousel"
          aria-label={t("featured_products")}
          className="relative h-48 sm:h-52 w-full overflow-hidden rounded-[26px] border border-white/10 bg-black shadow-[0_12px_36px_rgba(0,0,0,0.6)]"
          onMouseEnter={() => {
            if (typeof window !== "undefined" && window.matchMedia?.("(hover: hover)").matches) {
              setIsPaused(true);
            }
          }}
          onMouseLeave={() => {
            if (typeof window !== "undefined" && window.matchMedia?.("(hover: hover)").matches) {
              setIsPaused(false);
            }
          }}
          onTouchStart={handleTouchStart}
          onTouchEnd={handleTouchEnd}
          onTouchCancel={handleTouchCancel}
        >
          {featuredProducts.map((product, index) => {
            const isCurrent = index === activeSlide;
            const inStock = product.in_stock && product.available_quantity > 0;
            const isSupportAssisted = product.purchase_mode === "SUPPORT_ASSISTED";
            const isSupportSoldOut = isSupportAssisted && product.support_purchase_status === "SOLD_OUT";

            return (
              <div
                key={product.id}
                inert={!isCurrent}
                aria-hidden={!isCurrent}
                className={clsx(
                  "absolute inset-0 transition-all duration-500 ease-out",
                  isCurrent
                    ? "z-10 translate-x-0 opacity-100"
                    : index < activeSlide
                      ? "pointer-events-none z-0 -translate-x-full opacity-0"
                      : "pointer-events-none z-0 translate-x-full opacity-0"
                )}
              >
                {/* Full cover artwork background (Verifier Bot style) */}
                <ProductCoverImage
                  src={getProductCoverUrl(product)}
                  alt={product.display_name}
                  label={product.display_name}
                  loading={isCurrent ? "eager" : "lazy"}
                  className="absolute inset-0 h-full w-full"
                  imageClassName="h-full w-full object-cover"
                />

                {/* Smooth cinematic dark gradients ensuring 100% text legibility */}
                <div className="absolute inset-0 bg-gradient-to-t from-black/95 via-black/50 to-black/10 pointer-events-none" />
                <div className="absolute inset-0 bg-gradient-to-r from-black/90 via-black/40 to-transparent pointer-events-none" />

                {/* Full-card click target */}
                <button
                  type="button"
                  tabIndex={-1}
                  aria-hidden="true"
                  onClick={() => handleOpenProduct(product)}
                  className="absolute inset-0 z-10 cursor-pointer"
                />

                {/* Top-left Live Stock Badge (Verifier Bot style) */}
                <div className="absolute start-3.5 top-3.5 z-20 pointer-events-none">
                  {(() => {
                    const qty = product.available_quantity ?? 0;
                    if (isSupportAssisted) {
                      if (isSupportSoldOut) {
                        return (
                          <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-black/50 backdrop-blur-md px-2.5 py-1 text-2xs font-bold text-rose-300 shadow-sm">
                            {t("support_purchase_sold_out")}
                          </span>
                        );
                      }
                      return (
                        <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-black/50 backdrop-blur-md px-2.5 py-1 text-2xs font-bold text-sky-200 shadow-sm">
                          {t("support_purchase_available")}
                        </span>
                      );
                    }
                    if (!inStock || qty <= 0) {
                      return (
                        <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-black/50 backdrop-blur-md px-2.5 py-1 text-2xs font-bold text-rose-300 shadow-sm transition-all">
                          <span className="h-1.5 w-1.5 rounded-full bg-rose-400" aria-hidden="true" />
                          {t("out_of_stock")}
                        </span>
                      );
                    }
                    if (qty <= 5) {
                      return (
                        <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-black/50 backdrop-blur-md px-2.5 py-1 text-2xs font-bold text-amber-300 shadow-sm transition-all">
                          <span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" aria-hidden="true" />
                          {qty} {isRTL ? "متبقي" : "left"}
                        </span>
                      );
                    }
                    if (qty <= 15) {
                      return (
                        <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-black/50 backdrop-blur-md px-2.5 py-1 text-2xs font-bold text-[#4a9eff] shadow-sm transition-all">
                          <span className="h-1.5 w-1.5 rounded-full bg-[#3b82f6]" aria-hidden="true" />
                          {qty} {isRTL ? "متبقي" : "left"}
                        </span>
                      );
                    }
                    return (
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-black/50 backdrop-blur-md px-2.5 py-1 text-2xs font-bold text-emerald-300 shadow-sm transition-all">
                        <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
                        {qty} {isRTL ? "متوفر" : "stock"}
                      </span>
                    );
                  })()}
                </div>

                {/* Bottom row: Today's Pick micro-title & product name on left, Buy now pill button on right */}
                <div className="absolute bottom-0 inset-x-0 z-20 flex items-end justify-between gap-3 p-4 sm:p-5">
                  <div className="min-w-0 flex-1 space-y-1">
                    <span className="block text-[11px] font-extrabold uppercase tracking-widest text-sky-400">
                      {t("todays_pick")}
                    </span>
                    <h2 dir="auto" className="line-clamp-2 text-start text-base sm:text-lg font-extrabold leading-tight text-white drop-shadow-md">
                      {product.display_name}
                    </h2>
                    {product.duration && (
                      <p dir="auto" className="text-start text-2xs font-semibold text-slate-300">
                        {product.duration}
                      </p>
                    )}
                  </div>

                  {/* Vibrant blue "Buy now · price" pill button (Verifier Bot signature) */}
                  <button
                    type="button"
                    onClick={() => handleOpenProduct(product)}
                    className="shrink-0 rounded-full bg-[#007aff] hover:bg-[#0069d9] active:scale-95 px-4 py-2 sm:px-5 sm:py-2.5 text-xs sm:text-sm font-bold text-white shadow-lg shadow-[#007aff]/35 transition-all whitespace-nowrap"
                  >
                    {!inStock
                      ? t("out_of_stock")
                      : `${isRTL ? "شراء الآن" : "Buy now"} · ${formatPrice(product.price, product.price_usdt)}`}
                  </button>
                </div>
              </div>
            );
          })}

          {/* Segmented Indicators in top-right corner (Verifier Bot style) */}
          {featuredProducts.length > 1 && (
            <div
              role="tablist"
              aria-label={t("featured_products")}
              className="absolute end-3.5 top-3.5 z-30 flex items-center gap-1.5 rounded-full border border-white/15 bg-black/40 backdrop-blur-md px-2.5 py-1 shadow-sm"
            >
              {featuredProducts.map((_, dotIndex) => (
                <button
                  key={dotIndex}
                  type="button"
                  role="tab"
                  onClick={(event) => {
                    event.stopPropagation();
                    haptic.selection();
                    setCurrentSlide(dotIndex);
                  }}
                  aria-label={`${isRTL ? "شريحة" : "Slide"} ${dotIndex + 1}`}
                  aria-selected={dotIndex === activeSlide}
                  className="flex h-3 items-center justify-center py-0.5"
                >
                  <span
                    className={clsx(
                      "h-1.5 rounded-full transition-all duration-500 ease-out",
                      dotIndex === activeSlide
                        ? "w-4 bg-blue-500 shadow-[0_0_8px_rgba(59,130,246,0.8)]"
                        : "w-1.5 bg-white/40 hover:bg-white/60"
                    )}
                  />
                </button>
              ))}
            </div>
          )}
        </section>
      )}

      <div className="py-2 text-center">
        <h2 className="text-2xl sm:text-3xl font-bold tracking-tight text-white/95">
          {isRTL ? "جميع المنتجات" : "All products"}
        </h2>
      </div>

      {loading ? (
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("loading_products")}</span>
          <div className="grid grid-cols-2 gap-2.5 sm:gap-3">
            {Array.from({ length: 4 }).map((_, index) => (
              <div
                key={index}
                aria-hidden="true"
                className="animate-pulse overflow-hidden rounded-[22px] border border-white/[0.07] bg-[#121622]"
              >
                <div className="h-32 sm:h-36 bg-[#181d2c]/80" />
                <div className="space-y-2 p-3 sm:p-3.5">
                  <div className="h-2.5 w-2/3 rounded bg-slate-800" />
                  <div className="h-3.5 w-full rounded bg-slate-800" />
                  <div className="h-3.5 w-4/5 rounded bg-slate-800" />
                  <div className="flex items-center justify-between border-t border-white/[0.05] pt-2">
                    <div className="h-4 w-1/3 rounded bg-[#1e293b]" />
                    <div className="h-4 w-1/4 rounded-full bg-[#1e293b]" />
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : loadError ? (
        <div className="flex flex-col items-center justify-center space-y-3 rounded-2xl border border-rose-500/20 bg-slate-900/40 p-6 text-center">
          <AlertCircle className="h-9 w-9 text-rose-400" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-white">{t("products_load_failed")}</h3>
          <p className="max-w-xs text-xs leading-relaxed text-slate-400">
            {t("products_load_failed_hint")}
          </p>
          <button
            type="button"
            onClick={() => {
              haptic.selection();
              setReloadToken((value) => value + 1);
            }}
            className="inline-flex min-h-11 items-center gap-1.5 rounded-xl bg-primary px-4 text-xs font-bold text-primary-foreground hover:bg-primary-hover"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            {t("retry")}
          </button>
        </div>
      ) : filteredProducts.length === 0 ? (
        <div className="flex flex-col items-center justify-center space-y-3 rounded-2xl border border-slate-800/80 bg-slate-900/40 p-6 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-slate-800/60 text-slate-500">
            <ShoppingBag className="h-6 w-6" aria-hidden="true" />
          </div>
          <h3 className="text-sm font-semibold text-white">{t("no_products")}</h3>
          <p className="max-w-xs text-xs leading-relaxed text-slate-400">{t("no_products_hint")}</p>
          {(searchQuery || selectedCategory !== null) && (
            <button
              type="button"
              onClick={() => {
                setSearchQuery("");
                setSelectedCategory(null);
              }}
              className="min-h-11 rounded-xl border border-slate-700 px-4 text-xs font-semibold text-slate-200 hover:bg-slate-800"
            >
              {t("all_categories")}
            </button>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-2.5 sm:gap-3">
          {filteredProducts.map((product) => {
            const isInvite = product.is_team_invite;
            const isSupportAssisted = product.purchase_mode === "SUPPORT_ASSISTED";
            const isSupportSoldOut = isSupportAssisted && product.support_purchase_status === "SOLD_OUT";

            return (
              <button
                key={product.id}
                type="button"
                onClick={() => handleOpenProduct(product)}
                aria-haspopup="dialog"
                className="group flex w-full flex-col justify-between overflow-hidden rounded-[22px] border border-white/[0.07] bg-[#121622] shadow-lg shadow-black/40 text-start transition-all duration-300 hover:border-white/20 active:scale-[0.98]"
              >
                <div className="relative h-32 sm:h-36 w-full overflow-hidden rounded-t-[22px] bg-[#181d2c] flex items-center justify-center">
                  <ProductCoverImage
                    src={getProductCoverUrl(product)}
                    alt={product.display_name}
                    label={product.display_name}
                    className="h-full w-full"
                    imageClassName="h-full w-full object-cover transition-transform duration-500 ease-out group-hover:scale-105"
                  />
                  <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-[#121622] via-transparent to-black/20" />

                  {/* Badges on image top-left (Verifier Bot style) */}
                  <div className="absolute start-2 top-2 z-10 flex flex-wrap items-center gap-1">
                    {product.is_featured && (
                      <span className="inline-flex items-center gap-0.5 rounded-full bg-[#eb3d3d] px-2.5 py-0.5 text-[10px] font-black text-white shadow-sm">
                        ✦ {t("hot")}
                      </span>
                    )}
                    <span
                      title={isSupportAssisted ? t("support_purchase_method") : isInvite ? t("team_invite") : t("instant_delivery")}
                      className={`inline-flex items-center gap-0.5 rounded-full px-2 py-0.5 text-[10px] font-bold text-white shadow-sm ${isSupportAssisted ? "bg-sky-600" : "bg-emerald-600"}`}
                    >
                      {isSupportAssisted
                        ? isRTL ? "عبر الدعم" : "Support"
                        : `✓ ${isInvite ? (isRTL ? "دعوة" : "Invite") : isRTL ? "فوري" : "Instant"}`}
                    </span>
                  </div>

                  {/* Subtle circular chevron button in top-right corner (Verifier Bot style) */}
                  <div className="absolute end-2 top-2 z-10">
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-black/40 backdrop-blur-md text-white/70 shadow-sm transition-transform duration-200 group-hover:translate-x-0.5">
                      <ChevronRight className={clsx("h-3.5 w-3.5", isRTL && "rotate-180")} aria-hidden="true" />
                    </span>
                  </div>
                </div>

                <div className="flex flex-1 flex-col justify-between space-y-2 p-3 sm:p-3.5">
                  <div className="space-y-1">
                    <p dir="auto" className="truncate text-start text-[10px] font-bold tracking-wider uppercase text-zinc-400">
                      {product.category_name || t("all_categories")}
                      {product.duration ? ` · ${product.duration}` : ""}
                    </p>
                    <h3 dir="auto" className="line-clamp-2 min-h-[2.4rem] text-start text-xs sm:text-sm font-bold leading-snug text-white transition-colors group-hover:text-blue-300">
                      {product.display_name}
                    </h3>
                  </div>

                  <div className={clsx(
                    "border-t border-white/[0.05] pt-2",
                    isSupportAssisted
                      ? "flex flex-col items-start gap-1.5"
                      : "flex items-end justify-between gap-1"
                  )}>
                    <div className={clsx("min-w-0", isSupportAssisted && "w-full")}>
                      {isSupportAssisted && (
                        <span className="mb-0.5 block text-2xs font-semibold text-sky-300">
                          {t("support_price_estimate")}
                        </span>
                      )}
                      <div className="flex min-w-0 flex-wrap items-baseline gap-1">
                        <span className="text-base sm:text-lg font-black tabular-nums tracking-tight text-[#2f80ed]">
                          {formatPrice(product.price, product.price_usdt)}
                        </span>
                        {!isSupportAssisted && product.original_price && parseFloat(product.original_price) > 0 && (
                          <span className="whitespace-nowrap text-2xs tabular-nums text-zinc-500 line-through">
                            {formatPrice(product.original_price)}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className={isSupportAssisted ? "max-w-full" : "shrink-0"}>
                      {(() => {
                        const qty = product.available_quantity ?? 0;
                        if (isSupportAssisted) {
                          if (isSupportSoldOut) {
                            return (
                              <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-2xs font-bold text-rose-300">
                                {t("support_purchase_sold_out")}
                              </span>
                            );
                          }
                          return (
                            <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-2xs font-bold text-sky-200">
                              {t("support_purchase_available")}
                            </span>
                          );
                        }
                        if (!product.in_stock || qty <= 0) {
                          return (
                            <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-2xs font-bold text-rose-300">
                              <span className="h-1.5 w-1.5 rounded-full bg-rose-400" aria-hidden="true" />
                              {t("out_of_stock")}
                            </span>
                          );
                        }
                        if (qty <= 5) {
                          return (
                            <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/35 bg-amber-500/15 px-2 py-0.5 text-2xs font-bold text-amber-300">
                              <span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" aria-hidden="true" />
                              {qty} {isRTL ? "متبقي" : "left"}
                            </span>
                          );
                        }
                        if (qty <= 15) {
                          return (
                            <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-2xs font-bold text-[#4a9eff]">
                              <span className="h-1.5 w-1.5 rounded-full bg-[#3b82f6]" aria-hidden="true" />
                              {qty} {isRTL ? "متبقي" : "left"}
                            </span>
                          );
                        }
                        return (
                          <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-2xs font-bold text-emerald-300">
                            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
                            {qty} {isRTL ? "متوفر" : "stock"}
                          </span>
                        );
                      })()}
                    </div>
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      )}

      <ProductDrawer
        product={drawerProduct}
        isOpen={isDrawerOpen}
        onClose={() => setIsDrawerOpen(false)}
        onProceedToCheckout={handleProceedToCheckout}
      />

      <CheckoutModal
        isOpen={isCheckoutOpen}
        onClose={() => setIsCheckoutOpen(false)}
        plan={checkoutPlan}
      />

      <PaymentGuideModal
        isOpen={isPaymentGuideOpen}
        onClose={() => {
          /* Guide is opened from checkout in a future entry point. */
        }}
      />
    </div>
  );
}
