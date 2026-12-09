import { useState } from "react";
import {
  RiAlertLine,
  RiArrowRightUpLine,
  RiCheckLine,
  RiCloseCircleLine,
  RiEyeOffLine,
  RiInformationLine,
  RiLoader4Line,
  RiRefreshLine,
  RiSparkling2Line,
  RiUserSharedLine,
} from "@remixicon/react";
import type { ContinuityIssue } from "@novelova/shared-types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

interface ContinuityIssueCardProps {
  issue: ContinuityIssue;
  onResolve: (issue: ContinuityIssue, applyAction: boolean) => Promise<void>;
  onDismiss: (issue: ContinuityIssue) => Promise<void>;
  onReopen: (issue: ContinuityIssue) => Promise<void>;
  onJumpToChapter?: (chapterId: string, segmentId?: string | null) => void;
}

const CATEGORY_LABELS: Record<string, string> = {
  identity: "Identity",
  gender: "Gender",
  attribution: "Attribution",
  relationship: "Relationship",
};

const VERDICT_META: Record<string, { label: string; className: string }> = {
  confirmed: {
    label: "AI Confirmed",
    className:
      "bg-rose-500/10 text-rose-700 dark:text-rose-300 border-rose-500/20",
  },
  plot_event: {
    label: "Likely Plot Event",
    className:
      "bg-sky-500/10 text-sky-700 dark:text-sky-300 border-sky-500/20",
  },
  false_positive: {
    label: "Likely False Positive",
    className:
      "bg-neutral-500/10 text-neutral-600 dark:text-neutral-300 border-neutral-500/20",
  },
};

