import { useState } from "react";
import {
  RiCheckLine,
  RiLoader4Line,
  RiRefreshLine,
  RiShieldCheckLine,
  RiSparklingLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { ChapterProductionStatus } from "@novelova/shared-types";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Button } from "@/components/ui/button";
import { rebuildChapterMaster, verifyChapterTakes } from "@/services/chapters";
import { cn } from "@/lib/utils";

interface ChapterProductionStatusPopoverProps {
  projectId: string;
  chapterId: string;
  chapterNumber: number;
  status: ChapterProductionStatus;
  onOpenGenerateMissingAndStale: () => void;
  onOpenGenerateAll: () => void;
  onVerified?: () => void;
}

type Tone = "emerald" | "amber" | "slate" | "blue" | "red";

const DOT_CLASS: Record<Tone, string> = {
  emerald: "bg-emerald-500",
  amber: "bg-amber-500",
  slate: "bg-neutral-400 dark:bg-neutral-500",
  blue: "bg-sky-500 animate-pulse",
  red: "bg-red-500",
};

const TEXT_CLASS: Record<Tone, string> = {
  emerald: "text-emerald-700 dark:text-emerald-400",
  amber: "text-amber-700 dark:text-amber-400",
  slate: "text-neutral-600 dark:text-neutral-400",
  blue: "text-sky-700 dark:text-sky-400",
  red: "text-red-700 dark:text-red-400",
};

function getPillSummary(status: ChapterProductionStatus): {
  label: string;
  tone: Tone;
} {
  const { speech, final_master, overall_state } = status;
  if (overall_state === "generating") {
    return { label: "Generating", tone: "blue" };
  }
  if (overall_state === "failed") {
    return { label: "Audio failed", tone: "red" };
  }
  if (speech.stale_count > 0) {
    return {
      label: `${speech.stale_count} stale`,
      tone: "amber",
    };
  }
  if (speech.missing_count > 0 && speech.missing_count < speech.total_segments) {
    return {
      label: `${speech.missing_count} missing`,
      tone: "amber",
    };
  }
  if (final_master.state === "needs_rebuild") {
    return { label: "Mix out of date", tone: "amber" };
  }
  if (overall_state === "unverified") {
    return {
      label:
        speech.unverified_count > 0
          ? `${speech.unverified_count} unverified`
          : "Unverified",
      tone: "slate",
    };
  }
  if (overall_state === "ready") {
    return { label: "Ready", tone: "emerald" };
  }
  return { label: "Draft", tone: "slate" };
}

function StatusRow({
  label,
  value,
  tone,
  detail,
}: {
  label: string;
  value: string;
  tone: Tone;
  detail?: string;
}) {
  return (
    <div className="flex items-start justify-between gap-3 py-1.5">
      <div className="min-w-0">
        <div className="text-xs text-muted-foreground">{label}</div>
        {detail && (
          <div className="text-[11px] text-muted-foreground/80 mt-0.5 leading-snug">
            {detail}
          </div>
        )}
      </div>
      <span
        className={cn(
          "inline-flex items-center gap-1.5 text-xs font-medium shrink-0 tabular-nums",
          TEXT_CLASS[tone],
        )}
      >
        <span className={cn("h-1.5 w-1.5 rounded-full shrink-0", DOT_CLASS[tone])} />
        {value}
      </span>
    </div>
  );
}

