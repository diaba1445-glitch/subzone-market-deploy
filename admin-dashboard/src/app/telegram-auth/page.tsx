"use client";

import React, { useEffect, useState, useRef, Suspense } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "@/context/AuthContext";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Shield, Loader2, AlertCircle, ArrowRight } from "lucide-react";
import { ApiError } from "@/types/api";

function TelegramAuthContent() {
  const router = useRouter();
  const { loginWithTelegramTicket } = useAuth();
  const [statusText, setStatusText] = useState("Verifying Telegram credentials...");
  const [error, setError] = useState<string | null>(null);
  const exchangeAttempted = useRef(false);

  useEffect(() => {
    // Ensure this runs only once in browser
    if (exchangeAttempted.current) return;
    exchangeAttempted.current = true;

    // Initialize Telegram WebApp SDK if running inside Telegram in-app browser
    if (typeof window !== "undefined") {
      try {
        const tg = (window as unknown as { Telegram?: { WebApp?: { ready: () => void; expand: () => void } } }).Telegram?.WebApp;
        if (tg) {
          tg.ready();
          tg.expand();
        }
      } catch {
        // ignore if not inside Telegram
      }
    }

    // Prefetch dashboard page chunks immediately to make transition instant
    router.prefetch("/dashboard");

    let ticket: string | null = null;

    // 1. Extract ticket from URL fragment (#ticket=...) or query param (?ticket=...)
    if (typeof window !== "undefined") {
      if (window.location.hash) {
        const hashStr = window.location.hash.replace(/^#/, "");
        const hashParams = new URLSearchParams(hashStr);
        ticket = hashParams.get("ticket");
      }

      // Fallback: check query parameter if fragment is absent
      if (!ticket && window.location.search) {
        const searchParams = new URLSearchParams(window.location.search);
        ticket = searchParams.get("ticket");
      }

      // 2. IMMEDIATELY scrub ticket from browser address bar to eliminate trace in history
      window.history.replaceState({}, document.title, window.location.pathname);
    }

    if (!ticket) {
      setError("No authentication ticket provided. Please launch the admin dashboard from the authorized Telegram bot.");
      return;
    }

    const performExchange = async (rawTicket: string) => {
      try {
        setStatusText("Authenticating session with server...");
        await loginWithTelegramTicket(rawTicket);
        setStatusText("Redirecting to Admin Dashboard...");
        // Ensure webview persists the first-party cookie before loading dashboard
        window.location.replace("/dashboard");
      } catch (err) {
        if (err instanceof ApiError) {
          if (err.status === 401) {
            setError("This login ticket is invalid, expired, or has already been used.");
          } else if (err.status === 403) {
            setError(err.message || "Your Telegram administrator authorization has been revoked or is not mapped to an active admin account.");
          } else if (err.status === 429) {
            setError("Too many login attempts. Please wait 60 seconds before trying again.");
          } else {
            setError(err.message || "An error occurred during Telegram authentication.");
          }
        } else {
          setError("Network error: Could not reach the administration server.");
        }
      }
    };

    performExchange(ticket);
  }, [loginWithTelegramTicket, router]);

  return (
    <div className="min-h-screen flex items-center justify-center p-4 bg-[#090d16] relative overflow-hidden">
      {/* Background ambient glow */}
      <div className="absolute -top-40 -left-40 w-96 h-96 bg-emerald-600/10 rounded-full blur-3xl pointer-events-none" />
      <div className="absolute -bottom-40 -right-40 w-96 h-96 bg-cyan-600/10 rounded-full blur-3xl pointer-events-none" />

      <div className="w-full max-w-md relative z-10">
        {/* Brand header */}
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-12 h-12 rounded-xl bg-emerald-950/80 border border-emerald-500/40 text-emerald-400 font-bold text-xl shadow-lg shadow-emerald-950/50 mb-3">
            <Shield className="w-6 h-6" />
          </div>
          <h1 className="text-xl font-bold tracking-tight text-white">SUBZONE</h1>
          <p className="text-xs text-slate-400 mt-1 uppercase tracking-wider font-medium">
            Telegram Administrator Gateway
          </p>
        </div>

        <Card className="border-slate-800 bg-slate-900/90 shadow-2xl">
          <CardHeader className="pb-4">
            <CardTitle className="text-lg">
              {error ? "Authentication Failed" : "Authenticating"}
            </CardTitle>
            <CardDescription>
              {error
                ? "Could not verify your single-use login ticket."
                : "Establishing secure administrator session..."}
            </CardDescription>
          </CardHeader>

          <CardContent className="space-y-5">
            {error ? (
              <>
                <Alert variant="error">
                  <div className="flex items-start gap-2">
                    <AlertCircle className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />
                    <span>{error}</span>
                  </div>
                </Alert>

                <div className="pt-2">
                  <Link href="/login" className="w-full block">
                    <Button variant="primary" className="w-full justify-center">
                      Sign in with Username &amp; Password
                      <ArrowRight className="w-4 h-4 ml-2" />
                    </Button>
                  </Link>
                </div>
              </>
            ) : (
              <div className="py-8 flex flex-col items-center justify-center text-center space-y-4">
                <Loader2 className="w-8 h-8 text-emerald-400 animate-spin" />
                <p className="text-sm text-slate-300 font-medium">{statusText}</p>
                <p className="text-xs text-slate-500">
                  Tickets are single-use and expire within 90 seconds.
                </p>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

export default function TelegramAuthPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen flex items-center justify-center bg-[#090d16] text-slate-400">
          <Loader2 className="w-8 h-8 text-emerald-400 animate-spin" />
        </div>
      }
    >
      <TelegramAuthContent />
    </Suspense>
  );
}
