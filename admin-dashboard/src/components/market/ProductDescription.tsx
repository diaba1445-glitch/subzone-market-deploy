"use client";

import React, { useId, useMemo, useState } from "react";
import { Check, ChevronDown, ChevronUp, Copy, ExternalLink, ShieldAlert } from "lucide-react";
import { useTelegram } from "@/context/TelegramContext";
import { safeCopyToClipboard } from "@/lib/clipboard";
import {
  getLinkHostname,
  getLinkPurpose,
  sanitizeExternalUrl,
  splitUrlSuffix,
  URL_PATTERN,
} from "@/lib/linkify";
import { LinkifiedText } from "./LinkifiedText";

interface ProductDescriptionProps {
  rawDescription: string;
}

interface ParsedSection {
  items: Array<{ label: string; value: string }>;
  generalText: string[];
  warranty?: string;
  links: string[];
}

export function cleanTelegramMarkup(text: string): string {
  if (!text) return "";
  // 1. Replace <tg-emoji emoji-id="...">EMOJI</tg-emoji> with just EMOJI
  let cleaned = text.replace(/<tg-emoji[^>]*>(.*?)<\/tg-emoji>/gi, "$1");
  // 2. Remove standalone tg-emoji tags
  cleaned = cleaned.replace(/<\/?tg-emoji[^>]*>/gi, "");
  // 3. Remove html tags like <b>, </b>, <u>, </blockquote>, etc.
  cleaned = cleaned.replace(/<\/?(?:b|u|i|strong|em|code|pre|s|strike|blockquote)[^>]*>/gi, "");
  // 4. Convert <br> to newline
  cleaned = cleaned.replace(/<br\s*\/?>/gi, "\n");
  // 5. Unescape common HTML entities
  cleaned = cleaned
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
  return cleaned.trim();
}

