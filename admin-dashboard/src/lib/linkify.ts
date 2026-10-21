/** Shared URL handling for supplier-provided product and delivery text. */

export const URL_PATTERN = /((?:https?:\/\/|www\.)[^\s<>"']+)/gi;
const TRAILING_URL_PUNCTUATION = /[.,;:!?\])}]+$/;

export function splitUrlSuffix(raw: string): { url: string; suffix: string } {
  const match = raw.match(TRAILING_URL_PUNCTUATION);
  if (!match) return { url: raw, suffix: "" };
  return {
    url: raw.slice(0, -match[0].length),
    suffix: match[0],
  };
}

/**
 * Returns a safe absolute http(s) URL, or null for anything else.
 * This is deliberately strict: supplier text must never produce javascript:,
 * data:, file: or other executable schemes.
 */
export function sanitizeExternalUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;

  const candidate = /^www\./i.test(trimmed) ? `https://${trimmed}` : trimmed;

  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return null;
    if (!parsed.hostname) return null;
    return parsed.toString();
  } catch {
    return null;
  }
}

export function extractLinks(text: string): string[] {
  const matches = text.match(URL_PATTERN) ?? [];
  const links = matches
    .map((match) => splitUrlSuffix(match).url)
    .map(sanitizeExternalUrl)
    .filter((url): url is string => Boolean(url));

  return Array.from(new Set(links));
}

export type LinkPurpose = "redeem" | "setup" | "link";

/**
 * Classifies a link only from its verified destination path. Ambiguous links
 * stay generic instead of being mislabelled as redemption or setup links.
 */
export function getLinkPurpose(url: string): LinkPurpose {
  const safe = sanitizeExternalUrl(url);
  if (!safe) return "link";

  let path = "";
  try {
    const parsed = new URL(safe);
    // Query values often contain words like "redeem" without describing the page.
    path = decodeURIComponent(parsed.pathname).toLowerCase();
  } catch {
    return "link";
  }

  if (/\b(redeem|redemption|voucher|gift-code|giftcode)\b/.test(path)) return "redeem";
  if (/\b(setup|config|configure|install|guide|docs?|manual|instructions?|api)\b/.test(path)) {
    return "setup";
  }
  return "link";
}

export function getLinkHostname(url: string): string {
  const safe = sanitizeExternalUrl(url);
  if (!safe) return url;
  try {
    return new URL(safe).hostname.replace(/^www\./, "");
  } catch {
    return safe;
  }
}
