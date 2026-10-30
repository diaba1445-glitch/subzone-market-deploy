"use client";

import React, { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { CardDescription, CardHeader, CardTitle } from "@/components/ui/Card";
import {
  addOwnStockItem,
  deleteOwnStockItem,
  getOwnStockInventory,
  importOwnStockItems,
  ownStockTemplateUrl,
  previewOwnStockImport,
} from "@/lib/api/ownStock";
import { ApiError } from "@/lib/api/client";
import { CheckCircle2, Download, FileSpreadsheet, Loader2, Plus, Trash2, Upload } from "lucide-react";

interface OwnStockInventoryProps {
  productId: number;
}

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Something went wrong. Please try again.";
}

function labelImportError(code: string): string {
  const labels: Record<string, string> = {
    delivery_value_must_be_plain_text: "Enter the delivery value as text so codes keep leading zeros.",
    delivery_value_must_be_text_to_preserve_codes: "Delivery values must be text, not numbers.",
    delivery_value_is_required: "The delivery value is required.",
    delivery_value_too_long: "The delivery value is longer than 4,000 characters.",
    delivery_message_must_be_plain_text: "Delivery messages must be plain text.",
    delivery_message_must_be_text: "Delivery messages must be text.",
    delivery_message_too_long: "The delivery message is longer than 4,000 characters.",
    duplicate_value_in_file: "This delivery value appears more than once in the workbook.",
    duplicate_value_already_in_inventory: "This delivery value is already in this product's inventory.",
    row_limit_exceeded: "The workbook exceeds the 5,000 item limit.",
  };
  return labels[code] || code.replace(/_/g, " ");
}

