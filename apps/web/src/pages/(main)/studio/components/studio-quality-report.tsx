import { useState } from "react";
import useSWR from "swr";
import {
  RiAlertLine,
  RiArrowRightUpLine,
  RiCheckDoubleLine,
  RiErrorWarningLine,
  RiInformationLine,
  RiRefreshLine,
} from "@remixicon/react";
import type { ChapterQualityIssue } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { getChapterQualityReport } from "@/services/chapters";
import { cn } from "@/lib/utils";

interface StudioQualityReportProps {
  projectId: string;
  chapterId: string;
  onJumpToSegment: (segmentId: string) => void;
}

type SeverityFilter = "all" | "error" | "warning" | "info";

/**
 * Automated Chapter Quality Report Panel (Phase 6 — Semrush + Vanta audit pattern):
 * - Deterministic 0-100 health score bar + Errors / Warnings / Info filter pills.
 * - 1-click Jump to Line opens that segment in the Studio Script, Timeline, and Clip Editor.
 * - ACX Mastering-First policy readout (Neural SR strictly opt-in).
 */
export function StudioQualityReport({
  projectId,
  chapterId,
  onJumpToSegment,
}: StudioQualityReportProps) {
  const [filter, setFilter] = useState<SeverityFilter>("all");
  const {
    data: report,
    isLoading,
    isValidating,
    mutate,
  } = useSWR(`studio-qa-${projectId}-${chapterId}`, () =>
    getChapterQualityReport(projectId, chapterId),
  );

  if (isLoading || !report) {
    return (
      <div className="p-6 text-center text-xs text-muted-foreground shimmer-text">
        Running chapter quality audit....
      </div>
    );
  }

  const filteredIssues: ChapterQualityIssue[] =
    filter === "all" ? report.issues : report.issues.filter((i) => i.severity === filter);

  const scoreColor =
    report.score >= 85
      ? "text-emerald-600 dark:text-emerald-400"
      : report.score >= 60
        ? "text-amber-600 dark:text-amber-400"
        : "text-red-600 dark:text-red-400";

  const barColor =
    report.score >= 85
      ? "bg-emerald-500"
      : report.score >= 60
        ? "bg-amber-500"
        : "bg-red-500";

  return (
    <div className="p-4 space-y-4">
      {/* Header + Rerun */}
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
            Chapter Quality Control
          </div>
          <h3 className="text-sm font-semibold text-foreground mt-0.5">
            Automated Quality Report
          </h3>
        </div>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={isValidating}
          onClick={() => void mutate()}
          className="h-7 px-2 text-[11px] gap-1"
        >
          <RiRefreshLine className={cn("h-3.5 w-3.5", isValidating && "animate-spin")} />
          <span>Rerun</span>
        </Button>
      </div>

      {/* Score Summary Card (Vanta / Semrush style) */}
      <div className="rounded-xl border border-border/80 bg-muted/20 p-3.5 space-y-2.5">
        <div className="flex items-baseline justify-between">
          <div className="flex items-baseline gap-1.5">
            <span className={cn("text-2xl font-bold font-mono tabular-nums", scoreColor)}>
              {report.score}
            </span>
            <span className="text-xs text-muted-foreground">/ 100</span>
          </div>
          <span className="text-[11px] font-mono text-muted-foreground tabular-nums">
            {report.synthesized_segments} / {report.total_segments} lines synthesized
          </span>
        </div>

        <div className="h-1.5 w-full rounded-full bg-muted overflow-hidden">
          <div
            className={cn("h-full transition-all duration-300", barColor)}
            style={{ width: `${report.score}%` }}
          />
        </div>

        {/* Severity Filter Pills */}
        <div className="flex items-center gap-1 pt-0.5 flex-wrap">
          {(
            [
              { id: "all", label: `All (${report.issues.length})` },
              { id: "error", label: `Errors (${report.error_count})` },
              { id: "warning", label: `Warnings (${report.warning_count})` },
              { id: "info", label: `Info (${report.info_count})` },
            ] as const
          ).map((pill) => (
            <button
              key={pill.id}
              type="button"
              onClick={() => setFilter(pill.id)}
              className={cn(
                "px-2 py-0.5 rounded-md text-[10px] font-medium transition-colors cursor-pointer",
                filter === pill.id
                  ? "bg-foreground text-background"
                  : "bg-background text-muted-foreground hover:text-foreground border border-border/60",
              )}
            >
              {pill.label}
            </button>
          ))}
        </div>
      </div>

      {/* Issue List */}
      {filteredIssues.length === 0 ? (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4 text-center space-y-1">
          <RiCheckDoubleLine className="h-5 w-5 text-emerald-600 dark:text-emerald-400 mx-auto" />
          <div className="text-xs font-semibold text-foreground">No issues in this view</div>
          <p className="text-[11px] text-muted-foreground">
            All checked lines pass duration, attribution, and take coverage checks.
          </p>
        </div>
      ) : (
        <div className="space-y-2 max-h-[340px] overflow-y-auto pr-0.5">
          {filteredIssues.map((issue) => (
            <div
              key={issue.id}
              className="rounded-lg border border-border/70 bg-background/70 p-2.5 space-y-1.5"
            >
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-start gap-1.5 min-w-0">
                  {issue.severity === "error" ? (
                    <RiErrorWarningLine className="h-3.5 w-3.5 text-red-500 shrink-0 mt-0.5" />
                  ) : issue.severity === "warning" ? (
                    <RiAlertLine className="h-3.5 w-3.5 text-amber-500 shrink-0 mt-0.5" />
                  ) : (
                    <RiInformationLine className="h-3.5 w-3.5 text-sky-500 shrink-0 mt-0.5" />
                  )}
                  <span className="text-xs font-semibold text-foreground leading-snug">
                    {issue.title}
                  </span>
                </div>

                {issue.segment_id && (
                  <button
                    type="button"
                    onClick={() => onJumpToSegment(issue.segment_id!)}
                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-muted hover:bg-muted/80 text-[10px] font-medium text-foreground shrink-0 cursor-pointer"
                    title="Jump to this line in Studio"
                  >
                    <span>Jump</span>
                    <RiArrowRightUpLine className="h-3 w-3" />
                  </button>
                )}
              </div>
              <p className="text-[11px] text-muted-foreground leading-relaxed pl-5">
                {issue.detail}
              </p>
            </div>
          ))}
        </div>
      )}

      {/* ACX Mastering-First Policy Note */}
      <div className="rounded-lg border border-border/60 bg-muted/20 px-3 py-2 text-[10px] text-muted-foreground space-y-1">
        <div className="font-semibold text-foreground/80">
          ACX Mastering Target: {report.mastering_policy.acx_rms_target_min_dbfs} to{" "}
          {report.mastering_policy.acx_rms_target_max_dbfs} dBFS RMS · Peak ≤{" "}
          {report.mastering_policy.acx_true_peak_ceiling_dbfs} dBFS
        </div>
        <p>{report.mastering_policy.neural_sr_notice}</p>
      </div>
    </div>
  );
}
