"""app/telegram_icons.py

Centralized platform identity and Telegram custom emoji resolution.

Architecture:
  - Normalizes product titles into canonical platform identifiers
    (e.g., "Gemini Pro 18 Months" -> "gemini", "Capcut Pro 6M" -> "capcut").
  - Maps canonical platform identifiers to official Telegram custom_emoji_id strings.
  - Returns None for unmapped/unknown platforms to prevent fake IDs or incorrect brand logos.
  - Invariant: Never fabricates placeholder IDs.
"""

from __future__ import annotations

import re
from typing import Mapping


# ---------------------------------------------------------------------------
# Platform Custom Emoji ID Registry
#
# How to populate:
# 1. Create a custom emoji pack on Telegram using @Stickers (/newemojipack).
# 2. Upload the official logo for each platform.
# 3. Copy each sticker's custom_emoji_id and paste it as a string below.
#
# If an ID is not yet available, keep the value as None. The store button
# will safely render without an icon until the real ID is provided.
# ---------------------------------------------------------------------------

PLATFORM_CUSTOM_EMOJI_IDS: dict[str, str | None] = {
    "bolt": "5787604156621531268",
    "brain_fm": "5787295906818695821",
    "capcut": "5787359644133367482",
    "descript": "5787205334548356849",
    "elevenlabs": "5787329467693146446",
    "framer": "5787625631458009034",
    "gamma": "5785239274613907945",
    "gemini": "5787215934527643910",
    "granola": "5787407369809960999",
    "gumloop": "5785025273573416113",
    "higgsfield": "5787681487507693921",
    "linear": "5787324339502193928",
    "lovable": "5787673533228261043",
    "magic_pattern": "5787522874365452556",
    "manus": "5787400399078039545",
    "mobbin": "5785202024362549180",
    "n8n": "5787278928812973463",
    "notion": "5787373044431331331",
    "posthog": "5787273156376927845",
    "quillbot": "5787580620200746942",
    "replit": "5787531563084292530",
    "runway": "5787180445212876532",
    "supabase": "5787613326376706345",
    "warp": "5787211437696884890",
    "wispr_flow": "5787414112908616160",
}

# Recognized platform prefix/keyword matchers (ordered by specificity to prevent partial collisions)
_PLATFORM_KEYWORDS: list[tuple[str, str]] = [
    ("magic pattern", "magic_pattern"),
    ("magic_pattern", "magic_pattern"),
    ("magicpattern", "magic_pattern"),
    ("wispr flow", "wispr_flow"),
    ("wispr_flow", "wispr_flow"),
    ("wisprflow", "wispr_flow"),
    ("brain.fm", "brain_fm"),
    ("brain fm", "brain_fm"),
    ("brain_fm", "brain_fm"),
    ("brainfm", "brain_fm"),
    ("elevenlabs", "elevenlabs"),
    ("eleven_labs", "elevenlabs"),
    ("eleven labs", "elevenlabs"),
    ("elevanlabs", "elevenlabs"),  # Supplier spelling variation
    ("elevan_labs", "elevenlabs"),
    ("elevan labs", "elevenlabs"),
    ("higgsfield", "higgsfield"),
    ("higgs_field", "higgsfield"),
    ("higgsflied", "higgsfield"),  # Supplier spelling variation
    ("posthog", "posthog"),
    ("post_hog", "posthog"),
    ("post hog", "posthog"),
    ("supabase", "supabase"),
    ("quillbot", "quillbot"),
    ("quill_bot", "quillbot"),
    ("quill bot", "quillbot"),
    ("gumloop", "gumloop"),
    ("gum_loop", "gumloop"),
    ("gum loop", "gumloop"),
    ("descript", "descript"),
    ("lovable", "lovable"),
    ("granola", "granola"),
    ("replit", "replit"),
    ("framer", "framer"),
    ("runway", "runway"),
    ("notion", "notion"),
    ("capcut", "capcut"),
    ("cap_cut", "capcut"),
    ("cap cut", "capcut"),
    ("gemini", "gemini"),
    ("google", "gemini"),
    ("mobbin", "mobbin"),
    ("linear", "linear"),
    ("gamma", "gamma"),
    ("manus", "manus"),
    ("warp", "warp"),
    ("bolt", "bolt"),
    ("n8n", "n8n"),
    ("chatgpt", "chatgpt"),
    ("chat_gpt", "chatgpt"),
    ("chat gpt", "chatgpt"),
    ("openai", "chatgpt"),
    ("gpt", "chatgpt"),
    ("claude", "claude"),
    ("anthropic", "claude"),
    ("cursor", "cursor"),
    ("grok", "grok"),
    ("midjourney", "midjourney"),
    ("canva", "canva"),
    ("spotify", "spotify"),
    ("netflix", "netflix"),
]


