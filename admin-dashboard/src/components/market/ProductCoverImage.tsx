"use client";

import { useState } from "react";
import { ImageOff } from "lucide-react";
import clsx from "clsx";

interface ProductCoverImageProps {
  src: string;
  alt: string;
  label?: string;
  className?: string;
  imageClassName?: string;
  loading?: "lazy" | "eager";
}

/**
 * Product image with a polished, deterministic fallback when the remote image
 * is missing or fails to load. Keeps layout stable in cards, drawers and checkout.
 */
export function ProductCoverImage({
  src,
  alt,
  label,
  className,
  imageClassName,
  loading = "lazy",
}: ProductCoverImageProps) {
  const [prevSrc, setPrevSrc] = useState(src);
  const [failed, setFailed] = useState(false);

  if (src !== prevSrc) {
    setPrevSrc(src);
    setFailed(false);
  }

  const initial = (label || alt || "S").trim().charAt(0).toUpperCase();

  return (
    <div className={clsx("relative overflow-hidden bg-slate-900", className)}>
      {!failed && src ? (
        <img
          src={src}
          alt={alt}
          loading={loading}
          decoding="async"
          onError={() => setFailed(true)}
          className={clsx("h-full w-full object-cover", imageClassName)}
        />
      ) : (
        <div
          role="img"
          aria-label={alt}
          className="flex h-full w-full flex-col items-center justify-center gap-1 bg-gradient-to-br from-slate-800 via-slate-900 to-[#0b0f18] p-2 text-center"
        >
          <span className="text-lg font-bold text-slate-300">{initial}</span>
          <ImageOff className="h-3.5 w-3.5 text-slate-500" aria-hidden="true" />
        </div>
      )}
    </div>
  );
}
