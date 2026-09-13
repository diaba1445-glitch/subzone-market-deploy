"use client";

import React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { TelegramProvider, useTelegram } from "@/context/TelegramContext";
import { ShoppingBag, Package, Gift, Trophy, Globe } from "lucide-react";
import clsx from "clsx";

function MarketBottomNav() {
  const pathname = usePathname();
  const { t, lang, setLang, haptic } = useTelegram();

  const navItems = [
    {
      href: "/market",
      label: t("nav_market"),
      icon: ShoppingBag,
      active: pathname === "/market",
    },
    {
      href: "/market/giveaways",
      label: t("nav_giveaways"),
      icon: Trophy,
      active: pathname.startsWith("/market/giveaways"),
    },
    {
      href: "/market/orders",
      label: t("nav_orders"),
      icon: Package,
      active: pathname.startsWith("/market/orders"),
    },
    {
      href: "/market/account",
      label: t("nav_rewards"),
      icon: Gift,
      active: pathname === "/market/account",
    },
  ];

  return (
    <nav className="fixed bottom-0 left-0 right-0 z-40 bg-[#0c101a]/95 backdrop-blur-xl border-t border-slate-800/80 px-2 py-1.5 safe-area-bottom">
      <div className="max-w-md mx-auto flex items-center justify-around">
        {navItems.map((item) => {
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={() => haptic.selection()}
              className={clsx(
                "flex flex-col items-center justify-center py-1 px-2.5 rounded-xl transition-all duration-200",
                item.active
                  ? "text-primary font-bold scale-105"
                  : "text-slate-400 hover:text-slate-200"
              )}
            >
              <div
                className={clsx(
                  "p-1.5 rounded-lg mb-0.5 transition-colors",
                  item.active ? "bg-primary/20 text-primary shadow-sm shadow-primary/20" : ""
                )}
              >
                <Icon className="w-5 h-5" />
              </div>
              <span className="text-[10px] tracking-tight">{item.label}</span>
            </Link>
          );
        })}

        {/* Quick Language Toggle */}
        <button
          onClick={() => {
            haptic.impact("light");
            setLang(lang === "ar" ? "en" : "ar");
          }}
          className="flex flex-col items-center justify-center py-1 px-2 rounded-xl text-slate-400 hover:text-slate-200 transition-colors"
          title="Switch Language"
        >
          <div className="p-1.5 rounded-lg mb-0.5">
            <Globe className="w-5 h-5" />
          </div>
          <span className="text-[10px] font-mono uppercase">{lang === "ar" ? "EN" : "عربي"}</span>
        </button>
      </div>
    </nav>
  );
}

export default function MarketLayout({ children }: { children: React.ReactNode }) {
  return (
    <TelegramProvider>
      <div className="relative min-h-screen bg-[#07090e] pb-24 text-slate-100 overflow-x-hidden">
        {/* Ambient background glows */}
        <div className="pointer-events-none fixed top-0 left-1/2 -translate-x-1/2 w-[500px] h-[250px] bg-gradient-to-b from-primary/15 via-indigo-600/5 to-transparent blur-3xl -z-10" />
        <div className="pointer-events-none fixed bottom-10 right-0 w-72 h-72 bg-blue-600/10 rounded-full blur-3xl -z-10" />

        {/* Main Content Viewport */}
        <main className="max-w-lg mx-auto px-4 pt-3">{children}</main>

        {/* Bottom Nav */}
        <MarketBottomNav />
      </div>
    </TelegramProvider>
  );
}
