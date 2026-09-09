"use client";

import React, { useState, useRef } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { getBroadcastStats, previewBroadcast, sendBroadcast } from "@/lib/api/broadcast";
import { BroadcastStatsResponse } from "@/types/models";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/Skeleton";
import { formatDate } from "@/lib/utils";
import {
  Radio,
  Send,
  Image as ImageIcon,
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
} from "lucide-react";

/** Safely renders Telegram-supported HTML tags inside the mockup preview */
function renderTelegramPreview(text: string): string {
  if (!text) return "";
  // 1. Escape HTML special characters to prevent injection
  let escaped = text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");

  // 2. Safely restore allowed Telegram HTML tags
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

export default function BroadcastPage() {
  const queryClient = useQueryClient();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  // Form State
  const [messageText, setMessageText] = useState("");

  // Apply formatting tags to selected text in textarea
  const applyFormatting = (tag: string, placeholder = "text") => {
    const textarea = textareaRef.current;
    if (!textarea) return;

    const start = textarea.selectionStart;
    const end = textarea.selectionEnd;
    const rawSelected = messageText.substring(start, end);

    // Keep leading/trailing whitespace outside the HTML tag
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
      if (url === null) return; // User cancelled prompt
      const cleanUrl = url.trim() || "https://";
      openTag = `<a href="${cleanUrl}">`;
      closeTag = `</a>`;
      content = selectedText || "link text";
    }

    const replacement = `${leadingWhitespace}${openTag}${content}${closeTag}${trailingWhitespace}`;
    const newText = messageText.substring(0, start) + replacement + messageText.substring(end);
    setMessageText(newText);

    setTimeout(() => {
      textarea.focus();
      const contentStart = start + leadingWhitespace.length + openTag.length;
      if (selectedText) {
        // Keep formatted text selected
        textarea.setSelectionRange(contentStart, contentStart + content.length);
      } else {
        // Select placeholder text so user can immediately type their replacement
        textarea.setSelectionRange(contentStart, contentStart + content.length);
      }
    }, 0);
  };

  // Keyboard shortcuts (Ctrl+B, Ctrl+I, Ctrl+U, Ctrl+K)
  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.ctrlKey || e.metaKey) {
      if (e.key === "b" || e.key === "B") {
        e.preventDefault();
        applyFormatting("b", "bold text");
      } else if (e.key === "i" || e.key === "I") {
        e.preventDefault();
        applyFormatting("i", "italic text");
      } else if (e.key === "u" || e.key === "U") {
        e.preventDefault();
        applyFormatting("u", "underlined text");
      } else if (e.key === "k" || e.key === "K") {
        e.preventDefault();
        applyFormatting("a", "link text");
      }
    }
  };
  const [imageMode, setImageMode] = useState<"file" | "url">("file");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [imagePreviewUrl, setImagePreviewUrl] = useState<string | null>(null);
  const [imageUrl, setImageUrl] = useState("");
  const [buttonText, setButtonText] = useState("");
  const [buttonUrl, setButtonUrl] = useState("");

  // UI / Dialog State
  const [isConfirmOpen, setIsConfirmOpen] = useState(false);
  const [feedbackSuccess, setFeedbackSuccess] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);

  // Query stats & history
  const { data: stats, isLoading: isStatsLoading, refetch: refetchStats } =
    useQuery<BroadcastStatsResponse>({
      queryKey: ["broadcastStats"],
      queryFn: getBroadcastStats,
    });

  // Handle file select
  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files[0]) {
      const file = e.target.files[0];
      setSelectedFile(file);
      const preview = URL.createObjectURL(file);
      setImagePreviewUrl(preview);
    }
  };

  const handleClearFile = () => {
    setSelectedFile(null);
    if (imagePreviewUrl) {
      URL.revokeObjectURL(imagePreviewUrl);
      setImagePreviewUrl(null);
    }
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  };

  // Build FormData helper
  const createFormData = (): FormData => {
    const fd = new FormData();
    fd.append("message", messageText.trim());

    if (imageMode === "file" && selectedFile) {
      fd.append("image", selectedFile);
    } else if (imageMode === "url" && imageUrl.trim()) {
      fd.append("image_url", imageUrl.trim());
    }

    if (buttonText.trim()) {
      fd.append("button_text", buttonText.trim());
    }
    if (buttonUrl.trim()) {
      fd.append("button_url", buttonUrl.trim());
    }

    return fd;
  };

  // Preview Mutation
  const previewMutation = useMutation({
    mutationFn: (fd: FormData) => previewBroadcast(fd),
    onSuccess: (res) => {
      setFeedbackSuccess(
        `Preview sent successfully to your Telegram account (ID: ${res.preview_sent_to})!`
      );
      setFeedbackError(null);
      setTimeout(() => setFeedbackSuccess(null), 6000);
    },
    onError: (err: any) => {
      setFeedbackError(err.message || "Failed to send test preview.");
    },
  });

  // Send Broadcast Mutation
  const broadcastMutation = useMutation({
    mutationFn: (fd: FormData) => sendBroadcast(fd),
    onSuccess: (res) => {
      setIsConfirmOpen(false);
      setFeedbackSuccess(
        `Broadcast completed! Delivered to ${res.sent} users (${res.failed} failed/blocked).`
      );
      setFeedbackError(null);
      setMessageText("");
      handleClearFile();
      setImageUrl("");
      setButtonText("");
      setButtonUrl("");
      queryClient.invalidateQueries({ queryKey: ["broadcastStats"] });
    },
    onError: (err: any) => {
      setFeedbackError(err.message || "Broadcast delivery failed.");
    },
  });

  const handleSendPreview = () => {
    setFeedbackError(null);
    if (!messageText.trim()) {
      setFeedbackError("Please enter a message before sending a preview.");
      return;
    }
    previewMutation.mutate(createFormData());
  };

  const handleOpenConfirm = () => {
    setFeedbackError(null);
    if (!messageText.trim()) {
      setFeedbackError("Please enter a message to broadcast.");
      return;
    }
    setIsConfirmOpen(true);
  };

  const handleExecuteBroadcast = () => {
    broadcastMutation.mutate(createFormData());
  };

  const activeImagePreview =
    imageMode === "file" ? imagePreviewUrl : imageUrl.trim() ? imageUrl.trim() : null;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white flex items-center gap-2">
            <Radio className="w-6 h-6 text-indigo-400" />
            Broadcast Messages
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Dispatch announcements, promotional campaigns, and image banners to all registered bot customers.
          </p>
        </div>

        {stats && (
          <div className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-indigo-500/10 border border-indigo-500/20 text-xs font-semibold text-indigo-300">
            <Users className="w-4 h-4 text-indigo-400" />
            <span>Audience: {stats.total_registered_users} registered customers</span>
          </div>
        )}
      </div>

      {/* Notifications */}
      {feedbackSuccess && (
        <Alert variant="success" className="animate-in fade-in duration-200">
          <CheckCircle2 className="w-4 h-4" />
          {feedbackSuccess}
        </Alert>
      )}
      {feedbackError && (
        <Alert variant="error" className="animate-in fade-in duration-200">
          <XCircle className="w-4 h-4" />
          {feedbackError}
        </Alert>
      )}

      {/* Main Grid: Composer & Live Preview */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Composer Form (7 cols) */}
        <div className="lg:col-span-7 space-y-6">
          <Card className="bg-slate-900/60 border-slate-800/80">
            <CardHeader className="pb-4 border-b border-slate-800/80">
              <CardTitle className="text-base text-white flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-indigo-400" />
                Compose Announcement
              </CardTitle>
              <CardDescription>
                Write your message and optionally attach an image or action button.
              </CardDescription>
            </CardHeader>

            <CardContent className="p-5 space-y-5">
              {/* Message text with formatting toolbar */}
              <div>
                <div className="flex items-center justify-between mb-1.5">
                  <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
                    Message Content (HTML Supported) *
                  </label>
                  <span className="text-[11px] text-slate-500">{messageText.length} / 4000</span>
                </div>

                {/* Ready Font Formatting Toolbar */}
                <div className="flex flex-wrap items-center gap-1 px-2.5 py-1.5 bg-slate-900 border border-slate-800 rounded-t-xl border-b-slate-800/80">
                  <span className="text-[10px] font-semibold text-slate-500 uppercase tracking-wider mr-1 select-none">
                    Format:
                  </span>

                  <button
                    type="button"
                    title="Bold (<b>...</b>) [Ctrl+B]"
                    onClick={() => applyFormatting("b", "bold text")}
                    className="px-2 py-1 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 active:bg-slate-700 transition-colors flex items-center gap-1 text-xs font-medium border border-transparent hover:border-slate-700/60"
                  >
                    <Bold className="w-3.5 h-3.5 text-indigo-400" />
                    <span>Bold</span>
                  </button>

                  <button
                    type="button"
                    title="Italic (<i>...</i>) [Ctrl+I]"
                    onClick={() => applyFormatting("i", "italic text")}
                    className="px-2 py-1 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 active:bg-slate-700 transition-colors flex items-center gap-1 text-xs font-medium border border-transparent hover:border-slate-700/60"
                  >
                    <Italic className="w-3.5 h-3.5 text-indigo-400" />
                    <span className="italic">Italic</span>
                  </button>

                  <button
                    type="button"
                    title="Underline (<u>...</u>) [Ctrl+U]"
                    onClick={() => applyFormatting("u", "underlined text")}
                    className="px-2 py-1 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 active:bg-slate-700 transition-colors flex items-center gap-1 text-xs font-medium border border-transparent hover:border-slate-700/60"
                  >
                    <Underline className="w-3.5 h-3.5 text-indigo-400" />
                    <span className="underline">Underline</span>
                  </button>

                  <button
                    type="button"
                    title="Strikethrough (<s>...</s>)"
                    onClick={() => applyFormatting("s", "strikethrough text")}
                    className="px-2 py-1 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 active:bg-slate-700 transition-colors flex items-center gap-1 text-xs font-medium border border-transparent hover:border-slate-700/60"
                  >
                    <Strikethrough className="w-3.5 h-3.5 text-indigo-400" />
                    <span className="line-through">Strike</span>
                  </button>

                  <div className="h-4 w-px bg-slate-800 mx-0.5" />

                  <button
                    type="button"
                    title="Telegram Spoiler (<tg-spoiler>...</tg-spoiler>)"
                    onClick={() => applyFormatting("tg-spoiler", "hidden spoiler")}
                    className="px-2 py-1 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 active:bg-slate-700 transition-colors flex items-center gap-1 text-xs font-medium border border-transparent hover:border-slate-700/60"
                  >
                    <EyeOff className="w-3.5 h-3.5 text-amber-400" />
                    <span>Spoiler</span>
                  </button>

                  <button
                    type="button"
                    title="Inline Code (<code>...</code>)"
                    onClick={() => applyFormatting("code", "code snippet")}
                    className="px-2 py-1 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 active:bg-slate-700 transition-colors flex items-center gap-1 text-xs font-medium border border-transparent hover:border-slate-700/60"
                  >
                    <Code className="w-3.5 h-3.5 text-emerald-400" />
                    <span className="font-mono">Code</span>
                  </button>

                  <button
                    type="button"
                    title="Code Block (<pre>...</pre>)"
                    onClick={() => applyFormatting("pre", "code block")}
                    className="px-2 py-1 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 active:bg-slate-700 transition-colors flex items-center gap-1 text-xs font-medium border border-transparent hover:border-slate-700/60"
                  >
                    <FileCode className="w-3.5 h-3.5 text-emerald-400" />
                    <span className="font-mono">Pre</span>
                  </button>

                  <button
                    type="button"
                    title="Blockquote (<blockquote>...</blockquote>)"
                    onClick={() => applyFormatting("blockquote", "quoted announcement")}
                    className="px-2 py-1 rounded-lg text-slate-300 hover:text-white hover:bg-slate-800 active:bg-slate-700 transition-colors flex items-center gap-1 text-xs font-medium border border-transparent hover:border-slate-700/60"
                  >
                    <Quote className="w-3.5 h-3.5 text-purple-400" />
                    <span>Quote</span>
                  </button>

                  <div className="h-4 w-px bg-slate-800 mx-0.5" />

                  <button
                    type="button"
                    title="Insert Link (<a href='...'>...</a>) [Ctrl+K]"
                    onClick={() => applyFormatting("a", "link text")}
                    className="px-2.5 py-1 rounded-lg text-indigo-400 hover:text-indigo-300 hover:bg-indigo-950/60 active:bg-indigo-900/60 transition-colors flex items-center gap-1 text-xs font-semibold border border-indigo-500/30"
                  >
                    <Link2 className="w-3.5 h-3.5" />
                    <span>Link</span>
                  </button>

                  <span className="text-[10px] text-slate-500 ml-auto hidden xl:inline">
                    Select text & click format
                  </span>
                </div>

                <textarea
                  ref={textareaRef}
                  rows={6}
                  value={messageText}
                  onChange={(e) => setMessageText(e.target.value)}
                  onKeyDown={handleKeyDown}
                  placeholder="Enter your broadcast announcement here...&#10;&#10;Tip: Select any text and click Bold, Italic, Spoiler, etc. from the toolbar above, or use Ctrl+B / Ctrl+I / Ctrl+U!"
                  className="w-full px-3.5 py-3 bg-slate-950 border border-slate-800 rounded-b-xl border-t-0 text-sm text-white placeholder-slate-600 focus:outline-none focus:border-indigo-500 font-sans leading-relaxed"
                />
              </div>

              {/* Image Attachment Section */}
              <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800/80 space-y-3">
                <div className="flex items-center justify-between">
                  <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center gap-1.5">
                    <ImageIcon className="w-4 h-4 text-indigo-400" />
                    Attach Image (Optional)
                  </label>

                  {/* Mode switcher */}
                  <div className="flex rounded-lg bg-slate-900 border border-slate-800 p-0.5 text-xs">
                    <button
                      type="button"
                      onClick={() => setImageMode("file")}
                      className={`px-2.5 py-1 rounded-md transition-all ${
                        imageMode === "file"
                          ? "bg-indigo-600 text-white font-medium shadow"
                          : "text-slate-400 hover:text-white"
                      }`}
                    >
                      File Upload
                    </button>
                    <button
                      type="button"
                      onClick={() => setImageMode("url")}
                      className={`px-2.5 py-1 rounded-md transition-all ${
                        imageMode === "url"
                          ? "bg-indigo-600 text-white font-medium shadow"
                          : "text-slate-400 hover:text-white"
                      }`}
                    >
                      Image URL
                    </button>
                  </div>
                </div>

                {imageMode === "file" ? (
                  <div>
                    {selectedFile ? (
                      <div className="flex items-center justify-between p-3 rounded-lg bg-slate-900 border border-indigo-500/30">
                        <div className="flex items-center gap-3 truncate">
                          <div className="w-10 h-10 rounded-md bg-slate-950 border border-slate-800 overflow-hidden shrink-0">
                            {imagePreviewUrl && (
                              <img
                                src={imagePreviewUrl}
                                alt="Thumbnail"
                                className="w-full h-full object-cover"
                              />
                            )}
                          </div>
                          <div className="truncate">
                            <span className="text-xs font-medium text-white block truncate">
                              {selectedFile.name}
                            </span>
                            <span className="text-[10px] text-slate-400">
                              {(selectedFile.size / 1024).toFixed(1)} KB
                            </span>
                          </div>
                        </div>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={handleClearFile}
                          className="text-rose-400 hover:text-rose-300 hover:bg-rose-500/10 p-1.5 h-auto"
                        >
                          <Trash2 className="w-4 h-4" />
                        </Button>
                      </div>
                    ) : (
                      <label className="border-2 border-dashed border-slate-800 hover:border-indigo-500/50 rounded-xl p-5 flex flex-col items-center justify-center cursor-pointer transition-colors bg-slate-900/40">
                        <Upload className="w-6 h-6 text-slate-500 mb-1.5" />
                        <span className="text-xs font-medium text-slate-300">
                          Click to upload an image banner
                        </span>
                        <span className="text-[10px] text-slate-500 mt-0.5">
                          PNG, JPG, or WEBP (Max 10MB)
                        </span>
                        <input
                          ref={fileInputRef}
                          type="file"
                          accept="image/*"
                          onChange={handleFileChange}
                          className="hidden"
                        />
                      </label>
                    )}
                  </div>
                ) : (
                  <div>
                    <input
                      type="url"
                      value={imageUrl}
                      onChange={(e) => setImageUrl(e.target.value)}
                      placeholder="https://example.com/images/promo_banner.png"
                      className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-lg text-xs text-white placeholder-slate-600 focus:outline-none focus:border-indigo-500"
                    />
                    <span className="text-[10px] text-slate-500 mt-1 block">
                      Direct HTTPS URL to a publicly accessible image file.
                    </span>
                  </div>
                )}
              </div>

              {/* Action Button Section */}
              <div className="p-4 rounded-xl bg-slate-950/60 border border-slate-800/80 space-y-3">
                <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center gap-1.5">
                  <LinkIcon className="w-4 h-4 text-indigo-400" />
                  Inline Button (Optional)
                </label>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <input
                      type="text"
                      value={buttonText}
                      onChange={(e) => setButtonText(e.target.value)}
                      placeholder="Button Label (e.g. 🛍️ Open Store)"
                      className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-lg text-xs text-white placeholder-slate-600 focus:outline-none focus:border-indigo-500"
                    />
                  </div>
                  <div>
                    <input
                      type="url"
                      value={buttonUrl}
                      onChange={(e) => setButtonUrl(e.target.value)}
                      placeholder="Button Link (e.g. https://t.me/...)"
                      className="w-full px-3 py-2 bg-slate-900 border border-slate-800 rounded-lg text-xs text-white placeholder-slate-600 focus:outline-none focus:border-indigo-500"
                    />
                  </div>
                </div>
              </div>

              {/* Action Buttons */}
              <div className="flex flex-col sm:flex-row items-center justify-between gap-3 pt-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={handleSendPreview}
                  disabled={previewMutation.isPending || broadcastMutation.isPending}
                  className="gap-2 w-full sm:w-auto"
                >
                  <Eye className="w-4 h-4" />
                  {previewMutation.isPending ? "Sending Preview..." : "Send Test to My Telegram"}
                </Button>

                <Button
                  type="button"
                  size="sm"
                  onClick={handleOpenConfirm}
                  disabled={previewMutation.isPending || broadcastMutation.isPending}
                  className="gap-2 bg-indigo-600 hover:bg-indigo-500 text-white w-full sm:w-auto"
                >
                  <Send className="w-4 h-4" />
                  Broadcast to All Customers
                </Button>
              </div>
            </CardContent>
          </Card>
        </div>

        {/* Live Preview Box (5 cols) */}
        <div className="lg:col-span-5 space-y-4">
          <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider flex items-center gap-2">
            <Eye className="w-4 h-4 text-indigo-400" />
            Live Telegram Mockup Preview
          </div>

          <div className="p-4 rounded-2xl bg-[#0f172a]/90 border border-slate-800 shadow-2xl space-y-3">
            {/* Telegram Message Bubble */}
            <div className="rounded-2xl bg-[#1e293b] border border-slate-700/60 overflow-hidden shadow-lg">
              {activeImagePreview ? (
                <div className="w-full max-h-56 bg-slate-950 overflow-hidden flex items-center justify-center border-b border-slate-800">
                  <img
                    src={activeImagePreview}
                    alt="Preview"
                    className="w-full max-h-56 object-cover"
                    onError={(e) => {
                      (e.target as HTMLElement).style.display = "none";
                    }}
                  />
                </div>
              ) : null}

              <div className="p-3.5 space-y-2">
                <div className="text-xs text-slate-200 whitespace-pre-wrap font-sans leading-relaxed break-words">
                  {messageText.trim() ? (
                    <div
                      dangerouslySetInnerHTML={{
                        __html: renderTelegramPreview(messageText),
                      }}
                    />
                  ) : (
                    <span className="text-slate-500 italic">
                      Type your message on the left to see the live Telegram customer preview here...
                    </span>
                  )}
                </div>

                <div className="text-right">
                  <span className="text-[10px] text-slate-400">12:00 PM ✓✓</span>
                </div>
              </div>

              {buttonText.trim() && (
                <div className="p-2 border-t border-slate-700/60 bg-slate-900/60">
                  <div className="py-1.5 px-3 rounded-xl bg-indigo-600/30 text-indigo-300 text-xs font-medium text-center border border-indigo-500/40 flex items-center justify-center gap-1.5">
                    <span>{buttonText}</span>
                    <ExternalLink className="w-3 h-3" />
                  </div>
                </div>
              )}
            </div>

            <div className="p-3 rounded-xl bg-slate-900/50 border border-slate-800/80 text-[11px] text-slate-400">
              💡 <b>Tip:</b> Always send a test preview to your own Telegram account first to verify that formatting and emojis display correctly on mobile screens.
            </div>
          </div>
        </div>
      </div>

      {/* Broadcast History */}
      <Card className="bg-slate-900/60 border-slate-800/80 mt-6">
        <CardHeader className="pb-4 border-b border-slate-800/80">
          <CardTitle className="text-base text-white">Broadcast History</CardTitle>
          <CardDescription>Recent mass announcements delivered to customer accounts.</CardDescription>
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
                      {b.has_image ? (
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

      {/* Confirmation Modal */}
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
              This announcement will be dispatched immediately to all <b>{stats?.total_registered_users ?? "registered"}</b> bot customers. This action cannot be undone once started.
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
              onClick={handleExecuteBroadcast}
              disabled={broadcastMutation.isPending}
              className="gap-2 bg-rose-600 hover:bg-rose-500 text-white shadow-md shadow-rose-950/50"
            >
              <Send className="w-4 h-4" />
              {broadcastMutation.isPending ? "Broadcasting..." : "Yes, Send Broadcast"}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
}
