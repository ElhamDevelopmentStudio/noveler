import { useState, useMemo, useEffect } from "react";
import {
  RiSparklingLine,
  RiLoader4Line,
  RiAlertLine,
  RiUserVoiceLine,
} from "@remixicon/react";
import type { Chapter, TaggingJobOptionsDto } from "@novelova/shared-types";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";

interface TaggingConfigDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  chapters: Chapter[];
  activeChapterId?: string;
  onConfirmTagging: (options: TaggingJobOptionsDto) => Promise<void> | void;
}

export function TaggingConfigDialog({
  open,
  onOpenChange,
  chapters,
  activeChapterId,
  onConfirmTagging,
}: TaggingConfigDialogProps) {
  const [scope, setScope] = useState<"all" | "active" | "range">(
    activeChapterId ? "active" : "all",
  );
  const [startChapter, setStartChapter] = useState<number>(1);
  const [endChapter, setEndChapter] = useState<number>(Math.max(1, chapters.length));
  const [force, setForce] = useState<boolean>(false);
  const [allowOfflineHeuristic, setAllowOfflineHeuristic] = useState<boolean>(false);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    if (open) {
      setScope(activeChapterId ? "active" : "all");
      setForce(false);
    }
  }, [open, activeChapterId]);

  useEffect(() => {
    setEndChapter((prev) => Math.min(Math.max(1, chapters.length), Math.max(1, prev)));
  }, [chapters.length]);

  const activeChapter = useMemo(
    () => chapters.find((c) => c.id === activeChapterId) || chapters[0],
    [chapters, activeChapterId],
  );

  const targetedChapters = useMemo(() => {
    if (scope === "all") return chapters;
    if (scope === "active") return activeChapter ? [activeChapter] : [];
    if (scope === "range") {
      const minNum = Math.min(startChapter, endChapter);
      const maxNum = Math.max(startChapter, endChapter);
      return chapters.filter(
        (c) => c.chapter_number >= minNum && c.chapter_number <= maxNum,
      );
    }
    return chapters;
  }, [scope, chapters, activeChapter, startChapter, endChapter]);

  const alreadyTaggedCount = useMemo(
    () => targetedChapters.filter((c) => c.status === "tagged" || c.status === "complete").length,
    [targetedChapters],
  );

  const handleStart = async () => {
    setIsSubmitting(true);
    try {
      const options: TaggingJobOptionsDto = {
        resume: !force,
        force,
        allow_offline_heuristic: allowOfflineHeuristic,
      };

      if (scope === "active" && activeChapter) {
        options.chapter_ids = [activeChapter.id];
      } else if (scope === "range") {
        options.start_chapter = Math.min(startChapter, endChapter);
        options.end_chapter = Math.max(startChapter, endChapter);
      }

      await onConfirmTagging(options);
      onOpenChange(false);
    } finally {
      setIsSubmitting(false);
    }
  };

  const scopeSummaryLabel =
    scope === "active" && activeChapter
      ? `Ch. ${activeChapter.chapter_number}`
      : `${targetedChapters.length.toLocaleString()} chapter${targetedChapters.length === 1 ? "" : "s"}`;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[520px] p-0 gap-0 overflow-hidden rounded-2xl border border-border bg-card text-card-foreground shadow-2xl flex flex-col max-h-[88vh]">
        {/* Compact Studio Header */}
        <div className="px-5 pt-5 pb-4 border-b border-border/80 shrink-0">
          <DialogHeader className="space-y-1 text-left pr-6">
            <div className="flex items-center gap-2.5">
              <div className="h-8 w-8 rounded-lg bg-secondary border border-border flex items-center justify-center text-foreground shrink-0">
                <RiUserVoiceLine className="h-4 w-4" aria-hidden="true" />
              </div>
              <div>
                <DialogTitle className="font-display text-base font-semibold text-foreground tracking-tight">
                  Detect Speakers &amp; Emotions
                </DialogTitle>
                <DialogDescription className="text-xs text-muted-foreground">
                  Identify who speaks each line and capture emotional tone for voice casting.
                </DialogDescription>
              </div>
            </div>
          </DialogHeader>
        </div>

        {/* Body */}
        <div className="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-4">
          {/* Chapter Scope */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-foreground">Chapters</span>
              <span className="text-[11px] text-muted-foreground tabular-nums">
                {targetedChapters.length.toLocaleString()} of {chapters.length.toLocaleString()} selected
              </span>
            </div>

            <div
              role="radiogroup"
              aria-label="Chapters to analyze"
              className="grid grid-cols-3 gap-1.5 p-1 rounded-xl bg-secondary/60 border border-border/60"
            >
              {(
                [
                  {
                    id: "active",
                    title: "This Chapter",
                    sub: activeChapter ? `Ch. ${activeChapter.chapter_number}` : "None",
                    disabled: !activeChapter,
                  },
                  {
                    id: "range",
                    title: "Range",
                    sub: `${startChapter}–${endChapter}`,
                    disabled: chapters.length <= 1,
                  },
                  {
                    id: "all",
                    title: "All Chapters",
                    sub: `${chapters.length.toLocaleString()} total`,
                    disabled: chapters.length === 0,
                  },
                ] as const
              ).map((opt) => {
                const active = scope === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    role="radio"
                    aria-checked={active}
                    disabled={opt.disabled}
                    onClick={() => setScope(opt.id)}
                    className={cn(
                      "px-2.5 py-2 rounded-lg text-left transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      active
                        ? "bg-card text-foreground shadow-2xs border border-border/80"
                        : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <div className="text-xs font-medium leading-tight">{opt.title}</div>
                    <div className="text-[11px] text-muted-foreground mt-0.5 tabular-nums truncate">
                      {opt.sub}
                    </div>
                  </button>
                );
              })}
            </div>

            {scope === "range" && (
              <div className="flex items-center gap-2.5 pt-1">
                <div className="flex-1 flex items-center gap-2 px-3 py-1.5 rounded-lg border border-border bg-background">
                  <label
                    htmlFor="detect-range-from"
                    className="text-[11px] text-muted-foreground shrink-0"
                  >
                    From
                  </label>
                  <input
                    id="detect-range-from"
                    type="number"
                    min={1}
                    max={chapters.length}
                    value={startChapter}
                    onChange={(e) =>
                      setStartChapter(Math.max(1, parseInt(e.target.value, 10) || 1))
                    }
                    className="w-full bg-transparent text-xs font-mono text-foreground focus-visible:outline-none tabular-nums"
                  />
                </div>
                <span className="text-xs text-muted-foreground">to</span>
                <div className="flex-1 flex items-center gap-2 px-3 py-1.5 rounded-lg border border-border bg-background">
                  <label
                    htmlFor="detect-range-to"
                    className="text-[11px] text-muted-foreground shrink-0"
                  >
                    To
                  </label>
                  <input
                    id="detect-range-to"
                    type="number"
                    min={1}
                    max={chapters.length}
                    value={endChapter}
                    onChange={(e) =>
                      setEndChapter(
                        Math.min(chapters.length, Math.max(1, parseInt(e.target.value, 10) || 1)),
                      )
                    }
                    className="w-full bg-transparent text-xs font-mono text-foreground focus-visible:outline-none tabular-nums"
                  />
                </div>
              </div>
            )}
          </div>

          {/* Options (Fixed, crystal-clear toggle labels) */}
          <div className="space-y-2">
            <span className="text-xs font-medium text-foreground block">Options</span>

            <div className="rounded-xl border border-border divide-y divide-border bg-background/40">
              <div className="px-3.5 py-3 flex items-center justify-between gap-4">
                <div className="space-y-0.5">
                  <label
                    htmlFor="toggle-overwrite-tags"
                    className="text-xs font-medium text-foreground block cursor-pointer"
                  >
                    Overwrite existing tags
                  </label>
                  <p className="text-[11px] text-muted-foreground leading-relaxed">
                    Replace speaker and emotion tags that are already set. Leave off to keep your edits.
                  </p>
                </div>
                <Switch
                  id="toggle-overwrite-tags"
                  checked={force}
                  onCheckedChange={setForce}
                />
              </div>

              <div className="px-3.5 py-3 flex items-center justify-between gap-4">
                <div className="space-y-0.5">
                  <label
                    htmlFor="toggle-quick-rules"
                    className="text-xs font-medium text-foreground block cursor-pointer"
                  >
                    Fast rule-based mode (no AI)
                  </label>
                  <p className="text-[11px] text-muted-foreground leading-relaxed">
                    Instant and free, using punctuation and quote patterns. Skips AI emotion cues.
                  </p>
                </div>
                <Switch
                  id="toggle-quick-rules"
                  checked={allowOfflineHeuristic}
                  onCheckedChange={setAllowOfflineHeuristic}
                />
              </div>
            </div>
          </div>

          {/* Contextual Overwrite Warning (only when force is ON and tagged chapters exist) */}
          {force && alreadyTaggedCount > 0 && (
            <div
              role="alert"
              className="rounded-lg border border-amber-500/25 bg-amber-500/5 px-3 py-2 text-xs text-amber-700 dark:text-amber-300 flex items-center gap-2"
            >
              <RiAlertLine className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>
                Existing speaker edits in{" "}
                <strong className="font-medium tabular-nums">
                  {alreadyTaggedCount.toLocaleString()}
                </strong>{" "}
                tagged chapter{alreadyTaggedCount === 1 ? "" : "s"} will be replaced.
              </span>
            </div>
          )}
        </div>

        {/* Calm Studio Footer */}
        <div className="flex items-center justify-between gap-3 px-5 py-3.5 border-t border-border/80 bg-secondary/30 shrink-0">
          <div className="text-xs text-muted-foreground min-w-0 truncate tabular-nums">
            <span className="font-medium text-foreground">{scopeSummaryLabel}</span>
            <span className="mx-1.5 opacity-40">·</span>
            <span>Runs in background</span>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => onOpenChange(false)}
              disabled={isSubmitting}
              className="h-8 text-xs"
            >
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={handleStart}
              disabled={isSubmitting || targetedChapters.length === 0}
              className={cn(
                "h-8 px-3.5 text-xs font-medium gap-1.5",
                force && alreadyTaggedCount > 0 && "bg-amber-600 hover:bg-amber-700 text-white",
              )}
            >
              {isSubmitting ? (
                <>
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  <span>Starting…</span>
                </>
              ) : (
                <>
                  <RiSparklingLine className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>{force ? "Re-detect Speakers" : "Detect Speakers"}</span>
                </>
              )}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
