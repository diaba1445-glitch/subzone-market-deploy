"use client";

import React, { useMemo } from "react";
import {
  ShieldAlert,
  CheckCircle2,
  ExternalLink,
  Layers,
  Sparkles,
  Info,
} from "lucide-react";

interface ProductDescriptionProps {
  rawDescription: string;
}

interface ParsedSection {
  title?: string;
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
  const parsed = useMemo<ParsedSection>(() => {
    const cleaned = cleanTelegramMarkup(rawDescription);
    const lines = cleaned.split("\n").map((l) => l.trim()).filter(Boolean);

    const items: Array<{ label: string; value: string }> = [];
    const generalText: string[] = [];
    const links: string[] = [];
    let warranty: string | undefined = undefined;

    for (const line of lines) {
      // Check for URLs
      const urlMatch = line.match(/(https?:\/\/[^\s]+)/gi);
      if (urlMatch) {
        links.push(...urlMatch);
      }

      // Check for Warranty line
      if (/warranty:/i.test(line) || /ضمان:/i.test(line)) {
        warranty = line.replace(/^(?:warranty|ضمان):\s*/i, "").trim();
        continue;
      }

      // Check for Key: Value patterns (e.g. Plan: Pro 1 Month, Credits: 3,500, Supports: Veo 3)
      const kvMatch = line.match(/^([^:]{2,20}):\s*(.+)$/i);
      if (kvMatch) {
        const key = kvMatch[1].trim();
        const val = kvMatch[2].trim();
        // Ignore lines that look like generic sentences or URLs
        if (!key.startsWith("http") && val.length < 200) {
          items.push({ label: key, value: val });
          continue;
        }
      }

      // If line is just a URL, skip adding to general text since it's in links
      if (/^https?:\/\/[^\s]+$/i.test(line)) {
        continue;
      }

      generalText.push(line);
    }

    return { items, generalText, warranty, links };
  }, [rawDescription]);

  if (!rawDescription) return null;

  return (
    <div className="space-y-3">
      {/* Specifications / Key-Value Grid */}
      {parsed.items.length > 0 && (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {parsed.items.map((item, idx) => (
            <div
              key={idx}
              className="p-2.5 rounded-xl bg-slate-900/80 border border-slate-800/80 flex items-start gap-2 text-xs"
            >
              <div className="w-1.5 h-1.5 rounded-full bg-indigo-400 mt-1.5 shrink-0" />
              <div>
                <span className="font-semibold text-slate-400 block text-[11px]">
                  {item.label}
                </span>
                <span className="font-bold text-white text-xs leading-snug">
                  {item.value}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Clean General Description Paragraphs */}
      {parsed.generalText.length > 0 && (
        <div className="p-3.5 bg-slate-900/60 rounded-xl border border-slate-800/70 space-y-2 text-xs text-slate-300 leading-relaxed">
          {parsed.generalText.map((paragraph, idx) => (
            <p key={idx}>{paragraph}</p>
          ))}
        </div>
      )}

      {/* Warranty Notice Box */}
      {parsed.warranty && (
        <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/25 text-xs text-amber-200 space-y-1">
          <div className="flex items-center gap-1.5 font-bold text-amber-300">
            <ShieldAlert className="w-3.5 h-3.5 shrink-0" />
            <span>Warranty & Policy (سياسة الضمان)</span>
          </div>
          <p className="text-[11px] text-amber-200/90 leading-relaxed">
            {parsed.warranty}
          </p>
        </div>
      )}

      {/* External Link Buttons if any */}
      {parsed.links.length > 0 && (
        <div className="flex flex-wrap gap-2 pt-1">
          {parsed.links.slice(0, 2).map((link, idx) => {
            let hostname = link;
            try {
              hostname = new URL(link).hostname.replace(/^www\./, "");
            } catch {}
            return (
              <a
                key={idx}
                href={link}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-slate-900 border border-slate-800 hover:border-slate-700 text-indigo-400 text-xs font-medium hover:text-indigo-300 transition-colors"
              >
                <span>{hostname}</span>
                <ExternalLink className="w-3 h-3" />
              </a>
            );
          })}
        </div>
      )}
    </div>
  );
}
