"use client";

import React from "react";
import Link from "next/link";
import { AdminTopProductItem } from "@/types/models";
import { formatMoney } from "@/lib/utils";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { Package, ArrowRight, AlertTriangle } from "lucide-react";

interface TopProductsCardProps {
  products: AdminTopProductItem[];
  isLoading: boolean;
  isError: boolean;
  onRetry?: () => void;
}

export function TopProductsCard({
  products,
  isLoading,
  isError,
  onRetry,
}: TopProductsCardProps) {
  return (
    <Card className="border-slate-800/80 bg-slate-900/80 shadow-xl flex flex-col h-full">
      <CardHeader className="p-3.5 sm:p-4 pb-3 border-b border-slate-800/80 flex flex-row items-center justify-between space-y-0">
        <div className="flex items-center gap-2">
          <div className="w-6 h-6 rounded-md bg-emerald-950/60 border border-emerald-800/40 flex items-center justify-center text-emerald-400">
            <Package className="w-3.5 h-3.5" />
          </div>
          <CardTitle className="text-sm font-bold text-white tracking-tight">
            Top Products
          </CardTitle>
          <span className="text-[10px] text-slate-400 font-mono">
            (by revenue)
          </span>
        </div>

        <Link
          href="/products"
          className="text-xs text-emerald-400 hover:text-emerald-300 flex items-center gap-1 font-medium transition-colors"
        >
          <span>View Catalog</span>
          <ArrowRight className="w-3 h-3" />
        </Link>
      </CardHeader>

      <CardContent className="p-0 flex-1 flex flex-col justify-between">
        {isLoading ? (
          <div className="p-3.5 space-y-2">
            <Skeleton className="h-10 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-10 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-10 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-10 w-full rounded-lg bg-slate-800/50" />
            <Skeleton className="h-10 w-full rounded-lg bg-slate-800/50" />
          </div>
        ) : isError ? (
          <div className="p-6 text-center text-xs text-red-300 space-y-2">
            <AlertTriangle className="w-5 h-5 mx-auto text-red-400" />
            <p>Failed to load top products.</p>
            {onRetry && (
              <button
                type="button"
                onClick={onRetry}
                className="text-emerald-400 underline hover:text-emerald-300"
              >
                Retry
              </button>
            )}
          </div>
        ) : products.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            No fulfilled product sales recorded yet.
          </div>
        ) : (
          <div className="divide-y divide-slate-800/50">
            {products.map((item, index) => (
              <div
                key={item.product_id}
                className="p-2.5 sm:px-4 sm:py-2.5 flex items-center justify-between gap-3 hover:bg-slate-800/30 transition-colors text-xs"
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <span className="text-[10px] font-mono text-slate-500 font-bold w-4 text-center shrink-0">
                    #{index + 1}
                  </span>
                  <div className="min-w-0">
                    <Link
                      href={`/products/${item.product_id}`}
                      className="font-medium text-slate-200 hover:text-emerald-400 truncate block transition-colors text-xs"
                      title={item.product_name}
                    >
                      {item.product_name || `Product #${item.product_id}`}
                    </Link>
                    <span className="text-[10px] text-slate-400 block">
                      {item.units_sold} units • {item.order_count} orders
                    </span>
                  </div>
                </div>

                <div className="text-right shrink-0">
                  <span className="font-bold text-emerald-400 block font-mono text-xs">
                    {formatMoney(item.revenue, "EGP")}
                  </span>
                  <span className="text-[10px] text-slate-400 block font-mono">
                    Profit: {formatMoney(item.profit, "EGP")}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}

        <div className="p-2 sm:px-4 border-t border-slate-800/60 bg-slate-950/40 flex items-center justify-between text-[10px] text-slate-500">
          <span>All-time fulfilled sales ranking</span>
          <Link href="/products" className="text-slate-400 hover:text-white">
            Manage Catalog →
          </Link>
        </div>
      </CardContent>
    </Card>
  );
}
