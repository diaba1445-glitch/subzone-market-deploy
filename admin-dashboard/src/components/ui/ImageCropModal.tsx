"use client";

import React, { useState, useRef, useEffect, useCallback } from "react";
import {
  Crop,
  RotateCw,
  ZoomIn,
  ZoomOut,
  Maximize2,
  Check,
  X,
  Loader2,
  Sparkles,
  Sliders,
} from "lucide-react";
import { Dialog } from "@/components/ui/Dialog";
import { Button } from "@/components/ui/Button";
import { cn } from "@/lib/utils";

export interface ImageCropModalProps {
  isOpen: boolean;
  onClose: () => void;
  imageSrc: string;
  originalFile?: File | null;
  onCropComplete: (file: File) => Promise<void> | void;
  onSkipCrop?: () => void;
}

type AspectRatioType = "16:9" | "4:3" | "1:1" | "free";
type OutputResolution = "original" | "1200" | "800" | "600";

export const ImageCropModal: React.FC<ImageCropModalProps> = ({
  isOpen,
  onClose,
  imageSrc,
  originalFile,
  onCropComplete,
  onSkipCrop,
}) => {
  const [aspectRatio, setAspectRatio] = useState<AspectRatioType>("4:3");
  const [rotation, setRotation] = useState<number>(0);
  const [zoom, setZoom] = useState<number>(1);
  const [outputResolution, setOutputResolution] = useState<OutputResolution>("800");
  const [isProcessing, setIsProcessing] = useState<boolean>(false);
  const [imageLoaded, setImageLoaded] = useState<boolean>(false);

  // Crop box state in percentage of image displayed dimensions [0 - 100]
  const [crop, setCrop] = useState<{ x: number; y: number; width: number; height: number }>({
    x: 10,
    y: 10,
    width: 80,
    height: 60,
  });

  const imageRef = useRef<HTMLImageElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const activeDragRef = useRef<{
    type: "move" | "nw" | "ne" | "sw" | "se";
    startX: number;
    startY: number;
    startCrop: { x: number; y: number; width: number; height: number };
  } | null>(null);

  // Set initial crop according to aspect ratio
  const applyAspectRatio = useCallback(
    (ratio: AspectRatioType) => {
      setAspectRatio(ratio);
      if (!imageRef.current || !imageRef.current.naturalWidth) return;

      const natW = imageRef.current.naturalWidth;
      const natH = imageRef.current.naturalHeight;

      if (ratio === "free") {
        setCrop({ x: 5, y: 5, width: 90, height: 90 });
        return;
      }

      let targetRatio = 1;
      if (ratio === "16:9") targetRatio = 16 / 9;
      if (ratio === "4:3") targetRatio = 4 / 3;
      if (ratio === "1:1") targetRatio = 1;

      // Calculate width and height in percentage of the image
      const imgRatio = natW / natH;
      let newWidthPct = 80;
      let newHeightPct = (newWidthPct * imgRatio) / targetRatio;

      if (newHeightPct > 90) {
        newHeightPct = 90;
        newWidthPct = (newHeightPct * targetRatio) / imgRatio;
      }

      const x = Math.max(0, (100 - newWidthPct) / 2);
      const y = Math.max(0, (100 - newHeightPct) / 2);

      setCrop({
        x: Math.round(x),
        y: Math.round(y),
        width: Math.round(newWidthPct),
        height: Math.round(newHeightPct),
      });
    },
    []
  );

  useEffect(() => {
    if (isOpen) {
      setRotation(0);
      setZoom(1);
      setImageLoaded(false);
    }
  }, [isOpen, imageSrc]);

  const handleImageLoad = () => {
    setImageLoaded(true);
    applyAspectRatio(aspectRatio);
  };

  // Drag & Resize Handlers
  const handlePointerDown = (
    e: React.PointerEvent,
    type: "move" | "nw" | "ne" | "sw" | "se"
  ) => {
    e.preventDefault();
    e.stopPropagation();
    (e.target as HTMLElement).setPointerCapture(e.pointerId);

    activeDragRef.current = {
      type,
      startX: e.clientX,
      startY: e.clientY,
      startCrop: { ...crop },
    };
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    if (!activeDragRef.current || !imageRef.current) return;
    const { type, startX, startY, startCrop } = activeDragRef.current;

    const imgRect = imageRef.current.getBoundingClientRect();
    if (imgRect.width === 0 || imgRect.height === 0) return;

    const deltaXPct = ((e.clientX - startX) / imgRect.width) * 100;
    const deltaYPct = ((e.clientY - startY) / imgRect.height) * 100;

    if (type === "move") {
      const maxX = 100 - startCrop.width;
      const maxY = 100 - startCrop.height;
      const newX = Math.min(maxX, Math.max(0, startCrop.x + deltaXPct));
      const newY = Math.min(maxY, Math.max(0, startCrop.y + deltaYPct));

      setCrop((prev) => ({ ...prev, x: newX, y: newY }));
    } else {
      // Resizing from corners
      let newX = startCrop.x;
      let newY = startCrop.y;
      let newW = startCrop.width;
      let newH = startCrop.height;

      if (type === "se") {
        newW = Math.min(100 - startCrop.x, Math.max(15, startCrop.width + deltaXPct));
        newH = Math.min(100 - startCrop.y, Math.max(15, startCrop.height + deltaYPct));
      } else if (type === "sw") {
        const potentialW = startCrop.width - deltaXPct;
        if (potentialW >= 15 && startCrop.x + deltaXPct >= 0) {
          newX = startCrop.x + deltaXPct;
          newW = potentialW;
        }
        newH = Math.min(100 - startCrop.y, Math.max(15, startCrop.height + deltaYPct));
      } else if (type === "ne") {
        newW = Math.min(100 - startCrop.x, Math.max(15, startCrop.width + deltaXPct));
        const potentialH = startCrop.height - deltaYPct;
        if (potentialH >= 15 && startCrop.y + deltaYPct >= 0) {
          newY = startCrop.y + deltaYPct;
          newH = potentialH;
        }
      } else if (type === "nw") {
        const potentialW = startCrop.width - deltaXPct;
        if (potentialW >= 15 && startCrop.x + deltaXPct >= 0) {
          newX = startCrop.x + deltaXPct;
          newW = potentialW;
        }
        const potentialH = startCrop.height - deltaYPct;
        if (potentialH >= 15 && startCrop.y + deltaYPct >= 0) {
          newY = startCrop.y + deltaYPct;
          newH = potentialH;
        }
      }

      setCrop({ x: newX, y: newY, width: newW, height: newH });
    }
  };

  const handlePointerUp = (e: React.PointerEvent) => {
    if (activeDragRef.current) {
      try {
        (e.target as HTMLElement).releasePointerCapture(e.pointerId);
      } catch {
        // pointer capture fallback
      }
      activeDragRef.current = null;
    }
  };

  // Rotate 90 degrees
  const handleRotate = () => {
    setRotation((prev) => (prev + 90) % 360);
  };

  // Perform Final Crop on HTML5 Canvas
  const handleApplyCrop = async () => {
    if (!imageRef.current) return;
    setIsProcessing(true);

    try {
      const img = imageRef.current;
      const natW = img.naturalWidth;
      const natH = img.naturalHeight;

      // Crop coordinates in original image pixel space
      const sx = (crop.x / 100) * natW;
      const sy = (crop.y / 100) * natH;
      const sw = (crop.width / 100) * natW;
      const sh = (crop.height / 100) * natH;

      // Determine output target width
      let targetW = sw;
      if (outputResolution === "1200") targetW = Math.min(sw, 1200);
      else if (outputResolution === "800") targetW = Math.min(sw, 800);
      else if (outputResolution === "600") targetW = Math.min(sw, 600);

      const targetH = (sh / sw) * targetW;

      // Create offscreen canvas
      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d", { willReadFrequently: false });
      if (!ctx) throw new Error("Could not initialize 2D canvas context");

      // Set canvas dimensions based on rotation
      const isRotated90or270 = rotation === 90 || rotation === 270;
      canvas.width = Math.round(isRotated90or270 ? targetH : targetW);
      canvas.height = Math.round(isRotated90or270 ? targetW : targetH);

      // Smooth scaling
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";

      // Transform context for rotation
      ctx.save();
      ctx.translate(canvas.width / 2, canvas.height / 2);
      ctx.rotate((rotation * Math.PI) / 180);

      // Draw cropped slice
      const drawW = Math.round(targetW);
      const drawH = Math.round(targetH);

      ctx.drawImage(
        img,
        sx,
        sy,
        sw,
        sh,
        -drawW / 2,
        -drawH / 2,
        drawW,
        drawH
      );
      ctx.restore();

      // Convert to WebP blob
      const blob: Blob = await new Promise((resolve, reject) => {
        canvas.toBlob(
          (b) => {
            if (b) resolve(b);
            else reject(new Error("Canvas toBlob failed"));
          },
          "image/webp",
          0.92
        );
      });

      const croppedFile = new File([blob], "product-cover.webp", {
        type: "image/webp",
        lastModified: Date.now(),
      });

      await onCropComplete(croppedFile);
      onClose();
    } catch (err) {
      console.error("Failed to crop image:", err);
      alert("Failed to crop image. Please try again.");
    } finally {
      setIsProcessing(false);
    }
  };

  return (
    <Dialog
      isOpen={isOpen}
      onClose={onClose}
      title="Crop & Resize Image"
      description="Adjust your product cover for the customer Telegram Mini App storefront and Today's Pick hero banner."
      size="lg"
      footer={
        <div className="flex items-center justify-between w-full gap-2">
          {onSkipCrop ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                onSkipCrop();
                onClose();
              }}
              disabled={isProcessing}
              className="text-xs text-slate-400 border-slate-800 hover:text-white"
            >
              Skip Crop (Upload Original)
            </Button>
          ) : (
            <div />
          )}

          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={onClose}
              disabled={isProcessing}
              className="text-xs"
            >
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={handleApplyCrop}
              disabled={isProcessing || !imageLoaded}
              className="bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-xs flex items-center gap-1.5 shadow-md shadow-indigo-600/30"
            >
              {isProcessing ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  <span>Processing...</span>
                </>
              ) : (
                <>
                  <Check className="w-3.5 h-3.5" />
                  <span>Apply Crop & Save</span>
                </>
              )}
            </Button>
          </div>
        </div>
      }
    >
      <div className="space-y-4">
        {/* Controls Toolbar: Aspect Ratio & Tools */}
        <div className="flex flex-wrap items-center justify-between gap-3 p-2.5 rounded-xl bg-slate-950 border border-slate-800 text-xs">
          {/* Aspect Ratio Presets */}
          <div className="flex items-center gap-1">
            <span className="text-slate-400 text-[11px] font-medium mr-1 flex items-center gap-1">
              <Crop className="w-3 h-3 text-indigo-400" />
              Ratio:
            </span>
            <button
              type="button"
              onClick={() => applyAspectRatio("16:9")}
              className={cn(
                "px-2.5 py-1 rounded-md text-[11px] font-medium transition-colors",
                aspectRatio === "16:9"
                  ? "bg-indigo-600 text-white font-semibold shadow-sm"
                  : "bg-slate-900 text-slate-400 hover:text-white border border-slate-800"
              )}
            >
              16:9 (Hero Banner)
            </button>
            <button
              type="button"
              onClick={() => applyAspectRatio("4:3")}
              className={cn(
                "px-2.5 py-1 rounded-md text-[11px] font-medium transition-colors",
                aspectRatio === "4:3"
                  ? "bg-indigo-600 text-white font-semibold shadow-sm"
                  : "bg-slate-900 text-slate-400 hover:text-white border border-slate-800"
              )}
            >
              4:3 (Store Card)
            </button>
            <button
              type="button"
              onClick={() => applyAspectRatio("1:1")}
              className={cn(
                "px-2.5 py-1 rounded-md text-[11px] font-medium transition-colors",
                aspectRatio === "1:1"
                  ? "bg-indigo-600 text-white font-semibold shadow-sm"
                  : "bg-slate-900 text-slate-400 hover:text-white border border-slate-800"
              )}
            >
              1:1 (Square)
            </button>
            <button
              type="button"
              onClick={() => applyAspectRatio("free")}
              className={cn(
                "px-2.5 py-1 rounded-md text-[11px] font-medium transition-colors",
                aspectRatio === "free"
                  ? "bg-indigo-600 text-white font-semibold shadow-sm"
                  : "bg-slate-900 text-slate-400 hover:text-white border border-slate-800"
              )}
            >
              Free
            </button>
          </div>

          {/* Transform Controls: Rotate & Resize */}
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleRotate}
              title="Rotate 90°"
              className="flex items-center gap-1 px-2.5 py-1 rounded-md bg-slate-900 border border-slate-800 text-slate-300 hover:text-white hover:bg-slate-800 transition-colors text-[11px]"
            >
              <RotateCw className="w-3 h-3 text-cyan-400" />
              <span>Rotate 90°</span>
            </button>

            {/* Output resolution preset */}
            <div className="flex items-center gap-1 bg-slate-900 px-2 py-0.5 rounded-md border border-slate-800">
              <Sliders className="w-3 h-3 text-amber-400" />
              <select
                value={outputResolution}
                onChange={(e) => setOutputResolution(e.target.value as OutputResolution)}
                className="bg-transparent text-slate-200 text-[11px] focus:outline-none cursor-pointer"
              >
                <option value="original">Original Size</option>
                <option value="1200">HD (1200px)</option>
                <option value="800">Optimal (800px)</option>
                <option value="600">Compact (600px)</option>
              </select>
            </div>
          </div>
        </div>

        {/* Interactive Cropper Viewport */}
        <div
          ref={containerRef}
          className="relative w-full h-[360px] sm:h-[420px] bg-[#05070c] border border-slate-800 rounded-2xl overflow-hidden flex items-center justify-center select-none"
        >
          {/* Main Target Image */}
          <img
            ref={imageRef}
            src={imageSrc}
            crossOrigin="anonymous"
            alt="Crop candidate"
            onLoad={handleImageLoad}
            style={{
              transform: `rotate(${rotation}deg) scale(${zoom})`,
              transition: "transform 0.2s ease-out",
            }}
            className="max-w-full max-h-[360px] sm:max-h-[420px] object-contain pointer-events-none"
          />

          {/* Interactive Crop Frame Overlay */}
          {imageLoaded && (
            <div
              onPointerDown={(e) => handlePointerDown(e, "move")}
              onPointerMove={handlePointerMove}
              onPointerUp={handlePointerUp}
              style={{
                left: `${crop.x}%`,
                top: `${crop.y}%`,
                width: `${crop.width}%`,
                height: `${crop.height}%`,
                boxShadow: "0 0 0 9999px rgba(5, 7, 12, 0.75)",
              }}
              className="absolute border-2 border-indigo-400 cursor-move transition-shadow duration-75"
            >
              {/* Rule of Thirds Grid Guidelines */}
              <div className="absolute inset-0 pointer-events-none grid grid-cols-3 grid-rows-3">
                <div className="border-r border-b border-white/20 border-dashed" />
                <div className="border-r border-b border-white/20 border-dashed" />
                <div className="border-b border-white/20 border-dashed" />
                <div className="border-r border-b border-white/20 border-dashed" />
                <div className="border-r border-b border-white/20 border-dashed" />
                <div className="border-b border-white/20 border-dashed" />
                <div className="border-r border-white/20 border-dashed" />
                <div className="border-r border-white/20 border-dashed" />
                <div />
              </div>

              {/* Corner Handles */}
              <div
                onPointerDown={(e) => handlePointerDown(e, "nw")}
                className="absolute -top-1.5 -left-1.5 w-3.5 h-3.5 bg-white border border-slate-900 rounded-sm shadow-md cursor-nwse-resize hover:scale-125 transition-transform"
              />
              <div
                onPointerDown={(e) => handlePointerDown(e, "ne")}
                className="absolute -top-1.5 -right-1.5 w-3.5 h-3.5 bg-white border border-slate-900 rounded-sm shadow-md cursor-nesw-resize hover:scale-125 transition-transform"
              />
              <div
                onPointerDown={(e) => handlePointerDown(e, "sw")}
                className="absolute -bottom-1.5 -left-1.5 w-3.5 h-3.5 bg-white border border-slate-900 rounded-sm shadow-md cursor-nesw-resize hover:scale-125 transition-transform"
              />
              <div
                onPointerDown={(e) => handlePointerDown(e, "se")}
                className="absolute -bottom-1.5 -right-1.5 w-3.5 h-3.5 bg-white border border-slate-900 rounded-sm shadow-md cursor-nwse-resize hover:scale-125 transition-transform"
              />

              {/* Badge showing aspect ratio & live hint */}
              <div className="absolute top-2 left-2 pointer-events-none bg-black/70 backdrop-blur-md px-2 py-0.5 rounded text-[10px] font-mono text-cyan-300 border border-cyan-500/30">
                {aspectRatio.toUpperCase()}
              </div>
            </div>
          )}
        </div>

        {/* Footer info bar */}
        <div className="flex items-center justify-between text-[11px] text-slate-400 px-1">
          <span className="flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-indigo-400" />
            Drag box to move, drag corners to resize.
          </span>
          <span className="font-mono text-slate-500">
            Export format: WebP (92% quality, optimized for Telegram)
          </span>
        </div>
      </div>
    </Dialog>
  );
};
