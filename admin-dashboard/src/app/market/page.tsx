"use client";

import React, { useState, useEffect, useMemo } from "react";
import { getMarketCategories, getMarketProducts } from "@/lib/api/market";
import { MarketCategory, MarketProduct } from "@/types/market";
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
  Pause,
  Play,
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
    () => products.filter((product) => product.is_featured),
    [products]
  );

  const [currentSlide, setCurrentSlide] = useState(0);
  const activeSlide =
    featuredProducts.length > 0 ? currentSlide % featuredProducts.length : 0;
  const [isPaused, setIsPaused] = useState(false);
  const [isUserPaused, setIsUserPaused] = useState(false);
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
    if (
      featuredProducts.length <= 1 ||
      isPaused ||
      isUserPaused ||
      prefersReducedMotion
    ) {
      return;
    }
    const interval = window.setInterval(() => {
      setCurrentSlide((previous) => (previous + 1) % featuredProducts.length);
    }, 4200);
    return () => window.clearInterval(interval);
  }, [
    featuredProducts.length,
    isPaused,
    isUserPaused,
    prefersReducedMotion,
  ]);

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
              <div className="h-9 w-9 overflow-hidden rounded-xl border border-white/10 bg-slate-800">
                <img
                  src={user.photo_url}
                  alt={user?.first_name || (isRTL ? "صورة الحساب" : "Profile")}
                  className="h-full w-full object-cover"
                  onError={() => setAvatarFailed(true)}
                />
              </div>
            ) : (
              <div className="flex h-9 w-9 select-none items-center justify-center rounded-xl bg-gradient-to-br from-primary to-primary-hover text-sm font-extrabold text-white">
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
            <p className="mt-0.5 truncate text-2xs font-bold uppercase tracking-[0.16em] text-slate-500">
              SubZone Store
            </p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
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

      <div className="relative">
        <label htmlFor="catalog-search" className="sr-only">
          {t("search")}
        </label>
        <Search
          className="pointer-events-none absolute start-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400"
          aria-hidden="true"
        />
        <input
          id="catalog-search"
          type="search"
          value={searchQuery}
          onChange={(event) => setSearchQuery(event.target.value)}
          placeholder={t("search_placeholder")}
          className="h-11 w-full rounded-2xl border border-white/[0.08] bg-white/[0.03] backdrop-blur-xl py-2.5 pe-11 ps-10 text-sm text-white placeholder:text-slate-400 focus:border-primary/60 focus:bg-white/[0.06] focus:outline-none focus:ring-4 focus:ring-primary/15 transition-all shadow-inner shadow-black/20"
        />
        {searchQuery && (
          <button
            type="button"
            onClick={() => setSearchQuery("")}
            aria-label={t("clear_search")}
            className="absolute end-1 top-1/2 flex h-9 w-9 -translate-y-1/2 items-center justify-center rounded-lg text-sm text-slate-400 transition-colors hover:text-white"
          >
            ✕
          </button>
        )}
      </div>

      <div className="relative">
        <div
          role="group"
          aria-label={isRTL ? "تصفية حسب القسم" : "Filter by category"}
          className="no-scrollbar flex items-center gap-1.5 overflow-x-auto pb-1 text-xs font-medium"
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
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 end-0 w-8 bg-gradient-to-l from-[#06080d] to-transparent"
        />
      </div>

      {!searchQuery && selectedCategory === null && featuredProducts.length > 0 && (
        <section
          aria-roledescription="carousel"
          aria-label={t("featured_products")}
          className="relative min-h-[196px] sm:min-h-[204px] w-full overflow-hidden rounded-2xl sm:rounded-3xl border border-white/[0.1] bg-gradient-to-br from-slate-900/95 via-[#0d121f] to-[#070a12] shadow-xl shadow-black/40 backdrop-blur-md"
          onMouseEnter={() => setIsPaused(true)}
          onMouseLeave={() => setIsPaused(false)}
          onFocusCapture={() => setIsPaused(true)}
          onBlurCapture={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
              setIsPaused(false);
            }
          }}
          onTouchStart={handleTouchStart}
          onTouchEnd={handleTouchEnd}
        >
          {featuredProducts.map((product, index) => {
            const isCurrent = index === activeSlide;
            const inStock = product.in_stock && product.available_quantity > 0;

            return (
              <div
                key={product.id}
                inert={!isCurrent}
                aria-hidden={!isCurrent}
                className={clsx(
                  "absolute inset-0 flex flex-col justify-between p-4 sm:p-5 transition-all duration-500 ease-out",
                  isCurrent
                    ? "z-10 translate-x-0 opacity-100"
                    : index < activeSlide
                      ? "pointer-events-none z-0 -translate-x-full opacity-0"
                      : "pointer-events-none z-0 translate-x-full opacity-0"
                )}
              >
                {/* Product artwork positioned with smooth fade, preventing text collision */}
                <div className="pointer-events-none absolute inset-0 z-0 overflow-hidden">
                  <div
                    className={clsx(
                      "absolute top-0 bottom-0 w-3/5 sm:w-1/2 opacity-70 sm:opacity-85",
                      isRTL ? "start-0" : "end-0"
                    )}
                  >
                    <ProductCoverImage
                      src={getProductCoverUrl(product)}
                      alt={product.display_name}
                      label={product.display_name}
                      loading={isCurrent ? "eager" : "lazy"}
                      className="h-full w-full"
                      imageClassName="h-full w-full object-cover"
                    />
                    <div
                      className={clsx(
                        "absolute inset-0",
                        isRTL
                          ? "bg-gradient-to-l from-[#0d121f] via-[#0d121f]/75 to-transparent"
                          : "bg-gradient-to-r from-[#0d121f] via-[#0d121f]/75 to-transparent"
                      )}
                    />
                  </div>
                  <div className="absolute inset-0 bg-gradient-to-t from-[#080b13] via-[#0d121f]/80 to-transparent" />
                </div>

                <button
                  type="button"
                  tabIndex={-1}
                  aria-hidden="true"
                  onClick={() => handleOpenProduct(product)}
                  className="absolute inset-0 z-10 cursor-pointer"
                />

                <div className="pointer-events-none relative z-20 flex items-start justify-between gap-2 pe-16">
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-primary/30 bg-primary/20 px-2.5 py-1 text-[10px] font-extrabold uppercase tracking-wider text-indigo-300 backdrop-blur-md shadow-sm">
                    <Sparkles className="h-3 w-3 text-primary" aria-hidden="true" />
                    {t("todays_pick")}
                  </span>
                </div>

                <div className="pointer-events-none relative z-20 my-auto max-w-[78%] space-y-1">
                  <h2 className="line-clamp-2 text-base sm:text-lg font-black leading-snug text-white drop-shadow-sm">
                    {product.display_name}
                  </h2>
                  <p className="text-xs font-semibold text-indigo-300">
                    {product.duration ||
                      (product.is_team_invite ? t("team_invite") : t("instant_delivery"))}
                  </p>
                  <div className="flex flex-wrap items-baseline gap-2 pt-0.5">
                    <span className="text-base sm:text-lg font-extrabold tabular-nums text-white">
                      {formatPrice(product.price, product.price_usdt)}
                    </span>
                    {product.original_price && parseFloat(product.original_price) > 0 && (
                      <span className="text-2xs font-normal tabular-nums text-slate-400 line-through">
                        {formatPrice(product.original_price)}
                      </span>
                    )}
                  </div>
                </div>

                <div className="relative z-20 flex items-center justify-between gap-2 pt-1">
                  {!inStock ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-black/60 px-2.5 py-1 text-2xs font-semibold text-rose-300 backdrop-blur-md">
                      <span className="h-1.5 w-1.5 rounded-full bg-rose-400" aria-hidden="true" />
                      {t("out_of_stock")}
                    </span>
                  ) : product.available_quantity <= 10 ? (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/35 bg-black/60 px-2.5 py-1 text-2xs font-semibold text-amber-300 backdrop-blur-md">
                      <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden="true" />
                      {product.available_quantity} {isRTL ? "متبقي" : "left"}
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-black/60 px-2.5 py-1 text-2xs font-semibold text-emerald-300 backdrop-blur-md">
                      <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
                      {product.available_quantity} {isRTL ? "متوفر" : "in stock"}
                    </span>
                  )}

                  <button
                    type="button"
                    onClick={() => handleOpenProduct(product)}
                    className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-gradient-to-r from-primary to-primary-hover px-3.5 text-xs font-bold text-white shadow-md shadow-primary/25 transition-all hover:shadow-primary/40 active:scale-95"
                  >
                    {t("view_deal")}
                    <NextArrow className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              </div>
            );
          })}

          {featuredProducts.length > 1 && (
            <div className="absolute end-3 top-3 z-30 flex items-center gap-0.5 rounded-full border border-white/10 bg-black/45 backdrop-blur-md p-1 shadow-sm">
              <button
                type="button"
                onClick={() => {
                  haptic.selection();
                  setIsUserPaused((value) => !value);
                }}
                aria-label={isUserPaused ? t("resume_autoplay") : t("pause_autoplay")}
                aria-pressed={isUserPaused}
                className="flex h-7 w-7 items-center justify-center rounded-full text-slate-300 transition-colors hover:bg-white/10 hover:text-white"
              >
                {isUserPaused ? (
                  <Play className="h-3 w-3" aria-hidden="true" />
                ) : (
                  <Pause className="h-3 w-3" aria-hidden="true" />
                )}
              </button>
              <div role="group" aria-label={t("featured_products")} className="flex items-center px-1">
                {featuredProducts.map((_, dotIndex) => (
                  <button
                    key={dotIndex}
                    type="button"
                    onClick={() => {
                      haptic.selection();
                      setCurrentSlide(dotIndex);
                    }}
                    aria-label={`${isRTL ? "شريحة" : "Slide"} ${dotIndex + 1}`}
                    aria-current={dotIndex === activeSlide ? "true" : undefined}
                    className="flex h-6 w-5 items-center justify-center"
                  >
                    <span
                      className={clsx(
                        "h-1.5 rounded-full transition-all duration-300",
                        dotIndex === activeSlide
                          ? "w-4 bg-primary shadow-sm shadow-primary/50"
                          : "w-1.5 bg-white/35"
                      )}
                    />
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      <div className="flex items-center justify-between gap-3 pt-1">
        <h2 className="text-base sm:text-lg font-extrabold tracking-tight text-white">
          {isRTL ? "جميع المنتجات" : "All products"}
        </h2>
        <span className="shrink-0 rounded-full border border-white/[0.08] bg-white/[0.04] px-2.5 py-0.5 text-2xs font-semibold text-slate-400">
          {productCount}
        </span>
      </div>

      {loading ? (
        <div role="status" aria-live="polite">
          <span className="sr-only">{t("loading_products")}</span>
          <div className="grid grid-cols-2 gap-2.5 sm:gap-3">
            {Array.from({ length: 4 }).map((_, index) => (
              <div
                key={index}
                aria-hidden="true"
                className="animate-pulse overflow-hidden rounded-2xl border border-white/[0.08] bg-white/[0.03]"
              >
                <div className="h-26 bg-slate-800/60 sm:h-30" />
                <div className="space-y-2 p-2.5 sm:p-3">
                  <div className="h-2.5 w-2/3 rounded bg-slate-800" />
                  <div className="h-3 w-full rounded bg-slate-800" />
                  <div className="h-3 w-4/5 rounded bg-slate-800" />
                  <div className="h-7 border-t border-white/[0.06] pt-2">
                    <div className="h-3 w-1/2 rounded bg-slate-800" />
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

            return (
              <button
                key={product.id}
                type="button"
                onClick={() => handleOpenProduct(product)}
                aria-haspopup="dialog"
                className="group flex w-full flex-col justify-between overflow-hidden rounded-2xl border border-white/[0.08] bg-gradient-to-b from-white/[0.05] via-white/[0.02] to-transparent backdrop-blur-md shadow-lg shadow-black/20 text-start transition-all duration-300 hover:border-primary/50 hover:shadow-xl hover:shadow-primary/10 active:scale-[0.98]"
              >
                <div className="relative h-26 w-full overflow-hidden rounded-t-2xl bg-slate-950/70 sm:h-30">
                  <ProductCoverImage
                    src={getProductCoverUrl(product)}
                    alt={product.display_name}
                    label={product.display_name}
                    className="h-full w-full"
                    imageClassName="transition-transform duration-500 ease-out group-hover:scale-105"
                  />
                  <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-[#080b13] via-transparent to-black/25" />

                  {product.is_featured && (
                    <div className="absolute start-2 top-2 z-10">
                      <span className="inline-flex items-center gap-0.5 rounded-md bg-gradient-to-r from-amber-500 to-amber-600 px-1.5 py-0.5 text-[10px] font-extrabold text-slate-950 shadow-sm">
                        <Sparkles className="h-3 w-3" aria-hidden="true" />
                        {t("hot")}
                      </span>
                    </div>
                  )}

                  <div className="absolute end-2 top-2 z-10">
                    <span
                      title={isInvite ? t("team_invite") : t("instant_delivery")}
                      className={clsx(
                        "rounded-full px-2 py-0.5 text-[10px] font-bold backdrop-blur-md border border-white/15",
                        isInvite ? "bg-amber-600/90 text-white" : "bg-primary/90 text-white"
                      )}
                    >
                      {isInvite ? (isRTL ? "دعوة" : "Invite") : isRTL ? "فوري" : "Instant"}
                    </span>
                  </div>
                </div>

                <div className="flex flex-1 flex-col justify-between space-y-2 p-2.5 sm:p-3">
                  <div className="space-y-1">
                    <p className="truncate text-[10px] font-semibold tracking-wide uppercase text-indigo-400/90">
                      {product.category_name || t("all_categories")}
                      {product.duration ? ` · ${product.duration}` : ""}
                    </p>
                    <h3 className="line-clamp-2 min-h-[2.25rem] text-xs sm:text-sm font-bold leading-snug text-white transition-colors group-hover:text-primary">
                      {product.display_name}
                    </h3>
                  </div>

                  <div className="flex flex-wrap items-end justify-between gap-1 border-t border-white/[0.06] pt-2">
                    <div className="flex shrink-0 flex-wrap items-baseline gap-1">
                      <span className="text-sm sm:text-base font-extrabold tabular-nums text-white">
                        {formatPrice(product.price, product.price_usdt)}
                      </span>
                      {product.original_price && parseFloat(product.original_price) > 0 && (
                        <span className="text-2xs tabular-nums text-slate-500 line-through">
                          {formatPrice(product.original_price)}
                        </span>
                      )}
                    </div>

                    <div className="shrink-0">
                      {!product.in_stock || product.available_quantity <= 0 ? (
                        <span className="inline-flex items-center gap-1 rounded-md border border-rose-500/20 bg-rose-500/10 px-1.5 py-0.5 text-2xs font-medium text-rose-400">
                          <span className="h-1.5 w-1.5 rounded-full bg-rose-400" aria-hidden="true" />
                          {t("out_of_stock")}
                        </span>
                      ) : product.available_quantity <= 10 ? (
                        <span className="inline-flex items-center gap-1 rounded-md border border-amber-500/25 bg-amber-500/10 px-1.5 py-0.5 text-2xs font-semibold text-amber-300">
                          <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden="true" />
                          {product.available_quantity} {isRTL ? "متبقي" : "left"}
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded-md border border-emerald-500/20 bg-emerald-500/10 px-1.5 py-0.5 text-2xs font-medium text-emerald-400">
                          <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
                          {product.available_quantity} {isRTL ? "متوفر" : "in stock"}
                        </span>
                      )}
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
