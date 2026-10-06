"use client";

import React, { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { getBroadcastDestinations, BroadcastButtonDestination } from "@/lib/api/broadcast";
import { getProducts } from "@/lib/api/products";
import { Link2, X, ExternalLink, Sparkles, ShoppingBag } from "lucide-react";
import clsx from "clsx";

interface BroadcastButtonSelectorProps {
  buttonText: string;
  buttonUrl: string;
  onButtonChange: (text: string, url: string) => void;
  label?: string;
  disabled?: boolean;
}

export function BroadcastButtonSelector({
  buttonText,
  buttonUrl,
  onButtonChange,
  label = "Inline Action Button (Optional)",
  disabled = false,
}: BroadcastButtonSelectorProps) {
  // 1. Fetch backend bot destinations
  const { data: destinationsData, isLoading: isDestLoading } = useQuery({
    queryKey: ["broadcastDestinations"],
    queryFn: getBroadcastDestinations,
    staleTime: 1000 * 60 * 10,
  });

  // 2. Fetch active store products
  const { data: productsData, isLoading: isProdLoading } = useQuery({
    queryKey: ["adminProductsForButtons"],
    queryFn: () => getProducts({ page_size: 100, is_active: true }),
    staleTime: 1000 * 60 * 10,
  });

  const miniappUrl = destinationsData?.miniapp_url || "";
  const baseTg = destinationsData?.bot_username ? `https://t.me/${destinationsData.bot_username}` : "https://t.me";

  const destinations: BroadcastButtonDestination[] = useMemo(() => {
    if (destinationsData?.destinations?.length) {
      return destinationsData.destinations;
    }
    return [
      { id: "store", label_ar: "🛍️ فتح المتجر", label_en: "🛍️ Open Store", url: miniappUrl || `${baseTg}?start=store`, description: "Store Catalog" },
      { id: "orders", label_ar: "📦 متابعة طلباتي", label_en: "📦 My Orders", url: miniappUrl ? `${miniappUrl}/orders` : `${baseTg}?start=orders`, description: "My Orders" },
      { id: "wallet", label_ar: "💳 شحن المحفظة", label_en: "💳 Wallet", url: miniappUrl ? `${miniappUrl}/wallet` : `${baseTg}?start=wallet`, description: "Wallet" },
      { id: "luck", label_ar: "🎡 ساحة الحظ", label_en: "🎡 Luck Arena", url: miniappUrl ? `${miniappUrl}/luck` : `${baseTg}?start=luck`, description: "Luck Arena" },
      { id: "giveaways", label_ar: "🎁 السحوبات والجوائز", label_en: "🎁 Giveaways", url: miniappUrl ? `${miniappUrl}/giveaways` : `${baseTg}?start=giveaways`, description: "Giveaways" },
      { id: "offers", label_ar: "🔥 العروض والتخفيضات", label_en: "🔥 Special Offers", url: miniappUrl ? `${miniappUrl}/campaigns` : `${baseTg}?start=offers`, description: "Special Offers" },
      { id: "redeem", label_ar: "🎟️ استرداد كود الخصم", label_en: "🎟️ Redeem Promo Code", url: miniappUrl ? `${miniappUrl}/account?tab=rewards&action=redeem` : `${baseTg}?start=redeem`, description: "Redeem Promo Code" },
      { id: "referral", label_ar: "👥 دعوة الأصدقاء", label_en: "👥 Invite Friends", url: miniappUrl ? `${miniappUrl}/account?tab=referral` : `${baseTg}?start=referral`, description: "Referrals" },
      { id: "tickets", label_ar: "🎫 تذاكر الدعم الفني", label_en: "🎫 Support Tickets", url: miniappUrl ? `${miniappUrl}/tickets` : `${baseTg}?start=tickets`, description: "Support Tickets" },
      { id: "account", label_ar: "👤 تفاصيل الحساب", label_en: "👤 Account", url: miniappUrl ? `${miniappUrl}/account?tab=account` : `${baseTg}?start=account`, description: "Account Profile" },
      { id: "support", label_ar: "💬 الدعم الفني المباشر", label_en: "💬 Support", url: destinationsData?.support_url || `${baseTg}`, description: "Direct Support" },
    ];
  }, [destinationsData, miniappUrl, baseTg]);

  const products = productsData?.items || [];

  // Identify currently selected preset in dropdown
  const selectedPresetKey = useMemo(() => {
    if (!buttonUrl && !buttonText) return "";

    // Check destinations
    const matchedDest = destinations.find((d) => {
      if (d.url === buttonUrl) return true;
      if (buttonUrl.includes(`start=${d.id}`) || buttonUrl.includes(`startapp=${d.id}`)) return true;
      if (d.id === "referral" && (buttonUrl.includes("tab=referral") || buttonUrl.includes("start=referral"))) return true;
      if (d.id === "wallet" && buttonUrl.endsWith("/wallet")) return true;
      if (d.id === "orders" && buttonUrl.endsWith("/orders")) return true;
      if (d.id === "luck" && buttonUrl.endsWith("/luck")) return true;
      if (d.id === "giveaways" && buttonUrl.endsWith("/giveaways")) return true;
      if (d.id === "offers" && buttonUrl.endsWith("/campaigns")) return true;
      if (d.id === "tickets" && buttonUrl.endsWith("/tickets")) return true;
      if (d.id === "account" && (buttonUrl.endsWith("/account") || buttonUrl.includes("tab=account"))) return true;
      return false;
    });
    if (matchedDest) return matchedDest.id;

    // Check product start=prod_
    const prodMatch = buttonUrl.match(/[?&](?:start|startapp)=prod_(\d+)/) || buttonUrl.match(/[?&]product_id=(\d+)/);
    if (prodMatch && prodMatch[1]) {
      return `prod_${prodMatch[1]}`;
    }

    return "custom";
  }, [buttonUrl, buttonText, destinations]);

  const handleSelectPreset = (value: string) => {
    if (!value) return;

    if (value === "none") {
      onButtonChange("", "");
      return;
    }

    if (value === "custom") {
      return;
    }

    // Check if it's a standard bot destination
    const foundDest = destinations.find((d) => d.id === value);
    if (foundDest) {
      onButtonChange(foundDest.label_ar, foundDest.url);
      return;
    }

    // Check if it's a product
    if (value.startsWith("prod_")) {
      const pId = parseInt(value.replace("prod_", ""), 10);
      const product = products.find((p) => p.id === pId);
      if (product) {
        const prodUrl = destinationsData?.miniapp_url
          ? `${destinationsData.miniapp_url}${destinationsData.miniapp_url.includes("?") ? "&" : "?"}product_id=${product.id}`
          : `${baseTg}?start=prod_${product.id}`;
        const pName = product.custom_name || product.name;
        onButtonChange(`🛍️ شراء ${pName}`, prodUrl);
      }
    }
  };

  const hasButton = Boolean(buttonText.trim() || buttonUrl.trim());

  return (
    <div className="space-y-3 pt-2 border-t border-slate-800/80">
      <div className="flex items-center justify-between">
        <label className="text-xs font-semibold text-slate-300 flex items-center gap-1.5">
          <Link2 className="w-3.5 h-3.5 text-indigo-400" />
          {label}
        </label>
        {hasButton && (
          <button
            type="button"
            onClick={() => onButtonChange("", "")}
            disabled={disabled}
            className="text-[11px] text-rose-400 hover:text-rose-300 flex items-center gap-1 transition-colors"
            title="Remove action button"
          >
            <X className="w-3 h-3" />
            إلغاء الزر (Clear)
          </button>
        )}
      </div>

      {/* Preset List Dropdown */}
      <div className="space-y-1.5">
        <div className="relative">
          <select
            value={selectedPresetKey}
            onChange={(e) => handleSelectPreset(e.target.value)}
            disabled={disabled}
            className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-slate-200 text-xs focus:outline-none focus:border-indigo-500 transition-all cursor-pointer font-sans"
          >
            <option value="">-- اختر زر البوت الجاهز (Choose Bot Button Preset) --</option>

            <optgroup label="أزرار وأقسام البوت الأساسية (Core Bot Destinations)">
              {destinations.map((dest) => (
                <option key={dest.id} value={dest.id}>
                  {dest.label_ar} — ({dest.label_en})
                </option>
              ))}
            </optgroup>

            {products.length > 0 && (
              <optgroup label="منتجات المتجر المباشرة (Direct Store Products)">
                {products.slice(0, 50).map((prod) => (
                  <option key={`prod_${prod.id}`} value={`prod_${prod.id}`}>
                    💎 [منتج] {prod.custom_name || prod.name} ({prod.customer_price} {prod.currency || "EGP"})
                  </option>
                ))}
              </optgroup>
            )}

            <optgroup label="خيارات إضافية (Custom / Reset)">
              <option value="custom">✏️ رابط مخصص (Custom URL)</option>
              <option value="none">❌ بدون زر (No Button / Clear)</option>
            </optgroup>
          </select>
        </div>
        <p className="text-[11px] text-slate-500">
          اختر أي زر من القائمة وسيتم تعبئة نص الزر والرابط تلقائياً، مع إمكانية تعديلهما أدناه.
        </p>
      </div>

      {/* Manual Input Fields for Label & URL Fine-tuning */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label className="text-[11px] text-slate-400 block mb-1">
            نص الزر (Button Label)
          </label>
          <input
            type="text"
            value={buttonText}
            onChange={(e) => onButtonChange(e.target.value, buttonUrl)}
            placeholder="مثال: 🛍️ فتح المتجر أو 🛒 اطلب الآن"
            disabled={disabled}
            className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-slate-200 text-xs focus:outline-none focus:border-indigo-500 font-sans"
          />
        </div>
        <div>
          <label className="text-[11px] text-slate-400 block mb-1">
            رابط الزر (Destination URL)
          </label>
          <input
            type="url"
            value={buttonUrl}
            onChange={(e) => onButtonChange(buttonText, e.target.value)}
            placeholder="https://t.me/..."
            disabled={disabled}
            className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-slate-200 text-xs focus:outline-none focus:border-indigo-500 font-mono text-[11px]"
          />
        </div>
      </div>

      {/* Active Button Status Badge */}
      {hasButton && (
        <div className="flex items-center gap-2 p-2 rounded-lg bg-indigo-950/30 border border-indigo-500/20 text-indigo-300 text-[11px]">
          <Sparkles className="w-3.5 h-3.5 text-indigo-400 shrink-0" />
          <span className="truncate">
            <strong>زر مفعّل:</strong> {buttonText || "(بدون نص)"} ➔{" "}
            <span className="font-mono opacity-80">{buttonUrl || "(بدون رابط)"}</span>
          </span>
        </div>
      )}
    </div>
  );
}
