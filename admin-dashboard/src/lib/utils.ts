import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatMoney(amount: string | number | null | undefined, currency = "EGP"): string {
  if (amount === null || amount === undefined || amount === "") {
    return `0.00 ${currency}`;
  }
  const num = typeof amount === "string" ? parseFloat(amount) : amount;
  if (isNaN(num)) {
    return `0.00 ${currency}`;
  }
  return `${num.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`;
}

export function formatDate(isoString: string | null | undefined): string {
  if (!isoString) return "—";
  try {
    const d = new Date(isoString);
    if (isNaN(d.getTime())) return isoString;
    return d.toLocaleString("en-US", {
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
      timeZone: "UTC",
    }) + " UTC";
  } catch {
    return isoString;
  }
}

export function formatPercent(pct: string | number | null | undefined): string {
  if (pct === null || pct === undefined || pct === "") return "0.0%";
  const num = typeof pct === "string" ? parseFloat(pct) : pct;
  if (isNaN(num)) return "0.0%";
  return `${num.toFixed(1)}%`;
}

