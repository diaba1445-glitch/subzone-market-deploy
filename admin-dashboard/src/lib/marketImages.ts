import { MarketProduct } from "@/types/market";

export interface PlatformVisual {
  platformKey: string;
  gradient: string;
  badgeBg: string;
  badgeText: string;
  label: string;
  fallbackImage: string;
}

// Curated high quality visual presets for popular platforms
export const PLATFORM_VISUALS: Record<string, PlatformVisual> = {
  chatgpt: {
    platformKey: "chatgpt",
    gradient: "from-emerald-900/60 via-teal-950/40 to-[#0c121d]",
    badgeBg: "bg-emerald-500/20",
    badgeText: "text-emerald-300",
    label: "OpenAI ChatGPT",
    fallbackImage: "https://images.unsplash.com/photo-1677442136019-21780efad99a?w=600&auto=format&fit=crop&q=80",
  },
  gemini: {
    platformKey: "gemini",
    gradient: "from-blue-900/60 via-indigo-950/40 to-[#0c121d]",
    badgeBg: "bg-blue-500/20",
    badgeText: "text-blue-300",
    label: "Google Gemini",
    fallbackImage: "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=600&auto=format&fit=crop&q=80",
  },
  capcut: {
    platformKey: "capcut",
    gradient: "from-cyan-900/60 via-slate-900 to-[#0c121d]",
    badgeBg: "bg-cyan-500/20",
    badgeText: "text-cyan-300",
    label: "CapCut Pro",
    fallbackImage: "https://images.unsplash.com/photo-1574717024653-61fd2cf4d44d?w=600&auto=format&fit=crop&q=80",
  },
  claude: {
    platformKey: "claude",
    gradient: "from-amber-900/60 via-orange-950/40 to-[#0c121d]",
    badgeBg: "bg-amber-500/20",
    badgeText: "text-amber-300",
    label: "Anthropic Claude",
    fallbackImage: "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=600&auto=format&fit=crop&q=80",
  },
  cursor: {
    platformKey: "cursor",
    gradient: "from-purple-900/60 via-indigo-950/40 to-[#0c121d]",
    badgeBg: "bg-purple-500/20",
    badgeText: "text-purple-300",
    label: "Cursor AI",
    fallbackImage: "https://images.unsplash.com/photo-1555066931-4365d14bab8c?w=600&auto=format&fit=crop&q=80",
  },
  elevenlabs: {
    platformKey: "elevenlabs",
    gradient: "from-pink-900/60 via-purple-950/40 to-[#0c121d]",
    badgeBg: "bg-pink-500/20",
    badgeText: "text-pink-300",
    label: "ElevenLabs Voice",
    fallbackImage: "https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=600&auto=format&fit=crop&q=80",
  },
  elyum: {
    platformKey: "elyum",
    gradient: "from-violet-900/60 via-purple-950/40 to-[#0c121d]",
    badgeBg: "bg-violet-500/20",
    badgeText: "text-violet-300",
    label: "Elyum AI Pro",
    fallbackImage: "https://images.unsplash.com/photo-1620712943543-bcc4688e7485?w=600&auto=format&fit=crop&q=80",
  },
  notion: {
    platformKey: "notion",
    gradient: "from-zinc-800 via-slate-900 to-[#0c121d]",
    badgeBg: "bg-zinc-500/20",
    badgeText: "text-zinc-300",
    label: "Notion Workspace",
    fallbackImage: "https://images.unsplash.com/photo-1517842645767-c639042777db?w=600&auto=format&fit=crop&q=80",
  },
  grok: {
    platformKey: "grok",
    gradient: "from-red-900/60 via-slate-900 to-[#0c121d]",
    badgeBg: "bg-red-500/20",
    badgeText: "text-red-300",
    label: "SuperGrok AI",
    fallbackImage: "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=600&auto=format&fit=crop&q=80",
  },
  midjourney: {
    platformKey: "midjourney",
    gradient: "from-fuchsia-900/60 via-purple-950/40 to-[#0c121d]",
    badgeBg: "bg-fuchsia-500/20",
    badgeText: "text-fuchsia-300",
    label: "Midjourney",
    fallbackImage: "https://images.unsplash.com/photo-1634017839464-5c339ebe3cb4?w=600&auto=format&fit=crop&q=80",
  },
  canva: {
    platformKey: "canva",
    gradient: "from-sky-900/60 via-blue-950/40 to-[#0c121d]",
    badgeBg: "bg-sky-500/20",
    badgeText: "text-sky-300",
    label: "Canva Pro",
    fallbackImage: "https://images.unsplash.com/photo-1626785774573-4b799315345d?w=600&auto=format&fit=crop&q=80",
  },
  adobe: {
    platformKey: "adobe",
    gradient: "from-red-950/70 via-rose-950/40 to-[#0c121d]",
    badgeBg: "bg-red-500/20",
    badgeText: "text-red-300",
    label: "Adobe Creative Cloud",
    fallbackImage: "https://images.unsplash.com/photo-1542744094-3a31727223ec?w=600&auto=format&fit=crop&q=80",
  },
  codex: {
    platformKey: "codex",
    gradient: "from-blue-950/70 via-indigo-950/40 to-[#0c121d]",
    badgeBg: "bg-blue-500/20",
    badgeText: "text-blue-300",
    label: "OpenAI Codex",
    fallbackImage: "https://images.unsplash.com/photo-1555066931-4365d14bab8c?w=600&auto=format&fit=crop&q=80",
  },
};

