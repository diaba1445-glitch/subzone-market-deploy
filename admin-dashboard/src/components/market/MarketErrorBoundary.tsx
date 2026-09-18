"use client";

import React from "react";
import { AlertTriangle, RefreshCw, ArrowLeft } from "lucide-react";

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string | null;
  errorId: string | null;
}

interface MarketErrorBoundaryProps {
  children: React.ReactNode;
  /** Optional custom fallback override */
  fallback?: (reset: () => void, errorId: string | null) => React.ReactNode;
  /** The RTL direction to use for the fallback UI */
  isRTL?: boolean;
}

export class MarketErrorBoundary extends React.Component<
  MarketErrorBoundaryProps,
  ErrorBoundaryState
> {
  constructor(props: MarketErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, errorMessage: null, errorId: null };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    // Generate a short incident ID for support reference
    const errorId = Math.random().toString(36).slice(2, 8).toUpperCase();
    // Only expose a safe, generic message to the user — never raw stack traces
    const errorMessage =
      error?.message && error.message.length < 200
        ? error.message
        : "An unexpected error occurred";
    return { hasError: true, errorMessage, errorId };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    // Log full diagnostic details for debugging — not shown to user
    console.error("[MarketErrorBoundary] Caught render error:", {
      errorId: this.state.errorId,
      message: error?.message,
      name: error?.name,
      componentStack: info?.componentStack,
      stack: error?.stack?.slice(0, 800),
    });
  }

  handleReset = () => {
    this.setState({ hasError: false, errorMessage: null, errorId: null });
  };

  render() {
    if (this.state.hasError) {
      if (this.props.fallback) {
        return this.props.fallback(this.handleReset, this.state.errorId);
      }

      const isRTL = this.props.isRTL ?? false;

      return (
        <div
          dir={isRTL ? "rtl" : "ltr"}
          className="min-h-screen bg-[#07090e] flex items-center justify-center p-6"
        >
          <div className="w-full max-w-sm rounded-3xl bg-slate-900/90 border border-white/10 p-6 text-center space-y-5 shadow-2xl">
            {/* Error icon */}
            <div className="w-16 h-16 mx-auto rounded-2xl bg-rose-500/15 border border-rose-500/25 flex items-center justify-center text-rose-400">
              <AlertTriangle className="w-8 h-8" />
            </div>

            {/* Heading */}
            <div className="space-y-1.5">
              <h2 className="font-bold text-base text-white">
                {isRTL ? "حدث خطأ غير متوقع" : "Something went wrong"}
              </h2>
              <p className="text-xs text-slate-400">
                {isRTL
                  ? "حدث خطأ مؤقت. حاول مجدداً أو أعد تحميل التطبيق."
                  : "A temporary error occurred. Please try again or reload the app."}
              </p>
            </div>

            {/* Incident ID — for support without exposing stack */}
            {this.state.errorId && (
              <p className="text-[10px] font-mono text-slate-600">
                {isRTL ? "رمز الخطأ:" : "Ref:"} {this.state.errorId}
              </p>
            )}

            {/* Actions */}
            <div className="flex flex-col gap-2">
              <button
                type="button"
                onClick={this.handleReset}
                className="w-full py-3 px-4 rounded-2xl bg-primary hover:bg-primary-hover font-bold text-white text-sm transition flex items-center justify-center gap-2 min-h-[44px]"
              >
                <RefreshCw className="w-4 h-4" />
                {isRTL ? "حاول مجدداً" : "Try Again"}
              </button>

              <a
                href="/market"
                className="w-full py-3 px-4 rounded-2xl bg-slate-800 hover:bg-slate-700 font-bold text-slate-300 text-sm transition flex items-center justify-center gap-2 min-h-[44px]"
              >
                <ArrowLeft className="w-4 h-4" />
                {isRTL ? "العودة للمتجر" : "Back to Market"}
              </a>
            </div>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

/**
 * Lightweight inline error boundary for sub-sections (e.g. a single widget).
 * Shows a minimal error message inline rather than a full-screen fallback.
 */
interface InlineBoundaryProps {
  children: React.ReactNode;
  label?: string;
}

interface InlineBoundaryState {
  hasError: boolean;
}

export class MarketInlineErrorBoundary extends React.Component<
  InlineBoundaryProps,
  InlineBoundaryState
> {
  constructor(props: InlineBoundaryProps) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): InlineBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error(`[MarketInlineErrorBoundary:${this.props.label ?? "?"}]`, error?.message, info?.componentStack?.slice(0, 300));
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="p-4 rounded-2xl bg-rose-500/10 border border-rose-500/20 text-xs text-rose-400 text-center">
          {this.props.label
            ? `Failed to load ${this.props.label}`
            : "Section failed to load"}
          {" — "}
          <button
            type="button"
            className="underline hover:text-rose-300"
            onClick={() => this.setState({ hasError: false })}
          >
            retry
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
