"use client";

import React, { useState, useEffect, useMemo } from "react";
import { getMarketCategories, getMarketProducts } from "@/lib/api/market";
import { MarketCategory, MarketProduct } from "@/types/market";
import { useTelegram } from "@/context/TelegramContext";
import { ProductDrawer } from "@/components/market/ProductDrawer";
import { CheckoutModal } from "@/components/market/CheckoutModal";
import { getProductCoverUrl } from "@/lib/marketImages";
import {
  Search,
  Sparkles,
  Zap,
  Users,
  Clock,
  ShieldCheck,
  Loader2,
  Tag,
  ArrowRight,
  ArrowLeft,
  ShoppingBag,
  ShoppingCart,
  Check,
  Wallet,
} from "lucide-react";
import clsx from "clsx";
import { PaymentGuideModal } from "@/components/market/PaymentGuideModal";

function formatDisplayPrice(val: string | number | null | undefined): string {
  if (val === null || val === undefined) return "0";
  const num = parseFloat(String(val));
  if (isNaN(num)) return "0";
  return num % 1 === 0 ? num.toFixed(0) : num.toFixed(2);
}

export default function MarketHomePage() {
  const { t, user, isRTL, haptic, lang, setLang, currency, setCurrency, formatPrice, isReady } = useTelegram();

  const [categories, setCategories] = useState<MarketCategory[]>([]);
  const [products, setProducts] = useState<MarketProduct[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedCategory, setSelectedCategory] = useState<number | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [avatarFailed, setAvatarFailed] = useState(false);

  // Drawer and Checkout Modal states
  const [drawerProduct, setDrawerProduct] = useState<MarketProduct | null>(null);
  const [isDrawerOpen, setIsDrawerOpen] = useState(false);
  const [isPaymentGuideOpen, setIsPaymentGuideOpen] = useState(false);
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
    if (!isReady) return; // Fix CRASH-5: wait for auth before fetching
    async function loadCatalog() {
      try {
        setLoading(true);
        const [cats, prods] = await Promise.all([
          getMarketCategories(),
          getMarketProducts(),
        ]);
        setCategories(cats);
        setProducts(prods);
      } catch (err) {
        console.error("Failed to load marketplace catalog:", err);
      } finally {
        setLoading(false);
      }
    }
    loadCatalog();
  }, [isReady]);

  // Auto-open product drawer if product_id is specified in deep link or Telegram WebApp start_param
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
        const tg = (window as unknown as { Telegram?: { WebApp?: any } }).Telegram?.WebApp;
        if (tg?.initDataUnsafe?.start_param) {
          targetIdRaw = tg.initDataUnsafe.start_param;
        }
      }

      if (targetIdRaw) {
        const cleanIdStr = targetIdRaw.replace(/^(prod_|product_)/i, "");
        const targetId = parseInt(cleanIdStr, 10);
        if (!isNaN(targetId) && targetId > 0) {
          const found = products.find((p) => p.id === targetId);
          if (found) {
            hasAutoOpenedRef.current = true;
            setDrawerProduct(found);
            setIsDrawerOpen(true);
          }
        }
      }
    } catch (err) {
      console.warn("Failed to auto-open product from deep link:", err);
    }
  }, [products, loading]);

  const filteredProducts = useMemo(() => {
    const list = products.filter((p) => {
      const matchCategory =
        selectedCategory === null || p.category_id === selectedCategory;
      const term = searchQuery.toLowerCase().trim();
      const matchSearch =
        !term ||
        p.display_name.toLowerCase().includes(term) ||
        (p.description && p.description.toLowerCase().includes(term)) ||
        (p.category_name && p.category_name.toLowerCase().includes(term));
      return matchCategory && matchSearch;
    });

    // Stably demote sold-out products while preserving display_order
    return [...list].sort((a, b) => {
      const aInStock = a.in_stock && a.available_quantity > 0 ? 0 : 1;
      const bInStock = b.in_stock && b.available_quantity > 0 ? 0 : 1;
      return aInStock - bInStock;
    });
  }, [products, selectedCategory, searchQuery]);

  // Featured Hero "Today's Pick" (strictly admin-selected products with is_featured === true)
  const featuredProducts = useMemo(() => {
    return products.filter((p) => p.is_featured);
  }, [products]);

  const [currentSlide, setCurrentSlide] = useState(0);
  const [isPaused, setIsPaused] = useState(false);
  const touchStartXRef = React.useRef<number | null>(null);

  // Auto-slide every 4.2 seconds
  useEffect(() => {
    if (featuredProducts.length <= 1 || isPaused) return;
    const interval = setInterval(() => {
      setCurrentSlide((prev) => (prev + 1) % featuredProducts.length);
    }, 4200);
    return () => clearInterval(interval);
  }, [featuredProducts.length, isPaused]);

  // Touch swipe gesture support for mobile
  const handleTouchStart = (e: React.TouchEvent) => {
    touchStartXRef.current = e.touches[0].clientX;
    setIsPaused(true);
  };

  const handleTouchEnd = (e: React.TouchEvent) => {
    if (touchStartXRef.current !== null) {
      const diff = touchStartXRef.current - e.changedTouches[0].clientX;
      if (Math.abs(diff) > 40) {
        haptic.selection();
        if (diff > 0) {
          setCurrentSlide((prev) => (prev + 1) % featuredProducts.length);
        } else {
          setCurrentSlide((prev) => (prev - 1 + featuredProducts.length) % featuredProducts.length);
        }
      }
    }
    touchStartXRef.current = null;
    setIsPaused(false);
  };

  const [activeCardId, setActiveCardId] = useState<number | null>(null);

  const handleOpenProduct = (product: MarketProduct) => {
    haptic.selection();
    setActiveCardId(product.id);
    setDrawerProduct(product);
    setIsDrawerOpen(true);
    setTimeout(() => setActiveCardId(null), 350);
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
      {/* Top Header */}
      <header className="flex items-center justify-between py-1">
        <div className="flex items-center gap-2.5">
          <div className="relative shrink-0">
            {user?.photo_url && !avatarFailed ? (
              <div className="w-9 h-9 rounded-xl overflow-hidden shadow-md shadow-indigo-500/20 border border-white/10 bg-slate-800">
                <img
                  src={user.photo_url}
                  alt={user?.first_name || "User Avatar"}
                  className="w-full h-full object-cover"
                  onError={() => setAvatarFailed(true)}
                />
              </div>
            ) : (
              <div className="w-9 h-9 rounded-xl bg-gradient-to-tr from-indigo-600 via-purple-600 to-pink-500 flex items-center justify-center text-white font-extrabold text-sm shadow-md shadow-indigo-500/20 select-none">
                {userInitial ? userInitial : <Sparkles className="w-4 h-4" />}
              </div>
            )}
            {user?.is_premium && (
              <span className="absolute -top-1 -right-1 w-3.5 h-3.5 rounded-full bg-amber-500 text-[8px] text-slate-950 font-bold flex items-center justify-center ring-2 ring-slate-900">
                ★
              </span>
            )}
          </div>
          <div className="min-w-0">
            <h1 className="font-extrabold text-sm tracking-tight text-white flex items-center gap-1.5 truncate">
              <span>{userGreeting}</span>
            </h1>
            <div className="flex items-center gap-1.5 mt-0.5">
              <span className="text-[11px] font-bold text-slate-300 tracking-tight">SUBZONE</span>
              <span className="text-[9px] uppercase font-bold tracking-widest px-1.5 py-0.5 rounded bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 leading-none">
                STORE
              </span>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              haptic.selection();
              setLang(lang === "ar" ? "en" : "ar");
            }}
            className="px-2.5 py-1 rounded-full text-[11px] font-mono font-bold bg-slate-800/80 hover:bg-slate-700 text-slate-300 hover:text-white border border-white/10 transition-colors uppercase shadow-sm"
            title="Switch Language"
          >
            {lang === "ar" ? "EN" : "عربي"}
          </button>

          {/* Currency Switcher: [ EGP | USD ] */}
          <div className="flex items-center bg-slate-800/80 rounded-full p-0.5 border border-white/10 text-[10px] font-mono font-bold shadow-sm">
            <button
              type="button"
              onClick={() => {
                haptic.selection();
                setCurrency("EGP");
              }}
              className={clsx(
                "px-2 py-0.5 rounded-full transition-colors",
                currency === "EGP" ? "bg-indigo-600 text-white shadow-sm" : "text-slate-400 hover:text-slate-200"
              )}
              title="EGP Currency"
            >
              EGP
            </button>
            <button
              type="button"
              onClick={() => {
                haptic.selection();
                setCurrency("USD");
              }}
              className={clsx(
                "px-2 py-0.5 rounded-full transition-colors",
                currency === "USD" ? "bg-emerald-600 text-white shadow-sm" : "text-slate-400 hover:text-slate-200"
              )}
              title="USD Currency"
            >
              USD
            </button>
          </div>

          <div className="hidden xs:flex items-center gap-1 text-[11px] text-emerald-400 bg-emerald-500/10 px-2.5 py-1 rounded-full border border-emerald-500/20">
            <ShieldCheck className="w-3.5 h-3.5" />
            <span>{isRTL ? "معتمد" : "Verified"}</span>
          </div>
        </div>
      </header>

      {/* Search Input */}
      <div className="relative">
        <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-500" />
        <input
          type="text"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder={t("search_placeholder")}
          className="w-full pl-10 pr-4 py-2.5 bg-[#0e1320] border border-slate-800/90 rounded-xl text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-all shadow-inner"
        />
        {searchQuery && (
          <button
            onClick={() => setSearchQuery("")}
            className="absolute right-3 top-1/2 -translate-y-1/2 text-xs text-slate-500 hover:text-white"
          >
            ✕
          </button>
        )}
      </div>

      {/* Category Pills Bar */}
      <div className="flex items-center gap-2 overflow-x-auto pb-1 no-scrollbar text-xs font-medium">
        <button
          onClick={() => {
            haptic.selection();
            setSelectedCategory(null);
          }}
          className={clsx(
            "px-3.5 py-1.5 rounded-xl whitespace-nowrap transition-all flex items-center gap-1.5",
            selectedCategory === null
              ? "bg-indigo-600 text-white font-semibold shadow-md shadow-indigo-600/30"
              : "bg-[#0e1320] text-slate-400 border border-slate-800 hover:text-slate-200"
          )}
        >
          <span>{t("all_categories")}</span>
          <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-slate-800 text-slate-300">
            {products.length}
          </span>
        </button>
        {categories.map((cat) => (
          <button
            key={cat.id}
            onClick={() => {
              haptic.selection();
              setSelectedCategory(cat.id);
            }}
            className={clsx(
              "px-3.5 py-1.5 rounded-xl whitespace-nowrap transition-all flex items-center gap-1.5",
              selectedCategory === cat.id
                ? "bg-indigo-600 text-white font-semibold shadow-md shadow-indigo-600/30"
                : "bg-[#0e1320] text-slate-400 border border-slate-800 hover:text-slate-200"
            )}
          >
            <span>{cat.name}</span>
            {cat.products_count > 0 && (
              <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-slate-800 text-slate-300">
                {cat.products_count}
              </span>
            )}
          </button>
        ))}
      </div>

      {/* TODAY'S PICK AUTO-SLIDING HERO BANNER (matching Verifier Bot reference screenshot) */}
      {!searchQuery && selectedCategory === null && featuredProducts.length > 0 && (
        <div
          className="relative w-full h-44 overflow-hidden rounded-2xl border border-slate-700/60 shadow-2xl bg-[#0e1320]"
          onMouseEnter={() => setIsPaused(true)}
          onMouseLeave={() => setIsPaused(false)}
          onTouchStart={handleTouchStart}
          onTouchEnd={handleTouchEnd}
        >
          {featuredProducts.map((prod, index) => {
            const isCurrent = index === currentSlide;
            return (
              <div
                key={prod.id}
                onClick={() => handleOpenProduct(prod)}
                className={clsx(
                  "absolute inset-0 transition-all duration-700 ease-in-out cursor-pointer p-4 flex flex-col justify-between select-none",
                  isCurrent
                    ? "opacity-100 translate-x-0 z-10 pointer-events-auto"
                    : index < currentSlide
                    ? "opacity-0 -translate-x-full z-0 pointer-events-none"
                    : "opacity-0 translate-x-full z-0 pointer-events-none"
                )}
              >
                {/* Top Row: Label + Pagination Dots (---) */}
                <div className="relative z-10 flex items-center justify-between">
                  <span className="text-[10px] font-mono uppercase tracking-widest text-cyan-400 font-bold flex items-center gap-1 bg-black/50 backdrop-blur-md px-2 py-0.5 rounded-md border border-cyan-500/20">
                    <Sparkles className="w-3 h-3 text-cyan-400" />
                    TODAY&apos;S PICK
                  </span>

                  {/* Pagination Dots like Verifier Bot (---) */}
                  <div className="flex items-center gap-1.5 bg-black/50 backdrop-blur-md px-2 py-1 rounded-full border border-white/10">
                    {featuredProducts.map((_, dotIdx) => (
                      <button
                        key={dotIdx}
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          haptic.selection();
                          setCurrentSlide(dotIdx);
                        }}
                        className={clsx(
                          "transition-all duration-300 rounded-full h-1.5",
                          dotIdx === currentSlide
                            ? "w-6 bg-blue-500 shadow-sm shadow-blue-500/50"
                            : "w-1.5 bg-white/30 hover:bg-white/50"
                        )}
                        aria-label={`Slide ${dotIdx + 1}`}
                      />
                    ))}
                  </div>
                </div>

                {/* Middle: Product Title & Duration */}
                <div className="relative z-10 space-y-1 my-auto">
                  <h2 className="text-base sm:text-lg font-black text-white leading-snug line-clamp-2 max-w-[85%] drop-shadow-md">
                    {prod.display_name}
                  </h2>
                  <p className="text-[11px] text-slate-300 font-medium">
                    {prod.duration || (prod.is_team_invite ? "Team Invite Link" : "Instant Activation")}
                  </p>
                </div>

                {/* Bottom Row: Stock Indicator Pill + Clean Buy Button */}
                <div className="relative z-10 flex items-center justify-between pt-1">
                  {/* Stock status indicator pill */}
                  <div>
                    {!prod.in_stock || prod.available_quantity <= 0 ? (
                      <span className="inline-flex items-center gap-1.5 text-[10px] text-rose-300 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-full border border-rose-500/30 font-semibold shadow-sm">
                        <span className="w-1.5 h-1.5 rounded-full bg-rose-400" />
                        <span>{isRTL ? "نفد" : "Sold out"}</span>
                      </span>
                    ) : prod.available_quantity <= 10 ? (
                      <span className="inline-flex items-center gap-1.5 text-[10px] text-amber-300 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-full border border-amber-500/35 font-semibold shadow-sm">
                        <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
                        <span>
                          {prod.available_quantity} {isRTL ? "متبقي" : "left"}
                        </span>
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1.5 text-[10px] text-emerald-300 bg-black/60 backdrop-blur-md px-2.5 py-1 rounded-full border border-emerald-500/30 font-semibold shadow-sm">
                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                        <span>
                          {prod.available_quantity} {isRTL ? "متوفر" : "in stock"}
                        </span>
                      </span>
                    )}
                  </div>

                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleOpenProduct(prod);
                    }}
                    className={clsx(
                      "px-5 py-2 rounded-full font-bold text-xs shadow-lg flex items-center gap-1.5 transition-all active:scale-95",
                      !prod.in_stock || prod.available_quantity <= 0
                        ? "bg-slate-800 text-slate-400 border border-white/10"
                        : "bg-blue-600 hover:bg-blue-500 text-white shadow-blue-600/40"
                    )}
                  >
                    <span>
                      {!prod.in_stock || prod.available_quantity <= 0
                        ? isRTL
                          ? "نفد الكمية"
                          : "Sold out"
                        : isRTL
                        ? "طلب الآن"
                        : "Buy now"}
                    </span>
                    <span>•</span>
                    <span className="flex items-center gap-1.5">
                      <span>
                        {formatPrice(prod.price, prod.price_usdt)}
                      </span>
                      {prod.original_price && parseFloat(prod.original_price) > 0 && (
                        <span className="line-through text-white/60 text-[10px] font-normal">
                          {formatPrice(prod.original_price)}
                        </span>
                      )}
                    </span>
                  </button>
                </div>

                {/* Background image overlay */}
                <div className="absolute inset-0 z-0">
                  <img
                    src={getProductCoverUrl(prod)}
                    alt={prod.display_name}
                    className="w-full h-full object-cover"
                    onError={(e) => {
                      (e.target as HTMLElement).style.display = "none";
                    }}
                  />
                  <div className="absolute inset-0 bg-gradient-to-t from-[#0e1320] via-[#0e1320]/80 to-[#0e1320]/45" />
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* "All products" Styled Header (matching reference screenshot) */}
      <div className="pt-2 flex items-center justify-between">
        <h2 className="text-xl font-serif italic text-white/90 tracking-wide">
          {isRTL ? "جميع المنتجات" : "All products"}
        </h2>
        <span className="text-xs text-slate-500 font-mono">
          {filteredProducts.length} items
        </span>
      </div>

      {/* 2-COLUMN PRODUCT CARDS GRID (matching Verifier Bot reference screenshot) */}
      {loading ? (
        <div className="py-20 flex flex-col items-center justify-center text-center space-y-3">
          <Loader2 className="w-8 h-8 text-indigo-400 animate-spin" />
          <p className="text-xs text-slate-400">Loading subscriptions...</p>
        </div>
      ) : filteredProducts.length === 0 ? (
        <div className="py-16 bg-slate-900/40 rounded-2xl border border-slate-800/80 flex flex-col items-center justify-center text-center p-6 space-y-3">
          <div className="w-12 h-12 rounded-full bg-slate-800/60 flex items-center justify-center text-slate-500">
            <ShoppingBag className="w-6 h-6" />
          </div>
          <h3 className="text-sm font-semibold text-white">No subscriptions found</h3>
          <p className="text-xs text-slate-500 max-w-xs">
            Try adjusting your search query or browse another category.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-2.5 sm:gap-3">
          {filteredProducts.map((p) => {
            const coverImg = getProductCoverUrl(p);
            const isInvite = p.is_team_invite;
            const categoryTag = (p.category_name || "DIGITAL").toUpperCase();
            const durationTag = p.duration ? ` • ${p.duration.toUpperCase()}` : "";

            return (
              <div
                key={p.id}
                onClick={() => handleOpenProduct(p)}
                className={clsx(
                  "group relative cursor-pointer overflow-hidden rounded-2xl bg-[#0e1320] border transition-all duration-200 ease-out flex flex-col justify-between select-none active:scale-[0.97]",
                  activeCardId === p.id
                    ? "scale-[0.96] border-indigo-400 shadow-xl shadow-indigo-500/25 ring-2 ring-indigo-500/40"
                    : "border-slate-800/90 hover:border-indigo-500/50 hover:shadow-xl hover:shadow-indigo-500/10"
                )}
              >
                {/* Top Image Container (matching reference screenshot) */}
                <div className="relative w-full h-32 sm:h-36 overflow-hidden bg-slate-950/80 rounded-t-2xl">
                  <img
                    src={coverImg}
                    alt={p.display_name}
                    className={clsx(
                      "w-full h-full object-cover transition-transform duration-500 ease-out",
                      activeCardId === p.id ? "scale-110" : "group-hover:scale-105"
                    )}
                    loading="lazy"
                    onError={(e) => {
                      (e.target as HTMLElement).style.display = "none";
                    }}
                  />
                  {/* Subtle dark vignette at the bottom */}
                  <div className="absolute inset-0 bg-gradient-to-t from-[#0e1320] via-transparent to-black/30" />

                  {/* Top-left Badge (at most ONE badge to avoid collision) */}
                  <div className="absolute top-2.5 left-2.5 z-10">
                    {p.is_featured ? (
                      <span className="bg-gradient-to-r from-amber-500 to-orange-500 text-slate-950 font-black text-[9px] px-2 py-0.5 rounded shadow-sm flex items-center gap-0.5">
                        ★ HOT
                      </span>
                    ) : (
                      <span className="bg-emerald-600/90 backdrop-blur-sm text-white font-bold text-[9px] px-2 py-0.5 rounded shadow-sm flex items-center gap-0.5">
                        <Check className="w-2.5 h-2.5" />
                        OFFICIAL
                      </span>
                    )}
                  </div>

                  {/* Delivery Pill overlay top-right */}
                  <div className="absolute top-2.5 right-2.5 z-10">
                    <span
                      className={clsx(
                        "text-[9px] px-2 py-0.5 rounded-full font-bold backdrop-blur-md shadow-sm",
                        isInvite
                          ? "bg-amber-500/80 text-white"
                          : "bg-indigo-600/80 text-white"
                      )}
                    >
                      {isInvite ? "Invite" : "Instant"}
                    </span>
                  </div>
                </div>

                {/* Card Body */}
                <div className="p-3 flex-1 flex flex-col justify-between space-y-2">
                  <div className="space-y-1">
                    {/* Category • Duration Header */}
                    <p className="text-[9px] font-mono tracking-wider text-slate-400 uppercase truncate">
                      {categoryTag}
                      {durationTag}
                    </p>

                    {/* Product Title with fixed min-height for uniform alignment */}
                    <h3 className="font-bold text-xs sm:text-sm text-white group-hover:text-indigo-300 transition-colors line-clamp-2 leading-snug min-h-[2.25rem]">
                      {p.display_name}
                    </h3>
                  </div>

                  {/* Price & Stock Row */}
                  <div className="pt-2 border-t border-slate-800/80 flex items-center justify-between gap-1.5">
                    <div className="shrink-0 flex items-baseline gap-1.5 flex-wrap">
                      <span className="font-black text-indigo-400 text-sm sm:text-base font-mono">
                        {formatPrice(p.price, p.price_usdt)}
                      </span>
                      {p.original_price && parseFloat(p.original_price) > 0 && (
                        <span className="text-[11px] sm:text-xs text-slate-500 line-through font-mono">
                          {formatPrice(p.original_price)}
                        </span>
                      )}
                    </div>

                    {/* Stock status indicator - professional e-commerce thresholds */}
                    <div className="shrink-0">
                      {!p.in_stock || p.available_quantity <= 0 ? (
                        <span className="inline-flex items-center gap-1 text-[10px] text-rose-400 bg-rose-500/10 px-2 py-0.5 rounded-md border border-rose-500/20 font-medium">
                          <span className="w-1.5 h-1.5 rounded-full bg-rose-400" />
                          <span>{isRTL ? "نفد" : "Sold out"}</span>
                        </span>
                      ) : p.available_quantity <= 10 ? (
                        <span className="inline-flex items-center gap-1 text-[10px] text-amber-300 bg-amber-500/10 px-2 py-0.5 rounded-md border border-amber-500/25 font-semibold">
                          <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
                          <span>
                            {p.available_quantity} {isRTL ? "متبقي" : "left"}
                          </span>
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-[10px] text-emerald-400 bg-emerald-500/10 px-2 py-0.5 rounded-md border border-emerald-500/20 font-medium">
                          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                          <span>
                            {p.available_quantity} {isRTL ? "متوفر" : "in stock"}
                          </span>
                        </span>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Product View / Drawer */}
      <ProductDrawer
        product={drawerProduct}
        isOpen={isDrawerOpen}
        onClose={() => setIsDrawerOpen(false)}
        onProceedToCheckout={handleProceedToCheckout}
      />

      {/* Mobile Wallet Checkout Modal */}
      <CheckoutModal
        isOpen={isCheckoutOpen}
        onClose={() => setIsCheckoutOpen(false)}
        plan={checkoutPlan}
      />

      {/* Egyptian Wallets Payment Guide Modal */}
      <PaymentGuideModal
        isOpen={isPaymentGuideOpen}
        onClose={() => setIsPaymentGuideOpen(false)}
      />
    </div>
  );
}
