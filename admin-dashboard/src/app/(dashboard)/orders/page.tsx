"use client";

import React, { useState, useEffect, Suspense } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { getOrders } from "@/lib/api/orders";
import { getProducts } from "@/lib/api/products";
import { AdminOrderListItem } from "@/types/models";
import { formatMoney, formatDate } from "@/lib/utils";
import { getOrderStatusBadgeVariant } from "@/components/orders/OrderTransitionDialog";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Alert } from "@/components/ui/Alert";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  ShoppingCart,
  Search,
  RefreshCw,
  ChevronLeft,
  ChevronRight,
  RotateCcw,
  User,
  Package,
} from "lucide-react";

export default function OrdersPage() {
  return (
    <Suspense
      fallback={
        <div className="space-y-4 p-4">
          <Skeleton className="h-12 w-full rounded-xl bg-slate-900/80" />
          <Skeleton className="h-64 w-full rounded-xl bg-slate-900/80" />
        </div>
      }
    >
      <OrdersContent />
    </Suspense>
  );
}

function OrdersContent() {
  const searchParams = useSearchParams();
  const initialStatus = searchParams?.get("status") || "";
  const initialSearch = searchParams?.get("search") || "";

  // Pagination and filter state
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [search, setSearch] = useState(initialSearch);
  const [debouncedSearch, setDebouncedSearch] = useState(initialSearch);
  const [statusFilter, setStatusFilter] = useState<string>(initialStatus);
  const [productIdFilter, setProductIdFilter] = useState<number | undefined>(undefined);
  const [dateFrom, setDateFrom] = useState<string>("");
  const [dateTo, setDateTo] = useState<string>("");
  const [sortBy, setSortBy] = useState<string>("created_at");
  const [sortDir, setSortDir] = useState<string>("desc");

  // Reactively sync URL query parameters if navigated while component is mounted
  useEffect(() => {
    const nextStatus = searchParams?.get("status") ?? "";
    const nextSearch = searchParams?.get("search") ?? "";
    setStatusFilter(nextStatus);
    setSearch(nextSearch);
    setDebouncedSearch(nextSearch);
    setPage(1);
  }, [searchParams]);

  // Debounce search input
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search);
      setPage(1);
    }, 350);
    return () => clearTimeout(timer);
  }, [search]);

  // Query products for the product filter dropdown
  const { data: productsData } = useQuery({
    queryKey: ["products", "filter-list"],
    queryFn: () => getProducts({ page_size: 100 }),
  });
  const productsList = productsData?.items ?? [];

  // Query orders with server-side pagination, filters, and sorting
  const {
    data: ordersData,
    isLoading,
    isFetching,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: [
      "orders",
      page,
      pageSize,
      debouncedSearch,
      statusFilter,
      productIdFilter,
      dateFrom,
      dateTo,
      sortBy,
      sortDir,
    ],
    queryFn: () =>
      getOrders({
        page,
        page_size: pageSize,
        search: debouncedSearch || undefined,
        status: statusFilter || undefined,
        product_id: productIdFilter,
        date_from: dateFrom ? new Date(dateFrom).toISOString() : undefined,
        date_to: dateTo ? new Date(dateTo).toISOString() : undefined,
        sort_by: sortBy,
        sort_dir: sortDir,
      }),
  });

  const orders = ordersData?.items ?? [];
  const totalOrders = ordersData?.total ?? 0;
  const totalPages = ordersData?.total_pages ?? 1;

  const hasActiveFilters = Boolean(
    debouncedSearch || statusFilter || productIdFilter || dateFrom || dateTo || sortBy !== "created_at" || sortDir !== "desc"
  );

  const resetFilters = () => {
    setSearch("");
    setDebouncedSearch("");
    setStatusFilter("");
    setProductIdFilter(undefined);
    setDateFrom("");
    setDateTo("");
    setSortBy("created_at");
    setSortDir("desc");
    setPage(1);
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-slate-800">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-xl font-bold text-white tracking-tight">Orders & Operations</h1>
            <Badge variant="neutral" className="text-xs">
              {totalOrders} Total Orders
            </Badge>
          </div>
          <p className="text-xs text-slate-400 mt-1">
            Monitor customer transactions, track fulfillment statuses, and execute validated state transitions.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => refetch()}
            disabled={isFetching}
            className="h-9 px-3 text-slate-300 hover:text-white"
            title="Refresh Orders"
          >
            <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${isFetching ? "animate-spin text-emerald-400" : ""}`} />
            <span>Refresh</span>
          </Button>
        </div>
      </div>

      {/* Query Error Notice */}
      {isError && (
        <Alert variant="error" title="Failed to Load Orders">
          {(error as Error)?.message || "An operational error occurred while retrieving orders."}
        </Alert>
      )}

      {/* Filters Bar */}
      <Card className="p-4 bg-slate-900/90 border-slate-800">
        <div className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-3 lg:grid-cols-4 gap-3">
            {/* Search Input */}
            <div className="md:col-span-1 lg:col-span-2">
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Search Orders</label>
              <div className="relative">
                <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  placeholder="Order ID, Telegram User ID, Username..."
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  className="w-full pl-9 pr-4 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 transition-colors"
                />
              </div>
            </div>

            {/* Status Filter */}
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Order Status</label>
              <select
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setPage(1);
                }}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              >
                <option value="">All Statuses</option>
                <option value="PENDING_PAYMENT">PENDING_PAYMENT</option>
                <option value="PAYMENT_CREATED">PAYMENT_CREATED</option>
                <option value="PAYMENT_PENDING">PAYMENT_PENDING</option>
                <option value="PAYMENT_CONFIRMED">PAYMENT_CONFIRMED</option>
                <option value="FULFILLMENT_PENDING">FULFILLMENT_PENDING</option>
                <option value="FULFILLMENT_PROCESSING">FULFILLMENT_PROCESSING</option>
                <option value="FULFILLMENT_REVIEW">FULFILLMENT_REVIEW</option>
                <option value="FULFILLED">FULFILLED</option>
                <option value="FAILED">FAILED</option>
                <option value="CANCELLED">CANCELLED</option>
                <option value="REFUND_PENDING">REFUND_PENDING</option>
                <option value="REFUNDED">REFUNDED</option>
              </select>
            </div>

            {/* Product Filter */}
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Product</label>
              <select
                value={productIdFilter ?? ""}
                onChange={(e) => {
                  setProductIdFilter(e.target.value ? Number(e.target.value) : undefined);
                  setPage(1);
                }}
                className="w-full px-3 py-2 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              >
                <option value="">All Products</option>
                {productsList.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Date Range and Sorting Row */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 pt-1 border-t border-slate-800/60">
            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Date From (UTC)</label>
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => {
                  setDateFrom(e.target.value);
                  setPage(1);
                }}
                className="w-full px-3 py-1.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              />
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Date To (UTC)</label>
              <input
                type="date"
                value={dateTo}
                onChange={(e) => {
                  setDateTo(e.target.value);
                  setPage(1);
                }}
                className="w-full px-3 py-1.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              />
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Sort Field</label>
              <select
                value={sortBy}
                onChange={(e) => {
                  setSortBy(e.target.value);
                  setPage(1);
                }}
                className="w-full px-3 py-1.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              >
                <option value="created_at">Created Date</option>
                <option value="id">Order ID</option>
                <option value="updated_at">Updated Date</option>
                <option value="status">Order Status</option>
                <option value="customer_amount">Amount</option>
              </select>
            </div>

            <div>
              <label className="block text-[11px] font-medium text-slate-400 mb-1">Direction</label>
              <select
                value={sortDir}
                onChange={(e) => {
                  setSortDir(e.target.value);
                  setPage(1);
                }}
                className="w-full px-3 py-1.5 bg-slate-950/80 border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-emerald-500 transition-colors"
              >
                <option value="desc">Descending</option>
                <option value="asc">Ascending</option>
              </select>
            </div>

            <div className="flex items-end">
              {hasActiveFilters && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={resetFilters}
                  className="w-full h-8 px-2 text-rose-400 hover:text-rose-300 hover:bg-rose-950/20 text-xs"
                >
                  <RotateCcw className="w-3.5 h-3.5 mr-1" />
                  <span>Reset Filters</span>
                </Button>
              )}
            </div>
          </div>
        </div>
      </Card>

      {/* Orders Table Card */}
      <Card className="overflow-hidden border-slate-800 bg-slate-900/80">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-950/50 text-[11px] font-semibold text-slate-400 uppercase tracking-wider">
                <th className="px-5 py-3.5">Order Reference</th>
                <th className="px-5 py-3.5">Date (UTC)</th>
                <th className="px-5 py-3.5">Customer</th>
                <th className="px-5 py-3.5">Product</th>
                <th className="px-5 py-3.5">Amount</th>
                <th className="px-5 py-3.5">Order Status</th>
                <th className="px-5 py-3.5">Payment</th>
                <th className="px-5 py-3.5">Supplier</th>
                <th className="px-5 py-3.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60 text-xs">
              {isLoading ? (
                Array.from({ length: 6 }).map((_, i) => (
                  <tr key={i} className="animate-pulse">
                    <td className="px-5 py-4"><Skeleton className="h-4 w-28 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-24 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-24 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-32 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-20 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-5 w-24 rounded-full" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-16 rounded" /></td>
                    <td className="px-5 py-4"><Skeleton className="h-4 w-16 rounded" /></td>
                    <td className="px-5 py-4 text-right"><Skeleton className="h-7 w-20 rounded ml-auto" /></td>
                  </tr>
                ))
              ) : orders.length === 0 ? (
                <tr>
                  <td colSpan={9} className="py-12 text-center">
                    <EmptyState
                      icon={<ShoppingCart className="w-10 h-10 text-slate-500" />}
                      title={hasActiveFilters ? "No matching orders" : "No orders found"}
                      description={
                        hasActiveFilters
                          ? "No transactions match your current search, status, or date filters."
                          : "Customer orders placed via the Telegram storefront will appear here."
                      }
                      action={
                        hasActiveFilters ? (
                          <Button variant="outline" size="sm" onClick={resetFilters}>
                            Clear Filters
                          </Button>
                        ) : undefined
                      }
                    />
                  </td>
                </tr>
              ) : (
                orders.map((order: AdminOrderListItem) => {
                  const statusVariant = getOrderStatusBadgeVariant(order.status);
                  const customerDisplay = order.username
                    ? `@${order.username}`
                    : order.telegram_user_id
                    ? `TG: ${order.telegram_user_id}`
                    : `Customer #${order.customer_id}`;

                  return (
                    <tr
                      key={order.id}
                      className="hover:bg-slate-800/40 transition-colors group"
                    >
                      {/* Order Reference */}
                      <td className="px-5 py-4">
                        <Link
                          href={`/orders/${order.id}`}
                          className="font-mono text-xs font-semibold text-emerald-400 hover:text-emerald-300 hover:underline inline-flex items-center gap-1"
                        >
                          {order.internal_order_id}
                        </Link>
                        {order.failure_reason && (
                          <div className="text-[10px] text-rose-400 truncate max-w-[180px]" title={order.failure_reason}>
                            {order.failure_reason}
                          </div>
                        )}
                      </td>

                      {/* Created At */}
                      <td className="px-5 py-4 text-slate-400 whitespace-nowrap">
                        {formatDate(order.created_at)}
                      </td>

                      {/* Customer */}
                      <td className="px-5 py-4">
                        <Link
                          href={`/customers/${order.customer_id}`}
                          className="text-slate-200 hover:text-white hover:underline font-medium inline-flex items-center gap-1"
                        >
                          <User className="w-3 h-3 text-slate-500" />
                          <span>{customerDisplay}</span>
                        </Link>
                      </td>

                      {/* Product */}
                      <td className="px-5 py-4">
                        <Link
                          href={`/products/${order.product_id}`}
                          className="text-slate-300 hover:text-white hover:underline flex items-center gap-1 max-w-[200px] truncate"
                          title={order.product_name}
                        >
                          <Package className="w-3 h-3 text-slate-500 shrink-0" />
                          <span className="truncate">{order.product_name}</span>
                          {order.quantity > 1 && (
                            <span className="text-slate-500 text-[11px]">×{order.quantity}</span>
                          )}
                        </Link>
                      </td>

                      {/* Amount */}
                      <td className="px-5 py-4 font-semibold text-slate-100 whitespace-nowrap">
                        <div>{formatMoney(order.customer_amount, order.currency)}</div>
                        {order.crypto_amount && (
                          <div className="text-[10px] text-cyan-400 font-normal">
                            {order.crypto_amount} {order.crypto_currency || "USDT"}
                            {order.exchange_rate_snapshot && (
                              <span className="text-slate-500 ml-1">(@ {order.exchange_rate_snapshot})</span>
                            )}
                          </div>
                        )}
                      </td>

                      {/* Order Status */}
                      <td className="px-5 py-4 whitespace-nowrap">
                        <Badge variant={statusVariant} className="font-mono text-[11px]">
                          {order.status}
                        </Badge>
                      </td>

                      {/* Payment Status */}
                      <td className="px-5 py-4 whitespace-nowrap">
                        <div className="space-y-1">
                          <div className="flex items-center gap-1.5">
                            {order.wallet_method === "cryptobot" ? (
                              <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-cyan-950/60 text-cyan-300 border border-cyan-800/40">
                                CryptoBot
                              </span>
                            ) : order.wallet_method ? (
                              <span className="text-[10px] text-slate-400 uppercase">
                                {order.wallet_method.replace(/_/g, " ")}
                              </span>
                            ) : null}

                            {order.payment_status ? (
                              <span
                                className={`text-[11px] font-mono px-2 py-0.5 rounded ${
                                  order.payment_status === "COMPLETED" || order.payment_status === "PAID"
                                    ? "bg-emerald-950/50 text-emerald-300 border border-emerald-800/40"
                                    : order.payment_status === "PENDING"
                                    ? "bg-amber-950/50 text-amber-300 border border-amber-800/40"
                                    : "bg-slate-800 text-slate-400"
                                }`}
                              >
                                {order.payment_status}
                              </span>
                            ) : (
                              <span className="text-slate-500">—</span>
                            )}
                          </div>
                          {order.gateway_transaction_id && (
                            <div className="text-[10px] font-mono text-slate-500 truncate max-w-[130px]" title={order.gateway_transaction_id}>
                              Inv: {order.gateway_transaction_id}
                            </div>
                          )}
                        </div>
                      </td>

                      {/* Supplier Status */}
                      <td className="px-5 py-4 whitespace-nowrap">
                        {order.supplier_status ? (
                          <span
                            className={`text-[11px] font-mono px-2 py-0.5 rounded ${
                              order.supplier_status === "COMPLETED" || order.supplier_status === "FULFILLED"
                                ? "bg-emerald-950/50 text-emerald-300 border border-emerald-800/40"
                                : order.supplier_status === "PENDING" || order.supplier_status === "IN_PROGRESS"
                                ? "bg-cyan-950/50 text-cyan-300 border border-cyan-800/40"
                                : "bg-slate-800 text-slate-400"
                            }`}
                          >
                            {order.supplier_status}
                          </span>
                        ) : (
                          <span className="text-slate-500">—</span>
                        )}
                      </td>

                      {/* Actions */}
                      <td className="px-5 py-4 text-right whitespace-nowrap">
                        <Link href={`/orders/${order.id}`}>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="h-8 px-2.5 text-slate-300 hover:text-white"
                          >
                            <span>View Details</span>
                            <ChevronRight className="w-3.5 h-3.5 ml-1 text-slate-500" />
                          </Button>
                        </Link>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination Footer */}
        <div className="flex flex-col sm:flex-row items-center justify-between gap-4 px-5 py-4 border-t border-slate-800 bg-slate-950/40 text-xs text-slate-400">
          <div className="flex items-center gap-4">
            <span>
              Showing {orders.length > 0 ? (page - 1) * pageSize + 1 : 0} to{" "}
              {Math.min(page * pageSize, totalOrders)} of {totalOrders} orders
            </span>
            <div className="flex items-center gap-1.5">
              <span>Per page:</span>
              <select
                value={pageSize}
                onChange={(e) => {
                  setPageSize(Number(e.target.value));
                  setPage(1);
                }}
                className="bg-slate-900 border border-slate-800 rounded-lg px-2 py-1 text-xs text-slate-200 focus:outline-none focus:border-emerald-500"
              >
                <option value={10}>10</option>
                <option value={25}>25</option>
                <option value={50}>50</option>
                <option value={100}>100</option>
              </select>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-slate-400 text-xs mr-2">
              Page {page} of {totalPages}
            </span>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1 || isLoading}
              className="h-8 px-2 text-slate-300"
            >
              <ChevronLeft className="w-4 h-4" />
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={page >= totalPages || isLoading}
              className="h-8 px-2 text-slate-300"
            >
              <ChevronRight className="w-4 h-4" />
            </Button>
          </div>
        </div>
      </Card>
    </div>
  );
}