export function OwnStockInventory({ productId }: OwnStockInventoryProps) {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [deliveryValue, setDeliveryValue] = useState("");
  const [deliveryMessage, setDeliveryMessage] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [itemsPage, setItemsPage] = useState(1);
  const [manualSuccess, setManualSuccess] = useState<string | null>(null);
  const [importSuccess, setImportSuccess] = useState<string | null>(null);
  const [manualError, setManualError] = useState<string | null>(null);
  const [importError, setImportError] = useState<string | null>(null);

  const inventoryQuery = useQuery({
    queryKey: ["own-stock", productId, itemsPage],
    queryFn: () => getOwnStockInventory(productId, itemsPage),
  });
  const previewMutation = useMutation({
    mutationFn: (file: File) => previewOwnStockImport(productId, file),
  });
  const addMutation = useMutation({
    mutationFn: () => addOwnStockItem(productId, {
      delivery_value: deliveryValue.trim(),
      delivery_message: deliveryMessage.trim() || null,
    }),
    onSuccess: async () => {
      setDeliveryValue("");
      setDeliveryMessage("");
      setManualError(null);
      setManualSuccess("Stock item added.");
      setItemsPage(1);
      await queryClient.invalidateQueries({ queryKey: ["own-stock", productId] });
      await queryClient.invalidateQueries({ queryKey: ["products"] });
    },
    onError: (error) => {
      setManualSuccess(null);
      setManualError(errorMessage(error));
    },
  });
  const importMutation = useMutation({
    mutationFn: () => {
      if (!selectedFile) throw new Error("Choose an .xlsx workbook first.");
      return importOwnStockItems(productId, selectedFile);
    },
    onSuccess: async ({ added }) => {
      setImportError(null);
      setImportSuccess(`${added} stock ${added === 1 ? "item" : "items"} imported.`);
      setItemsPage(1);
      setSelectedFile(null);
      previewMutation.reset();
      if (fileInputRef.current) fileInputRef.current.value = "";
      await queryClient.invalidateQueries({ queryKey: ["own-stock", productId] });
      await queryClient.invalidateQueries({ queryKey: ["products"] });
    },
    onError: (error) => {
      setImportSuccess(null);
      setImportError(errorMessage(error));
    },
  });
  const deleteMutation = useMutation({
    mutationFn: (itemId: number) => deleteOwnStockItem(productId, itemId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["own-stock", productId] });
      await queryClient.invalidateQueries({ queryKey: ["products"] });
    },
  });

  const preview = previewMutation.data;
  const inventory = inventoryQuery.data;

  return (
    <section className="space-y-5">
      <CardHeader className="p-0">
        <CardTitle>My Own Stock</CardTitle>
        <CardDescription>
          Add codes or links one at a time, or import a workbook. Each paid order reserves and delivers one item per quantity.
        </CardDescription>
      </CardHeader>

      {inventoryQuery.isError && <Alert variant="error">{errorMessage(inventoryQuery.error)}</Alert>}
      {inventoryQuery.isLoading ? (
        <div className="flex items-center gap-2 text-sm text-slate-400"><Loader2 className="h-4 w-4 animate-spin" /> Loading stock…</div>
      ) : inventory && (
        <div className="grid grid-cols-3 gap-2">
          {[
            ["Available", inventory.available, "text-emerald-300"],
            ["Reserved", inventory.reserved, "text-amber-300"],
            ["Delivered", inventory.delivered, "text-slate-300"],
          ].map(([label, count, color]) => (
            <div key={String(label)} className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
              <div className="text-[11px] text-slate-400">{label}</div>
              <div className={`mt-1 text-xl font-semibold ${color}`}>{count}</div>
            </div>
          ))}
        </div>
      )}

      <div className="rounded-2xl border border-slate-800 bg-slate-950/30 p-4">
        <h3 className="text-sm font-semibold text-slate-100">Add one item manually</h3>
        <p className="mt-1 text-xs text-slate-400">The item message is optional. If blank, delivery uses the product&apos;s default message.</p>
        <form
          className="mt-4 space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            setManualSuccess(null);
            setManualError(null);
            addMutation.mutate();
          }}
        >
          <label className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">Code or link</span>
            <textarea
              required
              maxLength={4000}
              rows={2}
              value={deliveryValue}
              onChange={(event) => setDeliveryValue(event.target.value)}
              placeholder="Paste one code or link"
              className="w-full resize-y rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-slate-100 placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
            />
          </label>
          <label className="block space-y-1">
            <span className="text-xs font-medium text-slate-300">Message for this item (optional)</span>
            <textarea
              maxLength={4000}
              rows={2}
              value={deliveryMessage}
              onChange={(event) => setDeliveryMessage(event.target.value)}
              placeholder="Leave blank to use the product's default delivery message"
              className="w-full resize-y rounded-xl border border-slate-700 bg-slate-950 px-3 py-2.5 text-sm text-slate-100 placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
            />
          </label>
          {manualError && <Alert variant="error">{manualError}</Alert>}
          {manualSuccess && <Alert variant="success">{manualSuccess}</Alert>}
          <Button type="submit" loading={addMutation.isPending} disabled={!deliveryValue.trim()} className="gap-2">
            <Plus className="h-4 w-4" /> Add to stock
          </Button>
        </form>
      </div>

      <div className="rounded-2xl border border-slate-800 bg-slate-950/30 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">Import from Excel</h3>
            <p className="mt-1 text-xs text-slate-400">Use a .xlsx file with delivery_value and optional delivery_message columns.</p>
          </div>
          <a
            href={ownStockTemplateUrl(productId)}
            className="inline-flex h-9 items-center gap-2 rounded-xl border border-slate-700 px-3 text-xs font-medium text-slate-200 transition hover:border-slate-500"
          >
            <Download className="h-3.5 w-3.5" /> Download template
          </a>
        </div>
        <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center">
          <input
            ref={fileInputRef}
            type="file"
            accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(event) => {
              const file = event.target.files?.[0] || null;
              setSelectedFile(file);
              setImportSuccess(null);
              setImportError(null);
              previewMutation.reset();
            }}
            className="block w-full text-xs text-slate-300 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-800 file:px-3 file:py-2 file:text-xs file:font-medium file:text-slate-100 hover:file:bg-slate-700"
          />
          <Button
            type="button"
            variant="secondary"
            disabled={!selectedFile || previewMutation.isPending}
            loading={previewMutation.isPending}
            onClick={() => {
              setImportError(null);
              setImportSuccess(null);
              if (selectedFile) previewMutation.mutate(selectedFile);
            }}
            className="shrink-0 gap-2"
          >
            <FileSpreadsheet className="h-4 w-4" /> Preview
          </Button>
        </div>
        {previewMutation.isError && <div className="mt-3"><Alert variant="error">{errorMessage(previewMutation.error)}</Alert></div>}
        {preview && (
          <div className="mt-4 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-slate-200">
                {preview.valid_rows} valid of {preview.total_rows} rows
              </p>
              <Button
                type="button"
                disabled={!preview.can_import || importMutation.isPending}
                loading={importMutation.isPending}
                onClick={() => {
                  setImportError(null);
                  importMutation.mutate();
                }}
                className="gap-2"
              >
                <Upload className="h-4 w-4" /> Import stock
              </Button>
            </div>
            {preview.errors.length > 0 && (
              <div className="mt-3">
                <ul className="max-h-40 space-y-1 overflow-auto text-xs text-rose-300">
                  {preview.errors.map((item, index) => (
                    <li key={`${item.row}-${item.error}-${index}`}>Row {item.row}: {labelImportError(item.error)}</li>
                  ))}
                </ul>
                {preview.error_count > preview.errors.length && (
                  <p className="mt-2 text-[11px] text-rose-300">Showing the first {preview.errors.length} of {preview.error_count} errors.</p>
                )}
              </div>
            )}
          </div>
        )}
        {importError && <div className="mt-3"><Alert variant="error">{importError}</Alert></div>}
        {importSuccess && <div className="mt-3"><Alert variant="success">{importSuccess}</Alert></div>}
      </div>

      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold text-slate-100">Inventory items</h3>
          <span className="text-[11px] text-slate-500">{inventory?.total_items || 0} items · values masked</span>
        </div>
        {!inventory?.items.length ? (
          <div className="rounded-xl border border-dashed border-slate-800 p-5 text-center text-xs text-slate-500">No stock items yet.</div>
        ) : (
          <div className="divide-y divide-slate-800 overflow-hidden rounded-xl border border-slate-800">
            {inventory.items.map((item) => (
              <div key={item.id} className="flex items-center justify-between gap-3 bg-slate-950/40 px-3 py-2.5">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <code className="text-xs text-slate-200">{item.masked_value}</code>
                    <span className={`rounded-full px-2 py-0.5 text-[10px] ${
                      item.status === "AVAILABLE" ? "bg-emerald-500/10 text-emerald-300" :
                      item.status === "RESERVED" ? "bg-amber-500/10 text-amber-300" : "bg-slate-800 text-slate-400"
                    }`}>{item.status.toLowerCase()}</span>
                  </div>
                  {item.delivery_message && <p className="mt-1 truncate text-[11px] text-slate-500">{item.delivery_message}</p>}
                </div>
                {item.status === "AVAILABLE" && (
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={deleteMutation.isPending}
                    loading={deleteMutation.isPending && deleteMutation.variables === item.id}
                    onClick={() => {
                      if (window.confirm("Remove this available item from inventory? It cannot be restored from the masked list.")) {
                        deleteMutation.mutate(item.id);
                      }
                    }}
                    aria-label="Remove available item"
                    className="h-8 w-8 shrink-0 p-0 text-slate-400 hover:text-rose-300"
                  >
                    <Trash2 className="h-4 w-4" />
                  </Button>
                )}
              </div>
            ))}
          </div>
        )}
        {inventory && inventory.total_items > 50 && (
          <div className="flex items-center justify-between pt-1">
            <span className="text-[11px] text-slate-500">
              Page {itemsPage} of {Math.ceil(inventory.total_items / 50)}
            </span>
            <div className="flex gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={itemsPage <= 1}
                onClick={() => setItemsPage((page) => Math.max(1, page - 1))}
              >Previous</Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={itemsPage >= Math.ceil(inventory.total_items / 50)}
                onClick={() => setItemsPage((page) => page + 1)}
              >Next</Button>
            </div>
          </div>
        )}
        {deleteMutation.isError && <Alert variant="error">{errorMessage(deleteMutation.error)}</Alert>}
        {deleteMutation.isSuccess && <div className="flex items-center gap-1.5 text-xs text-emerald-300"><CheckCircle2 className="h-3.5 w-3.5" /> Available item removed.</div>}
      </div>
    </section>
  );
}