export function ChapterProductionStatusPopover({
  projectId,
  chapterId,
  chapterNumber,
  status,
  onOpenGenerateMissingAndStale,
  onOpenGenerateAll,
  onVerified,
}: ChapterProductionStatusPopoverProps) {
  const [open, setOpen] = useState(false);
  const [isVerifying, setIsVerifying] = useState(false);
  const [isRebuilding, setIsRebuilding] = useState(false);

  const pill = getPillSummary(status);
  const { speech, speech_qa, waveform_edits, foley_and_mixing, final_master } = status;
  const missingAndStaleCount = speech.missing_count + speech.stale_count;

  // Speech row copy
  let speechValue = "Not started";
  let speechTone: Tone = "slate";
  let speechDetail: string | undefined;
  if (speech.state === "generating") {
    speechValue = "Generating";
    speechTone = "blue";
  } else if (speech.state === "complete") {
    speechValue = "Complete";
    speechTone = "emerald";
    speechDetail = `${speech.current_count}/${speech.total_segments} verified takes`;
  } else if (speech.state === "needs_attention") {
    const parts: string[] = [];
    if (speech.stale_count > 0) parts.push(`${speech.stale_count} stale`);
    if (speech.missing_count > 0) parts.push(`${speech.missing_count} missing`);
    if (speech.unverified_count > 0) parts.push(`${speech.unverified_count} unverified`);
    speechValue = parts.join(" · ");
    speechTone = "amber";
    speechDetail = `${speech.current_count}/${speech.total_segments} current`;
  } else if (speech.state === "unverified") {
    speechValue = `${speech.unverified_count} unverified`;
    speechTone = "slate";
    speechDetail = "Legacy takes without source signature";
  } else if (speech.state === "not_started") {
    speechValue = `0/${speech.total_segments}`;
    speechTone = "slate";
  }

  // Foley & Mixing row copy
  let mixValue = "Not built";
  let mixTone: Tone = "slate";
  let mixDetail: string | undefined;
  if (foley_and_mixing.state === "generating") {
    mixValue = "Building";
    mixTone = "blue";
  } else if (foley_and_mixing.state === "up_to_date") {
    mixValue = "Up to date";
    mixTone = "emerald";
  } else if (foley_and_mixing.state === "out_of_date") {
    mixValue = "Out of date";
    mixTone = "amber";
    mixDetail = foley_and_mixing.reasons.slice(0, 2).join(" · ") || undefined;
  } else if (foley_and_mixing.state === "unverified") {
    mixValue = "Unverified";
    mixTone = "slate";
  }

  // Final Master row copy
  let masterValue = "Missing";
  let masterTone: Tone = "slate";
  if (final_master.state === "generating") {
    masterValue = "Building";
    masterTone = "blue";
  } else if (final_master.state === "current") {
    masterValue = "Current";
    masterTone = "emerald";
  } else if (final_master.state === "needs_rebuild") {
    masterValue = "Needs rebuild";
    masterTone = "amber";
  } else if (final_master.state === "unverified") {
    masterValue = "Unverified";
    masterTone = "slate";
  }

  const handleVerifyLegacy = async () => {
    if (isVerifying) return;
    setIsVerifying(true);
    try {
      const res = await verifyChapterTakes(projectId, chapterId, {
        include_stale: false,
        verify_master: true,
      });
      toast.success(res.message || "Legacy takes marked as verified.");
      onVerified?.();
      setOpen(false);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to verify chapter takes.");
    } finally {
      setIsVerifying(false);
    }
  };

  const handleRebuildMaster = async () => {
    if (isRebuilding) return;
    setIsRebuilding(true);
    try {
      await rebuildChapterMaster(projectId, chapterId);
      toast.success("Chapter master rebuilt from active takes.");
      onVerified?.();
      setOpen(false);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to rebuild chapter master.");
    } finally {
      setIsRebuilding(false);
    }
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            "inline-flex items-center gap-1.5 h-6 px-2 rounded-full border text-[11px] font-medium transition-colors cursor-pointer shrink-0 whitespace-nowrap",
            pill.tone === "emerald" &&
              "border-emerald-200/80 dark:border-emerald-900/60 bg-emerald-50/70 dark:bg-emerald-950/30 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-100/70 dark:hover:bg-emerald-950/50",
            pill.tone === "amber" &&
              "border-amber-200/90 dark:border-amber-900/60 bg-amber-50/80 dark:bg-amber-950/30 text-amber-800 dark:text-amber-300 hover:bg-amber-100/80 dark:hover:bg-amber-950/50",
            pill.tone === "blue" &&
              "border-sky-200/80 dark:border-sky-900/60 bg-sky-50/80 dark:bg-sky-950/30 text-sky-700 dark:text-sky-300",
            pill.tone === "red" &&
              "border-red-200/80 dark:border-red-900/60 bg-red-50/80 dark:bg-red-950/30 text-red-700 dark:text-red-300",
            pill.tone === "slate" &&
              "border-neutral-200/80 dark:border-neutral-700/80 bg-neutral-50/80 dark:bg-neutral-900 text-neutral-600 dark:text-neutral-300 hover:bg-neutral-100 dark:hover:bg-neutral-800",
          )}
          title="Inspect unified chapter production status"
        >
          <span className={cn("h-1.5 w-1.5 rounded-full shrink-0", DOT_CLASS[pill.tone])} />
          <span>{pill.label}</span>
        </button>
      </PopoverTrigger>

      <PopoverContent
        align="start"
        className="w-80 p-0 overflow-hidden border-border/80 shadow-lg"
      >
        <div className="px-3.5 py-2.5 border-b border-border/70 flex items-center justify-between bg-muted/30">
          <div className="text-xs font-semibold text-foreground tracking-tight">
            Chapter {chapterNumber} — Production status
          </div>
          <span
            className={cn(
              "inline-flex items-center gap-1 text-[11px] font-medium",
              TEXT_CLASS[pill.tone],
            )}
          >
            <span className={cn("h-1.5 w-1.5 rounded-full", DOT_CLASS[pill.tone])} />
            {pill.label}
          </span>
        </div>

        <div className="px-3.5 py-2 divide-y divide-border/50">
          <StatusRow
            label="Audio generation"
            value={speechValue}
            tone={speechTone}
            detail={speechDetail}
          />
          <StatusRow
            label="Speech QA"
            value={
              speech_qa.issues_count > 0
                ? `${speech_qa.issues_count} issues`
                : "Not run"
            }
            tone={speech_qa.issues_count > 0 ? "amber" : "slate"}
          />
          <StatusRow
            label="Waveform edits"
            value={
              waveform_edits.edited_takes_count > 0
                ? `${waveform_edits.edited_takes_count} saved`
                : "None"
            }
            tone={waveform_edits.edited_takes_count > 0 ? "emerald" : "slate"}
          />
          <StatusRow
            label="Foley & mixing"
            value={mixValue}
            tone={mixTone}
            detail={mixDetail}
          />
          <StatusRow
            label="Final master"
            value={masterValue}
            tone={masterTone}
          />
        </div>

        <div className="px-3.5 py-2.5 border-t border-border/70 bg-muted/20 flex flex-col gap-1.5">
          {missingAndStaleCount > 0 && speech.missing_count < speech.total_segments && (
            <Button
              size="sm"
              className="w-full h-8 text-xs font-medium justify-center gap-1.5"
              onClick={() => {
                setOpen(false);
                onOpenGenerateMissingAndStale();
              }}
            >
              <RiSparklingLine className="h-3.5 w-3.5" />
              Generate Missing &amp; Stale ({missingAndStaleCount})
            </Button>
          )}

          {speech.missing_count === speech.total_segments && speech.total_segments > 0 && (
            <Button
              size="sm"
              className="w-full h-8 text-xs font-medium justify-center gap-1.5"
              onClick={() => {
                setOpen(false);
                onOpenGenerateAll();
              }}
            >
              <RiSparklingLine className="h-3.5 w-3.5" />
              Generate Chapter Audio
            </Button>
          )}

          {missingAndStaleCount === 0 &&
            (final_master.state === "needs_rebuild" || final_master.state === "missing") &&
            speech.total_segments > 0 && (
              <Button
                size="sm"
                variant="secondary"
                disabled={isRebuilding}
                className="w-full h-8 text-xs font-medium justify-center gap-1.5"
                onClick={handleRebuildMaster}
              >
                {isRebuilding ? (
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RiRefreshLine className="h-3.5 w-3.5" />
                )}
                Rebuild Final Master (CPU)
              </Button>
            )}

          {(speech.unverified_count > 0 || final_master.state === "unverified") && (
            <Button
              size="sm"
              variant="outline"
              disabled={isVerifying}
              className="w-full h-8 text-xs font-medium justify-center gap-1.5"
              onClick={handleVerifyLegacy}
            >
              {isVerifying ? (
                <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RiShieldCheckLine className="h-3.5 w-3.5" />
              )}
              Accept Legacy Takes as Verified
            </Button>
          )}

          {status.overall_state === "ready" && (
            <div className="flex items-center justify-center gap-1.5 text-[11px] text-emerald-700 dark:text-emerald-400 py-0.5">
              <RiCheckLine className="h-3.5 w-3.5" />
              All speech takes and final mix are up to date
            </div>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
