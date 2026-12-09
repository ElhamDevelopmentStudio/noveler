import { useState } from "react";
import useSWR from "swr";
import { toast } from "sonner";
import {
  RiBookReadLine,
  RiLoader4Line,
  RiPlayLine,
  RiShieldCheckLine,
  RiSparkling2Line,
  RiStopCircleLine,
} from "@remixicon/react";
import type {
  ContinuityAuditMode,
  ContinuityAuditRun,
  ContinuityIssue,
  ContinuityIssueListResponse,
} from "@novelova/shared-types";
import {
  cancelContinuityAudit,
  dismissContinuityIssue,
  getLatestContinuityAudit,
  listContinuityIssues,
  reopenContinuityIssue,
  resolveContinuityIssue,
  startContinuityAudit,
} from "@/services/continuity";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ScrollFade } from "@/components/ui/scroll-fade";
import { ContinuityIssueCard } from "./continuity-issue-card";
import { ContinuityFactsDrawer } from "./continuity-facts-drawer";

interface WorkspaceContinuityViewProps {
  projectId: string;
  onRefreshWorkspace: () => void;
  onJumpToChapter: (chapterId: string, segmentId?: string | null) => void;
}

const MODE_OPTIONS: {
  id: ContinuityAuditMode;
  label: string;
  costHint: string;
  desc: string;
}[] = [
  {
    id: "deterministic",
    label: "Fast Scan",
    costHint: "Free · $0",
    desc: "Instant offline SQL & graph checks for identity splits, gender flips, dialogue parity, and dossier conflicts.",
  },
  {
    id: "hybrid",
    label: "Hybrid AI Verify",
    costHint: "~$0.01–$0.05 / 100 ch",
    desc: "Fast Scan + targeted AI verification on ambiguous flags to filter out plot twists, disguises, and flashbacks.",
  },
  {
    id: "deep",
    label: "Deep Relationship Audit",
    costHint: "~$0.05–$0.15 / 100 ch",
    desc: "Extracts per-chapter relationship & identity facts into the Fact Ledger, then runs full cross-chapter verification.",
  },
];

const CATEGORY_TABS = [
  { id: "all", label: "All" },
  { id: "identity", label: "Identity" },
  { id: "gender", label: "Gender" },
  { id: "attribution", label: "Attribution" },
  { id: "relationship", label: "Relationships" },
];

const STATUS_TABS = [
  { id: "open", label: "Open" },
  { id: "resolved", label: "Resolved" },
  { id: "dismissed", label: "Dismissed" },
];

