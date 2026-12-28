import { useState, useRef } from "react";
import { toast } from "sonner";
import {
  RiUploadCloud2Line,
  RiFileAddLine,
  RiSparklingLine,
  RiCheckLine,
  RiLoader4Line,
  RiShieldCheckLine,
  RiAlertLine,
  RiArrowRightLine,
} from "@remixicon/react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import type {
  Attachment,
  ExtendProjectOptionsDto,
  ExtendProjectPreviewData,
  ExtendProjectResponseData,
} from "@novelova/shared-types";
import { uploadAttachment } from "@/services/attachment";
import {
  analyzeManuscriptPreflight,
  applyManuscriptPreflight,
  type PreflightApplyMetrics,
} from "@/services/preflight";
import { extendProject, previewExtendProject } from "@/services/chapters";

interface ExtendNovelDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectId: string;
  projectTitle: string;
  existingChaptersCount: number;
  existingMaxChapterNumber: number;
  onExtended: (result: ExtendProjectResponseData) => void;
  onStartTaggingNewChapters?: (chapterIds: string[]) => Promise<void> | void;
}

export function ExtendNovelDialog({
  open,
  onOpenChange,
  projectId,
  projectTitle,
  existingChaptersCount,
  existingMaxChapterNumber,
  onExtended,
  onStartTaggingNewChapters,
}: ExtendNovelDialogProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [uploadedAttachment, setUploadedAttachment] = useState<Attachment | null>(null);
  const [activeAttachment, setActiveAttachment] = useState<Attachment | null>(null);
  const [uploadPercent, setUploadPercent] = useState<number>(0);
  const [isUploading, setIsUploading] = useState(false);

  const [isCleaning, setIsCleaning] = useState(false);
  const [cleanMetrics, setCleanMetrics] = useState<PreflightApplyMetrics | null>(null);

  const [deduplicateMode, setDeduplicateMode] = useState<"auto" | "append_all">("auto");
  const [startAfterInput, setStartAfterInput] = useState<string>("");
  const [autoFormat, setAutoFormat] = useState(true);

  const [isPreviewing, setIsPreviewing] = useState(false);
  const [preview, setPreview] = useState<ExtendProjectPreviewData | null>(null);

  const [isExtending, setIsExtending] = useState(false);
  const [result, setResult] = useState<ExtendProjectResponseData | null>(null);
  const [isStartingTag, setIsStartingTag] = useState(false);

  const buildExtendPayload = (attachmentId: string): ExtendProjectOptionsDto => {
    const parsedCutoff = startAfterInput.trim() ? Number(startAfterInput.trim()) : null;
    return {
      attachment_id: attachmentId,
      deduplicate_mode: deduplicateMode,
      start_after_chapter_number:
        parsedCutoff !== null && Number.isFinite(parsedCutoff) && parsedCutoff >= 0
          ? Math.floor(parsedCutoff)
          : null,
      include_front_matter: false,
      auto_format: autoFormat,
      parse_options: {
        remove_whitespace: true,
        normalize_paragraphs: true,
        separate_sentence_wise: true,
        detect_chapter_headings: true,
        preserve_italics: true,
        fix_punctuation_spacing: false,
        speak_unambiguous_numbers: true,
        preserve_existing_tags: true,
      },
      format_options: {
        remove_whitespace: true,
        normalize_paragraphs: true,
        fix_punctuation_spacing: true,
        speak_unambiguous_numbers: true,
        normalize_dialogue_quotes: true,
      },
    };
  };

  const runPreview = async (attachmentId: string) => {
    setIsPreviewing(true);
    try {
      const data = await previewExtendProject(projectId, buildExtendPayload(attachmentId));
      setPreview(data);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to preview extension chapters");
      setPreview(null);
    } finally {
      setIsPreviewing(false);
    }
  };

  const handleFileSelected = async (file: File | null) => {
    if (!file) return;
    setIsUploading(true);
    setUploadPercent(0);
    setCleanMetrics(null);
    setPreview(null);
    setResult(null);
    try {
      const att = await uploadAttachment(file, {
        onProgress: (p) => setUploadPercent(p.percent),
      });
      setUploadedAttachment(att);
      setActiveAttachment(att);
      toast.success(`Uploaded ${att.filename}`);
      await runPreview(att.id);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to upload manuscript file");
    } finally {
      setIsUploading(false);
    }
  };

  const handlePreflightClean = async () => {
    if (!uploadedAttachment || isCleaning) return;
    setIsCleaning(true);
    try {
      const report = await analyzeManuscriptPreflight(uploadedAttachment.id, false);
      const applied = await applyManuscriptPreflight(
        uploadedAttachment.id,
        report.default_plan,
      );
      setActiveAttachment(applied.cleaned_attachment);
      setCleanMetrics(applied.metrics);
      toast.success(
        `Pre-flight cleaned: ${applied.metrics.boilerplate_lines_removed} boilerplate lines removed, ${applied.metrics.chapters_written} chapters ready`,
      );
      await runPreview(applied.cleaned_attachment.id);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Pre-flight cleanup failed");
    } finally {
      setIsCleaning(false);
    }
  };

  const handleConfirmExtend = async () => {
    if (!activeAttachment || isExtending) return;
    setIsExtending(true);
    try {
      const res = await extendProject(projectId, buildExtendPayload(activeAttachment.id));
      setResult(res);
      toast.success(res.message);
      onExtended(res);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to extend novel");
    } finally {
      setIsExtending(false);
    }
  };

  const handleTagNewChapters = async () => {
    if (!result || result.appended_chapter_ids.length === 0 || !onStartTaggingNewChapters) return;
    setIsStartingTag(true);
    try {
      await onStartTaggingNewChapters(result.appended_chapter_ids);
      toast.success(`Started speaker tagging for ${result.appended_chapter_ids.length} new chapter(s).`);
      onOpenChange(false);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to start tagging");
    } finally {
      setIsStartingTag(false);
    }
  };

  const resetState = () => {
    setUploadedAttachment(null);
    setActiveAttachment(null);
    setUploadPercent(0);
    setCleanMetrics(null);
    setPreview(null);
    setResult(null);
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && !isUploading && !isCleaning && !isExtending) {
          resetState();
        }
        onOpenChange(next);
      }}
    >
      <DialogContent className="sm:max-w-[580px] p-0 gap-0 overflow-hidden bg-white dark:bg-neutral-950 border-neutral-200 dark:border-neutral-800">
        <DialogHeader className="px-6 pt-5 pb-4 border-b border-neutral-100 dark:border-neutral-800">
          <div className="flex items-center gap-2">
            <div className="h-8 w-8 rounded-lg bg-neutral-100 dark:bg-neutral-900 flex items-center justify-center text-neutral-700 dark:text-neutral-300">
              <RiFileAddLine className="h-4 w-4" />
            </div>
            <div>
              <DialogTitle className="text-base font-semibold tracking-tight">
                Extend Novel
              </DialogTitle>
              <DialogDescription className="text-xs text-muted-foreground mt-0.5">
                Append new chapters to <span className="font-medium text-foreground">{projectTitle}</span>{" "}
                ({existingChaptersCount.toLocaleString()} chapters, up to #{existingMaxChapterNumber}) without touching existing tags or audio.
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="px-6 py-4 space-y-4 max-h-[70vh] overflow-y-auto">
          {/* Non-destructive guarantee banner */}
          <div className="flex items-start gap-2.5 p-3 rounded-xl bg-emerald-50/70 dark:bg-emerald-950/30 border border-emerald-200/70 dark:border-emerald-900/60 text-xs text-emerald-900 dark:text-emerald-200">
            <RiShieldCheckLine className="h-4 w-4 shrink-0 mt-0.5 text-emerald-600 dark:text-emerald-400" />
            <span>
              <strong>Non-destructive append:</strong> Existing chapters, speaker tags, character
              casts, and synthesized audio takes are never modified or deleted.
            </span>
          </div>

          {/* Step 1: Upload file */}
          {!result && (
            <div className="space-y-2">
              <input
                ref={fileInputRef}
                type="file"
                accept=".epub,.txt,.docx,.pdf,.md,.rtf"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0] || null;
                  void handleFileSelected(f);
                  e.target.value = "";
                }}
              />

              <button
                type="button"
                disabled={isUploading || isCleaning || isExtending}
                onClick={() => fileInputRef.current?.click()}
                className="w-full rounded-xl border border-dashed border-neutral-300 dark:border-neutral-700 hover:border-neutral-400 dark:hover:border-neutral-600 bg-neutral-50/60 dark:bg-neutral-900/40 px-4 py-5 text-center transition-colors cursor-pointer disabled:opacity-50"
              >
                {isUploading ? (
                  <div className="flex flex-col items-center gap-1.5">
                    <RiLoader4Line className="h-5 w-5 animate-spin text-neutral-600 dark:text-neutral-300" />
                    <span className="text-xs font-medium">
                      Uploading manuscript… {uploadPercent}%
                    </span>
                  </div>
                ) : activeAttachment ? (
                  <div className="flex items-center justify-between gap-3 text-left">
                    <div className="min-w-0">
                      <div className="text-xs font-medium text-foreground truncate">
                        {activeAttachment.filename}
                      </div>
                      <div className="text-[11px] text-muted-foreground mt-0.5">
                        {(activeAttachment.size / (1024 * 1024)).toFixed(2)} MB
                        {cleanMetrics ? " · Pre-flight cleaned" : " · Click to replace file"}
                      </div>
                    </div>
                    <span className="text-xs font-medium text-neutral-600 dark:text-neutral-300 shrink-0">
                      Change
                    </span>
                  </div>
                ) : (
                  <div className="flex flex-col items-center gap-1.5">
                    <RiUploadCloud2Line className="h-5 w-5 text-neutral-500" />
                    <span className="text-xs font-medium text-foreground">
                      Upload continuation or updated novel (.epub, .txt, .docx, .pdf)
                    </span>
                    <span className="text-[11px] text-muted-foreground">
                      Works with either continuation-only files (e.g. Ch 2883–3200) or full updated EPUBs (Ch 1–3200).
                    </span>
                  </div>
                )}
              </button>
            </div>
          )}

          {/* Step 2: Optional Pre-Flight Clean + Options */}
          {activeAttachment && !result && (
            <div className="space-y-3 rounded-xl border border-neutral-200 dark:border-neutral-800 p-3.5 bg-neutral-50/40 dark:bg-neutral-900/30">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="text-xs font-medium text-foreground">
                    Clean manuscript before appending (optional)
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    Removes web-novel boilerplate, stray URLs, footnotes, and duplicate headings.
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handlePreflightClean}
                  disabled={isCleaning || isPreviewing || isExtending}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-700 bg-white dark:bg-neutral-900 hover:bg-neutral-100 dark:hover:bg-neutral-800 text-xs font-medium shrink-0 cursor-pointer disabled:opacity-50"
                >
                  {isCleaning ? (
                    <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RiSparklingLine className="h-3.5 w-3.5" />
                  )}
                  <span>{cleanMetrics ? "Re-clean" : "Run Pre-Flight Clean"}</span>
                </button>
              </div>

              {cleanMetrics && (
                <div className="text-[11px] text-emerald-700 dark:text-emerald-400 bg-emerald-50/70 dark:bg-emerald-950/30 px-2.5 py-1.5 rounded-lg">
                  Cleaned: {cleanMetrics.boilerplate_lines_removed} boilerplate lines,{" "}
                  {cleanMetrics.urls_stripped} URLs, {cleanMetrics.footnotes_stripped} footnotes
                  removed ({Math.round(cleanMetrics.word_retention_ratio * 100)}% word retention).
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-neutral-200/70 dark:border-neutral-800">
                <label className="space-y-1 block">
                  <span className="text-[11px] font-medium text-muted-foreground">
                    Deduplication mode
                  </span>
                  <select
                    value={deduplicateMode}
                    onChange={(e) => {
                      const nextMode = e.target.value as "auto" | "append_all";
                      setDeduplicateMode(nextMode);
                    }}
                    className="w-full h-8 rounded-lg border border-neutral-200 dark:border-neutral-700 bg-white dark:bg-neutral-900 px-2.5 text-xs"
                  >
                    <option value="auto">Auto (skip existing chapters)</option>
                    <option value="append_all">Append all sequentially</option>
                  </select>
                </label>

                <label className="space-y-1 block">
                  <span className="text-[11px] font-medium text-muted-foreground">
                    Start after chapter # (optional)
                  </span>
                  <input
                    type="number"
                    min={0}
                    placeholder={String(existingMaxChapterNumber)}
                    value={startAfterInput}
                    onChange={(e) => setStartAfterInput(e.target.value)}
                    className="w-full h-8 rounded-lg border border-neutral-200 dark:border-neutral-700 bg-white dark:bg-neutral-900 px-2.5 text-xs"
                  />
                </label>
              </div>

              <div className="flex items-center justify-between pt-1">
                <label className="inline-flex items-center gap-2 text-xs cursor-pointer">
                  <input
                    type="checkbox"
                    checked={autoFormat}
                    onChange={(e) => setAutoFormat(e.target.checked)}
                    className="rounded border-neutral-300"
                  />
                  <span>Auto-format newly appended chapters for TTS</span>
                </label>

                <button
                  type="button"
                  onClick={() => activeAttachment && void runPreview(activeAttachment.id)}
                  disabled={isPreviewing || isCleaning || isExtending}
                  className="text-xs font-medium text-neutral-700 dark:text-neutral-300 hover:underline cursor-pointer disabled:opacity-50"
                >
                  {isPreviewing ? "Refreshing…" : "Refresh preview"}
                </button>
              </div>
            </div>
          )}

          {/* Step 3: Preview Summary */}
          {isPreviewing && !result && (
            <div className="flex items-center justify-center gap-2 py-6 text-xs text-muted-foreground">
              <RiLoader4Line className="h-4 w-4 animate-spin" />
              <span>Parsing uploaded manuscript and checking existing chapters…</span>
            </div>
          )}

          {preview && !isPreviewing && !result && (
            <div className="rounded-xl border border-neutral-200 dark:border-neutral-800 p-3.5 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-foreground">Extension Preview</span>
                <span className="text-[11px] text-muted-foreground">
                  {preview.parsed_chapters_count.toLocaleString()} parsed in file
                </span>
              </div>

              <div className="grid grid-cols-3 gap-2 text-center">
                <div className="rounded-lg bg-emerald-50 dark:bg-emerald-950/40 p-2">
                  <div className="text-sm font-semibold text-emerald-700 dark:text-emerald-400">
                    +{preview.to_append_count.toLocaleString()}
                  </div>
                  <div className="text-[11px] text-muted-foreground">Will append</div>
                </div>
                <div className="rounded-lg bg-neutral-100 dark:bg-neutral-900 p-2">
                  <div className="text-sm font-semibold text-foreground">
                    {preview.to_skip_count.toLocaleString()}
                  </div>
                  <div className="text-[11px] text-muted-foreground">Skipped</div>
                </div>
                <div className="rounded-lg bg-neutral-100 dark:bg-neutral-900 p-2">
                  <div className="text-sm font-semibold text-foreground">
                    {(preview.existing_chapters_count + preview.to_append_count).toLocaleString()}
                  </div>
                  <div className="text-[11px] text-muted-foreground">New total</div>
                </div>
              </div>

              {preview.to_append_count > 0 ? (
                <div className="text-xs text-muted-foreground space-y-1 pt-1">
                  <div>
                    <span className="font-medium text-foreground">First new:</span>{" "}
                    #{preview.first_new_chapter_number} — {preview.first_new_chapter_title}
                  </div>
                  <div>
                    <span className="font-medium text-foreground">Last new:</span>{" "}
                    #{preview.last_new_chapter_number} — {preview.last_new_chapter_title}
                  </div>
                </div>
              ) : (
                <div className="flex items-center gap-2 text-xs text-amber-700 dark:text-amber-400 pt-1">
                  <RiAlertLine className="h-4 w-4 shrink-0" />
                  <span>
                    No new chapters detected. Switch to &ldquo;Append all sequentially&rdquo; if this
                    file restarts chapter numbering from 1.
                  </span>
                </div>
              )}
            </div>
          )}

          {/* Step 4: Success summary + one-click Tag New Chapters */}
          {result && (
            <div className="rounded-xl border border-emerald-200 dark:border-emerald-900 bg-emerald-50/50 dark:bg-emerald-950/20 p-4 space-y-3">
              <div className="flex items-center gap-2 text-emerald-700 dark:text-emerald-400">
                <RiCheckLine className="h-5 w-5" />
                <span className="text-sm font-semibold">Novel extended successfully</span>
              </div>
              <p className="text-xs text-foreground">{result.message}</p>
              <div className="grid grid-cols-3 gap-2 text-center text-xs">
                <div className="rounded-lg bg-white dark:bg-neutral-900 border border-neutral-200/70 dark:border-neutral-800 p-2">
                  <div className="font-semibold">+{result.appended_chapters_count}</div>
                  <div className="text-[11px] text-muted-foreground">Chapters added</div>
                </div>
                <div className="rounded-lg bg-white dark:bg-neutral-900 border border-neutral-200/70 dark:border-neutral-800 p-2">
                  <div className="font-semibold">
                    {result.appended_segments_count.toLocaleString()}
                  </div>
                  <div className="text-[11px] text-muted-foreground">Segments parsed</div>
                </div>
                <div className="rounded-lg bg-white dark:bg-neutral-900 border border-neutral-200/70 dark:border-neutral-800 p-2">
                  <div className="font-semibold">
                    {result.formatted_segments_count.toLocaleString()}
                  </div>
                  <div className="text-[11px] text-muted-foreground">Segments formatted</div>
                </div>
              </div>
            </div>
          )}
        </div>

        <div className="px-6 py-3.5 border-t border-neutral-100 dark:border-neutral-800 bg-neutral-50/50 dark:bg-neutral-900/40 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            disabled={isUploading || isCleaning || isExtending || isStartingTag}
            className="px-3.5 py-1.5 rounded-lg text-xs font-medium text-neutral-600 dark:text-neutral-300 hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors cursor-pointer"
          >
            {result ? "Close" : "Cancel"}
          </button>

          {!result ? (
            <button
              type="button"
              onClick={handleConfirmExtend}
              disabled={
                !activeAttachment ||
                !preview ||
                preview.to_append_count === 0 ||
                isUploading ||
                isCleaning ||
                isPreviewing ||
                isExtending
              }
              className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-neutral-950 text-white dark:bg-white dark:text-neutral-950 hover:opacity-90 text-xs font-medium transition-opacity cursor-pointer disabled:opacity-40"
            >
              {isExtending ? (
                <>
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                  <span>Appending chapters…</span>
                </>
              ) : (
                <>
                  <span>
                    Append {preview?.to_append_count ? `${preview.to_append_count} ` : ""}Chapter
                    {preview?.to_append_count === 1 ? "" : "s"}
                  </span>
                  <RiArrowRightLine className="h-3.5 w-3.5" />
                </>
              )}
            </button>
          ) : (
            onStartTaggingNewChapters &&
            result.appended_chapter_ids.length > 0 && (
              <button
                type="button"
                onClick={handleTagNewChapters}
                disabled={isStartingTag}
                className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-neutral-950 text-white dark:bg-white dark:text-neutral-950 hover:opacity-90 text-xs font-medium transition-opacity cursor-pointer disabled:opacity-50"
              >
                {isStartingTag ? (
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RiSparklingLine className="h-3.5 w-3.5" />
                )}
                <span>Tag {result.appended_chapter_ids.length} New Chapters</span>
              </button>
            )
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
