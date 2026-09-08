"use client";

import React from "react";
import { useAuth } from "@/context/AuthContext";
import { Button } from "@/components/ui/Button";
import { LogOut, Menu, User as UserIcon } from "lucide-react";

interface AdminHeaderProps {
  onMenuClick?: () => void;
  title?: string;
}

export function AdminHeader({ onMenuClick, title }: AdminHeaderProps) {
  const { user, logout, isLoading } = useAuth();

  return (
    <header className="h-16 border-b border-slate-800/80 bg-[#07090e]/85 backdrop-blur-xl sticky top-0 z-30 px-4 sm:px-6 flex items-center justify-between">
      <div className="flex items-center gap-3">
        {onMenuClick && (
          <button
            type="button"
            onClick={onMenuClick}
            className="md:hidden p-2 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
            aria-label="Open sidebar"
          >
            <Menu className="w-5 h-5" />
          </button>
        )}
        {title && <h1 className="text-sm font-semibold text-slate-100">{title}</h1>}
      </div>

      <div className="flex items-center gap-3">
        <div className="hidden sm:flex items-center gap-2 px-3 py-1.5 rounded-xl bg-slate-900/80 border border-slate-800 text-xs text-slate-300">
          <UserIcon className="w-3.5 h-3.5 text-indigo-400" />
          <span className="font-medium text-slate-200">{user?.username}</span>
          <span className="text-slate-600">•</span>
          <span className="text-slate-400 text-[11px] font-mono">{user?.email || "internal"}</span>
        </div>

        <Button
          variant="outline"
          size="sm"
          onClick={() => logout()}
          isLoading={isLoading}
          className="text-slate-300 hover:text-rose-400 hover:border-rose-900/60 transition-colors"
        >
          <LogOut className="w-3.5 h-3.5" />
          <span className="hidden sm:inline">Logout</span>
        </Button>
      </div>
    </header>
  );
}
