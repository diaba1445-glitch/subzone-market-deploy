"use client";

import React, { useState } from "react";
import { AdminSalesResponse } from "@/types/models";
import { formatMoney, cn } from "@/lib/utils";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { TrendingUp, AlertTriangle, BarChart2 } from "lucide-react";

interface SalesPerformanceCardProps {
  salesData: AdminSalesResponse | null;
  rangeDays: number;
  onRangeChange: (days: number) => void;
  isLoading: boolean;
  isError: boolean;
  onRetry?: () => void;
}

export function SalesPerformanceCard({
  salesData,
  rangeDays,
  onRangeChange,
  isLoading,
  isError,
  onRetry,
}: SalesPerformanceCardProps) {
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  const days = salesData?.days || [];
  const totalRevenue = salesData?.total_revenue || "0";
  const totalProfit = salesData?.total_profit || "0";
  const totalOrders = salesData?.total_orders || 0;

  // Compute chart dimensions & scaling
  const parsed = days.map((d) => ({
    date: d.date,
    orders: d.orders,
    revenue: parseFloat(d.revenue) || 0,
    profit: parseFloat(d.profit) || 0,
    rawRevenue: d.revenue,
    rawProfit: d.profit,
  }));

  const maxRevenue = Math.max(...parsed.map((d) => d.revenue), 100);
  const chartHeight = 160;
  const chartWidth = 600;
  const paddingLeft = 45;
  const paddingRight = 15;
  const paddingTop = 15;
  const paddingBottom = 30;

  const innerWidth = chartWidth - paddingLeft - paddingRight;
  const innerHeight = chartHeight - paddingTop - paddingBottom;
  const barCount = parsed.length;
  const slotWidth = barCount > 0 ? innerWidth / barCount : 10;
  const barWidth = Math.max(Math.min(slotWidth * 0.65, 24), 3);

  // Y steps
  const ySteps = [0, 0.5, 1].map((f) => ({
    val: maxRevenue * f,
    y: paddingTop + innerHeight * (1 - f),
  }));

  const labelInterval = Math.max(1, Math.floor(barCount / 6));
  const hoveredItem = hoveredIdx !== null ? parsed[hoveredIdx] : null;

  return (
    <Card className="border-slate-800/80 bg-slate-900/80 shadow-xl flex flex-col h-full">
      <CardHeader className="p-3.5 sm:p-4 pb-3 border-b border-slate-800/80 flex flex-col sm:flex-row sm:items-center justify-between gap-2 space-y-0">
        <div className="flex items-center gap-2">
          <div className="w-6 h-6 rounded-md bg-emerald-950/60 border border-emerald-800/40 flex items-center justify-center text-emerald-400">
            <BarChart2 className="w-3.5 h-3.5" />
          </div>
          <div>
            <CardTitle className="text-sm font-bold text-white tracking-tight">
              Sales Performance
            </CardTitle>
          </div>
        </div>

        {/* Range Controls: 7D, 30D, 90D */}
        <div className="flex items-center gap-1 bg-slate-950/80 p-0.5 rounded-lg border border-slate-800 self-start sm:self-auto">
          {[7, 30, 90].map((daysCount) => (
            <button
              key={daysCount}
              type="button"
              onClick={() => onRangeChange(daysCount)}
              className={cn(
                "px-2.5 py-1 rounded text-[11px] font-semibold transition-colors",
                rangeDays === daysCount
                  ? "bg-emerald-600/20 text-emerald-300 border border-emerald-500/40"
                  : "text-slate-400 hover:text-slate-200"
              )}
            >
              {daysCount}D
            </button>
          ))}
        </div>
      </CardHeader>

      <CardContent className="p-3 sm:p-4 flex-1 flex flex-col justify-between space-y-3">
        {/* KPI Mini Summary */}
        <div className="grid grid-cols-3 gap-2 text-center p-2 rounded-lg bg-slate-950/50 border border-slate-800/60 text-xs">
          <div>
            <span className="text-[10px] text-slate-400 block">Period Revenue</span>
            <span className="font-bold text-white font-mono text-xs sm:text-sm">
              {formatMoney(totalRevenue, "EGP")}
            </span>
          </div>
          <div>
            <span className="text-[10px] text-slate-400 block">Period Net Profit</span>
            <span
              className={cn(
                "font-bold font-mono text-xs sm:text-sm",
                parseFloat(totalProfit) < 0 ? "text-rose-400" : "text-emerald-400"
              )}
            >
              {formatMoney(totalProfit, "EGP")}
            </span>
          </div>
          <div>
            <span className="text-[10px] text-slate-400 block">Period Orders</span>
            <span className="font-bold text-white font-mono text-xs sm:text-sm">
              {totalOrders}
            </span>
          </div>
        </div>

        {/* Chart Visualization */}
        {isLoading ? (
          <div className="h-40 flex items-center justify-center">
            <Skeleton className="h-36 w-full rounded-lg bg-slate-800/50" />
          </div>
        ) : isError ? (
          <div className="h-40 flex flex-col items-center justify-center text-xs text-red-300 space-y-1">
            <AlertTriangle className="w-5 h-5 text-red-400" />
            <p>Failed to load sales analytics.</p>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                className="text-emerald-400 underline hover:text-emerald-300 text-xs"
              >
                Retry
              </button>
            )}
          </div>
        ) : days.length === 0 ? (
          <div className="h-40 flex flex-col items-center justify-center text-xs text-slate-500">
            No sales data recorded for the selected {rangeDays}-day period.
          </div>
        ) : (
          <div className="relative">
            {/* Hover details pill */}
            <div className="h-5 flex items-center justify-between text-[11px] px-1 mb-1">
              {hoveredItem ? (
                <span className="text-slate-200">
                  <span className="font-mono text-slate-400">{hoveredItem.date}</span>:{" "}
                  <span className="text-emerald-400 font-semibold font-mono">
                    {formatMoney(hoveredItem.rawRevenue, "EGP")}
                  </span>{" "}
                  rev •{" "}
                  <span
                    className={cn(
                      "font-semibold font-mono",
                      hoveredItem.profit < 0 ? "text-rose-400" : "text-cyan-300"
                    )}
                  >
                    {formatMoney(hoveredItem.rawProfit, "EGP")}
                  </span>{" "}
                  profit ({hoveredItem.orders} orders)
                </span>
              ) : (
                <span className="text-slate-500 text-[10px]">
                  Hover over bars for daily breakdown
                </span>
              )}

              <div className="flex items-center gap-3 text-[10px]">
                <span className="flex items-center gap-1 text-slate-400">
                  <span className="w-2 h-2 rounded-sm bg-emerald-500 inline-block" />
                  Revenue
                </span>
                <span className="flex items-center gap-1 text-slate-400">
                  <span className="w-2 h-2 rounded-sm bg-cyan-400 inline-block" />
                  Profit
                </span>
              </div>
            </div>

            {/* SVG Canvas */}
            <div className="overflow-hidden rounded-lg bg-slate-950/60 border border-slate-800/80 p-2">
              <svg
                viewBox={`0 0 ${chartWidth} ${chartHeight}`}
                className="w-full h-auto"
                style={{ maxHeight: "170px" }}
              >
                {/* Horizontal Grid */}
                {ySteps.map((s, idx) => (
                  <g key={idx}>
                    <line
                      x1={paddingLeft}
                      y1={s.y}
                      x2={chartWidth - paddingRight}
                      y2={s.y}
                      stroke="#1e293b"
                      strokeDasharray={idx === 0 ? undefined : "2 2"}
                      strokeWidth="1"
                    />
                    <text
                      x={paddingLeft - 6}
                      y={s.y + 3}
                      fill="#64748b"
                      fontSize="9"
                      textAnchor="end"
                    >
                      {s.val >= 1000
                        ? `${(s.val / 1000).toFixed(0)}k`
                        : s.val.toFixed(0)}
                    </text>
                  </g>
                ))}

                {/* Bars */}
                {parsed.map((item, idx) => {
                  const slotX = paddingLeft + idx * slotWidth;
                  const barX = slotX + (slotWidth - barWidth) / 2;

                  const revHeight =
                    maxRevenue > 0
                      ? (item.revenue / maxRevenue) * innerHeight
                      : 0;
                  const revY = paddingTop + innerHeight - revHeight;

                  const profHeight =
                    maxRevenue > 0 && item.profit > 0
                      ? (item.profit / maxRevenue) * innerHeight
                      : 0;
                  const profY = paddingTop + innerHeight - profHeight;

                  const isHovered = hoveredIdx === idx;

                  return (
                    <g
                      key={idx}
                      className="cursor-pointer"
                      onMouseEnter={() => setHoveredIdx(idx)}
                      onMouseLeave={() => setHoveredIdx(null)}
                    >
                      {/* Invisible hover area */}
                      <rect
                        x={slotX}
                        y={paddingTop}
                        width={slotWidth}
                        height={innerHeight}
                        fill="transparent"
                      />

                      {/* Hover column tint */}
                      {isHovered && (
                        <rect
                          x={slotX}
                          y={paddingTop}
                          width={slotWidth}
                          height={innerHeight}
                          fill="#10b981"
                          fillOpacity="0.08"
                          rx="1"
                        />
                      )}

                      {/* Revenue Bar */}
                      <rect
                        x={barX}
                        y={revY}
                        width={barWidth}
                        height={Math.max(revHeight, 2)}
                        fill={isHovered ? "#34d399" : "#059669"}
                        rx={Math.min(barWidth / 2, 2)}
                        opacity={hoveredIdx !== null && !isHovered ? 0.45 : 1}
                      />

                      {/* Profit Overlay */}
                      {profHeight > 0 && (
                        <rect
                          x={barX + barWidth * 0.2}
                          y={profY}
                          width={barWidth * 0.6}
                          height={Math.max(profHeight, 2)}
                          fill={isHovered ? "#38bdf8" : "#06b6d4"}
                          rx={Math.min(barWidth / 4, 1)}
                          opacity={hoveredIdx !== null && !isHovered ? 0.45 : 0.9}
                        />
                      )}

                      {/* X Label */}
                      {(idx % labelInterval === 0 || idx === barCount - 1) && (
                        <text
                          x={slotX + slotWidth / 2}
                          y={chartHeight - 8}
                          fill={isHovered ? "#f1f5f9" : "#64748b"}
                          fontSize="8.5"
                          textAnchor="middle"
                        >
                          {item.date.slice(5)}
                        </text>
                      )}
                    </g>
                  );
                })}
              </svg>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
