/**
 * safeCopyToClipboard — Telegram Mini App-compatible clipboard utility.
 *
 * Problems with direct navigator.clipboard usage in Telegram WebView:
 * - Android: requires explicit user permission → throws DOMException: NotAllowedError
 * - Some iOS Telegram versions: navigator.clipboard is undefined → TypeError
 * - HTTP (non-HTTPS): clipboard API unavailable entirely
 *
 * This utility:
 * 1. Validates input.
 * 2. Prefers navigator.clipboard.writeText() when available and permitted.
 * 3. Falls back to document.execCommand('copy') via a temporary textarea.
 * 4. Never throws — returns false on failure.
 * 5. Returns true on success, false on failure.
 */

export async function safeCopyToClipboard(text: string): Promise<boolean> {
  if (!text || typeof text !== "string") return false;

  // Prefer modern Clipboard API
  if (
    typeof navigator !== "undefined" &&
    navigator.clipboard &&
    typeof navigator.clipboard.writeText === "function"
  ) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // DOMException: NotAllowedError or NotSupportedError — fall through to execCommand
    }
  }

  // Fallback: textarea + execCommand (works in Telegram WebView and older browsers)
  if (typeof document !== "undefined") {
    try {
      const textarea = document.createElement("textarea");
      textarea.value = text;
      // Avoid scrolling to bottom
      textarea.style.position = "fixed";
      textarea.style.top = "0";
      textarea.style.left = "0";
      textarea.style.width = "1px";
      textarea.style.height = "1px";
      textarea.style.padding = "0";
      textarea.style.border = "none";
      textarea.style.outline = "none";
      textarea.style.boxShadow = "none";
      textarea.style.background = "transparent";
      textarea.style.opacity = "0";
      textarea.setAttribute("readonly", "");
      textarea.setAttribute("aria-hidden", "true");
      document.body.appendChild(textarea);
      textarea.focus();
      textarea.select();
      const success = document.execCommand("copy");
      document.body.removeChild(textarea);
      return success;
    } catch {
      // execCommand may throw in some sandboxed environments
    }
  }

  return false;
}
