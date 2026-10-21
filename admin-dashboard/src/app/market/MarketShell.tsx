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
      className="fixed bottom-0 left-0 right-0 z-40 border-t border-slate-800/80 bg-[#0c101a]/95 px-2 py-2 backdrop-blur-xl safe-area-bottom"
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
                "flex min-h-[48px] flex-col items-center justify-center rounded-2xl px-1 py-1.5 transition-colors duration-200",
                item.active
                  ? "font-bold text-primary"
                  : "text-slate-400 hover:text-slate-200"
              )}
            >
              <span
                className={clsx(
                  "mb-0.5 rounded-xl p-1.5 transition-colors",
                  item.active ? "bg-primary/15 text-primary" : ""
                )}
              >
                <Icon className="h-5 w-5" />
              </span>
              <span className="max-w-full truncate text-[11px] leading-tight tracking-tight">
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
        <div className="relative min-h-screen overflow-x-hidden bg-[#07090e] pb-24 text-slate-100">
          <main className="mx-auto max-w-lg px-4 pt-3">{children}</main>
          <MarketBottomNav />
        </div>
      </MarketErrorBoundaryWithRTL>
    </TelegramProvider>
  );
}
