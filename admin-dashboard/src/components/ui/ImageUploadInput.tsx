"use client";

import React, { useState, useRef } from "react";
import {
  UploadCloud,
  Link as LinkIcon,
  Trash2,
  Loader2,
  CheckCircle2,
  AlertCircle,
  Image as ImageIcon,
  RefreshCw,
  Crop,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { uploadImage } from "@/lib/api/upload";
import { ImageCropModal } from "@/components/ui/ImageCropModal";
import { normalizeUploadUrl } from "@/lib/marketImages";

export interface ImageUploadInputProps {
  value: string;
  onChange: (url: string) => void;
  label?: string;
  helperText?: string;
  error?: string;
  placeholder?: string;
  disabled?: boolean;
}

export const ImageUploadInput: React.FC<ImageUploadInputProps> = ({
  value,
  onChange,
  label,
  helperText,
  error: externalError,
  placeholder = "https://example.com/image.jpg",
  disabled = false,
}) => {
  const [activeTab, setActiveTab] = useState<"upload" | "url">("upload");
  const [isUploading, setIsUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Normalize image URL to handle legacy deployment domains safely
  const previewUrl = value ? normalizeUploadUrl(value) : "";
  const [failedUrls, setFailedUrls] = useState<Record<string, boolean>>({});
  const isImgError = Boolean(previewUrl && failedUrls[previewUrl]);

  // Crop & Resize Modal state
  const [isCropModalOpen, setIsCropModalOpen] = useState(false);
  const [cropImageSrc, setCropImageSrc] = useState<string>("");
  const [pendingOriginalFile, setPendingOriginalFile] = useState<File | null>(null);

  const displayError = uploadError || externalError;

  const uploadAndApply = async (fileToUpload: File) => {
    try {
      setIsUploading(true);
      setUploadError(null);
      const res = await uploadImage(fileToUpload);
      const finalUrl = normalizeUploadUrl(res.url || res.full_url);
      onChange(finalUrl);
    } catch (err: unknown) {
      console.error("Image upload failed:", err);
      const e = err as { message?: string; detail?: string };
      const msg = e?.message || e?.detail || "Failed to upload image. Please check file format and size.";
      setUploadError(typeof msg === "string" ? msg : JSON.stringify(msg));
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const handleFile = (file: File) => {
    setUploadError(null);

    // Client-side quick check
    const validTypes = ["image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml"];
    if (!validTypes.includes(file.type.toLowerCase())) {
      setUploadError("Please select a valid image file (PNG, JPEG, WebP, GIF, or SVG).");
      return;
    }

    if (file.size > 10 * 1024 * 1024) {
      setUploadError("Image size must be less than 10 MB.");
      return;
    }

    // Open Crop & Resize Modal before uploading
    const objectUrl = URL.createObjectURL(file);
    setCropImageSrc(objectUrl);
    setPendingOriginalFile(file);
    setIsCropModalOpen(true);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    if (disabled || isUploading) return;
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      handleFile(e.dataTransfer.files[0]);
    }
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    if (!disabled && !isUploading) {
      setIsDragging(true);
    }
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
  };

  const handleRemove = () => {
    onChange("");
    setUploadError(null);
  };

  return (
    <div className="w-full space-y-2">
      {/* Header row: Label + Mode Switcher */}
      <div className="flex items-center justify-between">
        {label && (
          <label className="block text-xs font-semibold text-slate-300">
            {label}
          </label>
        )}

        <div className="inline-flex rounded-lg bg-slate-950 p-0.5 border border-slate-800 text-[11px]">
          <button
            type="button"
            disabled={disabled || isUploading}
            onClick={() => {
              setActiveTab("upload");
              setUploadError(null);
            }}
            className={cn(
              "flex items-center gap-1.5 px-2.5 py-1 rounded-md font-medium transition-colors",
              activeTab === "upload"
                ? "bg-indigo-600 text-white shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            )}
          >
            <UploadCloud className="w-3.5 h-3.5" />
            <span>Upload File</span>
          </button>
          <button
            type="button"
            disabled={disabled || isUploading}
            onClick={() => {
              setActiveTab("url");
              setUploadError(null);
            }}
            className={cn(
              "flex items-center gap-1.5 px-2.5 py-1 rounded-md font-medium transition-colors",
              activeTab === "url"
                ? "bg-indigo-600 text-white shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            )}
          >
            <LinkIcon className="w-3.5 h-3.5" />
            <span>Direct URL</span>
          </button>
        </div>
      </div>

      {/* Mode 1: File Drop Zone */}
      {activeTab === "upload" && (
        <div>
          <input
            type="file"
            ref={fileInputRef}
            accept="image/png,image/jpeg,image/webp,image/gif,image/svg+xml"
            onChange={(e) => {
              if (e.target.files && e.target.files[0]) {
                handleFile(e.target.files[0]);
              }
            }}
            className="hidden"
            disabled={disabled || isUploading}
          />

          <div
            onDrop={handleDrop}
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onClick={() => {
              if (!disabled && !isUploading && fileInputRef.current) {
                fileInputRef.current.click();
              }
            }}
            className={cn(
              "relative flex flex-col items-center justify-center p-4 rounded-xl border-2 border-dashed transition-all cursor-pointer select-none",
              isDragging
                ? "border-indigo-500 bg-indigo-600/10 scale-[1.01]"
                : "border-slate-800 bg-[#0b0e17] hover:border-slate-700 hover:bg-slate-950",
              (disabled || isUploading) && "cursor-not-allowed opacity-60",
              displayError && "border-rose-500/50 bg-rose-500/5"
            )}
          >
            {isUploading ? (
              <div className="flex flex-col items-center gap-2 py-3">
                <Loader2 className="w-6 h-6 text-indigo-400 animate-spin" />
                <span className="text-xs font-medium text-slate-300">
                  Uploading image to server...
                </span>
                <span className="text-[10px] text-slate-500">
                  Optimizing and verifying file integrity
                </span>
              </div>
            ) : (
              <div className="flex flex-col items-center gap-1.5 py-2 text-center">
                <div className="w-10 h-10 rounded-xl bg-slate-900 border border-slate-800 flex items-center justify-center text-slate-400 mb-1 group-hover:text-indigo-400 transition-colors">
                  <UploadCloud className="w-5 h-5 text-indigo-400" />
                </div>
                <div className="text-xs text-slate-200 font-medium">
                  <span className="text-indigo-400 font-semibold underline underline-offset-2">
                    Click to browse
                  </span>{" "}
                  or drag & drop an image here
                </div>
                <div className="text-[10px] text-slate-500">
                  PNG, JPEG, WebP, GIF, SVG up to 10 MB • Crop & Resize tool included
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Mode 2: Direct URL Input */}
      {activeTab === "url" && (
        <div className="relative">
          <input
            type="url"
            value={value}
            disabled={disabled}
            onChange={(e) => {
              setUploadError(null);
              onChange(e.target.value);
            }}
            placeholder={placeholder}
            className={cn(
              "w-full rounded-lg border bg-[#0b0e17] px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-500",
              "transition-colors focus:outline-none focus:ring-2 focus:ring-offset-1 focus:ring-offset-[#07090e]",
              displayError
                ? "border-rose-500 focus:border-rose-500 focus:ring-rose-500/50"
                : "border-slate-800 focus:border-indigo-500 focus:ring-indigo-500/30",
              disabled && "opacity-60 cursor-not-allowed"
            )}
          />
        </div>
      )}

      {/* Image Preview & Details Card */}
      {value && (
        <div className="flex items-center justify-between gap-3 p-2.5 rounded-xl bg-slate-950 border border-slate-800/80 shadow-sm animate-fadeIn">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-12 h-12 rounded-lg overflow-hidden bg-slate-900 border border-slate-800 shrink-0 relative flex items-center justify-center">
              {isImgError ? (
                <ImageIcon className="w-5 h-5 text-slate-500" />
              ) : (
                <img
                  key={previewUrl}
                  src={previewUrl}
                  alt="Uploaded preview"
                  className="w-full h-full object-cover"
                  onError={() => {
                    if (previewUrl) {
                      setFailedUrls((prev) => ({ ...prev, [previewUrl]: true }));
                    }
                  }}
                />
              )}
            </div>
            <div className="min-w-0 space-y-0.5">
              <div className="flex items-center gap-1.5">
                <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                <span className="text-xs font-medium text-slate-200">
                  Image Ready
                </span>
              </div>
              <p className="text-[10px] text-slate-400 font-mono truncate max-w-xs sm:max-w-md">
                {value}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            {/* Crop / Resize current image button */}
            <button
              type="button"
              onClick={() => {
                if (previewUrl) {
                  setCropImageSrc(previewUrl);
                  setPendingOriginalFile(null);
                  setIsCropModalOpen(true);
                }
              }}
              disabled={disabled || isUploading}
              title="Crop & Resize image"
              className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-indigo-600/20 hover:bg-indigo-600/30 text-indigo-300 border border-indigo-500/30 text-xs font-medium transition-colors"
            >
              <Crop className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Crop & Resize</span>
            </button>

            {activeTab === "upload" && (
              <button
                type="button"
                onClick={() => {
                  if (!disabled && !isUploading && fileInputRef.current) {
                    fileInputRef.current.click();
                  }
                }}
                disabled={disabled || isUploading}
                title="Replace image"
                className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 hover:text-white transition-colors"
              >
                <RefreshCw className="w-3.5 h-3.5" />
              </button>
            )}

            <button
              type="button"
              onClick={handleRemove}
              disabled={disabled || isUploading}
              title="Remove image"
              className="p-1.5 rounded-lg hover:bg-rose-950/50 text-slate-400 hover:text-rose-400 transition-colors"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* Interactive Crop & Resize Modal */}
      {isCropModalOpen && cropImageSrc && (
        <ImageCropModal
          isOpen={isCropModalOpen}
          onClose={() => setIsCropModalOpen(false)}
          imageSrc={cropImageSrc}
          originalFile={pendingOriginalFile}
          onCropComplete={async (croppedFile) => {
            await uploadAndApply(croppedFile);
          }}
          onSkipCrop={
            pendingOriginalFile
              ? async () => {
                  await uploadAndApply(pendingOriginalFile);
                }
              : undefined
          }
        />
      )}

      {/* Error & Helper Messages */}
      {displayError && (
        <div className="flex items-center gap-1.5 text-xs text-rose-400 font-medium">
          <AlertCircle className="w-3.5 h-3.5 shrink-0" />
          <span>{displayError}</span>
        </div>
      )}
      {helperText && !displayError && (
        <p className="text-[11px] text-slate-400 leading-relaxed">{helperText}</p>
      )}
    </div>
  );
};