export function WorkspaceContinuityView({
  projectId,
  onRefreshWorkspace,
  onJumpToChapter,
}: WorkspaceContinuityViewProps) {
  const [selectedMode, setSelectedMode] =
    useState<ContinuityAuditMode>("deterministic");
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("open");
  const [isStarting, setIsStarting] = useState(false);
  const [factsOpen, setFactsOpen] = useState(false);

  const {
    data: latestRun,
    mutate: mutateRun,
  } = useSWR<ContinuityAuditRun | null>(
    projectId ? `/projects/${projectId}/continuity/audit/latest` : null,
    () => getLatestContinuityAudit(projectId),
    {
      refreshInterval: (run) =>
        run && (run.status === "pending" || run.status === "running")
          ? 1500
          : 0,
      onSuccess: (run) => {
        if (run && run.status === "completed") {
          mutateIssues();
        }
      },
    },
  );

  const issuesKey = projectId
    ? `/projects/${projectId}/continuity/issues?status=${statusFilter}&category=${categoryFilter}`
    : null;

  const {
    data: issuesData,
    isLoading: isIssuesLoading,
    mutate: mutateIssues,
  } = useSWR<ContinuityIssueListResponse>(
    issuesKey,
    () =>
      listContinuityIssues(projectId, {
        status: statusFilter,
        category: categoryFilter === "all" ? undefined : categoryFilter,
        limit: 200,
      }),
    { revalidateOnFocus: false },
  );

  const isRunning =
    latestRun?.status === "pending" || latestRun?.status === "running";
  const counts = issuesData?.counts;
  const issues = issuesData?.items || [];

  const handleStartAudit = async () => {
    setIsStarting(true);
    try {
      const run = await startContinuityAudit(projectId, { mode: selectedMode });
      await mutateRun(run, false);
      toast.success(
        `Started ${MODE_OPTIONS.find((m) => m.id === selectedMode)?.label || selectedMode} audit.`,
      );
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Failed to start continuity audit.",
      );
    } finally {
      setIsStarting(false);
    }
  };

  const handleCancelAudit = async () => {
    if (!latestRun) return;
    try {
      const cancelled = await cancelContinuityAudit(projectId, latestRun.id);
      await mutateRun(cancelled, false);
      toast.info("Continuity audit cancelled.");
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Failed to cancel audit.",
      );
    }
  };

  const handleResolve = async (issue: ContinuityIssue, applyAction: boolean) => {
    try {
      const res = await resolveContinuityIssue(projectId, issue.id, {
        apply_suggested_action: applyAction,
      });
      toast.success(res.message);
      await mutateIssues();
      if (applyAction) {
        onRefreshWorkspace();
      }
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Failed to resolve continuity issue.",
      );
    }
  };

  const handleDismiss = async (issue: ContinuityIssue) => {
    try {
      await dismissContinuityIssue(projectId, issue.id, "Marked intentional");
      toast.success("Issue dismissed (remembered across future scans).");
      await mutateIssues();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Failed to dismiss issue.",
      );
    }
  };

  const handleReopen = async (issue: ContinuityIssue) => {
    try {
      await reopenContinuityIssue(projectId, issue.id);
      toast.success("Issue reopened.");
      await mutateIssues();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : "Failed to reopen issue.",
      );
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col bg-background overflow-hidden">
      <ScrollFade className="flex-1 min-h-0 px-6 py-6">
        <div className="max-w-5xl mx-auto space-y-6">
          {/* Header */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <RiShieldCheckLine className="h-5 w-5 text-foreground" />
                <h2 className="text-lg font-semibold tracking-tight text-foreground">
                  Cross-Chapter Continuity
                </h2>
              </div>
              <p className="text-xs text-muted-foreground">
                Detect character identity splits, gender flips, dialogue
                attribution errors, and relationship contradictions before TTS
                production.
              </p>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setFactsOpen(true)}
                className="gap-1.5 text-xs"
              >
                <RiBookReadLine className="h-3.5 w-3.5" />
                <span>Fact Ledger</span>
              </Button>

              {isRunning ? (
                <Button
                  type="button"
                  variant="destructive"
                  size="sm"
                  onClick={handleCancelAudit}
                  className="gap-1.5 text-xs"
                >
                  <RiStopCircleLine className="h-3.5 w-3.5" />
                  <span>Cancel Audit</span>
                </Button>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  disabled={isStarting}
                  onClick={handleStartAudit}
                  className="gap-1.5 text-xs"
                >
                  {isStarting ? (
                    <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RiPlayLine className="h-3.5 w-3.5" />
                  )}
                  <span>Run Continuity Audit</span>
                </Button>
              )}
            </div>
          </div>

          {/* Scan Mode Picker */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {MODE_OPTIONS.map((opt) => {
              const active = selectedMode === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  disabled={isRunning}
                  onClick={() => setSelectedMode(opt.id)}
                  className={`text-left rounded-xl border p-3.5 transition-all cursor-pointer disabled:opacity-60 ${
                    active
                      ? "border-foreground bg-secondary/40 shadow-2xs"
                      : "border-border bg-card hover:bg-secondary/20"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 mb-1">
                    <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                      {opt.id !== "deterministic" && (
                        <RiSparkling2Line className="h-3.5 w-3.5 text-muted-foreground" />
                      )}
                      {opt.label}
                    </span>
                    <Badge variant="secondary" className="text-[10px] font-mono">
                      {opt.costHint}
                    </Badge>
                  </div>
                  <p className="text-[11px] text-muted-foreground leading-relaxed">
                    {opt.desc}
                  </p>
                </button>
              );
            })}
          </div>

          {/* Live Run Progress or Last Run Telemetry */}
          {latestRun && (
            <div className="rounded-xl border border-border bg-card px-4 py-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  {isRunning && (
                    <RiLoader4Line className="h-3.5 w-3.5 animate-spin text-foreground" />
                  )}
                  <span className="font-medium text-foreground">
                    {latestRun.stage_label}
                  </span>
                  <Badge variant="outline" className="text-[10px] capitalize">
                    {latestRun.mode}
                  </Badge>
                </div>

                <div className="flex flex-wrap items-center gap-3 text-[11px] text-muted-foreground tabular-nums">
                  <span>{latestRun.chapters_scanned} ch scanned</span>
                  <span>{latestRun.segments_scanned.toLocaleString()} segments</span>
                  {latestRun.llm_usage_json?.total_tokens ? (
                    <span>
                      {latestRun.llm_usage_json.total_tokens.toLocaleString()}{" "}
                      tokens (~$
                      {(
                        latestRun.llm_usage_json.estimated_cost_usd ?? 0
                      ).toFixed(4)}
                      )
                    </span>
                  ) : null}
                </div>
              </div>

              {isRunning && (
                <div className="w-full h-1.5 rounded-full bg-secondary overflow-hidden">
                  <div
                    className="h-full bg-foreground transition-all duration-300"
                    style={{ width: `${Math.max(5, latestRun.progress_percent)}%` }}
                  />
                </div>
              )}

              {latestRun.status === "failed" && latestRun.error_message && (
                <p className="text-xs text-destructive">
                  {latestRun.error_message}
                </p>
              )}
            </div>
          )}

          {/* Summary KPI Strip */}
          {counts && (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="rounded-xl border border-border bg-card px-3.5 py-2.5">
                <div className="text-[11px] text-muted-foreground">Open Errors</div>
                <div className="text-lg font-semibold tabular-nums text-rose-600 dark:text-rose-400">
                  {counts.by_severity?.error ?? 0}
                </div>
              </div>
              <div className="rounded-xl border border-border bg-card px-3.5 py-2.5">
                <div className="text-[11px] text-muted-foreground">Open Warnings</div>
                <div className="text-lg font-semibold tabular-nums text-amber-600 dark:text-amber-400">
                  {counts.by_severity?.warning ?? 0}
                </div>
              </div>
              <div className="rounded-xl border border-border bg-card px-3.5 py-2.5">
                <div className="text-[11px] text-muted-foreground">Resolved</div>
                <div className="text-lg font-semibold tabular-nums text-emerald-600 dark:text-emerald-400">
                  {counts.resolved}
                </div>
              </div>
              <div className="rounded-xl border border-border bg-card px-3.5 py-2.5">
                <div className="text-[11px] text-muted-foreground">Dismissed</div>
                <div className="text-lg font-semibold tabular-nums text-muted-foreground">
                  {counts.dismissed}
                </div>
              </div>
            </div>
          )}

          {/* Filters */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {CATEGORY_TABS.map((cat) => {
                const count =
                  cat.id === "all"
                    ? counts?.open
                    : counts?.by_category?.[cat.id];
                return (
                  <button
                    key={cat.id}
                    type="button"
                    onClick={() => setCategoryFilter(cat.id)}
                    className={`px-3 py-1.5 rounded-full text-xs font-medium transition-colors cursor-pointer inline-flex items-center gap-1.5 ${
                      categoryFilter === cat.id
                        ? "bg-foreground text-background"
                        : "bg-secondary text-muted-foreground hover:text-foreground"
                    }`}
                  >
                    <span>{cat.label}</span>
                    {count !== undefined && count > 0 && statusFilter === "open" && (
                      <span className="text-[10px] opacity-80 tabular-nums">
                        {count}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-1 rounded-lg bg-secondary/70 p-0.5">
              {STATUS_TABS.map((st) => (
                <button
                  key={st.id}
                  type="button"
                  onClick={() => setStatusFilter(st.id)}
                  className={`px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                    statusFilter === st.id
                      ? "bg-background text-foreground shadow-2xs"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {st.label}
                </button>
              ))}
            </div>
          </div>

          {/* Issue List */}
          {isIssuesLoading ? (
            <div className="py-12 flex items-center justify-center gap-2 text-xs text-muted-foreground">
              <RiLoader4Line className="h-4 w-4 animate-spin" />
              <span>Loading continuity issues...</span>
            </div>
          ) : issues.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-border bg-card/50 py-14 px-6 text-center space-y-2">
              <RiShieldCheckLine className="h-8 w-8 mx-auto text-muted-foreground/60" />
              <p className="text-sm font-medium text-foreground">
                {latestRun
                  ? `No ${statusFilter} continuity issues in this view`
                  : "No continuity audit run yet"}
              </p>
              <p className="text-xs text-muted-foreground max-w-md mx-auto">
                {latestRun
                  ? "Everything looks clean for the selected filters."
                  : "Click Run Continuity Audit above to scan your chapters for character splits, gender flips, dialogue attribution leaks, and relationship contradictions."}
              </p>
            </div>
          ) : (
            <div className="space-y-3 pb-8">
              {issues.map((issue) => (
                <ContinuityIssueCard
                  key={issue.id}
                  issue={issue}
                  onResolve={handleResolve}
                  onDismiss={handleDismiss}
                  onReopen={handleReopen}
                  onJumpToChapter={onJumpToChapter}
                />
              ))}
            </div>
          )}
        </div>
      </ScrollFade>

      <ContinuityFactsDrawer
        projectId={projectId}
        open={factsOpen}
        onOpenChange={setFactsOpen}
      />
    </div>
  );
}
