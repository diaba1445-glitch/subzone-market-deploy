"use client";

import React from "react";
import { sanitizeExternalUrl, splitUrlSuffix, URL_PATTERN } from "@/lib/linkify";

interface LinkifiedTextProps {
  text: string;
  className?: string;
}

/**
 * Renders plain text with safe, clickable http(s) links. Supplier text is
 * always rendered as text; no HTML is ever interpreted.
 */
export function LinkifiedText({ text, className }: LinkifiedTextProps) {
  const parts = text.split(URL_PATTERN);

  return (
    <span className={className}>
      {parts.map((part, index) => {
        if (!part) return null;

        // Even indexes are plain text, odd indexes are URLs (capturing group).
        if (index % 2 === 0) {
          return <React.Fragment key={index}>{part}</React.Fragment>;
        }

        const { url, suffix } = splitUrlSuffix(part);
        const href = sanitizeExternalUrl(url);
        if (!href) {
          return <React.Fragment key={index}>{part}</React.Fragment>;
        }

        return (
          <React.Fragment key={index}>
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              dir="ltr"
              onClick={(event) => event.stopPropagation()}
              className="break-all font-medium text-primary underline decoration-primary/40 underline-offset-2 hover:text-primary-hover hover:decoration-primary-hover"
            >
              {url}
            </a>
            {suffix}
          </React.Fragment>
        );
      })}
    </span>
  );
}