# Curated high quality product cover visuals (parity with marketplace catalog)
PLATFORM_COVER_IMAGES: dict[str, str] = {
    "gemini": "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=600&auto=format&fit=crop&q=80",
    "chatgpt": "https://images.unsplash.com/photo-1677442136019-21780efad99a?w=600&auto=format&fit=crop&q=80",
    "capcut": "https://images.unsplash.com/photo-1574717024653-61fd2cf4d44d?w=600&auto=format&fit=crop&q=80",
    "claude": "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=600&auto=format&fit=crop&q=80",
    "cursor": "https://images.unsplash.com/photo-1555066931-4365d14bab8c?w=600&auto=format&fit=crop&q=80",
    "elevenlabs": "https://images.unsplash.com/photo-1511671782779-c97d3d27a1d4?w=600&auto=format&fit=crop&q=80",
    "elyum": "https://images.unsplash.com/photo-1620712943543-bcc4688e7485?w=600&auto=format&fit=crop&q=80",
    "notion": "https://images.unsplash.com/photo-1517842645767-c639042777db?w=600&auto=format&fit=crop&q=80",
    "grok": "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=600&auto=format&fit=crop&q=80",
    "midjourney": "https://images.unsplash.com/photo-1634017839464-5c339ebe3cb4?w=600&auto=format&fit=crop&q=80",
    "canva": "https://images.unsplash.com/photo-1626785774573-4b799315345d?w=600&auto=format&fit=crop&q=80",
    "spotify": "https://images.unsplash.com/photo-1614680376593-902f749f7ffc?w=600&auto=format&fit=crop&q=80",
    "netflix": "https://images.unsplash.com/photo-1574375927938-d5a98e8ffe85?w=600&auto=format&fit=crop&q=80",
    "replit": "https://images.unsplash.com/photo-1555066931-4365d14bab8c?w=600&auto=format&fit=crop&q=80",
    "lovable": "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=600&auto=format&fit=crop&q=80",
    "gamma": "https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=600&auto=format&fit=crop&q=80",
    "descript": "https://images.unsplash.com/photo-1590602847861-f357a9332bbc?w=600&auto=format&fit=crop&q=80",
    "quillbot": "https://images.unsplash.com/photo-1455390582262-044cdead277a?w=600&auto=format&fit=crop&q=80",
    "supabase": "https://images.unsplash.com/photo-1558494949-ef010cbdcc31?w=600&auto=format&fit=crop&q=80",
    "posthog": "https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=600&auto=format&fit=crop&q=80",
    "warp": "https://images.unsplash.com/photo-1629654297299-c8506221ca97?w=600&auto=format&fit=crop&q=80",
    "granola": "https://images.unsplash.com/photo-1517842645767-c639042777db?w=600&auto=format&fit=crop&q=80",
    "mobbin": "https://images.unsplash.com/photo-1507238691740-187a5b1d37b8?w=600&auto=format&fit=crop&q=80",
    "runway": "https://images.unsplash.com/photo-1574717024653-61fd2cf4d44d?w=600&auto=format&fit=crop&q=80",
    "framer": "https://images.unsplash.com/photo-1507238691740-187a5b1d37b8?w=600&auto=format&fit=crop&q=80",
    "linear": "https://images.unsplash.com/photo-1555066931-4365d14bab8c?w=600&auto=format&fit=crop&q=80",
}


def get_platform_cover_image(product_name: str | None) -> str | None:
    """Resolve a product name to its standard high quality cover photo.

    Returns None if no specific platform brand is recognized.
    """
    if not product_name:
        return None
    platform = normalize_platform_name(product_name)
    if platform and platform in PLATFORM_COVER_IMAGES:
        return PLATFORM_COVER_IMAGES[platform]
    lower = product_name.lower().strip()
    for key, url in PLATFORM_COVER_IMAGES.items():
        if key.replace("_", " ") in lower or key in lower:
            return url
    return None


def normalize_platform_name(product_name: str) -> str | None:
    """Normalize a product name to its canonical platform identifier.

    Examples:
      "Gemini Pro 18 Months"      -> "gemini"
      "Gemini Pro 12 Months"      -> "gemini"
      "Notion Business 1 Year"    -> "notion"
      "Capcut Pro 6M"             -> "capcut"
      "Elevanlabs Creator 1 Year" -> "elevenlabs"
      "N8N Starter 1 Year"        -> "n8n"
      "Quillbot Premium 1M"       -> "quillbot"
      "Unknown Service 2026"      -> None
    """
    if not product_name:
        return None
    lower = product_name.lower().strip()
    for keyword, platform_id in _PLATFORM_KEYWORDS:
        # Match whole word or prefix boundary
        pattern = r"(?:^|[\s\-_])" + re.escape(keyword) + r"(?:$|[\s\-_])"
        if re.search(pattern, lower) or lower.startswith(keyword):
            return platform_id
    return None


def get_product_custom_emoji_id(
    product_name: str,
    registry: Mapping[str, str | None] | None = None,
) -> str | None:
    """Resolve a product name to its Telegram custom_emoji_id.

    Returns:
      - Non-empty custom_emoji_id string if mapped to a real Telegram ID.
      - None if the platform is unknown, unmapped, or set to None.
    """
    platform = normalize_platform_name(product_name)
    if platform is None:
        return None

    current_registry = registry if registry is not None else PLATFORM_CUSTOM_EMOJI_IDS
    val = current_registry.get(platform)
    if not val or not str(val).strip():
        return None
    return str(val).strip()
