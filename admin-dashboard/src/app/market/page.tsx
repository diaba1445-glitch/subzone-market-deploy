"use client";

import React, { useState, useEffect, useMemo } from "react";
import { getMarketCategories, getMarketProducts } from "@/lib/api/market";
import { MarketCategory, MarketProduct } from "@/types/market";
import { useTelegram } from "@/context/TelegramContext";
import { ProductDrawer } from "@/components/market/ProductDrawer";
import { CheckoutModal } from "@/components/market/CheckoutModal";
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
} from "lucide-react";
import clsx from "clsx";

export default function MarketHomePage() {
  const { t, user, isRTL, haptic } = useTelegram();

  const [categories, setCategories] = useState<MarketCategory[]>([]);
  const [products, setProducts] = useState<MarketProduct[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedCategory, setSelectedCategory] = useState<number | null>(null);
  const [searchQuery, setSearchQuery] = useState("");

  // Drawer and Checkout Modal states
  const [drawerProduct, setDrawerProduct] = useState<MarketProduct | null>(null);
  const [isDrawerOpen, setIsDrawerOpen] = useState(false);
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
  }, []);

  const filteredProducts = useMemo(() => {
    return products.filter((p) => {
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
  }, [products, selectedCategory, searchQuery]);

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

  return (
    <div className="space-y-4">
      {/* Top Welcome & Brand Banner */}
      <header className="relative overflow-hidden rounded-2xl p-4 bg-gradient-to-br from-[#121829] via-[#0d1322] to-[#090e18] border border-slate-800/80 shadow-xl">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-10 h-10 rounded-xl bg-gradient-to-tr from-indigo-600 to-purple-600 flex items-center justify-center text-white shadow-md shadow-indigo-500/25">
              <Sparkles className="w-5 h-5 animate-pulse" />
            </div>
            <div>
              <h1 className="font-extrabold text-base tracking-tight text-white flex items-center gap-1.5">
                <span>SUBZONE</span>
                <span className="text-[10px] uppercase font-bold tracking-widest px-1.5 py-0.5 rounded bg-indigo-500/20 text-indigo-400 border border-indigo-500/30">
                  MARKET
                </span>
              </h1>
              <p className="text-xs text-slate-400">
                {user?.first_name ? `${user.first_name} 👋` : t("market_subtitle")}
              </p>
            </div>
          </div>
          <div className="hidden sm:flex items-center gap-1 text-[11px] text-emerald-400 bg-emerald-500/10 px-2 py-1 rounded-full border border-emerald-500/20">
            <ShieldCheck className="w-3.5 h-3.5" />
            <span>Verified Store</span>
          </div>
        </div>

        {/* Search Bar */}
        <div className="mt-3.5 relative">
          <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-500" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder={t("search_placeholder")}
            className="w-full pl-10 pr-4 py-2.5 bg-slate-950/70 border border-slate-800/90 rounded-xl text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-all shadow-inner"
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
      </header>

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
              : "bg-slate-900/80 text-slate-400 border border-slate-800 hover:text-slate-200"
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
                : "bg-slate-900/80 text-slate-400 border border-slate-800 hover:text-slate-200"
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

      {/* Products Grid */}
      {loading ? (
        <div className="py-20 flex flex-col items-center justify-center text-center space-y-3">
          <Loader2 className="w-8 h-8 text-indigo-400 animate-spin" />
          <p className="text-xs text-slate-400">Loading catalog...</p>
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
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {filteredProducts.map((p) => {
            const isInvite = p.is_team_invite;
            return (
              <div
                key={p.id}
                onClick={() => handleOpenProduct(p)}
                className="group relative cursor-pointer overflow-hidden rounded-2xl bg-gradient-to-b from-[#0e1322] to-[#0a0e19] border border-slate-800/80 hover:border-indigo-500/40 p-4 transition-all duration-200 hover:shadow-xl hover:shadow-indigo-500/10 active:scale-[0.99] flex flex-col justify-between"
              >
                {/* Top badges */}
                <div className="flex items-start justify-between gap-2 mb-2.5">
                  <div className="w-10 h-10 rounded-xl bg-indigo-500/10 border border-indigo-500/30 flex items-center justify-center text-indigo-400 font-extrabold text-sm group-hover:scale-105 transition-transform">
                    {p.display_name.slice(0, 2).toUpperCase()}
                  </div>
                  <div className="flex flex-col items-end gap-1">
                    <span
                      className={clsx(
                        "inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold border",
                        isInvite
                          ? "bg-amber-500/10 text-amber-300 border-amber-500/20"
                          : "bg-emerald-500/10 text-emerald-300 border-emerald-500/20"
                      )}
                    >
                      {isInvite ? (
                        <>
                          <Users className="w-3 h-3" />
                          {t("team_invite")}
                        </>
                      ) : (
                        <>
                          <Zap className="w-3 h-3" />
                          {t("instant_delivery")}
                        </>
                      )}
                    </span>
                    {p.duration && (
                      <span className="text-[10px] text-slate-400 flex items-center gap-1 font-mono">
                        <Clock className="w-2.5 h-2.5 text-slate-500" />
                        {p.duration}
                      </span>
                    )}
                  </div>
                </div>

                {/* Info */}
                <div className="space-y-1 mb-4">
                  <h3 className="font-bold text-sm text-white group-hover:text-indigo-300 transition-colors line-clamp-1">
                    {p.display_name}
                  </h3>
                  {p.description && (
                    <p className="text-xs text-slate-400 line-clamp-2 leading-relaxed">
                      {p.description}
                    </p>
                  )}
                </div>

                {/* Price & Action Row */}
                <div className="pt-2.5 border-t border-slate-800/80 flex items-center justify-between">
                  <div>
                    <span className="text-[10px] uppercase text-slate-500 block leading-none mb-0.5">
                      {t("currency_egp")}
                    </span>
                    <span className="font-extrabold text-indigo-400 text-base">
                      {parseFloat(p.price).toFixed(0)}{" "}
                      <span className="text-xs font-normal text-slate-400">
                        {t("currency_egp")}
                      </span>
                    </span>
                  </div>
                  <button
                    type="button"
                    className="px-3.5 py-1.5 rounded-xl bg-indigo-600/90 group-hover:bg-indigo-500 text-white text-xs font-bold shadow-md shadow-indigo-600/20 flex items-center gap-1 transition-all"
                  >
                    <span>{t("buy_now")}</span>
                    <NextArrow className="w-3 h-3" />
                  </button>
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
    </div>
  );
}
