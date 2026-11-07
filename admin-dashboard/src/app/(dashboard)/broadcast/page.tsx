"use client";

import React, { useState, useRef, useEffect, useMemo } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  getBroadcastStats,
  previewBroadcast,
  sendBroadcast,
  getPendingDraftsCount,
  getBroadcastDrafts,
  updateBroadcastDraft,
  previewBroadcastDraft,
  refreshBroadcastDraft,
  approveBroadcastDraft,
  dismissBroadcastDraft,
  refreshAllBroadcastDrafts,
  getBroadcastPresets,
  updateBroadcastPreset,
  resetBroadcastPreset,
  getNewUserWelcomeConfig,
  updateNewUserWelcomeConfig,
  sendNewUserWelcomeTest,
  resetNewUserWelcomeConfig,
} from "@/lib/api/broadcast";
import {
  BroadcastStatsResponse,
  BroadcastPreset,
  BroadcastDraft,
  NewUserWelcomeConfig,
} from "@/types/models";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Skeleton } from "@/components/ui/Skeleton";
import { ImageUploadInput } from "@/components/ui/ImageUploadInput";
import { normalizeUploadUrl } from "@/lib/marketImages";
import { formatDate } from "@/lib/utils";
import clsx from "clsx";
import { BroadcastButtonSelector } from "@/components/broadcast/BroadcastButtonSelector";
import {
  Radio,
  Send,
  Image as ImageIcon,
  Video as VideoIcon,
  Link as LinkIcon,
  Upload,
  CheckCircle2,
  XCircle,
  AlertTriangle,
  Users,
  Eye,
  Trash2,
  ExternalLink,
  Sparkles,
  Bold,
  Italic,
  Underline,
  Strikethrough,
  Code,
  FileCode,
  Quote,
  EyeOff,
  Link2,
  Clock,
  RefreshCw,
  Edit3,
  Settings2,
  Check,
  Zap,
  Tag,
  ShoppingBag,
  Sliders,
  Layers,
  ArrowRightLeft,
  Package,
} from "lucide-react";

/** Telegram Bot API upload limit for videos sent by bots. */
const MAX_BROADCAST_VIDEO_BYTES = 50 * 1024 * 1024;

