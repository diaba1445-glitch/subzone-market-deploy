"use client";

import React, { useState, Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getPricingSettings,
  updatePricingSettings,
  refreshPricingFx,
  resetPricingSettings,
  getProductPricing,
  setProductPriceOverride,
  updatePaymentMethodSettings,
} from "@/lib/api/pricing";
import { getProducts } from "@/lib/api/products";
import { PricingSettings, ProductPriceBreakdown } from "@/types/models";
import { ApiError } from "@/lib/api/client";
import { formatMoney, formatPercent, formatDate } from "@/lib/utils";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  DollarSign,
  Settings2,
  RotateCcw,
  Save,
  CheckCircle2,
  AlertTriangle,
  RefreshCw,
  Search,
  ShieldCheck,
  Package,
  Coins,
  TrendingUp,
  Lock,
} from "lucide-react";

interface PricingSettingsFormProps {
  settings: PricingSettings;
}

function PricingSettingsForm({ settings }: PricingSettingsFormProps) {
  const queryClient = useQueryClient();

  const [markupPercent, setMarkupPercent] = useState(String(settings.default_markup_percent));
  const [minProfitEgp, setMinProfitEgp] = useState(String(settings.min_profit_egp));
  const [gatewayFeePercent, setGatewayFeePercent] = useState(String(settings.estimated_gateway_fee_percent));
  const [riskReserveEgp, setRiskReserveEgp] = useState(String(settings.risk_reserve_egp));

  const [settingsFormError, setSettingsFormError] = useState<string | null>(null);
  const [settingsSuccess, setSettingsSuccess] = useState<string | null>(null);

  const updateSettingsMutation = useMutation({
    mutationFn: () =>
      updatePricingSettings({
        markup_percent: markupPercent ? Number(markupPercent) : undefined,
        min_profit_egp: minProfitEgp ? Number(minProfitEgp) : undefined,
        gateway_fee_percent: gatewayFeePercent ? Number(gatewayFeePercent) : undefined,
        risk_reserve_egp: riskReserveEgp ? Number(riskReserveEgp) : undefined,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pricing-settings"] });
      setSettingsSuccess("Global pricing settings updated successfully.");
      setSettingsFormError(null);
      setTimeout(() => setSettingsSuccess(null), 4000);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | undefined;
      setSettingsFormError(detail?.message || err.message || "Failed to update pricing settings.");
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setSettingsFormError(null);
    updateSettingsMutation.mutate();
  };

  return (
    <Card className="border-slate-800/80 bg-slate-900/70 shadow-xl">
      <CardContent className="pt-6">
        {settingsSuccess && (
          <Alert variant="success" className="mb-4">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 text-emerald-400" />
              <span>{settingsSuccess}</span>
            </div>
          </Alert>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {settingsFormError && <Alert variant="error">{settingsFormError}</Alert>}

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <Input
              label="Default Markup (%)"
              type="number"
              step="0.1"
              min="0"
              placeholder="e.g., 20.0"
              value={markupPercent}
              onChange={(e) => setMarkupPercent(e.target.value)}
              helperText="Percentage added above supplier procurement cost"
              required
            />

            <Input
              label="Minimum Profit Floor (EGP)"
              type="number"
              step="0.01"
              min="0"
              placeholder="e.g., 15.00"
              value={minProfitEgp}
              onChange={(e) => setMinProfitEgp(e.target.value)}
              helperText="Absolute minimum profit required per fulfilled order"
              required
            />

            <Input
              label="Estimated Gateway Fee (%)"
              type="number"
              step="0.1"
              min="0"
              placeholder="e.g., 3.0"
              value={gatewayFeePercent}
              onChange={(e) => setGatewayFeePercent(e.target.value)}
              helperText="Estimated transaction fee deducted by payment gateways"
              required
            />

            <Input
              label="Risk Reserve Buffer (EGP)"
              type="number"
              step="0.01"
              min="0"
              placeholder="e.g., 5.00"
              value={riskReserveEgp}
              onChange={(e) => setRiskReserveEgp(e.target.value)}
              helperText="Fixed safety buffer for refund & chargeback coverage"
              required
            />
          </div>

          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pt-4 border-t border-slate-800/80">
            <div className="text-[11px] text-slate-500">
              {settings.updated_at && (
                <span>Last updated: {formatDate(settings.updated_at)}</span>
              )}
            </div>

            <Button
              type="submit"
              loading={updateSettingsMutation.isPending}
              className="gap-2"
            >
              <Save className="w-4 h-4" />
              <span>Save Global Pricing Settings</span>
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

interface ExchangeRateCryptoEngineProps {
  settings: PricingSettings;
}

function ExchangeRateCryptoEngine({ settings }: ExchangeRateCryptoEngineProps) {
  const queryClient = useQueryClient();

  const [rateMode, setRateMode] = useState<"MANUAL" | "AUTO_LIVE">(
    (settings.rate_mode as "MANUAL" | "AUTO_LIVE") || "MANUAL"
  );
  const [manualRate, setManualRate] = useState<string>(
    settings.manual_usd_to_egp_rate ? String(settings.manual_usd_to_egp_rate) : "50.00"
  );
  const [adminSpread, setAdminSpread] = useState<string>(
    settings.admin_spread_egp !== undefined && settings.admin_spread_egp !== null
      ? String(settings.admin_spread_egp)
      : "0.00"
  );

  const [formError, setFormError] = useState<string | null>(null);
  const [formSuccess, setFormSuccess] = useState<string | null>(null);

  const hasUnsavedChanges =
    rateMode !== (settings.rate_mode || "MANUAL") ||
    manualRate !== String(settings.manual_usd_to_egp_rate ?? "") ||
    adminSpread !== String(settings.admin_spread_egp ?? "0.00");

  const saveSettingsMutation = useMutation({
    mutationFn: () => {
      const parsedManual = parseFloat(manualRate);
      if (rateMode === "MANUAL" && (isNaN(parsedManual) || parsedManual <= 0)) {
        throw new Error("Manual USD/EGP rate must be a positive number.");
      }
      const parsedSpread = parseFloat(adminSpread);
      if (isNaN(parsedSpread) || parsedSpread < 0) {
        throw new Error("Admin spread must be a valid non-negative number.");
      }

      return updatePricingSettings({
        rate_mode: rateMode,
        manual_usd_to_egp_rate: parsedManual,
        admin_spread_egp: parsedSpread,
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pricing-settings"] });
      setFormSuccess("Exchange rate & FX controls saved successfully.");
      setFormError(null);
      setTimeout(() => setFormSuccess(null), 4000);
    },
    onError: (err: ApiError | Error) => {
      const detail = (err as ApiError).detail as { error?: string; message?: string } | undefined;
      setFormError(detail?.message || err.message || "Failed to update exchange rate settings.");
    },
  });

  const refreshFxMutation = useMutation({
    mutationFn: refreshPricingFx,
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["pricing-settings"] });
      setFormSuccess(
        `Live FX rate refreshed successfully: 1 USD = ${data.live_usd_to_egp_rate ?? data.effective_usd_to_egp_rate} EGP`
      );
      setFormError(null);
      setTimeout(() => setFormSuccess(null), 4000);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | undefined;
      setFormError(detail?.message || err.message || "Failed to refresh live exchange rate from external provider.");
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setFormError(null);
    saveSettingsMutation.mutate();
  };

  const previewEffective =
    rateMode === "MANUAL"
      ? manualRate
      : (
          (parseFloat(String(settings.live_usd_to_egp_rate || 50)) || 50) +
          (parseFloat(adminSpread) || 0)
        ).toFixed(2);

  return (
    <div className="space-y-6">
      {formSuccess && (
        <Alert variant="success">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-400" />
            <span>{formSuccess}</span>
          </div>
        </Alert>
      )}

      {formError && (
        <Alert variant="error">
          <div className="flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-rose-400" />
            <span>{formError}</span>
          </div>
        </Alert>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Exchange Rate Engine Card */}
        <Card className="lg:col-span-2 border-slate-800/80 bg-slate-900/70 shadow-xl">
          <CardHeader className="border-b border-slate-800 pb-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div>
                <CardTitle className="text-sm font-semibold text-white flex items-center gap-2">
                  <TrendingUp className="w-4 h-4 text-emerald-400" />
                  <span>USD/EGP Exchange Rate Engine</span>
                </CardTitle>
                <CardDescription className="text-xs text-slate-400">
                  Control how USD & USDT prices are converted from base EGP prices across customer MiniApp and CryptoBot checkout.
                </CardDescription>
              </div>

              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => refreshFxMutation.mutate()}
                loading={refreshFxMutation.isPending}
                className="gap-1.5 text-xs self-start sm:self-auto border-slate-700 hover:bg-slate-800"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${refreshFxMutation.isPending ? "animate-spin text-emerald-400" : ""}`} />
                <span>Refresh Live Rate</span>
              </Button>
            </div>
          </CardHeader>

          <CardContent className="pt-6">
            <form onSubmit={handleSubmit} className="space-y-6">
              {/* Mode Selection Toggle */}
              <div className="space-y-2">
                <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider">
                  Exchange Rate Mode
                </label>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div
                    onClick={() => setRateMode("MANUAL")}
                    className={`cursor-pointer p-4 rounded-xl border transition-all ${
                      rateMode === "MANUAL"
                        ? "bg-emerald-950/20 border-emerald-500/80 shadow-md ring-1 ring-emerald-500/50"
                        : "bg-slate-950/60 border-slate-800 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between mb-1">
                      <span className="text-xs font-bold text-white">MANUAL (Fixed Rate)</span>
                      <input
                        type="radio"
                        checked={rateMode === "MANUAL"}
                        onChange={() => setRateMode("MANUAL")}
                        className="accent-emerald-500"
                      />
                    </div>
                    <p className="text-[11px] text-slate-400">
                      Use an operator-configured fixed rate. Never fluctuates with upstream market changes.
                    </p>
                  </div>

                  <div
                    onClick={() => setRateMode("AUTO_LIVE")}
                    className={`cursor-pointer p-4 rounded-xl border transition-all ${
                      rateMode === "AUTO_LIVE"
                        ? "bg-emerald-950/20 border-emerald-500/80 shadow-md ring-1 ring-emerald-500/50"
                        : "bg-slate-950/60 border-slate-800 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between mb-1">
                      <span className="text-xs font-bold text-white">AUTO_LIVE (Live FX + Spread)</span>
                      <input
                        type="radio"
                        checked={rateMode === "AUTO_LIVE"}
                        onChange={() => setRateMode("AUTO_LIVE")}
                        className="accent-emerald-500"
                      />
                    </div>
                    <p className="text-[11px] text-slate-400">
                      Fetches live market FX and automatically applies your configured EGP profit spread.
                    </p>
                  </div>
                </div>
              </div>

              {/* Rate Inputs */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <Input
                  label="Manual USD/EGP Rate"
                  type="number"
                  step="0.01"
                  min="0.01"
                  placeholder="e.g., 50.00"
                  value={manualRate}
                  onChange={(e) => setManualRate(e.target.value)}
                  disabled={rateMode !== "MANUAL"}
                  helperText={
                    rateMode === "MANUAL"
                      ? "Active: Used directly for all customer USD/USDT conversions"
                      : "Inactive: Switch to MANUAL mode to enforce this rate"
                  }
                  required={rateMode === "MANUAL"}
                />

                <Input
                  label="Admin EGP Spread (+EGP)"
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="e.g., 0.50"
                  value={adminSpread}
                  onChange={(e) => setAdminSpread(e.target.value)}
                  helperText="Spread added above live FX market rate (effective = live_rate + spread)"
                  required
                />
              </div>

              {/* Rate Breakdown Overview */}
              <div className="p-4 rounded-xl bg-slate-950/80 border border-slate-800/80 grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div>
                  <div className="text-[11px] text-slate-500 uppercase font-medium">Effective Rate</div>
                  <div className="text-lg font-bold text-emerald-400">
                    1 USD = {settings.effective_usd_to_egp_rate || previewEffective} EGP
                  </div>
                  <div className="text-[10px] text-slate-400">
                    {hasUnsavedChanges ? `Preview: ~${previewEffective} EGP` : "Currently Active"}
                  </div>
                </div>

                <div>
                  <div className="text-[11px] text-slate-500 uppercase font-medium">Upstream Market Rate</div>
                  <div className="text-lg font-semibold text-slate-200">
                    {settings.live_usd_to_egp_rate ? `1 USD = ${settings.live_usd_to_egp_rate} EGP` : "Unavailable"}
                  </div>
                  <div className="text-[10px] text-slate-400 truncate" title={settings.live_rate_source || "Open Exchange Rates"}>
                    Source: {settings.live_rate_source || "ER-API"}
                  </div>
                </div>

                <div>
                  <div className="text-[11px] text-slate-500 uppercase font-medium">Last FX Refresh</div>
                  <div className="text-xs font-medium text-slate-300 mt-1">
                    {settings.live_rate_updated_at ? formatDate(settings.live_rate_updated_at) : "Never"}
                  </div>
                  <div className="text-[10px] text-slate-500 mt-0.5">
                    Mode: <span className="font-semibold text-slate-300">{settings.rate_mode || "MANUAL"}</span>
                  </div>
                </div>
              </div>

              {/* Form Action Bar */}
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pt-4 border-t border-slate-800/80">
                <div className="text-[11px] text-slate-500">
                  {hasUnsavedChanges ? (
                    <span className="text-amber-400 font-medium">● You have unsaved rate changes</span>
                  ) : (
                    <span>All rate settings in sync with server</span>
                  )}
                </div>

                <Button
                  type="submit"
                  loading={saveSettingsMutation.isPending}
                  className="gap-2"
                >
                  <Save className="w-4 h-4" />
                  <span>Save Exchange Rate Settings</span>
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>

        {/* CryptoBot Gateway Status Card */}
        <Card className="border-slate-800/80 bg-slate-900/70 shadow-xl flex flex-col justify-between">
          <div>
            <CardHeader className="border-b border-slate-800 pb-4">
              <CardTitle className="text-sm font-semibold text-white flex items-center gap-2">
                <Coins className="w-4 h-4 text-cyan-400" />
                <span>Payment Provider Controls</span>
              </CardTitle>
              <CardDescription className="text-xs text-slate-400">
                Pause or activate Sha7nawy and CryptoBot for new customer payments.
              </CardDescription>
            </CardHeader>

            <CardContent className="pt-6 space-y-4">
              <PaymentMethodsControls settings={settings} />
              <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800/80 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-400">API Token:</span>
                  <Badge variant={settings.cryptobot_configured ? "success" : "danger"}>
                    {settings.cryptobot_configured ? "Configured" : "Not Configured"}
                  </Badge>
                </div>

                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-400">Accepting Payments:</span>
                  <Badge variant={settings.cryptobot_active ? "success" : "warning"}>
                    {settings.cryptobot_active ? "Active" : "Disabled"}
                  </Badge>
                </div>

                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-400">Network:</span>
                  <span className="font-mono text-xs text-cyan-300 uppercase font-semibold">
                    {settings.cryptobot_network || "mainnet"}
                  </span>
                </div>

                <div className="flex items-center justify-between text-xs">
                  <span className="text-slate-400">Supported Asset:</span>
                  <span className="font-mono text-xs text-slate-200 font-semibold">USDT (TRC20 / TON)</span>
                </div>
              </div>

              <div className="p-3.5 rounded-xl bg-slate-950/70 border border-slate-800/80 space-y-2">
                <div className="text-xs font-semibold text-slate-300">Authoritative Webhook Path</div>
                <div className="font-mono text-[11px] text-cyan-400 bg-slate-900 px-2 py-1 rounded border border-slate-800 truncate select-all">
                  /api/v1/webhooks/cryptobot
                </div>
                <div className="text-[10px] text-slate-500">
                  Signed HMAC-SHA256 verification active. Duplicate webhook prevention with idempotency locking.
                </div>
              </div>

              <div className="p-3 rounded-lg bg-indigo-950/20 border border-indigo-800/40 text-[11px] text-indigo-300 flex items-start gap-2">
                <Lock className="w-4 h-4 text-indigo-400 shrink-0 mt-0.5" />
                <span>
                  Tokens and private credentials are never exposed to the browser. Final invoice amounts are server-computed.
                </span>
              </div>
            </CardContent>
          </div>
        </Card>
      </div>
    </div>
  );
}

function PaymentMethodsControls({ settings }: { settings: PricingSettings }) {
  const queryClient = useQueryClient();
  const [sha7nawyEnabled, setSha7nawyEnabled] = useState(settings.sha7nawy_enabled !== false);
  const [cryptobotEnabled, setCryptobotEnabled] = useState(settings.cryptobot_enabled !== false);
  const [error, setError] = useState<string | null>(null);

  React.useEffect(() => {
    setSha7nawyEnabled(settings.sha7nawy_enabled !== false);
    setCryptobotEnabled(settings.cryptobot_enabled !== false);
  }, [settings.sha7nawy_enabled, settings.cryptobot_enabled]);

  const updateMutation = useMutation({
    mutationFn: updatePaymentMethodSettings,
    onSuccess: (updated) => {
      setSha7nawyEnabled(updated.sha7nawy_enabled !== false);
      setCryptobotEnabled(updated.cryptobot_enabled !== false);
      setError(null);
      queryClient.invalidateQueries({ queryKey: ["pricing-settings"] });
    },
    onError: (err: ApiError, payload) => {
      setError(err.message || "Could not update payment availability.");
      if (payload.sha7nawy_enabled !== undefined) setSha7nawyEnabled(!payload.sha7nawy_enabled);
      if (payload.cryptobot_enabled !== undefined) setCryptobotEnabled(!payload.cryptobot_enabled);
      queryClient.invalidateQueries({ queryKey: ["pricing-settings"] });
    },
  });

  const toggle = (provider: "sha7nawy" | "cryptobot") => {
    const enabled = provider === "sha7nawy" ? !sha7nawyEnabled : !cryptobotEnabled;
    if (provider === "sha7nawy") setSha7nawyEnabled(enabled);
    else setCryptobotEnabled(enabled);
    setError(null);
    updateMutation.mutate(
      provider === "sha7nawy" ? { sha7nawy_enabled: enabled } : { cryptobot_enabled: enabled }
    );
  };

  return (
    <div className="rounded-xl border border-slate-800/80 bg-slate-950/70 p-3.5 space-y-3">
      <div>
        <div className="text-xs font-semibold text-white">Customer Payment Options</div>
        <p className="mt-1 text-[10px] text-slate-500">Changes apply to new checkouts and deposits.</p>
      </div>
      <PaymentMethodToggleRow
        label="Sha7nawy (Egyptian wallets)"
        enabled={sha7nawyEnabled}
        active={settings.sha7nawy_active === true}
        configured={settings.sha7nawy_configured === true}
        masterEnabled
        disabled={updateMutation.isPending}
        onToggle={() => toggle("sha7nawy")}
      />
      <PaymentMethodToggleRow
        label="CryptoBot (USDT)"
        enabled={cryptobotEnabled}
        active={settings.cryptobot_active === true}
        configured={settings.cryptobot_configured === true}
        masterEnabled={settings.cryptobot_master_enabled !== false}
        disabled={updateMutation.isPending}
        onToggle={() => toggle("cryptobot")}
      />
      {error && <p role="alert" className="text-[11px] text-rose-300">{error}</p>}
    </div>
  );
}

function PaymentMethodToggleRow({
  label,
  enabled,
  active,
  configured,
  masterEnabled,
  disabled,
  onToggle,
}: {
  label: string;
  enabled: boolean;
  active: boolean;
  configured: boolean;
  masterEnabled: boolean;
  disabled: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <div className="min-w-0">
        <div className="text-xs text-slate-200">{label}</div>
        <div className="mt-0.5 text-[10px] text-slate-500">
          {active
            ? "Accepting payments"
            : !configured
              ? "Provider credentials not configured"
              : !masterEnabled
                ? "Disabled by server configuration"
                : "Disabled"}
        </div>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        aria-label={`${label} ${enabled ? "enabled" : "disabled"}`}
        disabled={disabled}
        onClick={onToggle}
        className={`relative h-6 w-11 shrink-0 rounded-full border transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
          enabled ? "border-emerald-500 bg-emerald-600" : "border-slate-600 bg-slate-700"
        }`}
      >
        <span
          className={`absolute left-0.5 top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${
            enabled ? "translate-x-5" : "translate-x-0"
          }`}
        />
      </button>
    </div>
  );
}

interface ProductOverrideFormProps {
  breakdown: ProductPriceBreakdown;
  productId: number;
}

function ProductOverrideForm({ breakdown, productId }: ProductOverrideFormProps) {
  const queryClient = useQueryClient();

  const [overrideInput, setOverrideInput] = useState(
    breakdown.override_price_egp ? String(breakdown.override_price_egp) : ""
  );
  const [overrideError, setOverrideError] = useState<string | null>(null);
  const [overrideSuccess, setOverrideSuccess] = useState<string | null>(null);

  const setOverrideMutation = useMutation({
    mutationFn: (newPrice: string | null) =>
      setProductPriceOverride(productId, { override_price_egp: newPrice }),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["product-pricing", productId] });
      queryClient.invalidateQueries({ queryKey: ["product", productId] });
      queryClient.invalidateQueries({ queryKey: ["products"] });
      setOverrideError(null);
      if (updated.override_active) {
        setOverrideSuccess(`Price override set to ${formatMoney(updated.final_customer_price_egp, "EGP")}.`);
      } else {
        setOverrideSuccess("Reverted to formula suggested price.");
        setOverrideInput("");
      }
      setTimeout(() => setOverrideSuccess(null), 4000);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | undefined;
      setOverrideError(
        detail?.message ||
          (err.status === 422
            ? "Price override violates the server minimum profit requirement."
            : err.message || "Failed to set price override.")
      );
    },
  });

  const handleApplyOverride = (e: React.FormEvent) => {
    e.preventDefault();
    if (!overrideInput.trim()) {
      setOverrideError("Please enter a valid price override value.");
      return;
    }
    const val = parseFloat(overrideInput);
    if (isNaN(val) || val <= 0) {
      setOverrideError("Price override must be greater than 0.");
      return;
    }
    setOverrideError(null);
    setOverrideMutation.mutate(overrideInput.trim());
  };

  const handleClearOverride = () => {
    setOverrideError(null);
    setOverrideMutation.mutate(null);
  };

  return (
    <div className="space-y-6">
      {/* Breakdown Metric Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Card 1: Effective Price */}
        <Card className="border-slate-800/80 bg-slate-900/80 p-5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Effective Selling Price</span>
            {breakdown.override_active ? (
              <Badge variant="warning">Price Override Active</Badge>
            ) : (
              <Badge variant="neutral">Formula Driven</Badge>
            )}
          </div>
          <div className="text-2xl font-bold text-emerald-400">
            {formatMoney(breakdown.final_customer_price_egp, "EGP")}
          </div>
          <div className="text-[11px] text-slate-500">
            Suggested Formula Price: {formatMoney(breakdown.suggested_price_egp, "EGP")}
          </div>
        </Card>

        {/* Card 2: Expected Profit */}
        <Card className="border-slate-800/80 bg-slate-900/80 p-5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Expected Profit</span>
            {breakdown.is_profitable ? (
              <Badge variant="success">Profitable</Badge>
            ) : (
              <Badge variant="danger">Loss Risk</Badge>
            )}
          </div>
          <div className="text-2xl font-bold text-slate-100">
            {formatMoney(breakdown.expected_profit_egp, "EGP")}
          </div>
          <div className="text-[11px] text-slate-500">
            Profit Margin: <span className="font-semibold text-emerald-400">{formatPercent(breakdown.profit_margin_pct)}</span>
          </div>
        </Card>

        {/* Card 3: Supplier Cost */}
        <Card className="border-slate-800/80 bg-slate-900/80 p-5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Supplier Cost</span>
            <span className="text-[10px] text-slate-500">Base Cost</span>
          </div>
          <div className="text-2xl font-bold text-slate-200">
            {formatMoney(breakdown.supplier_cost_egp, "EGP")}
          </div>
          <div className="text-[11px] text-slate-500">
            Required Minimum Profit: {formatMoney(breakdown.min_profit_required_egp, "EGP")}
          </div>
        </Card>

        {/* Card 4: Reserves & Fees */}
        <Card className="border-slate-800/80 bg-slate-900/80 p-5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs text-slate-400 font-medium">Fee & Reserve Buffer</span>
            <ShieldCheck className="w-4 h-4 text-slate-500" />
          </div>
          <div className="text-sm font-medium text-slate-200 space-y-1">
            <div className="flex justify-between text-xs">
              <span className="text-slate-400">Gateway Fee:</span>
              <span>{formatMoney(breakdown.estimated_gateway_fee_egp, "EGP")}</span>
            </div>
            <div className="flex justify-between text-xs">
              <span className="text-slate-400">Risk Reserve:</span>
              <span>{formatMoney(breakdown.risk_reserve_egp, "EGP")}</span>
            </div>
          </div>
        </Card>
      </div>

      {/* Price Override Form Card */}
      <Card className="border-slate-800/80 bg-slate-900/70 shadow-xl">
        <CardHeader className="border-b border-slate-800 pb-4">
          <CardTitle className="text-sm font-semibold text-white">
            Set Price Override for &quot;{breakdown.product_name}&quot;
          </CardTitle>
          <CardDescription className="text-xs text-slate-400">
            Price override is the single canonical mutation path for changing product selling prices. All overrides are validated server-side for minimum profitability.
          </CardDescription>
        </CardHeader>

        <CardContent className="pt-6">
          {overrideSuccess && (
            <Alert variant="success" className="mb-4">
              <div className="flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                <span>{overrideSuccess}</span>
              </div>
            </Alert>
          )}

          <form onSubmit={handleApplyOverride} className="space-y-4 max-w-xl">
            {overrideError && (
              <Alert variant="error" className="text-xs">
                <div className="space-y-1">
                  <div className="font-semibold flex items-center gap-1.5">
                    <AlertTriangle className="w-4 h-4 text-red-400" />
                    <span>Price Rejected by Backend</span>
                  </div>
                  <p>{overrideError}</p>
                </div>
              </Alert>
            )}

            <div className="space-y-2">
              <Input
                label="New Customer Price Override (EGP)"
                type="number"
                step="0.01"
                min="0.01"
                placeholder="e.g., 299.00"
                value={overrideInput}
                onChange={(e) => setOverrideInput(e.target.value)}
                helperText={`Current selling price: ${formatMoney(breakdown.final_customer_price_egp, "EGP")}. Must cover supplier cost (${formatMoney(breakdown.supplier_cost_egp, "EGP")}) + gateway fees + minimum profit.`}
                required
              />
            </div>

            <div className="flex flex-wrap items-center gap-3 pt-2">
              <Button
                type="submit"
                loading={setOverrideMutation.isPending}
                className="gap-2"
              >
                <Save className="w-4 h-4" />
                <span>Save Price Override</span>
              </Button>

              {breakdown.override_active && (
                <Button
                  type="button"
                  variant="outline"
                  onClick={handleClearOverride}
                  disabled={setOverrideMutation.isPending}
                  className="text-amber-400 border-amber-800/60 hover:bg-amber-950/30 gap-1.5"
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  <span>Revert to Formula Price</span>
                </Button>
              )}
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}

function PricingPageContent() {
  const searchParams = useSearchParams();

  // Selected product ID (from URL param or manual dropdown selection)
  const initialProductId = searchParams.get("product_id")
    ? Number(searchParams.get("product_id"))
    : undefined;
  const [selectedProductId, setSelectedProductId] = useState<number | undefined>(initialProductId);

  // Modal state for reset confirmation
  const [isResetConfirmOpen, setIsResetConfirmOpen] = useState(false);

  // Product selector search filter
  const [productSearchTerm, setProductSearchTerm] = useState("");

  const queryClient = useQueryClient();

  // 1. Fetch Global Pricing Settings
  const {
    data: pricingSettings,
    isLoading: isSettingsLoading,
    isError: isSettingsError,
    refetch: refetchSettings,
  } = useQuery({
    queryKey: ["pricing-settings"],
    queryFn: getPricingSettings,
  });

  // 2. Fetch Products list for selector
  const { data: productsData } = useQuery({
    queryKey: ["products", "selector"],
    queryFn: () => getProducts({ page_size: 100 }),
  });

  // 3. Fetch Product Price Breakdown for selected product
  const {
    data: priceBreakdown,
    isLoading: isBreakdownLoading,
    isError: isBreakdownError,
    error: breakdownError,
    refetch: refetchBreakdown,
  } = useQuery({
    queryKey: ["product-pricing", selectedProductId],
    queryFn: () => getProductPricing(selectedProductId!),
    enabled: !!selectedProductId && !isNaN(selectedProductId),
  });

  // Reset Settings Mutation
  const resetSettingsMutation = useMutation({
    mutationFn: resetPricingSettings,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["pricing-settings"] });
      setIsResetConfirmOpen(false);
    },
    onError: (err: ApiError) => {
      alert(err.message || "Failed to reset pricing settings.");
    },
  });

  const productsList = productsData?.items || [];
  const filteredProducts = productsList.filter((p) => {
    const term = productSearchTerm.toLowerCase();
    return p.name.toLowerCase().includes(term) || (p.custom_name && p.custom_name.toLowerCase().includes(term));
  });

  return (
    <div className="space-y-8">
      {/* Header Banner */}
      <div className="p-6 rounded-2xl bg-gradient-to-r from-slate-900 via-slate-900 to-emerald-950/30 border border-slate-800 shadow-xl flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
              Commercial Engine
            </span>
            <Badge variant="neutral">Authoritative Pricing</Badge>
          </div>
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-white">
            Pricing & Margin Engine
          </h1>
          <p className="text-xs sm:text-sm text-slate-400">
            Configure global markup formulas and manage per-product price overrides with server-enforced profitability validation.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setIsResetConfirmOpen(true)}
            className="text-amber-400 border-amber-800/60 hover:bg-amber-950/30 gap-1.5"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            <span>Reset Settings to Defaults</span>
          </Button>
        </div>
      </div>

      {/* SECTION 1: GLOBAL PRICING SETTINGS */}
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-semibold text-white flex items-center gap-2">
              <Settings2 className="w-4 h-4 text-emerald-400" />
              <span>Global Pricing Rules</span>
            </h2>
            <p className="text-xs text-slate-400">
              Default markup percentage, minimum profit floor, payment gateway buffer, and risk reserves
            </p>
          </div>

          {pricingSettings && (
            <div className="flex items-center gap-2">
              <span className="text-xs text-slate-500">Configuration Source:</span>
              <Badge variant={pricingSettings.source === "database" ? "success" : "neutral"}>
                {pricingSettings.source === "database" ? "Database Configured" : "Environment Defaults"}
              </Badge>
            </div>
          )}
        </div>

        {isSettingsLoading ? (
          <Card className="p-6 space-y-4 bg-slate-900 border-slate-800">
            <Skeleton className="h-12 w-full rounded-xl" />
            <Skeleton className="h-12 w-full rounded-xl" />
          </Card>
        ) : isSettingsError ? (
          <Card className="border-red-900/40 bg-red-950/20 p-6">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <AlertTriangle className="w-6 h-6 text-red-400" />
                <span className="text-sm text-red-200">Failed to load global pricing settings.</span>
              </div>
              <Button variant="outline" size="sm" onClick={() => refetchSettings()}>
                <RefreshCw className="w-3.5 h-3.5 mr-1" /> Retry
              </Button>
            </div>
          </Card>
        ) : pricingSettings ? (
          <PricingSettingsForm
            key={pricingSettings.source + (pricingSettings.updated_at || "")}
            settings={pricingSettings}
          />
        ) : null}
      </div>

      {/* SECTION 2: PAYMENT METHODS & EXCHANGE RATE ENGINE */}
      <div className="space-y-4 pt-4 border-t border-slate-800">
        <div>
          <h2 className="text-sm font-semibold text-white flex items-center gap-2">
            <Coins className="w-4 h-4 text-cyan-400" />
            <span>Payment Methods & Exchange Rate Engine</span>
          </h2>
          <p className="text-xs text-slate-400">
            Enable or pause Sha7nawy and CryptoBot payments, and manage live and manual USD/EGP rates.
          </p>
        </div>

        {pricingSettings && (
          <ExchangeRateCryptoEngine
            key={`fx-${pricingSettings.source}-${pricingSettings.updated_at || ""}-${pricingSettings.rate_mode || ""}`}
            settings={pricingSettings}
          />
        )}
      </div>

      {/* SECTION 3: PRODUCT PRICING BREAKDOWN & PRICE OVERRIDE */}
      <div className="space-y-4 pt-4 border-t border-slate-800">
        <div>
          <h2 className="text-sm font-semibold text-white flex items-center gap-2">
            <DollarSign className="w-4 h-4 text-emerald-400" />
            <span>Product Pricing & Canonical Price Override</span>
          </h2>
          <p className="text-xs text-slate-400">
            Inspect authoritative breakdown and enforce custom selling prices through the verified Pricing API
          </p>
        </div>

        {/* Product Selector Bar */}
        <div className="flex flex-col sm:flex-row gap-4 items-start sm:items-center">
          <div className="w-full sm:w-80">
            <label className="block text-xs font-medium text-slate-400 mb-1">
              Select Product to Inspect & Override
            </label>
            <select
              value={selectedProductId ?? ""}
              onChange={(e) => {
                setSelectedProductId(e.target.value ? Number(e.target.value) : undefined);
              }}
              className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
            >
              <option value="">-- Choose a product ({filteredProducts.length} shown) --</option>
              {filteredProducts.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.custom_name || p.name} ({formatMoney(p.customer_price, p.currency)})
                </option>
              ))}
            </select>
          </div>

          <div className="w-full sm:w-64 pt-5 sm:pt-0">
            <div className="relative">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-slate-500" />
              <input
                type="text"
                placeholder="Filter dropdown list..."
                value={productSearchTerm}
                onChange={(e) => setProductSearchTerm(e.target.value)}
                className="w-full pl-8 pr-3 py-1.5 bg-slate-950 border border-slate-800 rounded-lg text-xs text-slate-300 placeholder-slate-500 focus:outline-none focus:border-emerald-500"
              />
            </div>
          </div>
        </div>

        {/* Product Price Breakdown Card */}
        {!selectedProductId ? (
          <Card className="border-slate-800/80 bg-slate-900/40 p-8 text-center">
            <Package className="w-10 h-10 text-slate-600 mx-auto mb-2" />
            <h3 className="text-sm font-medium text-slate-300">No Product Selected</h3>
            <p className="text-xs text-slate-500 mt-1">
              Select a product from the dropdown above to view its live financial breakdown and manage price overrides.
            </p>
          </Card>
        ) : isBreakdownLoading ? (
          <Card className="p-6 space-y-4 bg-slate-900 border-slate-800">
            <Skeleton className="h-8 w-64 rounded-xl" />
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <Skeleton className="h-24 rounded-xl" />
              <Skeleton className="h-24 rounded-xl" />
              <Skeleton className="h-24 rounded-xl" />
            </div>
          </Card>
        ) : isBreakdownError || !priceBreakdown ? (
          <Card className="border-red-900/40 bg-red-950/20 p-6">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-3">
                <AlertTriangle className="w-6 h-6 text-red-400" />
                <span className="text-sm text-red-200">
                  {(breakdownError as ApiError)?.message || "Failed to load pricing breakdown for this product."}
                </span>
              </div>
              <Button variant="outline" size="sm" onClick={() => refetchBreakdown()}>
                <RefreshCw className="w-3.5 h-3.5 mr-1" /> Retry
              </Button>
            </div>
          </Card>
        ) : (
          <ProductOverrideForm
            key={`${selectedProductId}-${priceBreakdown.override_price_egp}`}
            breakdown={priceBreakdown}
            productId={selectedProductId}
          />
        )}
      </div>

      {/* Reset Pricing Settings Confirmation Dialog */}
      <Dialog
        isOpen={isResetConfirmOpen}
        onClose={() => setIsResetConfirmOpen(false)}
        title="Reset Pricing Settings"
        description="Revert global pricing rules to environment configuration defaults."
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setIsResetConfirmOpen(false)}
              disabled={resetSettingsMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="danger"
              onClick={() => resetSettingsMutation.mutate()}
              loading={resetSettingsMutation.isPending}
            >
              Reset to Defaults
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          <div className="p-4 rounded-xl bg-amber-950/30 border border-amber-800/60 text-xs text-amber-200 space-y-2">
            <div className="flex items-center gap-2 font-semibold">
              <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
              <span>Confirmation Notice</span>
            </div>
            <p>
              This will remove custom database pricing configurations and restore the default values specified in application settings (.env).
              Existing per-product manual price overrides will remain unaffected.
            </p>
          </div>
          <p className="text-xs text-slate-400">
            Are you sure you want to revert global pricing settings?
          </p>
        </div>
      </Dialog>
    </div>
  );
}

export default function PricingPage() {
  return (
    <Suspense fallback={<div className="p-6 text-slate-400 text-xs">Loading Pricing Engine...</div>}>
      <PricingPageContent />
    </Suspense>
  );
}
