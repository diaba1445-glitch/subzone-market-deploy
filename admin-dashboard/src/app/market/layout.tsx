import type { Metadata, Viewport } from "next";
import { MarketShell } from "./MarketShell";

export const metadata: Metadata = {
  title: "SubZone Store",
  description:
    "SubZone digital marketplace on Telegram — subscriptions, digital products and instant account delivery.",
};

export const viewport: Viewport = {
  themeColor: "#07090e",
  colorScheme: "dark",
  interactiveWidget: "resizes-content",
};

export default function MarketLayout({ children }: { children: React.ReactNode }) {
  return <MarketShell>{children}</MarketShell>;
}
