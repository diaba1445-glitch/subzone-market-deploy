"use client";

import React, { useState } from "react";
import { AdminSalesDayItem } from "@/types/models";
import { formatMoney, cn } from "@/lib/utils";
import { BarChart3, TrendingUp, TrendingDown, DollarSign, ShoppingCart } from "lucide-react";

interface SalesTrendChartProps {
  days: AdminSalesDayItem[];
  totalRevenue: string;
  totalProfit: string;
  totalOrders: number;
}

export function SalesTrendChart({
  days,
  totalRevenue,
  totalProfit,
  totalOrders,
}: SalesTrendChartProps) {
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);

  if (!days || days.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center p-12 text-center border border-dashed rounded-xl border-slate-800 bg-slate-900/40">
        <BarChart3 className="w-10 h-10 mb-3 text-slate-600" />
        <p className="text-sm font-medium text-slate-300">No Sales Data in Selected Period</p>
        <p className="mt-1 text-xs text-slate-500">
          No paid or fulfilled orders match the selected date range.
        </p>
      </div>
    );
  }

  // Parse numerical data for chart scaling
  const parsedData = days.map((d) => {
    const rev = parseFloat(d.revenue) || 0;
    const prof = parseFloat(d.profit) || 0;
    return {
      date: d.date,
      orders: d.orders,
      revenue: rev,
      profit: prof,
      rawRevenue: d.revenue,
      rawProfit: d.profit,
    };
  });

  const maxRevenue = Math.max(...parsedData.map((d) => d.revenue), 100);
  const chartHeight = 200;
  const chartWidth = 760;
  const paddingLeft = 65;
  const paddingRight = 20;
  const paddingTop = 20;
  const paddingBottom = 40;

  const innerWidth = chartWidth - paddingLeft - paddingRight;
  const innerHeight = chartHeight - paddingTop - paddingBottom;

  const barCount = parsedData.length;
  const slotWidth = innerWidth / barCount;
  const barWidth = Math.max(Math.min(slotWidth * 0.65, 32), 4);

  // Y-axis steps (4 intervals: 0, 33%, 66%, 100%)
  const ySteps = [0, 0.33, 0.66, 1].map((fraction) => ({
    value: maxRevenue * fraction,
    y: paddingTop + innerHeight * (1 - fraction),
  }));

  // X-axis label sampling
  const maxLabels = Math.min(barCount, 7);
  const labelInterval = Math.max(1, Math.floor(barCount / maxLabels));

  const hoveredItem = hoveredIndex !== null ? parsedData[hoveredIndex] : null;

  return (
    <div className="space-y-4">
      {/* KPI Header for this series */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="flex items-center gap-3 p-3 border rounded-lg border-slate-800 bg-slate-900/60">
          <div className="p-2 border rounded-md bg-emerald-500/10 border-emerald-500/20 text-emerald-400">
            <DollarSign className="w-4 h-4" />
          </div>
          <div>
            <p className="text-xs text-slate-400">Period Revenue</p>
            <p className="text-sm font-bold text-white">{formatMoney(totalRevenue)}</p>
          </div>
        </div>

        {(() => {
          const isTotalLoss = (parseFloat(totalProfit) || 0) < 0;
          return (
            <div className="flex items-center gap-3 p-3 border rounded-lg border-slate-800 bg-slate-900/60">
              <div
                className={cn(
                  "p-2 border rounded-md",
                  isTotalLoss
                    ? "bg-rose-500/10 border-rose-500/20 text-rose-400"
                    : "bg-cyan-500/10 border-cyan-500/20 text-cyan-400"
                )}
              >
                {isTotalLoss ? <TrendingDown className="w-4 h-4" /> : <TrendingUp className="w-4 h-4" />}
              </div>
              <div>
                <p className="text-xs text-slate-400">Period Profit</p>
                <p
                  className={cn(
                    "text-sm font-bold",
                    isTotalLoss ? "text-rose-400" : "text-white"
                  )}
                >
                  {formatMoney(totalProfit)}
                </p>
              </div>
            </div>
          );
        })()}

        <div className="flex items-center gap-3 p-3 border rounded-lg border-slate-800 bg-slate-900/60">
          <div className="p-2 border rounded-md bg-purple-500/10 border-purple-500/20 text-purple-400">
            <ShoppingCart className="w-4 h-4" />
          </div>
          <div>
            <p className="text-xs text-slate-400">Period Orders</p>
            <p className="text-sm font-bold text-white">{totalOrders.toLocaleString()} orders</p>
          </div>
        </div>
      </div>

      {/* Legend & Tooltip state */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs">
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-1.5">
            <span className="w-3 h-3 rounded-sm bg-emerald-500" />
            <span className="text-slate-300">Revenue (Paid)</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="w-3 h-3 rounded-sm bg-cyan-400" />
            <span className="text-slate-300">Profit (Fulfilled)</span>
          </div>
        </div>

        {hoveredItem ? (
          <div className="px-2.5 py-1 text-xs rounded border border-slate-700 bg-slate-800 text-slate-200">
            <span className="font-semibold text-white">{hoveredItem.date}</span>:{" "}
            <span className="text-emerald-400 font-medium">{formatMoney(hoveredItem.rawRevenue)}</span> rev |{" "}
            <span
              className={cn(
                "font-medium",
                (parseFloat(hoveredItem.rawProfit) || 0) < 0 ? "text-rose-400" : "text-cyan-400"
              )}
            >
              {formatMoney(hoveredItem.rawProfit)}
            </span>{" "}
            profit |{" "}
            <span className="text-purple-300 font-medium">{hoveredItem.orders} orders</span>
          </div>
        ) : (
          <span className="text-slate-500">Hover over bars for daily details</span>
        )}
      </div>

      {/* Chart SVG Canvas */}
      <div className="relative w-full overflow-hidden border rounded-xl border-slate-800 bg-slate-950/60 p-2 sm:p-4">
        <svg
          viewBox={`0 0 ${chartWidth} ${chartHeight}`}
          className="w-full h-auto"
          style={{ maxHeight: "280px" }}
        >
          {/* Horizontal grid lines & Y labels */}
          {ySteps.map((step, idx) => (
            <g key={idx}>
              <line
                x1={paddingLeft}
                y1={step.y}
                x2={chartWidth - paddingRight}
                y2={step.y}
                stroke="#334155"
                strokeDasharray={idx === 0 ? undefined : "3 3"}
                strokeWidth={idx === 0 ? "1.5" : "1"}
                strokeOpacity={idx === 0 ? "0.8" : "0.4"}
              />
              <text
                x={paddingLeft - 8}
                y={step.y + 4}
                fill="#94a3b8"
                fontSize="10"
                textAnchor="end"
              >
                {step.value >= 1000
                  ? `${(step.value / 1000).toFixed(1)}k`
                  : step.value.toFixed(0)}
              </text>
            </g>
          ))}

          {/* Data Bars */}
          {parsedData.map((item, idx) => {
            const slotX = paddingLeft + idx * slotWidth;
            const barX = slotX + (slotWidth - barWidth) / 2;

            const revHeight = maxRevenue > 0 ? (item.revenue / maxRevenue) * innerHeight : 0;
            const revY = paddingTop + innerHeight - revHeight;

            const profHeight = maxRevenue > 0 ? (item.profit / maxRevenue) * innerHeight : 0;
            const profY = paddingTop + innerHeight - profHeight;

            const isHovered = hoveredIndex === idx;

            return (
              <g
                key={idx}
                className="cursor-pointer transition-opacity"
                onMouseEnter={() => setHoveredIndex(idx)}
                onMouseLeave={() => setHoveredIndex(null)}
              >
                {/* Invisible hover capture area */}
                <rect
                  x={slotX}
                  y={paddingTop}
                  width={slotWidth}
                  height={innerHeight}
                  fill="transparent"
                />

                {/* Highlight background column on hover */}
                {isHovered && (
                  <rect
                    x={slotX}
                    y={paddingTop}
                    width={slotWidth}
                    height={innerHeight}
                    fill="#38bdf8"
                    fillOpacity="0.08"
                    rx="2"
                  />
                )}

                {/* Revenue Bar */}
                <rect
                  x={barX}
                  y={revY}
                  width={barWidth}
                  height={Math.max(revHeight, 2)}
                  fill={isHovered ? "#34d399" : "#10b981"}
                  rx={Math.min(barWidth / 2, 3)}
                  opacity={hoveredIndex !== null && !isHovered ? 0.45 : 1}
                />

                {/* Profit Bar (narrower overlay or inner bar) */}
                {profHeight > 0 && (
                  <rect
                    x={barX + barWidth * 0.2}
                    y={profY}
                    width={barWidth * 0.6}
                    height={Math.max(profHeight, 2)}
                    fill={isHovered ? "#38bdf8" : "#06b6d4"}
                    rx={Math.min(barWidth / 4, 2)}
                    opacity={hoveredIndex !== null && !isHovered ? 0.45 : 0.9}
                  />
                )}

                {/* X-axis date labels for sampled positions */}
                {(idx % labelInterval === 0 || idx === barCount - 1) && (
                  <text
                    x={slotX + slotWidth / 2}
                    y={chartHeight - 12}
                    fill={isHovered ? "#f8fafc" : "#64748b"}
                    fontSize="9"
                    fontWeight={isHovered ? "600" : "400"}
                    textAnchor="middle"
                  >
                    {item.date.slice(5)} {/* MM-DD */}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
