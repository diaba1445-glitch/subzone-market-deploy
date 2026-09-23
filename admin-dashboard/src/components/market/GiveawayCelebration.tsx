"use client";

import React, { useEffect, useRef } from "react";

interface GiveawayCelebrationProps {
  onComplete?: () => void;
  durationMs?: number;
}

interface ConfettiRibbon {
  kind: "ribbon";
  x: number;
  y: number;
  w: number;
  h: number;
  color: string;
  vx: number;
  vy: number;
  angle: number;
  angularVelocity: number;
  wobble: number;
  wobbleSpeed: number;
}

interface EmojiParticle {
  kind: "emoji";
  x: number;
  y: number;
  char: string;
  size: number;
  vx: number;
  vy: number;
  rotation: number;
  rotationSpeed: number;
}

type Particle = ConfettiRibbon | EmojiParticle;

const FESTIVE_COLORS = [
  "#f59e0b", // Amber / Gold
  "#10b981", // Emerald
  "#3b82f6", // Blue
  "#8b5cf6", // Purple
  "#ec4899", // Pink
  "#f97316", // Orange
  "#06b6d4", // Cyan
];

const FESTIVE_EMOJIS = ["🎉", "🎈", "🎁", "⭐", "✨"];

export function GiveawayCelebration({
  onComplete,
  durationMs = 3500,
}: GiveawayCelebrationProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    // 1. Reduced motion check
    const prefersReducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (prefersReducedMotion) {
      // Gentle fallback for users who prefer reduced motion: simple timeout
      const timer = setTimeout(() => {
        if (onComplete) onComplete();
      }, 1500);
      return () => clearTimeout(timer);
    }

    const canvas = canvasRef.current;
    if (!canvas) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let width = (canvas.width = window.innerWidth);
    let height = (canvas.height = window.innerHeight);

    const handleResize = () => {
      if (!canvas) return;
      width = canvas.width = window.innerWidth;
      height = canvas.height = window.innerHeight;
    };
    window.addEventListener("resize", handleResize);

    // 2. Initialize lightweight particles (approx 60 confetti ribbons, 18 festive emojis)
    const particles: Particle[] = [];

    // Ribbons
    for (let i = 0; i < 60; i++) {
      particles.push({
        kind: "ribbon",
        x: width * 0.5 + (Math.random() - 0.5) * (width * 0.7),
        y: Math.random() * -height * 0.4,
        w: 6 + Math.random() * 6,
        h: 10 + Math.random() * 8,
        color: FESTIVE_COLORS[Math.floor(Math.random() * FESTIVE_COLORS.length)],
        vx: (Math.random() - 0.5) * 4,
        vy: 2 + Math.random() * 4,
        angle: Math.random() * Math.PI * 2,
        angularVelocity: (Math.random() - 0.5) * 0.15,
        wobble: Math.random() * Math.PI,
        wobbleSpeed: 0.05 + Math.random() * 0.08,
      });
    }

    // Emojis (🎉, 🎈, 🎁, ⭐, ✨)
    for (let i = 0; i < 20; i++) {
      particles.push({
        kind: "emoji",
        x: Math.random() * width,
        y: Math.random() * -height * 0.3,
        char: FESTIVE_EMOJIS[Math.floor(Math.random() * FESTIVE_EMOJIS.length)],
        size: 20 + Math.random() * 14,
        vx: (Math.random() - 0.5) * 3,
        vy: 1.5 + Math.random() * 3.5,
        rotation: (Math.random() - 0.5) * 0.4,
        rotationSpeed: (Math.random() - 0.5) * 0.04,
      });
    }

    let animationFrameId: number;
    const startTime = performance.now();
    const fadeOutDuration = 800; // last 800ms smoothly fades out

    const render = (now: number) => {
      const elapsed = now - startTime;
      if (elapsed >= durationMs) {
        ctx.clearRect(0, 0, width, height);
        if (onComplete) onComplete();
        return;
      }

      // Calculate global fade-out in final stage
      let globalAlpha = 1;
      const remaining = durationMs - elapsed;
      if (remaining < fadeOutDuration) {
        globalAlpha = Math.max(0, remaining / fadeOutDuration);
      }

      ctx.clearRect(0, 0, width, height);
      ctx.save();
      ctx.globalAlpha = globalAlpha;

      for (const p of particles) {
        if (p.kind === "ribbon") {
          p.x += p.vx;
          p.y += p.vy;
          p.angle += p.angularVelocity;
          p.wobble += p.wobbleSpeed;

          // Gentle sway
          p.x += Math.sin(p.wobble) * 1.2;

          ctx.save();
          ctx.translate(p.x, p.y);
          ctx.rotate(p.angle);
          ctx.scale(Math.cos(p.wobble), 1);
          ctx.fillStyle = p.color;
          ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
          ctx.restore();
        } else if (p.kind === "emoji") {
          p.x += p.vx;
          p.y += p.vy;
          p.rotation += p.rotationSpeed;
          p.x += Math.cos(p.y * 0.02) * 0.8;

          ctx.save();
          ctx.translate(p.x, p.y);
          ctx.rotate(p.rotation);
          ctx.font = `${p.size}px "Segoe UI Emoji", "Apple Color Emoji", sans-serif`;
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(p.char, 0, 0);
          ctx.restore();
        }

        // Loop back up if fallen past bottom during early animation
        if (p.y > height + 20 && remaining > fadeOutDuration) {
          p.y = -20;
          p.x = Math.random() * width;
        }
      }

      ctx.restore();
      animationFrameId = requestAnimationFrame(render);
    };

    animationFrameId = requestAnimationFrame(render);

    return () => {
      cancelAnimationFrame(animationFrameId);
      window.removeEventListener("resize", handleResize);
    };
  }, [durationMs, onComplete]);

  return (
    <div
      className="fixed inset-0 pointer-events-none z-50 overflow-hidden"
      aria-hidden="true"
    >
      <canvas ref={canvasRef} className="w-full h-full block" />
    </div>
  );
}
