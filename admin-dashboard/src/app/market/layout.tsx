"use client";

import React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { TelegramProvider, useTelegram } from "@/context/TelegramContext";
import { MarketErrorBoundary } from "@/components/market/MarketErrorBoundary";
import { ShoppingBag, Package, Trophy, Globe, Wallet, User } from "lucide-react";
import clsx from "clsx";

function MarketBottomNav() {
  const pathname = usePathname();
  const { t, lang, setLang, haptic, isRTL } = useTelegram();

  const navItems = [
    {
      href: "/market",
      label: t("nav_market"),
      icon: ShoppingBag,
      active: pathname === "/market",
    },
    {
      href: "/market/events",
      label: isRTL ? "الفعاليات" : "Event",
      icon: Trophy,
      active:
        pathname.startsWith("/market/events") ||
        pathname.startsWith("/market/luck") ||
        pathname.startsWith("/market/giveaways") ||
        pathname.startsWith("/market/campaigns"),
    },
    {
      href: "/market/orders",
      label: t("nav_orders"),
      icon: Package,
      active: pathname.startsWith("/market/orders"),
    },
    {
      href: "/market/wallet",
      label: isRTL ? "المحفظة" : "Wallet",
      icon: Wallet,
      active: pathname.startsWith("/market/wallet"),
    },
    {
      href: "/market/account",
      label: t("nav_account"),
      icon: User,
      active: pathname === "/market/account",
    },
  ];

  return (
    <nav className="fixed bottom-0 left-0 right-0 z-40 bg-[#0c101a]/95 backdrop-blur-xl border-t border-slate-800/80 px-2 py-2 safe-area-bottom">
      <div className="max-w-md mx-auto grid grid-cols-5 gap-1">
        {navItems.map((item) => {
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={() => haptic.selection()}
              className={clsx(
                "flex flex-col items-center justify-center py-1.5 px-2 rounded-2xl transition-all duration-200",
                item.active
                  ? "text-primary font-bold scale-[1.03]"
                  : "text-slate-400 hover:text-slate-200"
              )}
            >
              <div
                className={clsx(
                  "p-1.5 rounded-xl mb-0.5 transition-colors",
                  item.active ? "bg-primary/20 text-primary shadow-sm shadow-primary/20" : ""
                )}
              >
                <Icon className="w-5 h-5" />
              </div>
              <span className="text-[11px] tracking-tight truncate max-w-full">{item.label}</span>
            </Link>
          );
        })}
      </div>
    </nav>
  );
}

/** Thin wrapper that reads isRTL from context and passes it to the class-based ErrorBoundary */
function MarketErrorBoundaryWithRTL({ children }: { children: React.ReactNode }) {
  const { isRTL } = useTelegram();
  return <MarketErrorBoundary isRTL={isRTL}>{children}</MarketErrorBoundary>;
}

export default function MarketLayout({ children }: { children: React.ReactNode }) {
  return (
    <TelegramProvider>
      <MarketErrorBoundaryWithRTL>
        <div className="relative min-h-screen bg-[#07090e] pb-24 text-slate-100 overflow-x-hidden">
          {/* Ambient background glows */}
          <div className="pointer-events-none fixed top-0 left-1/2 -translate-x-1/2 w-[500px] h-[250px] bg-gradient-to-b from-primary/15 via-indigo-600/5 to-transparent blur-3xl -z-10" />
          <div className="pointer-events-none fixed bottom-10 right-0 w-72 h-72 bg-blue-600/10 rounded-full blur-3xl -z-10" />

          {/* Main Content Viewport */}
          <main className="max-w-lg mx-auto px-4 pt-3">{children}</main>

          {/* Bottom Nav */}
          <MarketBottomNav />
        </div>
      </MarketErrorBoundaryWithRTL>
    </TelegramProvider>
  );
}