export function ProductDescription({ rawDescription }: ProductDescriptionProps) {
  const { t, haptic } = useTelegram();
  const [copied, setCopied] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const detailsId = useId();

  const cleaned = useMemo(() => cleanTelegramMarkup(rawDescription), [rawDescription]);

  const parsed = useMemo<ParsedSection>(() => {
    const lines = cleaned.split("\n").map((line) => line.trim()).filter(Boolean);

    const items: Array<{ label: string; value: string }> = [];
    const generalText: string[] = [];
    const links: string[] = [];
    let warranty: string | undefined;

    for (const line of lines) {
      const urlMatches = line.match(URL_PATTERN);
      if (urlMatches) {
        for (const match of urlMatches) {
          const safe = sanitizeExternalUrl(splitUrlSuffix(match).url);
          if (safe) links.push(safe);
        }
      }

      if (/warranty:/i.test(line) || /ضمان:/i.test(line)) {
        warranty = line.replace(/^(?:warranty|ضمان):\s*/i, "").trim();
        continue;
      }

      // Key: Value lines (Plan, Credits, Supports, etc.) become a definition list.
      const kvMatch = line.match(/^([^:]{2,20}):\s*(.+)$/i);
      if (kvMatch) {
        const key = kvMatch[1].trim();
        const value = kvMatch[2].trim();
        if (!key.startsWith("http") && value.length < 200) {
          items.push({ label: key, value });
          continue;
        }
      }

      if (/^(?:https?:\/\/|www\.)[^\s]+$/i.test(line)) continue;
      generalText.push(line);
    }

    return {
      items,
      generalText,
      warranty,
      links: Array.from(new Set(links)),
    };
  }, [cleaned]);

  const handleCopy = async () => {
    const success = await safeCopyToClipboard(cleaned);
    if (!success) {
      haptic.notification("error");
      return;
    }
    haptic.notification("success");
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };

  if (!rawDescription) return null;

  const canCollapse =
    cleaned.length > 320 || parsed.items.length > 4 || parsed.generalText.length > 4;
  const isCollapsed = canCollapse && !expanded;

  return (
    <section className="select-text space-y-3" aria-label={t("product_details")}>
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
          {t("product_details")}
        </h3>
        <button
          type="button"
          onClick={handleCopy}
          aria-label={t("copy_description")}
          className={`inline-flex min-h-11 items-center gap-1.5 rounded-xl border px-3 text-2xs font-medium transition-colors ${
            copied
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
              : "border-slate-800 bg-slate-900 text-slate-400 hover:border-slate-700 hover:text-white"
          }`}
        >
          {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
          <span>{copied ? t("copied") : t("copy_description")}</span>
        </button>
        <span className="sr-only" role="status" aria-live="polite">
          {copied ? t("description_copied") : ""}
        </span>
      </div>

      <div
        id={detailsId}
        inert={isCollapsed}
        className={`relative space-y-3 ${isCollapsed ? "max-h-48 overflow-hidden" : ""}`}
      >
        {parsed.items.length > 0 && (
          <dl className="divide-y divide-slate-800/70 border-y border-slate-800/70">
            {parsed.items.map((item, index) => (
              <div key={`${item.label}-${index}`} dir="auto" className="grid gap-0.5 py-2.5 text-start sm:grid-cols-[9rem_1fr] sm:gap-3">
                <dt dir="auto" className="text-start text-2xs font-semibold uppercase tracking-wide text-slate-500">
                  {item.label}
                </dt>
                <dd dir="auto" className="break-words text-start text-[13px] font-medium leading-5 text-slate-200">
                  <LinkifiedText text={item.value} />
                </dd>
              </div>
            ))}
          </dl>
        )}

        {parsed.generalText.length > 0 && (
          <div className="space-y-2 text-[13px] leading-6 text-slate-300">
            {parsed.generalText.map((paragraph, index) => (
              <p key={index} dir="auto" className="break-words text-start">
                <LinkifiedText text={paragraph} />
              </p>
            ))}
          </div>
        )}

        {parsed.warranty && (
          <div className="space-y-1 rounded-xl border border-amber-500/25 bg-amber-500/10 p-3 text-2xs text-amber-200">
            <div className="flex items-center gap-1.5 font-bold text-amber-300">
              <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
              <span>{t("warranty_policy")}</span>
            </div>
            <p dir="auto" className="text-start leading-relaxed text-amber-200/90">
              <LinkifiedText text={parsed.warranty} />
            </p>
          </div>
        )}

        {parsed.links.length > 0 && (
          <div className="space-y-2 pt-1">
            {parsed.links.slice(0, 4).map((link) => {
              const purpose = getLinkPurpose(link);
              const hostname = getLinkHostname(link);
              const label =
                purpose === "redeem"
                  ? t("redeem_link")
                  : purpose === "setup"
                    ? t("setup_guide")
                    : hostname;

              return (
                <a
                  key={link}
                  href={link}
                  target="_blank"
                  rel="noopener noreferrer"
                  title={link}
                  aria-label={`${label} — ${hostname}`}
                  className="flex min-h-11 items-center gap-2 rounded-xl border border-slate-800 bg-slate-900/70 px-3 text-xs font-medium text-primary transition-colors hover:border-slate-700 hover:text-primary-hover"
                >
                  <ExternalLink className="h-3.5 w-3.5 shrink-0" />
                  <span className="shrink-0">{label}</span>
                  {purpose !== "link" && (
                    <span dir="ltr" className="ms-auto truncate text-2xs font-normal text-slate-500">
                      {hostname}
                    </span>
                  )}
                </a>
              );
            })}
          </div>
        )}

        {isCollapsed && (
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-14 bg-gradient-to-t from-[#0d111b] to-transparent" />
        )}
      </div>

      {canCollapse && (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          aria-expanded={expanded}
          aria-controls={detailsId}
          className="inline-flex min-h-11 items-center gap-1.5 text-xs font-semibold text-primary hover:text-primary-hover"
        >
          {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
          {expanded ? t("hide_full_details") : t("show_full_details")}
        </button>
      )}
    </section>
  );
}