export function ContinuityIssueCard({
  issue,
  onResolve,
  onDismiss,
  onReopen,
  onJumpToChapter,
}: ContinuityIssueCardProps) {
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(issue.severity === "error");

  const severityStyles =
    issue.severity === "error"
      ? {
          icon: RiCloseCircleLine,
          badge: "bg-rose-500/10 text-rose-700 dark:text-rose-300 border-rose-500/25",
          border: "border-rose-500/25 dark:border-rose-500/20",
        }
      : issue.severity === "warning"
        ? {
            icon: RiAlertLine,
            badge: "bg-amber-500/10 text-amber-700 dark:text-amber-300 border-amber-500/25",
            border: "border-border",
          }
        : {
            icon: RiInformationLine,
            badge: "bg-sky-500/10 text-sky-700 dark:text-sky-300 border-sky-500/25",
            border: "border-border",
          };

  const SevIcon = severityStyles.icon;
  const verdictMeta = VERDICT_META[issue.llm_verdict];
  const suggestedAction = issue.suggested_action_json;
  const hasExecutableAction =
    Boolean(suggestedAction) && suggestedAction?.type !== "manual_review";

  const handleAction = async (key: string, fn: () => Promise<void>) => {
    setBusyAction(key);
    try {
      await fn();
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div
      className={cn(
        "rounded-xl border bg-card p-4 transition-colors space-y-3",
        severityStyles.border,
        issue.status !== "open" && "opacity-75",
      )}
    >
      {/* Top Row: Badges + Title */}
      <div className="flex items-start justify-between gap-3">
        <div className="space-y-1.5 min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={cn(
                "inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium border capitalize",
                severityStyles.badge,
              )}
            >
              <SevIcon className="h-3 w-3 shrink-0" />
              {issue.severity}
            </span>
            <Badge variant="secondary" className="text-[11px] font-medium">
              {CATEGORY_LABELS[issue.category] || issue.category}
            </Badge>
            {issue.chapter_number != null && (
              <Badge variant="outline" className="text-[11px] tabular-nums">
                Ch. {issue.chapter_number}
              </Badge>
            )}
            {verdictMeta && (
              <span
                className={cn(
                  "inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium border",
                  verdictMeta.className,
                )}
              >
                <RiSparkling2Line className="h-3 w-3 shrink-0" />
                {verdictMeta.label}
                {issue.llm_confidence != null
                  ? ` · ${Math.round(issue.llm_confidence * 100)}%`
                  : ""}
              </span>
            )}
            <span className="text-[10px] font-mono text-muted-foreground">
              {issue.rule_code}
            </span>
          </div>

          <h4 className="text-sm font-semibold text-foreground leading-snug">
            {issue.title}
          </h4>
          <p className="text-xs text-muted-foreground leading-relaxed">
            {issue.description}
          </p>

          {issue.llm_rationale && (
            <div className="mt-1.5 rounded-lg bg-secondary/50 border border-border/70 px-3 py-2 text-xs text-foreground/90 flex items-start gap-2">
              <RiSparkling2Line className="h-3.5 w-3.5 text-muted-foreground shrink-0 mt-0.5" />
              <span>{issue.llm_rationale}</span>
            </div>
          )}
        </div>

        {issue.evidence_json && issue.evidence_json.length > 0 && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-xs text-muted-foreground shrink-0"
            onClick={() => setExpanded((prev) => !prev)}
          >
            {expanded ? "Hide evidence" : `Evidence (${issue.evidence_json.length})`}
          </Button>
        )}
      </div>

      {/* Evidence Excerpts */}
      {expanded && issue.evidence_json && issue.evidence_json.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 pt-1">
          {issue.evidence_json.map((ex, i) => (
            <div
              key={`${issue.id}-ev-${i}`}
              className="rounded-lg border border-border/80 bg-muted/30 p-3 space-y-1.5 text-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-foreground truncate">
                  {ex.label ||
                    (ex.chapter_number != null
                      ? `Chapter ${ex.chapter_number}`
                      : "Evidence")}
                </span>
                {ex.chapter_id && onJumpToChapter && (
                  <button
                    type="button"
                    onClick={() => onJumpToChapter(ex.chapter_id!, ex.segment_id)}
                    className="inline-flex items-center gap-0.5 text-[11px] font-medium text-primary hover:underline cursor-pointer shrink-0"
                  >
                    <span>Jump</span>
                    <RiArrowRightUpLine className="h-3 w-3" />
                  </button>
                )}
              </div>

              {ex.context_before && ex.context_before.length > 0 && (
                <div className="text-[11px] text-muted-foreground/80 line-clamp-2">
                  {ex.context_before[ex.context_before.length - 1]}
                </div>
              )}
              <div className="rounded-md bg-background/90 border border-border/60 px-2.5 py-1.5 text-foreground leading-relaxed">
                {ex.speaker && (
                  <span className="font-semibold mr-1.5">{ex.speaker}:</span>
                )}
                <span>{ex.text}</span>
              </div>
              {ex.context_after && ex.context_after.length > 0 && (
                <div className="text-[11px] text-muted-foreground/80 line-clamp-2">
                  {ex.context_after[0]}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      {/* Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border/60">
        <div className="flex flex-wrap items-center gap-2">
          {issue.status === "open" ? (
            <>
              {hasExecutableAction && suggestedAction && (
                <Button
                  type="button"
                  size="sm"
                  disabled={busyAction !== null}
                  onClick={() =>
                    handleAction("apply", () => onResolve(issue, true))
                  }
                  className="h-7 px-2.5 text-xs gap-1.5"
                >
                  {busyAction === "apply" ? (
                    <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RiUserSharedLine className="h-3.5 w-3.5" />
                  )}
                  <span>{suggestedAction.label}</span>
                </Button>
              )}

              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busyAction !== null}
                onClick={() =>
                  handleAction("resolve", () => onResolve(issue, false))
                }
                className="h-7 px-2.5 text-xs gap-1"
              >
                {busyAction === "resolve" ? (
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RiCheckLine className="h-3.5 w-3.5" />
                )}
                <span>Mark Resolved</span>
              </Button>

              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={busyAction !== null}
                onClick={() => handleAction("dismiss", () => onDismiss(issue))}
                className="h-7 px-2.5 text-xs gap-1 text-muted-foreground hover:text-foreground"
              >
                {busyAction === "dismiss" ? (
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RiEyeOffLine className="h-3.5 w-3.5" />
                )}
                <span>Dismiss (Intentional)</span>
              </Button>
            </>
          ) : (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <span className="capitalize font-medium text-foreground">
                {issue.status}
              </span>
              {issue.resolution_note && (
                <span className="truncate max-w-md">— {issue.resolution_note}</span>
              )}
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busyAction !== null}
                onClick={() => handleAction("reopen", () => onReopen(issue))}
                className="h-7 px-2.5 text-xs gap-1"
              >
                {busyAction === "reopen" ? (
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RiRefreshLine className="h-3.5 w-3.5" />
                )}
                <span>Reopen</span>
              </Button>
            </div>
          )}
        </div>

        {issue.chapter_id && onJumpToChapter && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => onJumpToChapter(issue.chapter_id!, issue.segment_id)}
            className="h-7 px-2 text-xs gap-1 text-muted-foreground hover:text-foreground"
          >
            <span>Open Ch. {issue.chapter_number ?? ""}</span>
            <RiArrowRightUpLine className="h-3.5 w-3.5" />
          </Button>
        )}
      </div>
    </div>
  );
}
