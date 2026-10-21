"use client";

import { useEffect, useRef } from "react";

type ModalAccessibilityOptions = {
  isOpen: boolean;
  onRequestClose: () => void;
  /** Set false for critical operations that must not be dismissed with Escape. */
  closeOnEscape?: boolean;
};

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

// Shared modal stack so closing one sheet cannot unlock the page or steal focus
// from another sheet that opened on top of it.
const openModals: symbol[] = [];
let bodyLockCount = 0;
let savedBodyOverflow = "";
let triggerFocus: HTMLElement | null = null;

function lockBodyScroll() {
  if (bodyLockCount === 0) {
    savedBodyOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
  }
  bodyLockCount += 1;
}

function unlockBodyScroll() {
  bodyLockCount = Math.max(0, bodyLockCount - 1);
  if (bodyLockCount === 0) {
    document.body.style.overflow = savedBodyOverflow;
  }
}

/**
 * Focus, scroll-lock and Escape handling for the storefront's custom dialogs.
 * Restores focus to the originating control when the dialog closes.
 */
export function useModalAccessibility<T extends HTMLElement = HTMLDivElement>({
  isOpen,
  onRequestClose,
  closeOnEscape = true,
}: ModalAccessibilityOptions) {
  const containerRef = useRef<T>(null);
  const closeRef = useRef(onRequestClose);
  const escapeRef = useRef(closeOnEscape);

  useEffect(() => {
    closeRef.current = onRequestClose;
    escapeRef.current = closeOnEscape;
  });

  useEffect(() => {
    if (!isOpen || typeof document === "undefined") return;

    const container = containerRef.current;
    const modalId = Symbol("modal");

    if (openModals.length === 0) {
      triggerFocus =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
    }
    openModals.push(modalId);
    lockBodyScroll();

    const focusTimer = window.setTimeout(() => {
      if (openModals[openModals.length - 1] !== modalId) return;
      const firstFocusable = container?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
      (firstFocusable ?? container)?.focus({ preventScroll: true });
    }, 0);

    const handleKeyDown = (event: KeyboardEvent) => {
      // Only the top-most sheet responds to keyboard shortcuts.
      if (openModals[openModals.length - 1] !== modalId) return;

      if (event.key === "Escape" && escapeRef.current) {
        event.preventDefault();
        closeRef.current();
        return;
      }

      if (event.key !== "Tab" || !container) return;

      const focusable = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
        (element) =>
          !element.hasAttribute("disabled") &&
          element.getAttribute("aria-hidden") !== "true" &&
          element.getClientRects().length > 0
      );

      if (focusable.length === 0) {
        event.preventDefault();
        container.focus({ preventScroll: true });
        return;
      }

      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;

      if (!container.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
        return;
      }

      if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown, true);

    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", handleKeyDown, true);

      const stackIndex = openModals.indexOf(modalId);
      if (stackIndex !== -1) openModals.splice(stackIndex, 1);
      unlockBodyScroll();

      if (openModals.length === 0) {
        if (triggerFocus?.isConnected) {
          triggerFocus.focus({ preventScroll: true });
        }
        triggerFocus = null;
      }
    };
  }, [isOpen]);

  return containerRef;
}
