"use client";

import React, { useEffect } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { TelegramProvider, useTelegram } from "@/context/TelegramContext";
import { MarketErrorBoundary } from "@/components/market/MarketErrorBoundary";
import { ShoppingBag, Package, Trophy, Wallet, User } from "lucide-react";
import clsx from "clsx";

/** Keeps the document language, direction and title in sync with the selected locale. */
function DocumentLocale() {
  const { lang, isRTL } = useTelegram();

  useEffect(() => {
    const root = document.documentElement;
    root.lang = lang;
    root.dir = isRTL ? "rtl" : "ltr";
    document.title = lang === "ar" ? "متجر ساب زون" : "SubZone Store";

    return () => {
      root.lang = "en";
      root.dir = "ltr";
    };
  }, [lang, isRTL]);

  return null;
}

function MarketBottomNav() {
  const pathname = usePathname();
  const { t, haptic, isRTL } = useTelegram();

  const navItems = [
    {
      href: "/market",
      label: t("nav_market"),
      icon: ShoppingBag,
      active: pathname === "/market",
    },
    {
      href: "/market/events",
      label: isRTL ? "الفعاليات" : "Rewards",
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
    <nav
      aria-label={isRTL ? "التنقل الرئيسي" : "Main navigation"}
      className="fixed bottom-0 left-0 right-0 z-40 border-t border-white/[0.08] bg-[#070a12]/85 px-2 py-1.5 backdrop-blur-2xl shadow-[0_-8px_32px_rgba(0,0,0,0.45)] safe-area-bottom"
    >
      <div className="mx-auto grid max-w-md grid-cols-5 gap-1">
        {navItems.map((item) => {
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              onClick={() => haptic.selection()}
              aria-current={item.active ? "page" : undefined}
              className={clsx(
                "group flex min-h-[48px] flex-col items-center justify-center rounded-2xl px-1 py-1 transition-all duration-200 active:scale-95",
                item.active
                  ? "font-bold text-white"
                  : "text-slate-400 hover:text-slate-200"
              )}
            >
              <span
                className={clsx(
                  "mb-0.5 rounded-xl p-1.5 transition-all duration-300",
                  item.active
                    ? "bg-gradient-to-r from-indigo-500/20 to-purple-500/20 text-indigo-400 border border-indigo-400/30 shadow-[0_0_12px_rgba(99,102,241,0.35)] scale-105"
                    : "text-slate-400 group-hover:text-slate-200"
                )}
              >
                <Icon className="h-5 w-5" />
              </span>
              <span
                className={clsx(
                  "max-w-full truncate text-[11px] leading-tight tracking-tight transition-colors",
                  item.active ? "text-white font-extrabold" : "text-slate-400"
                )}
              >
                {item.label}
              </span>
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

export function MarketShell({ children }: { children: React.ReactNode }) {
  return (
    <TelegramProvider>
      <DocumentLocale />
      <MarketErrorBoundaryWithRTL>
        <div className="relative min-h-screen overflow-x-hidden pb-24 text-slate-100">
          <main className="mx-auto max-w-lg px-3.5 pt-2 sm:px-4">{children}</main>
          <MarketBottomNav />
        </div>
      </MarketErrorBoundaryWithRTL>
    </TelegramProvider>
  );
}
