"use client";

import React, { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getCategories,
  createCategory,
  updateCategory,
  deleteCategory,
} from "@/lib/api/categories";
import { Category } from "@/types/models";
import { ApiError } from "@/lib/api/client";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  FolderTree,
  Plus,
  Edit2,
  Trash2,
  Search,
  RefreshCw,
  Layers,
  AlertTriangle,
  CheckCircle2,
} from "lucide-react";

export default function CategoriesPage() {
  const queryClient = useQueryClient();
  const [searchTerm, setSearchTerm] = useState("");

  // Modals state
  const [isCreateOpen, setIsCreateOpen] = useState(false);
  const [editingCategory, setEditingCategory] = useState<Category | null>(null);
  const [deletingCategory, setDeletingCategory] = useState<Category | null>(null);

  // Form states
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [isActive, setIsActive] = useState(true);
  const [formError, setFormError] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  // 1. Fetch Categories
  const {
    data: categories = [],
    isLoading,
    isError,
    error,
    refetch,
  } = useQuery({
    queryKey: ["categories"],
    queryFn: getCategories,
  });

  // 2. Create Category Mutation
  const createMutation = useMutation({
    mutationFn: (payload: { name: string; slug?: string; is_active: boolean }) =>
      createCategory(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["categories"] });
      setIsCreateOpen(false);
      setName("");
      setSlug("");
      setIsActive(true);
      setFormError(null);
      setSuccessMessage("Category created successfully.");
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | undefined;
      setFormError(detail?.message || err.message || "Failed to create category.");
    },
  });

  // 3. Update Category Mutation
  const updateMutation = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: { name: string; slug?: string; is_active: boolean } }) =>
      updateCategory(id, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["categories"] });
      setEditingCategory(null);
      setFormError(null);
      setSuccessMessage("Category updated successfully.");
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string } | undefined;
      setFormError(detail?.message || err.message || "Failed to update category.");
    },
  });

  // 4. Delete Category Mutation
  const deleteMutation = useMutation({
    mutationFn: (id: number) => deleteCategory(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["categories"] });
      setDeletingCategory(null);
      setDeleteError(null);
      setSuccessMessage("Category deleted successfully.");
      setTimeout(() => setSuccessMessage(null), 4000);
    },
    onError: (err: ApiError) => {
      const detail = err.detail as { error?: string; message?: string; product_count?: number } | undefined;
      setDeleteError(
        detail?.message ||
          (err.status === 409
            ? "This category cannot be deleted because products are still assigned to it."
            : err.message || "Failed to delete category.")
      );
    },
  });

  const handleOpenCreate = () => {
    setName("");
    setSlug("");
    setIsActive(true);
    setFormError(null);
    setIsCreateOpen(true);
  };

  const handleOpenEdit = (cat: Category) => {
    setName(cat.name);
    setSlug(cat.slug || "");
    setIsActive(cat.is_active);
    setFormError(null);
    setEditingCategory(cat);
  };

  const handleOpenDelete = (cat: Category) => {
    setDeleteError(null);
    setDeletingCategory(cat);
  };

  const handleCreateSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) {
      setFormError("Category name is required.");
      return;
    }
    setFormError(null);
    createMutation.mutate({
      name: name.trim(),
      slug: slug.trim() ? slug.trim() : undefined,
      is_active: isActive,
    });
  };

  const handleEditSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingCategory) return;
    if (!name.trim()) {
      setFormError("Category name is required.");
      return;
    }
    setFormError(null);
    updateMutation.mutate({
      id: editingCategory.id,
      payload: {
        name: name.trim(),
        slug: slug.trim() ? slug.trim() : undefined,
        is_active: isActive,
      },
    });
  };

  const filteredCategories = categories.filter((c) => {
    const term = searchTerm.toLowerCase();
    return c.name.toLowerCase().includes(term) || c.slug.toLowerCase().includes(term);
  });

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-6 rounded-2xl bg-gradient-to-r from-slate-900 via-slate-900 to-emerald-950/30 border border-slate-800 shadow-xl">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
              Catalog Structure
            </span>
            <Badge variant="neutral">Flat Model</Badge>
          </div>
          <h1 className="text-xl sm:text-2xl font-bold tracking-tight text-white">
            Category Management
          </h1>
          <p className="text-xs sm:text-sm text-slate-400">
            Organize catalog offerings into flat store categories. Protected against accidental deletion when products reference them.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <Button onClick={handleOpenCreate} className="gap-2 shrink-0">
            <Plus className="w-4 h-4" />
            <span>Create Category</span>
          </Button>
        </div>
      </div>

      {/* Success Notification */}
      {successMessage && (
        <Alert variant="success" className="animate-in fade-in duration-200">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-400" />
            <span>{successMessage}</span>
          </div>
        </Alert>
      )}

      {/* Controls & Search */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="relative w-full sm:w-80">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-500" />
          <input
            type="text"
            placeholder="Search categories..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            className="w-full pl-9 pr-4 py-2 bg-slate-900 border border-slate-800 rounded-xl text-xs sm:text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-emerald-500 focus:ring-1 focus:ring-emerald-500 transition-colors"
          />
        </div>

        <div className="flex items-center gap-2 text-xs text-slate-400">
          <Layers className="w-4 h-4 text-slate-500" />
          <span>Total Categories: {categories.length}</span>
        </div>
      </div>

      {/* Main Content Area */}
      {isLoading ? (
        <Card className="border-slate-800/80 bg-slate-900/60 p-6 space-y-4">
          <Skeleton className="h-8 w-full rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
          <Skeleton className="h-12 w-full rounded-xl" />
        </Card>
      ) : isError ? (
        <Card className="border-red-900/40 bg-red-950/20 p-6">
          <div className="flex flex-col sm:flex-row items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <AlertTriangle className="w-6 h-6 text-red-400 shrink-0" />
              <div>
                <h3 className="text-sm font-semibold text-red-200">Failed to load categories</h3>
                <p className="text-xs text-red-300/80">{(error as ApiError)?.message || "A network or server error occurred."}</p>
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => refetch()} className="gap-2">
              <RefreshCw className="w-3.5 h-3.5" />
              <span>Retry</span>
            </Button>
          </div>
        </Card>
      ) : filteredCategories.length === 0 ? (
        <EmptyState
          icon={<FolderTree className="w-10 h-10 text-emerald-400" />}
          title={searchTerm ? "No matching categories" : "No categories yet"}
          description={
            searchTerm
              ? `No categories match "${searchTerm}". Try another search term.`
              : "Categories help customers browse your store catalog. Create your first category now."
          }
          action={
            !searchTerm ? (
              <Button onClick={handleOpenCreate} className="gap-2 mt-4">
                <Plus className="w-4 h-4" />
                <span>Create Category</span>
              </Button>
            ) : undefined
          }
        />
      ) : (
        <Card className="border-slate-800/80 bg-slate-900/70 overflow-hidden shadow-xl">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="bg-slate-950/60 text-slate-400 uppercase text-[10px] tracking-wider border-b border-slate-800">
                <tr>
                  <th className="px-5 py-3.5 font-medium">Category Name</th>
                  <th className="px-5 py-3.5 font-medium">Slug</th>
                  <th className="px-5 py-3.5 font-medium">Products Assigned</th>
                  <th className="px-5 py-3.5 font-medium">Status</th>
                  <th className="px-5 py-3.5 font-medium text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 text-slate-300">
                {filteredCategories.map((cat) => (
                  <tr key={cat.id} className="hover:bg-slate-800/30 transition-colors">
                    <td className="px-5 py-4 font-medium text-slate-100">
                      {cat.name}
                    </td>
                    <td className="px-5 py-4 font-mono text-xs text-slate-400">
                      {cat.slug}
                    </td>
                    <td className="px-5 py-4">
                      <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-slate-800 text-slate-300 border border-slate-700/60">
                        {cat.products_count ?? 0} {cat.products_count === 1 ? "product" : "products"}
                      </span>
                    </td>
                    <td className="px-5 py-4">
                      {cat.is_active ? (
                        <Badge variant="success">Active</Badge>
                      ) : (
                        <Badge variant="neutral">Inactive</Badge>
                      )}
                    </td>
                    <td className="px-5 py-4 text-right">
                      <div className="flex items-center justify-end gap-2">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => handleOpenEdit(cat)}
                          className="h-8 px-2.5 text-slate-300 hover:text-white"
                          title="Edit Category"
                        >
                          <Edit2 className="w-3.5 h-3.5 mr-1" />
                          <span>Edit</span>
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => handleOpenDelete(cat)}
                          className="h-8 px-2.5 text-red-400 hover:text-red-300 hover:bg-red-950/30"
                          title="Delete Category"
                        >
                          <Trash2 className="w-3.5 h-3.5 mr-1" />
                          <span>Delete</span>
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {/* Create Category Dialog */}
      <Dialog
        isOpen={isCreateOpen}
        onClose={() => setIsCreateOpen(false)}
        title="Create Category"
        description="Add a new flat catalog category for grouping products."
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setIsCreateOpen(false)}
              disabled={createMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              onClick={handleCreateSubmit}
              loading={createMutation.isPending}
            >
              Create Category
            </Button>
          </>
        }
      >
        <form onSubmit={handleCreateSubmit} className="space-y-4">
          {formError && <Alert variant="error">{formError}</Alert>}

          <Input
            label="Category Name"
            placeholder="e.g., Discord Nitro, VPN, Gaming"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            autoFocus
          />

          <Input
            label="URL Slug (Optional)"
            placeholder="e.g., discord-nitro (auto-generated if empty)"
            value={slug}
            onChange={(e) => setSlug(e.target.value)}
            helperText="Lowercase alphanumeric with hyphens. Must be unique."
          />

          <div className="flex items-center justify-between p-3 rounded-xl bg-slate-950/50 border border-slate-800">
            <div>
              <span className="text-xs font-medium text-slate-200 block">Active Status</span>
              <span className="text-[11px] text-slate-400">
                Active categories are visible to customers in Telegram catalog browsing.
              </span>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={isActive}
              onClick={() => setIsActive(!isActive)}
              className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                isActive ? "bg-emerald-500" : "bg-slate-700"
              }`}
            >
              <span
                aria-hidden="true"
                className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                  isActive ? "translate-x-5" : "translate-x-0"
                }`}
              />
            </button>
          </div>
        </form>
      </Dialog>

      {/* Edit Category Dialog */}
      <Dialog
        isOpen={!!editingCategory}
        onClose={() => setEditingCategory(null)}
        title="Edit Category"
        description={`Modify category details for "${editingCategory?.name}".`}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setEditingCategory(null)}
              disabled={updateMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              onClick={handleEditSubmit}
              loading={updateMutation.isPending}
            >
              Save Changes
            </Button>
          </>
        }
      >
        <form onSubmit={handleEditSubmit} className="space-y-4">
          {formError && <Alert variant="error">{formError}</Alert>}

          <Input
            label="Category Name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            autoFocus
          />

          <Input
            label="URL Slug"
            value={slug}
            onChange={(e) => setSlug(e.target.value)}
            helperText="Slug must be unique across all categories."
          />

          <div className="flex items-center justify-between p-3 rounded-xl bg-slate-950/50 border border-slate-800">
            <div>
              <span className="text-xs font-medium text-slate-200 block">Active Status</span>
              <span className="text-[11px] text-slate-400">
                Active categories are visible to customers in Telegram catalog browsing.
              </span>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={isActive}
              onClick={() => setIsActive(!isActive)}
              className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                isActive ? "bg-emerald-500" : "bg-slate-700"
              }`}
            >
              <span
                aria-hidden="true"
                className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                  isActive ? "translate-x-5" : "translate-x-0"
                }`}
              />
            </button>
          </div>
        </form>
      </Dialog>

      {/* Delete Category Confirmation Dialog */}
      <Dialog
        isOpen={!!deletingCategory}
        onClose={() => setDeletingCategory(null)}
        title="Delete Category"
        description={`Confirm deletion of category "${deletingCategory?.name}".`}
        footer={
          <>
            <Button
              type="button"
              variant="outline"
              onClick={() => setDeletingCategory(null)}
              disabled={deleteMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="danger"
              onClick={() => deletingCategory && deleteMutation.mutate(deletingCategory.id)}
              loading={deleteMutation.isPending}
            >
              Delete Category
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          {deleteError ? (
            <Alert variant="error">{deleteError}</Alert>
          ) : (
            <div className="p-4 rounded-xl bg-amber-950/30 border border-amber-800/60 text-xs text-amber-200 space-y-2">
              <div className="flex items-center gap-2 font-semibold">
                <AlertTriangle className="w-4 h-4 text-amber-400 shrink-0" />
                <span>Deletion Protection Notice</span>
              </div>
              <p>
                Categories can only be deleted if zero products are currently assigned to them.
                If products are assigned, the backend will reject the deletion with a 409 Conflict.
              </p>
              {deletingCategory && deletingCategory.products_count > 0 && (
                <p className="font-semibold text-amber-300">
                  ⚠️ This category currently has {deletingCategory.products_count} assigned product(s).
                  Reassign or archive those products first, or deactivate the category instead.
                </p>
              )}
            </div>
          )}

          <p className="text-xs text-slate-400">
            Are you sure you want to delete this category? This action cannot be undone.
          </p>
        </div>
      </Dialog>
    </div>
  );
}
