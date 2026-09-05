import React from "react";
import { cn } from "@/lib/utils";
import { AlertCircle, CheckCircle2, Info, AlertTriangle } from "lucide-react";

export interface AlertProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: "info" | "success" | "warning" | "error";
  title?: string;
}

export function Alert({ className, variant = "info", title, children, ...props }: AlertProps) {
  const configs = {
    info: {
      border: "border-cyan-800/60 bg-cyan-950/40 text-cyan-200",
      icon: <Info className="w-5 h-5 text-cyan-400 shrink-0 mt-0.5" />,
    },
    success: {
      border: "border-emerald-800/60 bg-emerald-950/40 text-emerald-200",
      icon: <CheckCircle2 className="w-5 h-5 text-emerald-400 shrink-0 mt-0.5" />,
    },
    warning: {
      border: "border-amber-800/60 bg-amber-950/40 text-amber-200",
      icon: <AlertTriangle className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />,
    },
    error: {
      border: "border-rose-800/60 bg-rose-950/40 text-rose-200",
      icon: <AlertCircle className="w-5 h-5 text-rose-400 shrink-0 mt-0.5" />,
    },
  };

  const c = configs[variant];

  return (
    <div className={cn("flex gap-3 rounded-lg border p-4 text-sm", c.border, className)} {...props}>
      {c.icon}
      <div className="space-y-1">
        {title && <h5 className="font-medium leading-none tracking-tight text-white">{title}</h5>}
        <div className="text-xs leading-relaxed opacity-90">{children}</div>
      </div>
    </div>
  );
}