const DEFAULT_VISUAL: PlatformVisual = {
  platformKey: "subzone",
  gradient: "from-indigo-900/50 via-purple-950/30 to-[#0c121d]",
  badgeBg: "bg-indigo-500/20",
  badgeText: "text-indigo-300",
  label: "Digital Product",
  fallbackImage: "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=600&auto=format&fit=crop&q=80",
};

export function getProductVisual(product: MarketProduct): PlatformVisual {
  const key = (product.platform_key || "").toLowerCase();
  const name = (product.display_name || "").toLowerCase();

  for (const [pKey, visual] of Object.entries(PLATFORM_VISUALS)) {
    if (key.includes(pKey) || name.includes(pKey)) {
      return visual;
    }
  }

  // Check specific keywords
  if (name.includes("chatgpt") || name.includes("gpt") || name.includes("openai")) {
    return PLATFORM_VISUALS.chatgpt;
  }
  if (name.includes("gemini") || name.includes("google")) {
    return PLATFORM_VISUALS.gemini;
  }
  if (name.includes("capcut")) {
    return PLATFORM_VISUALS.capcut;
  }
  if (name.includes("cursor")) {
    return PLATFORM_VISUALS.cursor;
  }
  if (name.includes("elyum")) {
    return PLATFORM_VISUALS.elyum;
  }
  if (name.includes("grok")) {
    return PLATFORM_VISUALS.grok;
  }
  if (name.includes("adobe") || name.includes("photoshop") || name.includes("illustrator")) {
    return PLATFORM_VISUALS.adobe;
  }
  if (name.includes("codex") || name.includes("token")) {
    return PLATFORM_VISUALS.codex;
  }

  return DEFAULT_VISUAL;
}

export function normalizeUploadUrl(url: string): string {
  const trimmed = url.trim();
  const uploadsIdx = trimmed.indexOf("/uploads/");
  if (uploadsIdx !== -1) {
    return trimmed.slice(uploadsIdx);
  }
  if (trimmed.startsWith("uploads/")) {
    return `/${trimmed}`;
  }
  return trimmed;
}

export function getProductCoverUrl(product: MarketProduct): string {
  if (product.image_url && product.image_url.trim()) {
    return normalizeUploadUrl(product.image_url);
  }
  const visual = getProductVisual(product);
  return visual.fallbackImage;
}

export function getAdminProductCoverUrl(product: {
  broadcast_image_url?: string | null;
  name: string;
  custom_name?: string | null;
}): string {
  if (product.broadcast_image_url && product.broadcast_image_url.trim()) {
    return normalizeUploadUrl(product.broadcast_image_url);
  }
  const name = (product.custom_name || product.name || "").toLowerCase();
  for (const [pKey, visual] of Object.entries(PLATFORM_VISUALS)) {
    if (name.includes(pKey)) {
      return visual.fallbackImage;
    }
  }
  if (name.includes("chatgpt") || name.includes("gpt") || name.includes("openai")) {
    return PLATFORM_VISUALS.chatgpt.fallbackImage;
  }
  if (name.includes("gemini") || name.includes("google")) {
    return PLATFORM_VISUALS.gemini.fallbackImage;
  }
  if (name.includes("claude") || name.includes("anthropic")) {
    return PLATFORM_VISUALS.claude.fallbackImage;
  }
  if (name.includes("adobe") || name.includes("creative cloud") || name.includes("photoshop")) {
    return PLATFORM_VISUALS.adobe.fallbackImage;
  }
  if (name.includes("codex") || name.includes("token")) {
    return PLATFORM_VISUALS.codex.fallbackImage;
  }
  return DEFAULT_VISUAL.fallbackImage;
}