/** Safely renders Telegram-supported HTML tags inside the mockup preview */
function renderTelegramPreview(text: string): string {
  if (!text) return "";
  let escaped = text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");

  // Bold
  escaped = escaped.replace(/&lt;b&gt;([\s\S]*?)&lt;\/b&gt;/gi, "<strong class='font-bold text-white'>$1</strong>");
  escaped = escaped.replace(/&lt;strong&gt;([\s\S]*?)&lt;\/strong&gt;/gi, "<strong class='font-bold text-white'>$1</strong>");

  // Italic
  escaped = escaped.replace(/&lt;i&gt;([\s\S]*?)&lt;\/i&gt;/gi, "<em class='italic text-slate-100'>$1</em>");
  escaped = escaped.replace(/&lt;em&gt;([\s\S]*?)&lt;\/em&gt;/gi, "<em class='italic text-slate-100'>$1</em>");

  // Underline
  escaped = escaped.replace(/&lt;u&gt;([\s\S]*?)&lt;\/u&gt;/gi, "<u class='underline decoration-slate-400'>$1</u>");
  escaped = escaped.replace(/&lt;ins&gt;([\s\S]*?)&lt;\/ins&gt;/gi, "<u class='underline decoration-slate-400'>$1</u>");

  // Strikethrough
  escaped = escaped.replace(/&lt;s&gt;([\s\S]*?)&lt;\/s&gt;/gi, "<s class='line-through text-slate-400'>$1</s>");
  escaped = escaped.replace(/&lt;strike&gt;([\s\S]*?)&lt;\/strike&gt;/gi, "<s class='line-through text-slate-400'>$1</s>");
  escaped = escaped.replace(/&lt;del&gt;([\s\S]*?)&lt;\/del&gt;/gi, "<s class='line-through text-slate-400'>$1</s>");

  // Telegram Spoiler
  escaped = escaped.replace(
    /&lt;tg-spoiler&gt;([\s\S]*?)&lt;\/tg-spoiler&gt;/gi,
    "<span class='bg-slate-700/80 text-transparent hover:text-white hover:bg-slate-700 transition-all rounded px-1 cursor-pointer select-none filter blur-[3px] hover:blur-none' title='Spoiler: Hover to reveal'>$1</span>"
  );

  // Inline Code
  escaped = escaped.replace(
    /&lt;code&gt;([\s\S]*?)&lt;\/code&gt;/gi,
    "<code class='bg-slate-900 text-amber-300 font-mono px-1.5 py-0.5 rounded text-[11px] border border-slate-700/50'>$1</code>"
  );

  // Pre / Code block
  escaped = escaped.replace(
    /&lt;pre&gt;([\s\S]*?)&lt;\/pre&gt;/gi,
    "<pre class='bg-slate-900 border border-slate-700 text-amber-200 font-mono p-2 rounded-lg text-[11px] my-1.5 overflow-x-auto whitespace-pre'>$1</pre>"
  );

  // Blockquote
  escaped = escaped.replace(
    /&lt;blockquote&gt;([\s\S]*?)&lt;\/blockquote&gt;/gi,
    "<blockquote class='border-l-2 border-indigo-400 pl-2.5 py-0.5 italic text-slate-300 my-1 bg-slate-800/40 rounded-r'>$1</blockquote>"
  );

  // Links
  escaped = escaped.replace(
    /&lt;a\s+href=(?:&quot;|&#39;|"|')((?:https?:\/\/|tg:\/\/)[^&"'\s<>]+)(?:&quot;|&#39;|"|')&gt;([\s\S]*?)&lt;\/a&gt;/gi,
    "<a href='$1' target='_blank' rel='noopener noreferrer' class='text-indigo-400 underline hover:text-indigo-300 font-medium'>$2</a>"
  );

  return escaped;
}

type TabType = "queue" | "manual" | "presets" | "history" | "welcome";

export default function BroadcastPage() {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const editDraftTextareaRef = useRef<HTMLTextAreaElement>(null);
  const welcomeTextareaRef = useRef<HTMLTextAreaElement>(null);

  // Navigation Tab
  const [activeTab, setActiveTab] = useState<TabType>("queue");

  // Form State (Manual Broadcast)
  const [messageText, setMessageText] = useState("");
  const [imageMode, setImageMode] = useState<"none" | "file" | "url">("none");
  const [imageUrl, setImageUrl] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [imagePreviewUrl, setImagePreviewUrl] = useState<string | null>(null);
  const [videoFile, setVideoFile] = useState<File | null>(null);
  const [videoUrl, setVideoUrl] = useState("");
  const [videoError, setVideoError] = useState<string | null>(null);
  const videoInputRef = useRef<HTMLInputElement>(null);
  const [buttonText, setButtonText] = useState("");
  const [buttonUrl, setButtonUrl] = useState("");

  // RTL Text Orientation States
  const [isRtl, setIsRtl] = useState(false);
  const [welcomeIsRtl, setWelcomeIsRtl] = useState(false);
  const [editDraftIsRtl, setEditDraftIsRtl] = useState(false);

  // Form State (New User Welcome)
  const [welcomeEnabled, setWelcomeEnabled] = useState(false);
  const [welcomeMessage, setWelcomeMessage] = useState("");
  const [welcomeImageUrl, setWelcomeImageUrl] = useState("");
  const [welcomeButtonText, setWelcomeButtonText] = useState("");
  const [welcomeButtonUrl, setWelcomeButtonUrl] = useState("");

  // Dialog States
  const [isConfirmOpen, setIsConfirmOpen] = useState(false);
  const [isEditDraftOpen, setIsEditDraftOpen] = useState(false);
  const [editingDraft, setEditingDraft] = useState<BroadcastDraft | null>(null);
  const [editDraftText, setEditDraftText] = useState("");
  const [editDraftButtonText, setEditDraftButtonText] = useState("");
  const [editDraftButtonUrl, setEditDraftButtonUrl] = useState("");
  const [editDraftImageUrl, setEditDraftImageUrl] = useState("");

  const [isApproveConfirmOpen, setIsApproveConfirmOpen] = useState(false);
  const [draftToApprove, setDraftToApprove] = useState<BroadcastDraft | null>(null);

  const [isEditPresetOpen, setIsEditPresetOpen] = useState(false);
  const [editingPreset, setEditingPreset] = useState<BroadcastPreset | null>(null);
  const [editPresetName, setEditPresetName] = useState("");
  const [editPresetTemplate, setEditPresetTemplate] = useState("");
  const [editPresetButtonTemplate, setEditPresetButtonTemplate] = useState("");
  const [editPresetAutoBroadcast, setEditPresetAutoBroadcast] = useState(false);

  const [isAutoBroadcastConfirmOpen, setIsAutoBroadcastConfirmOpen] = useState(false);
  const [presetToEnableAuto, setPresetToEnableAuto] = useState<BroadcastPreset | null>(null);

  // Auto-grow helper for message textareas
  const autoGrowTextarea = (el: HTMLTextAreaElement | null) => {
    if (!el) return;
    el.style.height = "auto";
    const newHeight = Math.max(200, Math.min(el.scrollHeight + 4, 600));
    el.style.height = `${newHeight}px`;
  };

  useEffect(() => {
    autoGrowTextarea(textareaRef.current);
  }, [messageText]);

  useEffect(() => {
    autoGrowTextarea(welcomeTextareaRef.current);
  }, [welcomeMessage]);

  useEffect(() => {
    if (isEditDraftOpen) {
      setTimeout(() => autoGrowTextarea(editDraftTextareaRef.current), 50);
    }
  }, [isEditDraftOpen, editDraftText]);

  // Feedback Notifications
  const [feedbackSuccess, setFeedbackSuccess] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);

  // Queries
  const { data: stats, isLoading: isStatsLoading } = useQuery<BroadcastStatsResponse>({
    queryKey: ["broadcastStats"],
    queryFn: getBroadcastStats,
  });

  const { data: pendingCountData } = useQuery({
    queryKey: ["broadcastPendingCount"],
    queryFn: getPendingDraftsCount,
    refetchInterval: 10000,
  });
  const pendingCount = pendingCountData?.pending_count || 0;

  const { data: draftsData, isLoading: isDraftsLoading } = useQuery({
    queryKey: ["broadcastDrafts", "PENDING_APPROVAL"],
    queryFn: () => getBroadcastDrafts({ status: "PENDING_APPROVAL" }),
    refetchInterval: 15000,
  });
  const pendingDrafts = draftsData?.items || [];

  const { data: presets, isLoading: isPresetsLoading } = useQuery({
    queryKey: ["broadcastPresets"],
    queryFn: getBroadcastPresets,
  });

  const { data: welcomeConfig, isLoading: isWelcomeLoading } = useQuery<NewUserWelcomeConfig>({
    queryKey: ["newUserWelcomeConfig"],
    queryFn: getNewUserWelcomeConfig,
  });

  useEffect(() => {
    if (welcomeConfig) {
      setWelcomeEnabled(welcomeConfig.is_enabled);
      setWelcomeMessage(welcomeConfig.message_text || "");
      if (/[\u0600-\u06FF]/.test(welcomeConfig.message_text || "")) {
        setWelcomeIsRtl(true);
      }
      setWelcomeImageUrl(welcomeConfig.image_url || "");
      setWelcomeButtonText(welcomeConfig.button_text || "");
      setWelcomeButtonUrl(welcomeConfig.button_url || "");
    }
  }, [welcomeConfig]);

  // Switch default tab to queue if pending drafts exist
  useEffect(() => {
    if (pendingCount > 0 && activeTab === "manual") {
      // Leave user on manual if explicitly chosen, otherwise default is queue
    }
  }, [pendingCount]);

  // Apply formatting tags helper
  const applyFormatting = (
    tag: string,
    target: "manual" | "editDraft" | "welcome",
    placeholder = "text"
  ) => {
    const textarea =
      target === "manual"
        ? textareaRef.current
        : target === "editDraft"
        ? editDraftTextareaRef.current
        : welcomeTextareaRef.current;
    if (!textarea) return;

    const currentVal =
      target === "manual" ? messageText : target === "editDraft" ? editDraftText : welcomeMessage;
    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const rawSelected = currentVal.substring(start, end);

    let leadingWhitespace = "";
    let trailingWhitespace = "";
    let selectedText = rawSelected;

    if (rawSelected.length > 0) {
      const matchLeading = rawSelected.match(/^(\s*)/);
      if (matchLeading && matchLeading[1]) {
        leadingWhitespace = matchLeading[1];
        selectedText = selectedText.substring(leadingWhitespace.length);
      }
      const matchTrailing = selectedText.match(/(\s*)$/);
      if (matchTrailing && matchTrailing[1]) {
        trailingWhitespace = matchTrailing[1];
        selectedText = selectedText.substring(0, selectedText.length - trailingWhitespace.length);
      }
    }

    let openTag = `<${tag}>`;
    let closeTag = `</${tag}>`;
    let content = selectedText || placeholder;

    if (tag === "a") {
      const url = window.prompt("Enter destination URL:", "https://");
      if (url === null) return;
      const cleanUrl = url.trim() || "https://";
      openTag = `<a href="${cleanUrl}">`;
      closeTag = `</a>`;
      content = selectedText || "link text";
    }

    const replacement = `${leadingWhitespace}${openTag}${content}${closeTag}${trailingWhitespace}`;
    const newText = currentVal.substring(0, start) + replacement + currentVal.substring(end);

    if (target === "manual") {
      setMessageText(newText);
    } else if (target === "editDraft") {
      setEditDraftText(newText);
    } else {
      setWelcomeMessage(newText);
    }

    setTimeout(() => {
      textarea.focus();
      const newCursorPos = start + leadingWhitespace.length + openTag.length + content.length;
      textarea.setSelectionRange(newCursorPos, newCursorPos);
    }, 0);
  };

  // Helper to insert template variable chips
  const insertVariableChip = (variableName: string) => {
    const insertion = `{${variableName}}`;
    setEditPresetTemplate((prev) => `${prev} ${insertion}`);
  };

  // Local object URL for the selected video file preview (revoked on change/unmount)
  const videoObjectUrl = useMemo(() => (videoFile ? URL.createObjectURL(videoFile) : null), [videoFile]);
  useEffect(() => {
    return () => {
      if (videoObjectUrl) URL.revokeObjectURL(videoObjectUrl);
    };
  }, [videoObjectUrl]);

  const handleVideoFileSelected = (file: File | null) => {
    setVideoError(null);
    if (!file) return;
    const isMp4 = file.type === "video/mp4" || file.name.toLowerCase().endsWith(".mp4");
    if (!isMp4) {
      setVideoError("Only MP4 videos are supported.");
      return;
    }
    if (file.size > MAX_BROADCAST_VIDEO_BYTES) {
      setVideoError("Video must be 50 MB or smaller (Telegram bot limit).");
      return;
    }
    setVideoUrl("");
    setVideoFile(file);
  };

  const clearVideo = () => {
    setVideoFile(null);
    setVideoUrl("");
    setVideoError(null);
    if (videoInputRef.current) videoInputRef.current.value = "";
  };

  const hasVideo = Boolean(videoFile || videoUrl.trim());

  // Build FormData for manual broadcast
  const createFormData = (): FormData => {
    const fd = new FormData();
    fd.append("message", messageText.trim());
    if (videoFile) {
      fd.append("video", videoFile);
    } else if (videoUrl.trim()) {
      fd.append("video_url", videoUrl.trim());
    } else if (imageMode === "file" && selectedFile) {
      fd.append("image", selectedFile);
    } else if (imageUrl.trim()) {
      fd.append("image_url", imageUrl.trim());
    }
    if (buttonText.trim()) fd.append("button_text", buttonText.trim());
    if (buttonUrl.trim()) fd.append("button_url", buttonUrl.trim());
    return fd;
  };

  // Manual Mutations
  const previewMutation = useMutation({
    mutationFn: (fd: FormData) => previewBroadcast(fd),
    onSuccess: (res) => {
      if (res.warning) {
        setFeedbackError(`⚠️ Preview sent to Telegram: ${res.warning}`);
        setFeedbackSuccess(null);
      } else {
        setFeedbackSuccess(`Preview sent to your Telegram account (ID: ${res.preview_sent_to})!`);
        setFeedbackError(null);
        setTimeout(() => setFeedbackSuccess(null), 6000);
      }
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to send test preview."),
  });

  const broadcastMutation = useMutation({
    mutationFn: (fd: FormData) => sendBroadcast(fd),
    onSuccess: (res) => {
      setIsConfirmOpen(false);
      setFeedbackSuccess(`Broadcast completed! Delivered to ${res.sent} users (${res.failed} failed/blocked).`);
      setFeedbackError(null);
      setMessageText("");
      setSelectedFile(null);
      setImageUrl("");
      clearVideo();
      setButtonText("");
      setButtonUrl("");
      queryClient.invalidateQueries({ queryKey: ["broadcastStats"] });
    },
    onError: (err: any) => setFeedbackError(err.message || "Broadcast delivery failed."),
  });

  // Draft Mutations
  const previewDraftMutation = useMutation({
    mutationFn: (id: number) => previewBroadcastDraft(id),
    onSuccess: (res) => {
      if (res.warning) {
        setFeedbackError(`⚠️ Test preview sent to Telegram: ${res.warning}`);
        setFeedbackSuccess(null);
      } else {
        setFeedbackSuccess(`Test preview sent to your Telegram account (ID: ${res.preview_sent_to})!`);
        setFeedbackError(null);
        setTimeout(() => setFeedbackSuccess(null), 6000);
      }
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to send draft preview."),
  });

  const refreshDraftMutation = useMutation({
    mutationFn: (id: number) => refreshBroadcastDraft(id),
    onSuccess: () => {
      setFeedbackSuccess("Draft refreshed with live product catalog attributes!");
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["broadcastDrafts"] });
      setTimeout(() => setFeedbackSuccess(null), 4000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to refresh draft."),
  });

  const refreshAllDraftsMutation = useMutation({
    mutationFn: refreshAllBroadcastDrafts,
    onSuccess: (data) => {
      setFeedbackSuccess(`Synchronized ${data.refreshed_count} drafts with live catalog!`);
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["broadcastDrafts"] });
      queryClient.invalidateQueries({ queryKey: ["broadcastPendingCount"] });
      setTimeout(() => setFeedbackSuccess(null), 4000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to sync drafts with live catalog."),
  });

  const updateDraftMutation = useMutation({
    mutationFn: ({ id, body }: { id: number; body: any }) => updateBroadcastDraft(id, body),
    onSuccess: () => {
      setIsEditDraftOpen(false);
      setFeedbackSuccess("Draft updated successfully!");
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["broadcastDrafts"] });
      setTimeout(() => setFeedbackSuccess(null), 4000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to update draft."),
  });

  const approveDraftMutation = useMutation({
    mutationFn: (id: number) => approveBroadcastDraft(id),
    onSuccess: (res) => {
      setIsApproveConfirmOpen(false);
      setDraftToApprove(null);
      setFeedbackSuccess(`Broadcast approved and dispatched! Delivered to ${res.sent} users (${res.failed} failed).`);
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["broadcastDrafts"] });
      queryClient.invalidateQueries({ queryKey: ["broadcastPendingCount"] });
      queryClient.invalidateQueries({ queryKey: ["broadcastStats"] });
      setTimeout(() => setFeedbackSuccess(null), 6000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Approval or delivery failed."),
  });

  const dismissDraftMutation = useMutation({
    mutationFn: (id: number) => dismissBroadcastDraft(id),
    onSuccess: () => {
      setFeedbackSuccess("Draft dismissed.");
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["broadcastDrafts"] });
      queryClient.invalidateQueries({ queryKey: ["broadcastPendingCount"] });
      setTimeout(() => setFeedbackSuccess(null), 4000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to dismiss draft."),
  });

  // Preset Mutations
  const updatePresetMutation = useMutation({
    mutationFn: ({ eventType, body }: { eventType: string; body: any }) => updateBroadcastPreset(eventType, body),
    onSuccess: () => {
      setIsEditPresetOpen(false);
      setFeedbackSuccess("Preset template updated successfully!");
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["broadcastPresets"] });
      setTimeout(() => setFeedbackSuccess(null), 4000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to update preset."),
  });

  const resetPresetMutation = useMutation({
    mutationFn: (eventType: string) => resetBroadcastPreset(eventType),
    onSuccess: () => {
      setFeedbackSuccess("Preset template reset to canonical default!");
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["broadcastPresets"] });
      setTimeout(() => setFeedbackSuccess(null), 4000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to reset preset."),
  });

  // Welcome Mutations
  const updateWelcomeMutation = useMutation({
    mutationFn: (body: any) => updateNewUserWelcomeConfig(body),
    onSuccess: () => {
      setFeedbackSuccess("New User Welcome configuration saved successfully!");
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["newUserWelcomeConfig"] });
      setTimeout(() => setFeedbackSuccess(null), 5000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to save welcome configuration."),
  });

  const testWelcomeMutation = useMutation({
    mutationFn: () => sendNewUserWelcomeTest(),
    onSuccess: (res) => {
      if (res.warning) {
        setFeedbackError(`⚠️ Test sent to Telegram: ${res.warning}`);
        setFeedbackSuccess(null);
      } else {
        setFeedbackSuccess(`Test welcome message sent to your Telegram account (ID: ${res.test_sent_to})!`);
        setFeedbackError(null);
        setTimeout(() => setFeedbackSuccess(null), 6000);
      }
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to send test message."),
  });

  const resetWelcomeMutation = useMutation({
    mutationFn: () => resetNewUserWelcomeConfig(),
    onSuccess: () => {
      setFeedbackSuccess("Welcome configuration reset to canonical default!");
      setFeedbackError(null);
      queryClient.invalidateQueries({ queryKey: ["newUserWelcomeConfig"] });
      setTimeout(() => setFeedbackSuccess(null), 5000);
    },
    onError: (err: any) => setFeedbackError(err.message || "Failed to reset welcome configuration."),
  });

  // Open Edit Draft Modal
  const handleOpenEditDraft = (draft: BroadcastDraft) => {
    setEditingDraft(draft);
    setEditDraftText(draft.message_text);
    setEditDraftButtonText(draft.button_text || "");
    setEditDraftButtonUrl(draft.button_url || "");
    setEditDraftImageUrl(draft.image_url || "");
    setEditDraftIsRtl(/[\u0600-\u06FF]/.test(draft.message_text || ""));
    setIsEditDraftOpen(true);
  };

  const handleSaveDraft = () => {
    if (!editingDraft) return;
    updateDraftMutation.mutate({
      id: editingDraft.id,
      body: {
        message_text: editDraftText,
        button_text: editDraftButtonText.trim() || null,
        button_url: editDraftButtonUrl.trim() || null,
        image_url: editDraftImageUrl.trim() || null,
      },
    });
  };

  // Open Edit Preset Modal
  const handleOpenEditPreset = (preset: BroadcastPreset) => {
    setEditingPreset(preset);
    setEditPresetName(preset.name);
    setEditPresetTemplate(preset.template_text);
    setEditPresetButtonTemplate(preset.button_text_template);
    setEditPresetAutoBroadcast(preset.auto_broadcast ?? false);
    setIsEditPresetOpen(true);
  };

  const handleSavePreset = () => {
    if (!editingPreset) return;
    updatePresetMutation.mutate({
      eventType: editingPreset.event_type,
      body: {
        name: editPresetName,
        template_text: editPresetTemplate,
        button_text_template: editPresetButtonTemplate,
        auto_broadcast: editPresetAutoBroadcast,
      },
    });
  };

  const handleTogglePreset = (preset: BroadcastPreset) => {
    updatePresetMutation.mutate({
      eventType: preset.event_type,
      body: { is_enabled: !preset.is_enabled },
    });
  };

  const handleToggleAutoBroadcast = (preset: BroadcastPreset) => {
    if (!preset.auto_broadcast) {
      // Prompt user with confirmation modal when enabling Auto Broadcast
      setPresetToEnableAuto(preset);
      setIsAutoBroadcastConfirmOpen(true);
    } else {
      // Immediately switch back to Manual Approval without prompt
      updatePresetMutation.mutate({
        eventType: preset.event_type,
        body: { auto_broadcast: false },
      });
    }
  };

  const handleConfirmEnableAutoBroadcast = () => {
    if (!presetToEnableAuto) return;
    updatePresetMutation.mutate({
      eventType: presetToEnableAuto.event_type,
      body: { auto_broadcast: true },
    });
    setIsAutoBroadcastConfirmOpen(false);
    setPresetToEnableAuto(null);
  };

  const getEventBadge = (eventType: string) => {
    switch (eventType) {
      case "NEW_PRODUCT":
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-semibold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
            <Sparkles className="w-3.5 h-3.5 text-emerald-400" />
            New Product Arrival
          </span>
        );
      case "PRICE_DROP":
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/30">
            <Tag className="w-3.5 h-3.5 text-amber-400" />
            Price Drop Alert
          </span>
        );
      case "BACK_IN_STOCK":
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-semibold bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
            <Zap className="w-3.5 h-3.5 text-cyan-400" />
            Back In Stock
          </span>
        );
      case "PROMOTION":
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-semibold bg-purple-500/15 text-purple-300 border border-purple-500/30">
            <ShoppingBag className="w-3.5 h-3.5 text-purple-400" />
            Promotion Announcement
          </span>
        );
      default:
        return (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-semibold bg-slate-800 text-slate-300 border border-slate-700">
            {eventType}
          </span>
        );
    }
  };

  return (
    <div className="space-y-6 max-w-7xl mx-auto pb-12">
      {/* Top Banner & Title */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-slate-800/80 pb-5">
        <div>
          <h1 className="text-xl font-bold text-white tracking-tight flex items-center gap-2.5">
            <div className="p-2 rounded-xl bg-indigo-600/20 border border-indigo-500/30 text-indigo-400">
              <Radio className="w-5 h-5" />
            </div>
            Customer Broadcast Center
          </h1>
          <p className="text-xs text-slate-400 mt-1">
            Automated product-triggered announcements, approval queue, preset templates, and mass DM delivery.
          </p>
        </div>

        {/* Audience Pill */}
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2.5 px-3.5 py-2 rounded-xl bg-slate-900/80 border border-slate-800 text-xs">
            <Users className="w-4 h-4 text-indigo-400" />
            <span className="text-slate-400">Audience:</span>
            <span className="font-mono font-bold text-white">
              {isStatsLoading ? "..." : (stats?.total_registered_users ?? 0).toLocaleString()}
            </span>
            <span className="text-slate-500">active customers</span>
          </div>
        </div>
      </div>

      {/* Global Feedback Messages */}
      {feedbackSuccess && (
        <div className="p-3.5 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs flex items-center gap-3 shadow-lg shadow-emerald-950/20">
          <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-400" />
          <span className="font-medium flex-1">{feedbackSuccess}</span>
          <button onClick={() => setFeedbackSuccess(null)} className="text-emerald-400 hover:text-emerald-200">
            ×
          </button>
        </div>
      )}
      {feedbackError && (
        <div className="p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center gap-3 shadow-lg shadow-rose-950/20">
          <XCircle className="w-4 h-4 shrink-0 text-rose-400" />
          <span className="font-medium flex-1">{feedbackError}</span>
          <button onClick={() => setFeedbackError(null)} className="text-rose-400 hover:text-rose-200">
            ×
          </button>
        </div>
      )}

      {/* Navigation Tabs */}
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-800/80 pb-3">
        <button
          onClick={() => setActiveTab("queue")}
          className={`flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-semibold transition-all ${
            activeTab === "queue"
              ? "bg-indigo-600 text-white shadow-md shadow-indigo-950/50"
              : "text-slate-400 hover:text-slate-200 hover:bg-slate-900/60"
          }`}
        >
          <Clock className="w-4 h-4" />
          <span>Pending Approvals</span>
          {pendingCount > 0 && (
            <span className="px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-amber-400 text-slate-950 ml-1 shadow-sm">
              {pendingCount}
            </span>
          )}
        </button>

        <button
          onClick={() => setActiveTab("manual")}
          className={`flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-semibold transition-all ${
            activeTab === "manual"
              ? "bg-indigo-600 text-white shadow-md shadow-indigo-950/50"
              : "text-slate-400 hover:text-slate-200 hover:bg-slate-900/60"
          }`}
        >
          <Edit3 className="w-4 h-4" />
          <span>Manual Composer</span>
        </button>

        <button
          onClick={() => setActiveTab("presets")}
          className={`flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-semibold transition-all ${
            activeTab === "presets"
              ? "bg-indigo-600 text-white shadow-md shadow-indigo-950/50"
              : "text-slate-400 hover:text-slate-200 hover:bg-slate-900/60"
          }`}
        >
          <Sliders className="w-4 h-4" />
          <span>Preset Templates</span>
        </button>

        <button
          onClick={() => setActiveTab("history")}
          className={`flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-semibold transition-all ${
            activeTab === "history"
              ? "bg-indigo-600 text-white shadow-md shadow-indigo-950/50"
              : "text-slate-400 hover:text-slate-200 hover:bg-slate-900/60"
          }`}
        >
          <Layers className="w-4 h-4" />
          <span>Delivery History</span>
        </button>

        <button
          onClick={() => setActiveTab("welcome")}
          className={`flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-semibold transition-all ${
            activeTab === "welcome"
              ? "bg-indigo-600 text-white shadow-md shadow-indigo-950/50"
              : "text-slate-400 hover:text-slate-200 hover:bg-slate-900/60"
          }`}
        >
          <Sparkles className="w-4 h-4" />
          <span>New User Welcome</span>
          {welcomeConfig?.is_enabled ? (
            <span className="w-2 h-2 rounded-full bg-emerald-400 inline-block ml-1 animate-pulse" />
          ) : (
            <span className="px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-slate-800 text-slate-400 ml-1">
              OFF
            </span>
          )}
        </button>
      </div>

      {/* ==================================================================== */}
      {/* TAB 1: PENDING APPROVALS QUEUE */}
      {/* ==================================================================== */}
      {activeTab === "queue" && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-white">Pending Approval Queue</h2>
              <p className="text-xs text-slate-400">
                Broadcasts automatically generated from product events. Review, test, or edit before releasing to customers.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  queryClient.invalidateQueries({ queryKey: ["broadcastDrafts"] });
                  queryClient.invalidateQueries({ queryKey: ["broadcastPendingCount"] });
                }}
                className="gap-1.5 text-xs"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                Refresh Queue
              </Button>
              {pendingDrafts.length > 0 && (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => refreshAllDraftsMutation.mutate()}
                  disabled={refreshAllDraftsMutation.isPending}
                  className="gap-1.5 text-xs text-cyan-400 hover:text-cyan-300"
                >
                  <RefreshCw className={`w-3.5 h-3.5 ${refreshAllDraftsMutation.isPending ? "animate-spin" : ""}`} />
                  Sync All with Live Catalog
                </Button>
              )}
            </div>
          </div>

          {isDraftsLoading ? (
            <div className="space-y-3">
              {[1, 2].map((i) => (
                <div key={i} className="h-40 rounded-2xl bg-slate-900/50 border border-slate-800 animate-pulse" />
              ))}
            </div>
          ) : pendingDrafts.length === 0 ? (
            <Card className="bg-slate-900/40 border-slate-800/80 p-12 text-center">
              <div className="w-12 h-12 rounded-2xl bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 flex items-center justify-center mx-auto mb-3">
                <CheckCircle2 className="w-6 h-6" />
              </div>
              <h3 className="text-sm font-semibold text-white">Approval Queue is Clear</h3>
              <p className="text-xs text-slate-400 max-w-md mx-auto mt-1">
                No broadcasts waiting for review. When major product actions occur (new products added, price drops, or restocks), automated drafts will appear here.
              </p>
              <Button
                variant="secondary"
                size="sm"
                className="mt-4 gap-2"
                onClick={() => setActiveTab("manual")}
              >
                <Edit3 className="w-3.5 h-3.5" />
                Compose Manual Broadcast
              </Button>
            </Card>
          ) : (
            <div className="grid grid-cols-1 gap-4">
              {pendingDrafts.map((draft) => {
                const parity = draft.live_parity;
                const isParityWarning = parity && !parity.matches_live;

                return (
                  <Card
                    key={draft.id}
                    className="bg-slate-900/70 border-slate-800/80 hover:border-slate-700/80 transition-all overflow-hidden"
                  >
                    <div className="p-5 flex flex-col lg:flex-row gap-6">
                      {/* Left: Metadata & Telegram Message Preview */}
                      <div className="flex-1 space-y-3 min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          {getEventBadge(draft.event_type)}

                          {draft.product_name && (
                            <span className="text-xs font-semibold text-white px-2 py-0.5 rounded bg-slate-800/80 border border-slate-700">
                              {draft.product_name}
                            </span>
                          )}

                          {parity?.matches_live && (
                            <span className="text-[11px] font-medium text-emerald-400 flex items-center gap-1 bg-emerald-500/10 px-2 py-0.5 rounded border border-emerald-500/20">
                              <Check className="w-3 h-3" /> Live Store Parity OK
                            </span>
                          )}

                          {isParityWarning && (
                            <span className="text-[11px] font-medium text-amber-400 flex items-center gap-1 bg-amber-500/10 px-2 py-0.5 rounded border border-amber-500/20">
                              <AlertTriangle className="w-3 h-3" /> Product modified since draft created
                            </span>
                          )}

                          {parity && parity.live_stock !== undefined && (
                            <span
                              className={`text-[11px] font-medium flex items-center gap-1 px-2 py-0.5 rounded border ${
                                parity.live_stock > 0
                                  ? "text-cyan-400 bg-cyan-500/10 border-cyan-500/20"
                                  : "text-rose-400 bg-rose-500/10 border-rose-500/20"
                              }`}
                            >
                              <Package className="w-3 h-3" />
                              {parity.live_stock > 0 ? `${parity.live_stock} in stock` : "Out of stock"}
                            </span>
                          )}

                          <span className="text-[11px] text-slate-500 ml-auto">
                            Created {formatDate(draft.created_at)}
                          </span>
                        </div>

                        {/* Telegram Rendered Preview Box */}
                        <div className="p-4 rounded-xl bg-slate-950/90 border border-slate-800 text-xs text-slate-200 leading-relaxed max-h-56 overflow-y-auto font-sans shadow-inner">
                          {draft.image_url && (
                            <div className="mb-2 p-2 rounded-lg bg-slate-900/80 border border-slate-800/80 flex items-center justify-between gap-2">
                              <div className="flex items-center gap-2 overflow-hidden text-[11px] text-indigo-400 font-mono">
                                <ImageIcon className="w-3.5 h-3.5 shrink-0 text-indigo-400" />
                                <span className="truncate" title={draft.image_url}>
                                  Attached image: {draft.image_url}
                                </span>
                              </div>
                              <a
                                href={draft.image_url}
                                target="_blank"
                                rel="noreferrer"
                                className="text-[10px] text-slate-400 hover:text-indigo-300 underline shrink-0"
                              >
                                View File
                              </a>
                            </div>
                          )}
                          <div
                            dangerouslySetInnerHTML={{
                              __html: renderTelegramPreview(draft.message_text),
                            }}
                            className="whitespace-pre-wrap"
                          />

                          {draft.button_text && (
                            <div className="mt-3 pt-3 border-t border-slate-800/80 flex items-center gap-2">
                              <div className="px-3 py-1.5 rounded-lg bg-indigo-600/30 border border-indigo-500/50 text-indigo-200 font-medium text-xs flex items-center gap-1.5 shadow-sm">
                                <ExternalLink className="w-3 h-3" />
                                <span>{draft.button_text}</span>
                              </div>
                              <span className="text-[10px] text-slate-500 truncate max-w-xs font-mono">
                                {draft.button_url}
                              </span>
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Right: Actions Column */}
                      <div className="lg:w-64 shrink-0 flex flex-col justify-between border-t lg:border-t-0 lg:border-l border-slate-800/80 pt-4 lg:pt-0 lg:pl-5 gap-3">
                        <div className="space-y-2">
                          <span className="text-[10px] uppercase tracking-wider font-bold text-slate-400 block mb-1">
                            Review Actions
                          </span>

                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => previewDraftMutation.mutate(draft.id)}
                            disabled={previewDraftMutation.isPending}
                            className="w-full justify-start gap-2 text-xs"
                          >
                            <Eye className="w-3.5 h-3.5 text-indigo-400" />
                            Send Test Preview to Bot
                          </Button>

                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => handleOpenEditDraft(draft)}
                            className="w-full justify-start gap-2 text-xs"
                          >
                            <Edit3 className="w-3.5 h-3.5 text-amber-400" />
                            Edit Copy & Buttons
                          </Button>

                          {draft.product_id && (
                            <Button
                              size="sm"
                              variant="secondary"
                              onClick={() => refreshDraftMutation.mutate(draft.id)}
                              disabled={refreshDraftMutation.isPending && (refreshDraftMutation.variables as any) === draft.id}
                              className="w-full justify-start gap-2 text-xs"
                            >
                              <RefreshCw
                                className={`w-3.5 h-3.5 text-cyan-400 ${
                                  refreshDraftMutation.isPending && (refreshDraftMutation.variables as any) === draft.id
                                    ? "animate-spin"
                                    : ""
                                }`}
                              />
                              {refreshDraftMutation.isPending && (refreshDraftMutation.variables as any) === draft.id
                                ? "Syncing Live Catalog..."
                                : "Sync Live Catalog Data"}
                            </Button>
                          )}
                        </div>

                        <div className="pt-2 border-t border-slate-800/60 flex items-center gap-2">
                          <Button
                            size="sm"
                            onClick={() => {
                              setDraftToApprove(draft);
                              setIsApproveConfirmOpen(true);
                            }}
                            className="flex-1 gap-1.5 bg-emerald-600 hover:bg-emerald-500 text-white font-semibold text-xs shadow-md shadow-emerald-950/40"
                          >
                            <Send className="w-3.5 h-3.5" />
                            Approve & Send
                          </Button>

                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => dismissDraftMutation.mutate(draft.id)}
                            disabled={dismissDraftMutation.isPending}
                            title="Dismiss Draft"
                            className="text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 px-2.5"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </Button>
                        </div>
                      </div>
                    </div>
                  </Card>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* ==================================================================== */}
      {/* TAB 2: PRESET TEMPLATES */}
      {/* ==================================================================== */}
      {activeTab === "presets" && (
        <div className="space-y-4">
          <div>
            <h2 className="text-sm font-semibold text-white">Broadcast Preset Templates</h2>
            <p className="text-xs text-slate-400">
              Customize the auto-generated templates used when product actions occur. Placeholders are dynamically populated at draft time.
            </p>
          </div>

          {isPresetsLoading ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {[1, 2, 3, 4].map((i) => (
                <div key={i} className="h-48 rounded-2xl bg-slate-900/50 border border-slate-800 animate-pulse" />
              ))}
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {presets?.map((preset) => (
                <Card key={preset.id} className="bg-slate-900/60 border-slate-800/80 flex flex-col justify-between">
                  <CardHeader className="pb-3 border-b border-slate-800/60">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <div className="flex items-center gap-2">
                          {getEventBadge(preset.event_type)}
                          <CardTitle className="text-sm text-white">{preset.name}</CardTitle>
                        </div>
                        <CardDescription className="text-[11px] mt-1">
                          Auto-triggered on: <code className="text-indigo-300 font-mono">{preset.event_type}</code>
                        </CardDescription>
                      </div>

                      {/* Separate Controls: Trigger Status & Delivery Mode */}
                      <div className="flex flex-col sm:flex-row items-end sm:items-center gap-2">
                        {/* Control 1: Trigger Status (is_enabled) */}
                        <div className="flex items-center gap-1.5 bg-slate-950/80 px-2 py-1 rounded-lg border border-slate-800/80">
                          <span className="text-[10px] uppercase font-bold text-slate-400">Trigger</span>
                          <button
                            type="button"
                            onClick={() => handleTogglePreset(preset)}
                            className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase transition-all flex items-center gap-1 ${
                              preset.is_enabled
                                ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 hover:bg-emerald-500/30"
                                : "bg-slate-800 text-slate-400 border border-slate-700 hover:bg-slate-700"
                            }`}
                          >
                            <span className={`w-1.5 h-1.5 rounded-full ${preset.is_enabled ? "bg-emerald-400 animate-pulse" : "bg-slate-500"}`} />
                            {preset.is_enabled ? "Enabled" : "Disabled"}
                          </button>
                        </div>

                        {/* Control 2: Delivery Mode (auto_broadcast) */}
                        <div className="flex items-center gap-1.5 bg-slate-950/80 px-2 py-1 rounded-lg border border-slate-800/80">
                          <span className="text-[10px] uppercase font-bold text-slate-400">Delivery</span>
                          <button
                            type="button"
                            onClick={() => handleToggleAutoBroadcast(preset)}
                            title={preset.auto_broadcast ? "Auto Broadcast enabled (sends immediately)" : "Manual Approval mode (creates pending draft)"}
                            className={`px-2 py-0.5 rounded text-[10px] font-bold uppercase transition-all flex items-center gap-1 ${
                              preset.auto_broadcast
                                ? "bg-rose-500/20 text-rose-300 border border-rose-500/40 hover:bg-rose-500/30"
                                : "bg-indigo-500/20 text-indigo-300 border border-indigo-500/40 hover:bg-indigo-500/30"
                            }`}
                          >
                            {preset.auto_broadcast ? (
                              <>
                                <Zap className="w-3 h-3 text-rose-400 animate-pulse" />
                                Auto Broadcast
                              </>
                            ) : (
                              <>
                                <Clock className="w-3 h-3 text-indigo-400" />
                                Manual Approval
                              </>
                            )}
                          </button>
                        </div>
                      </div>
                    </div>
                  </CardHeader>

                  <CardContent className="p-4 flex-1 flex flex-col justify-between gap-3">
                    <div className="p-3 rounded-lg bg-slate-950/80 border border-slate-800 font-mono text-[11px] text-slate-300 max-h-40 overflow-y-auto whitespace-pre-wrap">
                      {preset.template_text}
                    </div>

                    <div className="flex items-center justify-between text-xs pt-2 border-t border-slate-800/60">
                      <div className="text-slate-400 text-[11px]">
                        Button: <span className="font-medium text-white">{preset.button_text_template}</span>
                      </div>

                      <div className="flex items-center gap-2">
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => resetPresetMutation.mutate(preset.event_type)}
                          disabled={resetPresetMutation.isPending}
                          className="text-[11px] px-2.5 py-1 h-7 text-slate-400 hover:text-slate-200"
                        >
                          Reset Default
                        </Button>
                        <Button
                          size="sm"
                          onClick={() => handleOpenEditPreset(preset)}
                          className="text-[11px] px-3 py-1 h-7 gap-1 bg-indigo-600 hover:bg-indigo-500 text-white font-semibold"
                        >
                          <Edit3 className="w-3 h-3" />
                          Edit Template
                        </Button>
                      </div>
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </div>
      )}

      {/* ==================================================================== */}
      {/* TAB 3: MANUAL COMPOSER (ORIGINAL PRESERVED) */}
      {/* ==================================================================== */}
      {activeTab === "manual" && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Editor Form */}
          <div className="lg:col-span-7 space-y-6">
            <Card className="bg-slate-900/60 border-slate-800/80 shadow-xl">
              <CardHeader className="pb-4 border-b border-slate-800/80">
                <CardTitle className="text-base text-white flex items-center gap-2">
                  <Edit3 className="w-4 h-4 text-indigo-400" />
                  Compose Broadcast Announcement
                </CardTitle>
                <CardDescription>
                  Supports Telegram-formatted HTML (&lt;b&gt;, &lt;i&gt;, &lt;s&gt;, &lt;tg-spoiler&gt;, &lt;code&gt;).
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-5 pt-4">
                {/* HTML Formatting Toolbar */}
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <label className="text-xs font-semibold text-slate-300 block">
                      Announcement Message <span className="text-rose-400">*</span>
                    </label>
                    <button
                      type="button"
                      onClick={() => setIsRtl(!isRtl)}
                      title={isRtl ? "Switch to Left-to-Right (English)" : "Switch to Right-to-Left (العربية)"}
                      className={clsx(
                        "px-2.5 py-1 rounded-lg text-xs font-medium transition-all flex items-center gap-1.5 border cursor-pointer",
                        isRtl
                          ? "bg-indigo-600/30 border-indigo-500/60 text-indigo-300 shadow-sm shadow-indigo-500/10"
                          : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                      )}
                    >
                      <ArrowRightLeft className="w-3.5 h-3.5" />
                      <span>{isRtl ? "RTL (عربي ⬅)" : "LTR (EN ➡)"}</span>
                    </button>
                  </div>
                  <div className="flex flex-wrap items-center gap-1 p-1.5 rounded-lg bg-slate-950 border border-slate-800">
                    <button
                      type="button"
                      onClick={() => applyFormatting("b", "manual", "bold text")}
                      title="Bold (<b>)"
                      className="p-1.5 rounded hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                    >
                      <Bold className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => applyFormatting("i", "manual", "italic text")}
                      title="Italic (<i>)"
                      className="p-1.5 rounded hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                    >
                      <Italic className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => applyFormatting("u", "manual", "underlined text")}
                      title="Underline (<u>)"
                      className="p-1.5 rounded hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                    >
                      <Underline className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => applyFormatting("s", "manual", "strikethrough text")}
                      title="Strikethrough (<s>)"
                      className="p-1.5 rounded hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                    >
                      <Strikethrough className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => applyFormatting("tg-spoiler", "manual", "spoiler text")}
                      title="Spoiler (<tg-spoiler>)"
                      className="p-1.5 rounded hover:bg-slate-800 text-amber-400 hover:text-amber-300 transition-colors"
                    >
                      <EyeOff className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => applyFormatting("code", "manual", "inline code")}
                      title="Inline Code (<code>)"
                      className="p-1.5 rounded hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                    >
                      <Code className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => applyFormatting("blockquote", "manual", "quote text")}
                      title="Quote (<blockquote>)"
                      className="p-1.5 rounded hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                    >
                      <Quote className="w-3.5 h-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => applyFormatting("a", "manual")}
                      title="Insert Link (<a>)"
                      className="p-1.5 rounded hover:bg-slate-800 text-indigo-400 hover:text-indigo-300 transition-colors"
                    >
                      <Link2 className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <textarea
                    ref={textareaRef}
                    value={messageText}
                    dir={isRtl ? "rtl" : "ltr"}
                    onChange={(e) => {
                      const val = e.target.value;
                      setMessageText(val);
                      if (!isRtl && /[\u0600-\u06FF]/.test(val)) {
                        setIsRtl(true);
                      }
                      autoGrowTextarea(e.target);
                    }}
                    placeholder={isRtl ? "اكتب نص الإعلان هنا..." : "Enter broadcast message here..."}
                    rows={9}
                    className={clsx(
                      "w-full px-3.5 py-3 rounded-xl bg-slate-950 border border-slate-800 text-slate-200 placeholder-slate-500 text-sm leading-relaxed focus:outline-none focus:border-indigo-500/80 transition-all resize-y min-h-[220px]",
                      isRtl ? "text-right font-sans" : "text-left font-mono"
                    )}
                  />
                  <div className="flex justify-between text-[11px] text-slate-500">
                    <span>Use tags for Telegram formatting</span>
                    <span>{messageText.length} / 4000</span>
                  </div>
                </div>

                {/* Media Attachment Selection */}
                <div className="space-y-2 pt-2 border-t border-slate-800/80">
                  <ImageUploadInput
                    label="Photo Attachment (Optional)"
                    placeholder="https://example.com/banner.jpg"
                    value={imageUrl}
                    onChange={(url) => {
                      setImageUrl(url);
                      setImagePreviewUrl(url);
                      if (url) {
                        setImageMode("url");
                      } else {
                        setImageMode("none");
                        setSelectedFile(null);
                      }
                    }}
                    helperText="Upload an image file directly or enter a public image URL. Supported formats: PNG, JPEG, WebP, GIF, SVG."
                    disabled={hasVideo}
                  />
                </div>

                {/* Video Attachment (MP4) */}
                <div className="space-y-2 pt-2 border-t border-slate-800/80">
                  <div className="flex items-center justify-between">
                    <label className="text-xs font-semibold text-slate-300 flex items-center gap-1.5">
                      <VideoIcon className="w-3.5 h-3.5 text-indigo-400" />
                      Video Attachment (Optional)
                    </label>
                    {hasVideo && (
                      <button
                        type="button"
                        onClick={clearVideo}
                        className="text-[11px] text-rose-400 hover:text-rose-300 flex items-center gap-1"
                      >
                        <Trash2 className="w-3 h-3" />
                        Remove video
                      </button>
                    )}
                  </div>
                  <div className="flex flex-col sm:flex-row gap-2">
                    <input
                      ref={videoInputRef}
                      type="file"
                      accept="video/mp4,.mp4"
                      disabled={Boolean(imageUrl.trim()) || Boolean(videoUrl.trim())}
                      onChange={(e) => handleVideoFileSelected(e.target.files?.[0] ?? null)}
                      className="text-xs text-slate-300 file:mr-3 file:px-3 file:py-2 file:rounded-lg file:border-0 file:bg-indigo-600/20 file:text-indigo-300 disabled:opacity-50"
                    />
                    <input
                      type="url"
                      value={videoUrl}
                      disabled={Boolean(imageUrl.trim()) || Boolean(videoFile)}
                      onChange={(e) => {
                        setVideoError(null);
                        setVideoUrl(e.target.value);
                      }}
                      placeholder="https://example.com/video.mp4"
                      className="flex-1 px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-slate-200 placeholder-slate-500 text-xs focus:outline-none focus:border-indigo-500/80 disabled:opacity-50"
                    />
                  </div>
                  {videoError && <p className="text-[11px] text-rose-400">{videoError}</p>}
                  <p className="text-[11px] text-slate-500">
                    MP4 only, up to 50 MB (URLs: public https link, up to 20 MB). A broadcast carries a photo or a video,
                    not both. With a video the message is limited to 1024 characters. If Telegram rejects the video, the
                    broadcast is aborted before any customer is messaged.
                  </p>
                </div>

                {/* Inline Action Button with Bot Selector */}
                <BroadcastButtonSelector
                  buttonText={buttonText}
                  buttonUrl={buttonUrl}
                  onButtonChange={(t, u) => {
                    setButtonText(t);
                    setButtonUrl(u);
                  }}
                  label="Inline Action Button (Optional)"
                />

                {/* Actions */}
                <div className="flex items-center justify-between pt-4 border-t border-slate-800/80">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      if (!messageText.trim()) {
                        setFeedbackError("Please enter a message before sending a preview.");
                        return;
                      }
                      previewMutation.mutate(createFormData());
                    }}
                    disabled={previewMutation.isPending}
                    className="gap-2 text-xs"
                  >
                    <Eye className="w-3.5 h-3.5 text-indigo-400" />
                    Send Test Preview to Bot
                  </Button>

                  <Button
                    size="sm"
                    onClick={() => {
                      if (!messageText.trim()) {
                        setFeedbackError("Please enter a message to broadcast.");
                        return;
                      }
                      setIsConfirmOpen(true);
                    }}
                    disabled={broadcastMutation.isPending}
                    className="gap-2 bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-xs shadow-md shadow-indigo-950/50"
                  >
                    <Send className="w-3.5 h-3.5" />
                    Broadcast to All Customers
                  </Button>
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Phone Preview Mockup */}
          <div className="lg:col-span-5">
            <Card className="bg-slate-900/60 border-slate-800/80 sticky top-6">
              <CardHeader className="pb-3 border-b border-slate-800/80">
                <CardTitle className="text-sm text-white flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-indigo-400" />
                  Live Telegram Preview
                </CardTitle>
                <CardDescription>Visual mockup of customer mobile appearance.</CardDescription>
              </CardHeader>
              <CardContent className="p-4 flex justify-center">
                <div className="w-full max-w-[320px] rounded-3xl bg-[#0f141c] border-2 border-slate-800 p-3 shadow-2xl">
                  {/* Message Bubble */}
                  <div className="rounded-2xl bg-[#1e293b] p-3 text-xs text-slate-100 shadow-md">
                    {hasVideo && (
                      <div className="w-full rounded-xl overflow-hidden mb-2 bg-slate-900 flex items-center justify-center">
                        {videoObjectUrl ? (
                          <video src={videoObjectUrl} controls muted playsInline className="w-full max-h-48 object-cover" />
                        ) : (
                          <div className="h-24 flex items-center gap-2 text-slate-400 text-[11px]">
                            <VideoIcon className="w-4 h-4" />
                            <span className="truncate max-w-[220px]">{videoUrl}</span>
                          </div>
                        )}
                      </div>
                    )}
                    {!hasVideo && (imagePreviewUrl || (imageMode === "url" && imageUrl)) && (
                      <div className="w-full h-36 rounded-xl overflow-hidden mb-2 bg-slate-900 flex items-center justify-center">
                        <img
                          src={normalizeUploadUrl(imagePreviewUrl || imageUrl)}
                          alt="Broadcast Attachment"
                          className="w-full h-full object-cover"
                          onError={(e) => {
                            (e.target as HTMLElement).style.display = "none";
                          }}
                        />
                      </div>
                    )}
                    <div
                      dir={isRtl ? "rtl" : "ltr"}
                      dangerouslySetInnerHTML={{
                        __html: renderTelegramPreview(messageText) || "<span class='text-slate-500 italic'>Message text will appear here...</span>",
                      }}
                      className={clsx("whitespace-pre-wrap leading-relaxed text-[12px]", isRtl ? "text-right font-sans" : "text-left font-mono")}
                    />
                    <div className="text-[10px] text-slate-400 text-right mt-1.5 font-mono">
                      12:00 PM
                    </div>
                  </div>

                  {buttonText && (
                    <div className="mt-2 text-center py-2 px-3 rounded-xl bg-indigo-600/30 border border-indigo-500/40 text-indigo-200 text-xs font-semibold flex items-center justify-center gap-1.5">
                      <ExternalLink className="w-3 h-3" />
                      <span>{buttonText}</span>
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>
          </div>
        </div>
      )}

      {/* ==================================================================== */}
      {/* TAB 4: DELIVERY HISTORY */}
      {/* ==================================================================== */}
      {activeTab === "history" && (
        <Card className="bg-slate-900/60 border-slate-800/80">
          <CardHeader className="pb-4 border-b border-slate-800/80">
            <CardTitle className="text-base text-white">Broadcast Delivery History</CardTitle>
            <CardDescription>Record of previous mass announcements delivered to customer accounts.</CardDescription>
          </CardHeader>
          <CardContent className="p-0 overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-300">
              <thead className="bg-slate-950/80 border-b border-slate-800/80 text-slate-400 uppercase font-semibold">
                <tr>
                  <th className="py-3 px-4">Date</th>
                  <th className="py-3 px-4">Media</th>
                  <th className="py-3 px-4">Targeted</th>
                  <th className="py-3 px-4">Delivered</th>
                  <th className="py-3 px-4">Failed / Blocked</th>
                  <th className="py-3 px-4">Message Preview</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {isStatsLoading ? (
                  <tr>
                    <td colSpan={6} className="py-8 text-center text-slate-500">
                      Loading broadcast history...
                    </td>
                  </tr>
                ) : stats?.recent_broadcasts?.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-8 text-center text-slate-500">
                      No broadcast history recorded yet.
                    </td>
                  </tr>
                ) : (
                  stats?.recent_broadcasts?.map((b) => (
                    <tr key={b.id} className="hover:bg-slate-850/40 transition-colors">
                      <td className="py-3 px-4 text-slate-400">{formatDate(b.created_at)}</td>
                      <td className="py-3 px-4">
                        {b.has_video ? (
                          <Badge variant="info" className="gap-1">
                            <VideoIcon className="w-3 h-3" />
                            Video
                          </Badge>
                        ) : b.has_image ? (
                          <Badge variant="info" className="gap-1">
                            <ImageIcon className="w-3 h-3" />
                            Photo
                          </Badge>
                        ) : (
                          <Badge variant="neutral">Text</Badge>
                        )}
                      </td>
                      <td className="py-3 px-4 font-mono font-medium text-white">{b.total}</td>
                      <td className="py-3 px-4 font-mono text-emerald-400 font-semibold">{b.sent}</td>
                      <td className="py-3 px-4 font-mono text-rose-400">{b.failed}</td>
                      <td className="py-3 px-4 text-slate-400 max-w-xs truncate">
                        {b.message_preview || "—"}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}

      {/* ==================================================================== */}
      {/* TAB 5: NEW USER WELCOME / ONBOARDING */}
      {/* ==================================================================== */}
      {activeTab === "welcome" && (
        <div className="space-y-6">
          {/* Header Card with Status Toggle */}
          <Card className="bg-slate-900/60 border-slate-800/80">
            <CardContent className="p-5">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="space-y-1">
                  <div className="flex items-center gap-2.5">
                    <h2 className="text-base font-bold text-white flex items-center gap-2">
                      👋 New User Welcome
                    </h2>
                    <span
                      className={`px-2.5 py-0.5 rounded-lg text-[11px] font-bold uppercase tracking-wider flex items-center gap-1.5 ${
                        welcomeEnabled
                          ? "bg-emerald-500/15 text-emerald-300 border border-emerald-500/30"
                          : "bg-slate-800 text-slate-400 border border-slate-700"
                      }`}
                    >
                      <span
                        className={`w-2 h-2 rounded-full ${
                          welcomeEnabled ? "bg-emerald-400 animate-pulse" : "bg-slate-500"
                        }`}
                      />
                      {welcomeEnabled ? "ENABLED" : "DISABLED"}
                    </span>
                    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-lg text-[11px] font-medium bg-indigo-500/10 text-indigo-300 border border-indigo-500/20">
                      <Check className="w-3 h-3 text-indigo-400" />
                      Sent once per customer
                    </span>
                  </div>
                  <p className="text-xs text-slate-400 max-w-2xl">
                    Automatically send this welcome message to customers the first time they start the bot (/start).
                    Turning OFF and ON again will not resend the message to users who already received it.
                  </p>
                </div>

                {/* Status Toggle Switch */}
                <div className="flex items-center gap-3 shrink-0">
                  <span className="text-xs font-semibold text-slate-300">
                    Status:
                  </span>
                  <button
                    type="button"
                    onClick={() => setWelcomeEnabled(!welcomeEnabled)}
                    className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none ${
                      welcomeEnabled ? "bg-emerald-500" : "bg-slate-700"
                    }`}
                    title={welcomeEnabled ? "Click to Disable" : "Click to Enable"}
                  >
                    <span
                      className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-lg ring-0 transition duration-200 ease-in-out ${
                        welcomeEnabled ? "translate-x-5" : "translate-x-0"
                      }`}
                    />
                  </button>
                </div>
              </div>
            </CardContent>
          </Card>

          {/* Two-Column Layout: Editor on Left, Live Mockup on Right */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            {/* Editor Column */}
            <div className="lg:col-span-7 space-y-6">
              <Card className="bg-slate-900/60 border-slate-800/80">
                <CardHeader className="pb-3 border-b border-slate-800/80 flex flex-row items-center justify-between">
                  <div>
                    <CardTitle className="text-sm text-white">Content Editor</CardTitle>
                    <CardDescription>
                      Customize the welcome message, image attachment, and action buttons.
                    </CardDescription>
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      if (confirm("Reset welcome message and image to the canonical default?")) {
                        resetWelcomeMutation.mutate();
                      }
                    }}
                    disabled={resetWelcomeMutation.isPending}
                    className="gap-1.5 text-xs text-slate-400 hover:text-slate-200"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    Reset to Default
                  </Button>
                </CardHeader>
                <CardContent className="p-5 space-y-5">
                  {/* Media Upload / URL */}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <label className="text-xs font-semibold text-slate-300">
                        Image / Media (Optional)
                      </label>
                      {welcomeImageUrl && (
                        <button
                          type="button"
                          onClick={() => setWelcomeImageUrl("")}
                          className="text-[11px] text-rose-400 hover:text-rose-300 flex items-center gap-1"
                        >
                          <Trash2 className="w-3 h-3" />
                          Remove Image
                        </button>
                      )}
                    </div>
                    <ImageUploadInput
                      label=""
                      placeholder="https://example.com/welcome-image.jpg or /uploads/..."
                      value={welcomeImageUrl}
                      onChange={setWelcomeImageUrl}
                      helperText="Upload a welcome banner, tutorial infographic, or promotional image."
                    />
                      {/* Message Caption Editor */}
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <label className="text-xs font-semibold text-slate-300">
                        Message Text / Caption (HTML Formatted)
                      </label>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => setWelcomeIsRtl(!welcomeIsRtl)}
                          title={welcomeIsRtl ? "Switch to Left-to-Right (English)" : "Switch to Right-to-Left (العربية)"}
                          className={clsx(
                            "px-2 py-0.5 rounded text-[11px] font-medium transition-all flex items-center gap-1 border cursor-pointer",
                            welcomeIsRtl
                              ? "bg-indigo-600/30 border-indigo-500/60 text-indigo-300 shadow-sm"
                              : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                          )}
                        >
                          <ArrowRightLeft className="w-3 h-3" />
                          <span>{welcomeIsRtl ? "RTL (عربي)" : "LTR (EN)"}</span>
                        </button>
                        <span className="text-[10px] text-slate-400 font-mono">
                          {welcomeMessage.length} characters
                        </span>
                      </div>
                    </div>

                    {/* Formatting Toolbar */}
                    <div className="flex flex-wrap items-center gap-1 p-1 rounded-xl bg-slate-950 border border-slate-800">
                      <button
                        type="button"
                        onClick={() => applyFormatting("b", "welcome", "bold text")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                        title="Bold"
                      >
                        <Bold className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => applyFormatting("i", "welcome", "italic text")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                        title="Italic"
                      >
                        <Italic className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => applyFormatting("u", "welcome", "underlined text")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                        title="Underline"
                      >
                        <Underline className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => applyFormatting("s", "welcome", "strikethrough text")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                        title="Strikethrough"
                      >
                        <Strikethrough className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => applyFormatting("code", "welcome", "inline code")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                        title="Inline Code"
                      >
                        <Code className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => applyFormatting("pre", "welcome", "preformatted block")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                        title="Code Block"
                      >
                        <FileCode className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => applyFormatting("blockquote", "welcome", "quote text")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-300 hover:text-white transition-colors"
                        title="Blockquote"
                      >
                        <Quote className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => applyFormatting("tg-spoiler", "welcome", "hidden spoiler")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-amber-400 hover:text-amber-300 transition-colors"
                        title="Telegram Spoiler"
                      >
                        <EyeOff className="w-3.5 h-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => applyFormatting("a", "welcome", "link text")}
                        className="p-1.5 rounded-lg hover:bg-slate-800 text-indigo-400 hover:text-indigo-300 transition-colors"
                        title="Hyperlink"
                      >
                        <Link2 className="w-3.5 h-3.5" />
                      </button>
                    </div>

                    <textarea
                      ref={welcomeTextareaRef}
                      value={welcomeMessage}
                      dir={welcomeIsRtl ? "rtl" : "ltr"}
                      onChange={(e) => {
                        const val = e.target.value;
                        setWelcomeMessage(val);
                        if (!welcomeIsRtl && /[\u0600-\u06FF]/.test(val)) {
                          setWelcomeIsRtl(true);
                        }
                        autoGrowTextarea(e.target);
                      }}
                      placeholder="Enter the welcome message text or HTML..."
                      rows={9}
                      className={clsx(
                        "w-full px-3.5 py-3 rounded-xl bg-slate-950 border border-slate-800 text-slate-200 text-sm leading-relaxed focus:outline-none focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500 transition-all resize-y min-h-[200px]",
                        welcomeIsRtl ? "text-right font-sans" : "text-left font-mono"
                      )}
                    />
                  </div>

                  {/* Optional Action Button with Bot Selector */}
                  <BroadcastButtonSelector
                    buttonText={welcomeButtonText}
                    buttonUrl={welcomeButtonUrl}
                    onButtonChange={(t, u) => {
                      setWelcomeButtonText(t);
                      setWelcomeButtonUrl(u);
                    }}
                    label="Action Button (Optional)"
                  />
                  </div>

                  {/* Action Buttons Footer */}
                  <div className="flex flex-wrap items-center justify-between gap-3 pt-4 border-t border-slate-800/80">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => testWelcomeMutation.mutate()}
                      disabled={testWelcomeMutation.isPending}
                      className="gap-2 text-xs border-indigo-500/30 hover:bg-indigo-600/10 text-indigo-300"
                    >
                      <Send className="w-3.5 h-3.5 text-indigo-400" />
                      {testWelcomeMutation.isPending ? "Sending Test..." : "Send Test"}
                    </Button>

                    <Button
                      size="sm"
                      onClick={() => {
                        if (!welcomeMessage.trim()) {
                          setFeedbackError("Welcome message cannot be empty.");
                          return;
                        }
                        updateWelcomeMutation.mutate({
                          is_enabled: welcomeEnabled,
                          message_text: welcomeMessage.trim(),
                          image_url: welcomeImageUrl.trim() || null,
                          clear_image: !welcomeImageUrl.trim(),
                          button_text: welcomeButtonText.trim() || null,
                          button_url: welcomeButtonUrl.trim() || null,
                          clear_button: !welcomeButtonText.trim() && !welcomeButtonUrl.trim(),
                        });
                      }}
                      disabled={updateWelcomeMutation.isPending}
                      className="gap-2 bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-xs shadow-md shadow-indigo-950/50"
                    >
                      <Check className="w-3.5 h-3.5" />
                      {updateWelcomeMutation.isPending ? "Saving..." : "Save Changes"}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            </div>

            {/* Live Telegram Preview Mockup */}
            <div className="lg:col-span-5">
              <Card className="bg-slate-900/60 border-slate-800/80 sticky top-6">
                <CardHeader className="pb-3 border-b border-slate-800/80">
                  <div className="flex items-center justify-between">
                    <CardTitle className="text-sm text-white flex items-center gap-2">
                      <Eye className="w-4 h-4 text-indigo-400" />
                      Live Telegram Preview
                    </CardTitle>
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">
                      Customer View
                    </span>
                  </div>
                  <CardDescription>
                    Renders formatted caption, media, and button without raw HTML tags.
                  </CardDescription>
                </CardHeader>
                <CardContent className="p-4 flex justify-center">
                  <div className="w-full max-w-[340px] rounded-3xl bg-[#0f141c] border-2 border-slate-800 p-3 shadow-2xl space-y-3">
                    {/* Telegram Chat Bubble */}
                    <div className="rounded-2xl bg-[#1e293b] p-3 text-xs text-slate-100 shadow-md">
                      {/* Telegram Header */}
                      <div className="flex items-center gap-2 pb-2 mb-2 border-b border-slate-700/50">
                        <div className="w-6 h-6 rounded-full bg-indigo-600 flex items-center justify-center text-white text-[10px] font-bold">
                          SZ
                        </div>
                        <div className="text-[11px] font-bold text-white flex items-center gap-1.5">
                          SubZone Store Bot
                          <span className="text-[9px] px-1 py-0.2 rounded bg-indigo-500/20 text-indigo-300">
                            bot
                          </span>
                        </div>
                      </div>

                      {/* Image Attachment */}
                      {welcomeImageUrl && (
                        <div className="w-full max-h-56 rounded-xl overflow-hidden mb-2.5 bg-slate-900 flex items-center justify-center">
                          <img
                            src={normalizeUploadUrl(welcomeImageUrl)}
                            alt="Welcome Infographic"
                            className="w-full h-full object-cover"
                            onError={(e) => {
                              (e.target as HTMLElement).style.display = "none";
                            }}
                          />
                        </div>
                      )}

                      {/* Message Content */}
                      <div
                        dir={welcomeIsRtl ? "rtl" : "ltr"}
                        dangerouslySetInnerHTML={{
                          __html:
                            renderTelegramPreview(welcomeMessage) ||
                            "<span class='text-slate-500 italic'>Message text will appear here...</span>",
                        }}
                        className={clsx("whitespace-pre-wrap leading-relaxed text-[12px]", welcomeIsRtl ? "text-right font-sans" : "text-left font-mono")}
                      />

                      <div className="text-[10px] text-slate-400 text-right mt-1.5 font-mono">
                        Just now
                      </div>
                    </div>

                    {/* Inline Button Preview */}
                    {welcomeButtonText && (
                      <div className="text-center py-2 px-3 rounded-xl bg-indigo-600/30 border border-indigo-500/40 text-indigo-200 text-xs font-semibold flex items-center justify-center gap-1.5">
                        <ExternalLink className="w-3 h-3" />
                        <span>{welcomeButtonText}</span>
                      </div>
                    )}

                    <div className="p-2.5 rounded-xl bg-slate-900/80 border border-slate-800 text-[11px] text-slate-400 text-center">
                      💡 Followed immediately by the normal Store menu on /start
                    </div>
                  </div>
                </CardContent>
              </Card>
            </div>
          </div>
        </div>
      )}

      {/* ==================================================================== */}
      {/* DIALOG: EDIT DRAFT MODAL */}
      {/* ==================================================================== */}
      <Dialog
        isOpen={isEditDraftOpen}
        onClose={() => setIsEditDraftOpen(false)}
        title={`Edit Draft Announcement (#${editingDraft?.id ?? ""})`}
      >
        <div className="space-y-4">
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-xs font-semibold text-slate-300">Message Content</label>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setEditDraftIsRtl(!editDraftIsRtl)}
                  title={editDraftIsRtl ? "Switch to Left-to-Right" : "Switch to Right-to-Left (العربية)"}
                  className={clsx(
                    "px-2 py-0.5 rounded text-[11px] font-medium transition-all flex items-center gap-1 border cursor-pointer",
                    editDraftIsRtl
                      ? "bg-indigo-600/30 border-indigo-500/60 text-indigo-300 shadow-sm"
                      : "bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200"
                  )}
                >
                  <ArrowRightLeft className="w-3 h-3" />
                  <span>{editDraftIsRtl ? "RTL (عربي)" : "LTR (EN)"}</span>
                </button>
                <span className="text-[10px] text-slate-400 font-mono">{editDraftText.length} chars</span>
              </div>
            </div>

            {/* Toolbar */}
            <div className="flex flex-wrap items-center gap-1 p-1 rounded-lg bg-slate-950 border border-slate-800">
              <button
                type="button"
                onClick={() => applyFormatting("b", "editDraft", "bold text")}
                className="p-1 rounded hover:bg-slate-800 text-slate-300"
                title="Bold"
              >
                <Bold className="w-3 h-3" />
              </button>
              <button
                type="button"
                onClick={() => applyFormatting("i", "editDraft", "italic text")}
                className="p-1 rounded hover:bg-slate-800 text-slate-300"
                title="Italic"
              >
                <Italic className="w-3 h-3" />
              </button>
              <button
                type="button"
                onClick={() => applyFormatting("s", "editDraft", "strikethrough text")}
                className="p-1 rounded hover:bg-slate-800 text-slate-300"
                title="Strikethrough"
              >
                <Strikethrough className="w-3 h-3" />
              </button>
              <button
                type="button"
                onClick={() => applyFormatting("code", "editDraft", "code")}
                className="p-1 rounded hover:bg-slate-800 text-slate-300"
                title="Code"
              >
                <Code className="w-3 h-3" />
              </button>
              <button
                type="button"
                onClick={() => applyFormatting("tg-spoiler", "editDraft", "spoiler")}
                className="p-1 rounded hover:bg-slate-800 text-amber-400"
                title="Spoiler"
              >
                <EyeOff className="w-3 h-3" />
              </button>
            </div>

            <textarea
              ref={editDraftTextareaRef}
              value={editDraftText}
              dir={editDraftIsRtl ? "rtl" : "ltr"}
              onChange={(e) => {
                const val = e.target.value;
                setEditDraftText(val);
                if (!editDraftIsRtl && /[\u0600-\u06FF]/.test(val)) {
                  setEditDraftIsRtl(true);
                }
                autoGrowTextarea(e.target);
              }}
              rows={8}
              className={clsx(
                "w-full px-3 py-2.5 rounded-xl bg-slate-950 border border-slate-800 text-slate-200 text-sm leading-relaxed focus:outline-none focus:border-indigo-500 min-h-[180px] resize-y",
                editDraftIsRtl ? "text-right font-sans" : "text-left font-mono"
              )}
            />
          </div>

          {/* Action Button with Bot Selector */}
          <BroadcastButtonSelector
            buttonText={editDraftButtonText}
            buttonUrl={editDraftButtonUrl}
            onButtonChange={(t, u) => {
              setEditDraftButtonText(t);
              setEditDraftButtonUrl(u);
            }}
            label="Inline Action Button (Optional)"
          />

          <ImageUploadInput
            label="Draft Image Attachment (Optional)"
            placeholder="https://example.com/broadcast.jpg"
            value={editDraftImageUrl}
            onChange={setEditDraftImageUrl}
            helperText="Upload an image file directly or paste an external image URL."
          />

          <div className="flex justify-end gap-2 pt-3 border-t border-slate-800">
            <Button variant="secondary" size="sm" onClick={() => setIsEditDraftOpen(false)}>
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={handleSaveDraft}
              disabled={updateDraftMutation.isPending}
              className="bg-indigo-600 hover:bg-indigo-500 text-white font-semibold"
            >
              Save Draft Changes
            </Button>
          </div>
        </div>
      </Dialog>

      {/* ==================================================================== */}
      {/* DIALOG: EDIT PRESET MODAL */}
      {/* ==================================================================== */}
      <Dialog
        isOpen={isEditPresetOpen}
        onClose={() => setIsEditPresetOpen(false)}
        title={`Edit Preset Template: ${editingPreset?.name ?? ""}`}
      >
        <div className="space-y-4">
          <div>
            <label className="text-xs font-semibold text-slate-300 block mb-1">Preset Name</label>
            <input
              type="text"
              value={editPresetName}
              onChange={(e) => setEditPresetName(e.target.value)}
              className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-slate-200 text-xs focus:outline-none focus:border-indigo-500"
            />
          </div>

          {/* Placeholders chips */}
          <div>
            <label className="text-xs font-semibold text-slate-300 block mb-1.5">
              Insert Variable Placeholders (Click to insert)
            </label>
            <div className="flex flex-wrap gap-1.5">
              {[
                "product_name",
                "current_price",
                "old_price",
                "discount_percent",
                "category_name",
                "currency",
                "delivery_type",
                "available_stock",
                "available_quantity",
                "deep_link",
                "store_link",
              ].map((chip) => (
                <button
                  key={chip}
                  type="button"
                  onClick={() => insertVariableChip(chip)}
                  className="px-2 py-0.5 rounded-md bg-indigo-600/15 border border-indigo-500/30 text-indigo-300 hover:bg-indigo-600/30 text-[11px] font-mono transition-all"
                >
                  +{chip}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="text-xs font-semibold text-slate-300 block mb-1">Template Text (Telegram HTML)</label>
            <textarea
              value={editPresetTemplate}
              onChange={(e) => setEditPresetTemplate(e.target.value)}
              rows={8}
              className="w-full px-3.5 py-3 rounded-xl bg-slate-950 border border-slate-800 text-slate-200 text-sm leading-relaxed font-sans focus:outline-none focus:border-indigo-500 min-h-[180px] resize-y"
            />
          </div>

          <div>
            <label className="text-xs font-semibold text-slate-300 block mb-1">Default Button Template</label>
            <input
              type="text"
              value={editPresetButtonTemplate}
              onChange={(e) => setEditPresetButtonTemplate(e.target.value)}
              className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-slate-200 text-xs focus:outline-none focus:border-indigo-500"
            />
          </div>

          {/* Delivery Mode Setting */}
          <div className="p-3 rounded-xl bg-slate-950 border border-slate-800 space-y-2">
            <div className="flex items-center justify-between">
              <div>
                <span className="text-xs font-semibold text-white block">Delivery Mode</span>
                <span className="text-[11px] text-slate-400 block">
                  Choose whether this trigger sends immediately or creates a draft for review
                </span>
              </div>
              <button
                type="button"
                onClick={() => setEditPresetAutoBroadcast(!editPresetAutoBroadcast)}
                className={`px-3 py-1 rounded-lg text-xs font-bold transition-all flex items-center gap-1.5 ${
                  editPresetAutoBroadcast
                    ? "bg-rose-500/20 text-rose-300 border border-rose-500/40"
                    : "bg-indigo-500/20 text-indigo-300 border border-indigo-500/40"
                }`}
              >
                {editPresetAutoBroadcast ? (
                  <>
                    <Zap className="w-3.5 h-3.5 text-rose-400" />
                    Auto Broadcast
                  </>
                ) : (
                  <>
                    <Clock className="w-3.5 h-3.5 text-indigo-400" />
                    Manual Approval
                  </>
                )}
              </button>
            </div>
            {editPresetAutoBroadcast && (
              <p className="text-[11px] text-amber-300 bg-amber-500/10 p-2 rounded-lg border border-amber-500/20">
                ⚠️ Warning: Broadcasts will be sent directly to all customers without review.
              </p>
            )}
          </div>

          <div className="flex justify-end gap-2 pt-3 border-t border-slate-800">
            <Button variant="secondary" size="sm" onClick={() => setIsEditPresetOpen(false)}>
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={handleSavePreset}
              disabled={updatePresetMutation.isPending}
              className="bg-indigo-600 hover:bg-indigo-500 text-white font-semibold"
            >
              Save Preset
            </Button>
          </div>
        </div>
      </Dialog>

      {/* ==================================================================== */}
      {/* DIALOG: APPROVE & BROADCAST CONFIRMATION */}
      {/* ==================================================================== */}
      <Dialog
        isOpen={isApproveConfirmOpen}
        onClose={() => {
          setIsApproveConfirmOpen(false);
          setDraftToApprove(null);
        }}
        title="Confirm Broadcast Delivery"
      >
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-emerald-500/10 border border-emerald-500/20 text-emerald-300 text-xs flex items-start gap-2.5">
            <CheckCircle2 className="w-5 h-5 shrink-0 text-emerald-400" />
            <div>
              <span className="font-semibold block mb-0.5">Approval Confirmation</span>
              You are approving this draft for delivery to all{" "}
              <b>{stats?.total_registered_users ?? "registered"}</b> bot customers. Delivery is automatically paced at ~25 msgs/sec.
            </div>
          </div>

          {draftToApprove && (
            <div className="p-3 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-300 max-h-40 overflow-y-auto whitespace-pre-wrap font-sans">
              <div
                dangerouslySetInnerHTML={{
                  __html: renderTelegramPreview(draftToApprove.message_text),
                }}
              />
            </div>
          )}

          <div className="flex justify-end gap-3 pt-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setIsApproveConfirmOpen(false);
                setDraftToApprove(null);
              }}
              disabled={approveDraftMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={() => {
                if (draftToApprove) {
                  approveDraftMutation.mutate(draftToApprove.id);
                }
              }}
              disabled={approveDraftMutation.isPending}
              className="gap-2 bg-emerald-600 hover:bg-emerald-500 text-white shadow-md shadow-emerald-950/50"
            >
              <Send className="w-4 h-4" />
              {approveDraftMutation.isPending ? "Broadcasting..." : "Yes, Approve & Broadcast"}
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Manual Broadcast Confirmation Modal */}
      <Dialog
        isOpen={isConfirmOpen}
        onClose={() => setIsConfirmOpen(false)}
        title="Confirm Customer Broadcast"
      >
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs flex items-start gap-2.5">
            <AlertTriangle className="w-5 h-5 shrink-0 text-amber-400" />
            <div>
              <span className="font-semibold block mb-0.5">High-Impact Action</span>
              This announcement will be dispatched immediately to all <b>{stats?.total_registered_users ?? "registered"}</b> bot customers.
            </div>
          </div>

          <div className="p-3 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-300 max-h-36 overflow-y-auto whitespace-pre-wrap">
            {messageText}
          </div>

          <div className="flex justify-end gap-3 pt-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => setIsConfirmOpen(false)}
              disabled={broadcastMutation.isPending}
            >
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={() => broadcastMutation.mutate(createFormData())}
              disabled={broadcastMutation.isPending}
              className="gap-2 bg-rose-600 hover:bg-rose-500 text-white shadow-md shadow-rose-950/50"
            >
              <Send className="w-4 h-4" />
              {broadcastMutation.isPending ? "Broadcasting..." : "Yes, Send Broadcast"}
            </Button>
          </div>
        </div>
      </Dialog>

      {/* Auto Broadcast Confirmation Modal */}
      <Dialog
        isOpen={isAutoBroadcastConfirmOpen}
        onClose={() => {
          setIsAutoBroadcastConfirmOpen(false);
          setPresetToEnableAuto(null);
        }}
        title="Confirm Auto Broadcast Delivery Mode"
      >
        <div className="space-y-4">
          <div className="p-3.5 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs flex items-start gap-2.5">
            <AlertTriangle className="w-5 h-5 shrink-0 text-amber-400 mt-0.5" />
            <div>
              <span className="font-semibold block mb-0.5">Warning: Automated Live Dispatches</span>
              Switching <b>{presetToEnableAuto?.name}</b> to <b>Auto Broadcast</b> means future product events will immediately dispatch broadcast messages to all <b>{stats?.total_registered_users ?? "registered"}</b> bot customers, without requiring manual approval.
            </div>
          </div>

          <p className="text-xs text-slate-400 leading-relaxed">
            Ensure your preset template and button text are tested and production-ready before enabling automated broadcasting.
          </p>

          <div className="flex justify-end gap-3 pt-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setIsAutoBroadcastConfirmOpen(false);
                setPresetToEnableAuto(null);
              }}
            >
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={handleConfirmEnableAutoBroadcast}
              disabled={updatePresetMutation.isPending}
              className="gap-2 bg-rose-600 hover:bg-rose-500 text-white shadow-md shadow-rose-950/50"
            >
              <Zap className="w-4 h-4" />
              {updatePresetMutation.isPending ? "Updating..." : "Yes, Enable Auto Broadcast"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
