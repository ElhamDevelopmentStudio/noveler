import { useState } from "react";
import {
  RiSparklingLine,
  RiAlertLine,
  RiLoader4Line,
  RiUserVoiceLine,
} from "@remixicon/react";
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

interface ChapterTagConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  chapterNumber: number;
  chapterTitle: string;
  totalDialogueCount: number;
  taggedDialogueCount: number;
  onConfirm: (options: { force: boolean; allowOfflineHeuristic: boolean }) => Promise<void> | void;
}

export function ChapterTagConfirmDialog({
  open,
  onOpenChange,
  chapterNumber,
  chapterTitle,
  totalDialogueCount,
  taggedDialogueCount,
  onConfirm,
}: ChapterTagConfirmDialogProps) {
  const isAlreadyTagged = taggedDialogueCount > 0;
  // Default to non-destructive "resume" so manual edits are never overwritten accidentally
  const [strategy, setStrategy] = useState<"overwrite" | "resume">("resume");
  const [allowOfflineHeuristic, setAllowOfflineHeuristic] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const handleExecute = async () => {
    setIsSubmitting(true);
    try {
      await onConfirm({
        force: strategy === "overwrite",
        allowOfflineHeuristic,
      });
      onOpenChange(false);
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[460px] p-0 gap-0 overflow-hidden rounded-2xl border border-border bg-card text-card-foreground shadow-2xl">
        {/* Header */}
        <div className="px-5 pt-5 pb-4 border-b border-border/80">
          <DialogHeader className="space-y-1 text-left pr-6">
            <div className="flex items-center gap-2.5">
              <div className="h-8 w-8 rounded-lg bg-secondary border border-border flex items-center justify-center text-foreground shrink-0">
                <RiUserVoiceLine className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="min-w-0">
                <DialogTitle className="font-display text-base font-semibold text-foreground tracking-tight">
                  {isAlreadyTagged ? "Update Chapter Speakers" : "Detect Chapter Speakers"}
                </DialogTitle>
                <DialogDescription className="text-xs text-muted-foreground truncate">
                  Chapter {chapterNumber}: {chapterTitle}
                </DialogDescription>
              </div>
            </div>
          </DialogHeader>
        </div>

        {/* Body */}
        <div className="px-5 py-4 space-y-4">
          {isAlreadyTagged ? (
            <div className="space-y-3">
              <div className="rounded-xl border border-amber-500/25 bg-amber-500/5 px-3.5 py-2.5 text-xs text-amber-700 dark:text-amber-300 flex items-start gap-2.5">
                <RiAlertLine className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
                <p className="leading-relaxed">
                  <strong className="font-medium tabular-nums">
                    {taggedDialogueCount} of {totalDialogueCount}
                  </strong>{" "}
                  dialogue lines already have speaker tags. Choose whether to keep them or start fresh.
                </p>
              </div>

              <div
                role="radiogroup"
                aria-label="How to handle existing speaker tags"
                className="grid grid-cols-2 gap-1.5 p-1 rounded-xl bg-secondary/60 border border-border/60"
              >
                <button
                  type="button"
                  role="radio"
                  aria-checked={strategy === "resume"}
                  onClick={() => setStrategy("resume")}
                  className={cn(
                    "px-3 py-2 rounded-lg text-left transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    strategy === "resume"
                      ? "bg-card text-foreground shadow-2xs border border-border/80"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <div className="text-xs font-medium">Keep existing tags</div>
                  <div className="text-[11px] text-muted-foreground mt-0.5">
                    Tag untagged lines only
                  </div>
                </button>

                <button
                  type="button"
                  role="radio"
                  aria-checked={strategy === "overwrite"}
                  onClick={() => setStrategy("overwrite")}
                  className={cn(
                    "px-3 py-2 rounded-lg text-left transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    strategy === "overwrite"
                      ? "bg-card text-foreground shadow-2xs border border-amber-500/40"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <div className="text-xs font-medium">Overwrite all</div>
                  <div className="text-[11px] text-muted-foreground mt-0.5">
                    Re-detect every line
                  </div>
                </button>
              </div>
            </div>
          ) : (
            <p className="text-xs text-muted-foreground leading-relaxed">
              Analyze{" "}
              <strong className="font-medium text-foreground tabular-nums">
                {totalDialogueCount.toLocaleString()}
              </strong>{" "}
              dialogue lines in Chapter {chapterNumber} to assign speakers and emotional tone.
            </p>
          )}

          {/* Fast rule-based toggle */}
          <div className="rounded-xl border border-border bg-background/40 px-3.5 py-3 flex items-center justify-between gap-4">
            <div className="space-y-0.5">
              <label
                htmlFor="chapter-tag-quick-rules"
                className="text-xs font-medium text-foreground block cursor-pointer"
              >
                Fast rule-based mode (no AI)
              </label>
              <p className="text-[11px] text-muted-foreground leading-relaxed">
                Instant and free, using text patterns. Skips AI emotion cues.
              </p>
            </div>
            <Switch
              id="chapter-tag-quick-rules"
              checked={allowOfflineHeuristic}
              onCheckedChange={setAllowOfflineHeuristic}
            />
          </div>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between gap-3 px-5 py-3.5 border-t border-border/80 bg-secondary/30">
          <span className="text-xs text-muted-foreground tabular-nums">
            {totalDialogueCount.toLocaleString()} dialogue line{totalDialogueCount === 1 ? "" : "s"}
          </span>

          <div className="flex items-center gap-2">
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
              onClick={handleExecute}
              disabled={isSubmitting}
              className={cn(
                "h-8 px-3.5 text-xs font-medium gap-1.5",
                isAlreadyTagged && strategy === "overwrite" && "bg-amber-600 hover:bg-amber-700 text-white",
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
                  <span>
                    {isAlreadyTagged && strategy === "overwrite"
                      ? "Re-detect All"
                      : "Detect Speakers"}
                  </span>
                </>
              )}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
