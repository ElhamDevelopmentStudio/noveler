import { useState, useMemo } from "react";
import {
  RiHistoryLine,
  RiAlertLine,
  RiStopLine,
  RiDownloadLine,
  RiFileCopyLine,
  RiCheckDoubleLine,
  RiSearchLine,
  RiSparklingLine,
} from "@remixicon/react";
import type { TaggingJob, TaggingJobScope } from "@novelova/shared-types";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { CharacterAvatar } from "@/components/ui/character-avatar";
import { cn } from "@/lib/utils";

interface TaggingHistoryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  jobs: TaggingJob[];
  currentJob?: TaggingJob | null;
  onRetag?: () => void;
}

function formatUsd(amount?: number | null): string {
  const val = amount || 0;
  if (val === 0) return "$0.00";
  if (val < 0.01) return `$${val.toFixed(4)}`;
  return `$${val.toFixed(2)}`;
}

function formatCompact(n?: number | null): string {
  const val = n || 0;
  if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(1)}M`;
  if (val >= 1_000) return `${(val / 1_000).toFixed(1)}k`;
  return val.toLocaleString();
}

function formatDuration(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return "0s";
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.round(seconds % 60);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function formatRunDate(dateStr?: string | null): string {
  if (!dateStr) return "Unknown";
  const d = new Date(dateStr);
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
}

function getScopeLabel(scope?: TaggingJobScope | null, totalChapters?: number): string {
  return scope?.label || (totalChapters === 1 ? "Single Chapter" : "Full Novel");
}

export function TaggingHistoryDialog({
  open,
  onOpenChange,
  jobs,
  currentJob,
  onRetag,
}: TaggingHistoryDialogProps) {
  const allJobs = useMemo(() => {
    const list = [...jobs];
    if (currentJob && !list.some((j) => j.id === currentJob.id)) {
      list.unshift(currentJob);
    }
    return list.sort(
      (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
    );
  }, [jobs, currentJob]);

  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<"overview" | "usage" | "json">("overview");
  const [copiedJson, setCopiedJson] = useState(false);
  const [characterSearch, setCharacterSearch] = useState("");
  const [genderFilter, setGenderFilter] = useState<"all" | "male" | "female" | "neutral">("all");

  const activeJob = useMemo(() => {
    if (!allJobs.length) return null;
    if (selectedJobId) {
      const found = allJobs.find((j) => j.id === selectedJobId);
      if (found) return found;
    }
    return allJobs[0];
  }, [allJobs, selectedJobId]);

  const lifetimeMetrics = useMemo(() => {
    let totalCost = 0;
    let totalTokens = 0;
    for (const j of allJobs) {
      if (j.llm_report) {
        totalCost += j.llm_report.cost?.estimated_cost_usd || 0;
        totalTokens += j.llm_report.tokens?.total_tokens || 0;
      }
    }
    return { totalCost, totalTokens };
  }, [allJobs]);

  const report = activeJob?.llm_report;

  const totalCharactersDetected = report?.breakdown?.characters_synced?.length || 0;

  const sortedCharacters = useMemo(() => {
    if (!report?.breakdown?.characters_synced) return [];
    const list = [...report.breakdown.characters_synced].sort(
      (a, b) => (b.lines || 0) - (a.lines || 0),
    );
    const q = characterSearch.toLowerCase().trim();
    return list.filter((char) => {
      const matchesSearch = !q || char.name.toLowerCase().includes(q);
      const matchesGender =
        genderFilter === "all" || char.gender.toLowerCase() === genderFilter;
      return matchesSearch && matchesGender;
    });
  }, [report, characterSearch, genderFilter]);

  const totalDialogue = report?.breakdown?.dialogue_segments || 1;
  const cacheHitPct = report?.tokens?.prompt_tokens
    ? Math.round(((report.tokens.cache_hit_tokens || 0) / report.tokens.prompt_tokens) * 100)
    : 0;

  const handleDownloadReport = (jobToDownload: TaggingJob) => {
    if (!jobToDownload.llm_report) return;
    const blob = new Blob([JSON.stringify(jobToDownload.llm_report, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `novelova_speaker_detection_${jobToDownload.id.slice(0, 8)}.json`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const handleCopyRawJson = () => {
    if (!activeJob?.llm_report) return;
    navigator.clipboard.writeText(JSON.stringify(activeJob.llm_report, null, 2));
    setCopiedJson(true);
    setTimeout(() => setCopiedJson(false), 1800);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[94vw] max-w-5xl h-[82vh] max-h-[760px] p-0 flex flex-col gap-0 overflow-hidden bg-background text-foreground border border-border shadow-2xl rounded-xl">
        {/* Single Minimal Top Bar */}
        <div className="h-13 px-5 border-b border-border flex items-center justify-between gap-4 shrink-0 pr-12">
          <div className="flex items-center gap-2.5 min-w-0">
            <DialogTitle className="font-display text-sm font-semibold text-foreground tracking-tight truncate">
              Speaker Detection History
            </DialogTitle>
            <DialogDescription className="sr-only">
              Inspect past speaker detection runs, detected cast, and usage costs.
            </DialogDescription>
            {allJobs.length > 0 && (
              <span className="text-xs text-muted-foreground tabular-nums hidden sm:inline">
                {allJobs.length} {allJobs.length === 1 ? "run" : "runs"} ·{" "}
                {formatUsd(lifetimeMetrics.totalCost)} total
              </span>
            )}
          </div>

          {report && activeJob && (
            <div className="flex items-center gap-1 shrink-0">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={handleCopyRawJson}
                className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground gap-1.5"
                title="Copy JSON report"
              >
                {copiedJson ? (
                  <>
                    <RiCheckDoubleLine className="h-3.5 w-3.5 text-emerald-500" aria-hidden="true" />
                    <span className="text-emerald-600 dark:text-emerald-400">Copied</span>
                  </>
                ) : (
                  <>
                    <RiFileCopyLine className="h-3.5 w-3.5" aria-hidden="true" />
                    <span className="hidden sm:inline">Copy JSON</span>
                  </>
                )}
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => handleDownloadReport(activeJob)}
                className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground gap-1.5"
                title="Export JSON report"
              >
                <RiDownloadLine className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">Export</span>
              </Button>
            </div>
          )}
        </div>

        {/* Body */}
        {allJobs.length === 0 ? (
          <div className="flex-1 flex flex-col items-center justify-center p-10 text-center space-y-3">
            <RiHistoryLine className="h-6 w-6 text-muted-foreground/60" aria-hidden="true" />
            <div className="space-y-1 max-w-xs">
              <h4 className="text-sm font-medium text-foreground">No detection runs yet</h4>
              <p className="text-xs text-muted-foreground leading-relaxed">
                Run speaker detection to inspect discovered cast members and usage costs here.
              </p>
            </div>
            {onRetag && (
              <Button
                type="button"
                size="sm"
                onClick={() => {
                  onOpenChange(false);
                  onRetag();
                }}
                className="mt-1 h-8 px-3.5 text-xs gap-1.5"
              >
                <RiSparklingLine className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Detect Speakers</span>
              </Button>
            )}
          </div>
        ) : (
          <div className="flex-1 flex flex-col md:flex-row min-h-0 overflow-hidden">
            {/* Flat Left Rail — Zero Boxed Cards */}
            <aside
              aria-label="Past runs"
              className="w-full md:w-60 lg:w-64 border-b md:border-b-0 md:border-r border-border bg-muted/25 flex flex-col shrink-0 max-h-40 md:max-h-none overflow-y-auto"
            >
              <div className="p-2 space-y-0.5">
                {allJobs.map((job, idx) => {
                  const isSelected = activeJob?.id === job.id;
                  const runNum = allJobs.length - idx;
                  const jr = job.llm_report;
                  const isCompleted = job.status === "completed";
                  const isRunning = job.status === "running" || job.status === "pending";
                  const isFailed = job.status === "failed";

                  return (
                    <button
                      key={job.id}
                      type="button"
                      onClick={() => setSelectedJobId(job.id)}
                      aria-current={isSelected ? "true" : undefined}
                      className={cn(
                        "w-full text-left px-3 py-2.5 rounded-lg transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        isSelected
                          ? "bg-card text-foreground shadow-2xs ring-1 ring-border"
                          : "text-muted-foreground hover:bg-muted/60 hover:text-foreground",
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={cn(
                            "text-xs truncate",
                            isSelected ? "font-semibold text-foreground" : "font-medium",
                          )}
                        >
                          {getScopeLabel(job.target_scope, job.total_chapters)}
                        </span>
                        <span
                          className={cn(
                            "h-1.5 w-1.5 rounded-full shrink-0",
                            isCompleted
                              ? "bg-emerald-500"
                              : isRunning
                                ? "bg-blue-500 animate-pulse"
                                : isFailed
                                  ? "bg-destructive"
                                  : "bg-amber-500",
                          )}
                          title={job.status}
                        />
                      </div>

                      <div className="mt-1 flex items-center justify-between text-[11px] text-muted-foreground tabular-nums">
                        <span className="truncate">
                          {formatRunDate(job.started_at || job.created_at)}
                        </span>
                        <span className="shrink-0 ml-2">
                          {jr?.cost ? formatUsd(jr.cost.estimated_cost_usd) : `#${runNum}`}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </aside>

            {/* Right Detail Canvas */}
            {activeJob && (
              <div className="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden bg-background">
                {/* Combined Run Context + View Switcher (1 bar instead of 2) */}
                <div className="px-6 py-3 border-b border-border flex flex-wrap items-center justify-between gap-3 shrink-0">
                  <div className="flex items-center gap-2 min-w-0 text-xs">
                    <span className="font-semibold text-foreground truncate">
                      {getScopeLabel(activeJob.target_scope, activeJob.total_chapters)}
                    </span>
                    <span className="text-muted-foreground/40">·</span>
                    <span className="text-muted-foreground tabular-nums shrink-0">
                      {formatRunDate(activeJob.started_at || activeJob.created_at)}
                    </span>
                    {report?.duration_seconds ? (
                      <>
                        <span className="text-muted-foreground/40 hidden sm:inline">·</span>
                        <span className="text-muted-foreground tabular-nums hidden sm:inline">
                          {formatDuration(report.duration_seconds)}
                        </span>
                      </>
                    ) : null}
                  </div>

                  {/* Compact Segmented View Switcher */}
                  <div
                    role="tablist"
                    aria-label="Run details view"
                    className="inline-flex items-center p-0.5 rounded-lg bg-muted border border-border/60 text-[11px] font-medium shrink-0"
                  >
                    {(
                      [
                        { id: "overview", label: "Overview" },
                        { id: "usage", label: "Usage & Cost" },
                        { id: "json", label: "Raw JSON" },
                      ] as const
                    ).map((tab) => {
                      const selected = activeTab === tab.id;
                      return (
                        <button
                          key={tab.id}
                          type="button"
                          role="tab"
                          aria-selected={selected}
                          onClick={() => setActiveTab(tab.id)}
                          className={cn(
                            "px-2.5 py-1 rounded-md transition-colors cursor-pointer",
                            selected
                              ? "bg-card text-foreground shadow-2xs"
                              : "text-muted-foreground hover:text-foreground",
                          )}
                        >
                          {tab.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Inline Status Alert (Only when failed or cancelled) */}
                {activeJob.status === "failed" && (
                  <div
                    role="alert"
                    className="px-6 py-2.5 border-b border-destructive/20 bg-destructive/5 text-destructive text-xs flex items-center gap-2 shrink-0"
                  >
                    <RiAlertLine className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="truncate">
                      <strong>Run failed:</strong>{" "}
                      {activeJob.error_message || activeJob.current_step || "Unexpected error"}
                    </span>
                  </div>
                )}

                {activeJob.status === "cancelled" && (
                  <div className="px-6 py-2.5 border-b border-amber-500/20 bg-amber-500/5 text-amber-700 dark:text-amber-300 text-xs flex items-center gap-2 shrink-0">
                    <RiStopLine className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="truncate">
                      Stopped early after {activeJob.processed_segments.toLocaleString()} lines.
                    </span>
                  </div>
                )}

                {/* TAB 1: OVERVIEW (Flat Metric Strip + Flat Hairline Cast Table) */}
                {activeTab === "overview" && (
                  <div className="flex-1 flex flex-col min-h-0 overflow-hidden">
                    {/* Flat Hairline Metric Strip — Zero Nested Cards */}
                    <div className="grid grid-cols-2 sm:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-border border-b border-border shrink-0">
                      <div className="px-6 py-4">
                        <div className="text-[11px] text-muted-foreground">Dialogue</div>
                        <div className="mt-1 text-xl font-semibold tracking-tight text-foreground tabular-nums">
                          {(
                            report?.breakdown?.dialogue_segments ?? activeJob.processed_segments
                          ).toLocaleString()}
                        </div>
                        <div className="mt-0.5 text-[11px] text-muted-foreground tabular-nums">
                          {report?.breakdown?.total_segments
                            ? `${Math.round(
                                (report.breakdown.dialogue_segments /
                                  report.breakdown.total_segments) *
                                  100,
                              )}% of script`
                            : `${activeJob.total_chapters.toLocaleString()} chapters`}
                        </div>
                      </div>

                      <div className="px-6 py-4">
                        <div className="text-[11px] text-muted-foreground">Narration</div>
                        <div className="mt-1 text-xl font-semibold tracking-tight text-foreground tabular-nums">
                          {(report?.breakdown?.narration_segments || 0).toLocaleString()}
                        </div>
                        <div className="mt-0.5 text-[11px] text-muted-foreground">
                          Skipped AI
                        </div>
                      </div>

                      <div className="px-6 py-4">
                        <div className="text-[11px] text-muted-foreground">Cache hit</div>
                        <div className="mt-1 text-xl font-semibold tracking-tight text-emerald-600 dark:text-emerald-400 tabular-nums">
                          {cacheHitPct}%
                        </div>
                        <div className="mt-0.5 text-[11px] text-muted-foreground tabular-nums">
                          {formatCompact(report?.tokens?.cache_hit_tokens)} tokens
                        </div>
                      </div>

                      <div
                        className="px-6 py-4"
                        title={
                          report?.cost?.estimated_cost_usd
                            ? `Exact estimate: $${report.cost.estimated_cost_usd.toFixed(4)} USD`
                            : undefined
                        }
                      >
                        <div className="text-[11px] text-muted-foreground">Cost</div>
                        <div className="mt-1 text-xl font-semibold tracking-tight text-foreground tabular-nums">
                          {formatUsd(report?.cost?.estimated_cost_usd)}
                        </div>
                        <div className="mt-0.5 text-[11px] text-muted-foreground tabular-nums">
                          {(report?.total_api_calls || 0).toLocaleString()} requests
                        </div>
                      </div>
                    </div>

                    {/* Cast Toolbar */}
                    <div className="px-6 py-3 border-b border-border flex flex-wrap items-center justify-between gap-2.5 shrink-0">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold text-foreground">
                          Detected Cast
                        </span>
                        <span className="text-xs text-muted-foreground tabular-nums">
                          {sortedCharacters.length === totalCharactersDetected
                            ? totalCharactersDetected.toLocaleString()
                            : `${sortedCharacters.length.toLocaleString()} / ${totalCharactersDetected.toLocaleString()}`}
                        </span>
                      </div>

                      <div className="flex items-center gap-2">
                        <div
                          role="group"
                          aria-label="Filter by gender"
                          className="inline-flex items-center p-0.5 rounded-lg bg-muted/70 text-[11px]"
                        >
                          {(["all", "male", "female", "neutral"] as const).map((g) => (
                            <button
                              key={g}
                              type="button"
                              aria-pressed={genderFilter === g}
                              onClick={() => setGenderFilter(g)}
                              className={cn(
                                "px-2 py-0.5 rounded-md capitalize transition-colors cursor-pointer",
                                genderFilter === g
                                  ? "bg-card text-foreground font-medium shadow-2xs"
                                  : "text-muted-foreground hover:text-foreground",
                              )}
                            >
                              {g}
                            </button>
                          ))}
                        </div>

                        <div className="relative">
                          <RiSearchLine
                            className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none"
                            aria-hidden="true"
                          />
                          <input
                            type="search"
                            aria-label="Search detected speakers"
                            value={characterSearch}
                            onChange={(e) => setCharacterSearch(e.target.value)}
                            placeholder="Filter speakers…"
                            className="h-7 pl-8 pr-2.5 rounded-lg border border-border bg-card text-xs text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring w-36 sm:w-44"
                          />
                        </div>
                      </div>
                    </div>

                    {/* Flat Hairline Cast Table (Zero card clutter, effortless vertical scanning) */}
                    <div className="flex-1 min-h-0 overflow-y-auto">
                      {sortedCharacters.length === 0 ? (
                        <div className="py-14 text-center text-xs text-muted-foreground">
                          {totalCharactersDetected === 0
                            ? "No speakers were recorded for this run."
                            : "No speakers match your filter."}
                        </div>
                      ) : (
                        <div className="divide-y divide-border/60">
                          {sortedCharacters.map((char) => {
                            const sharePct = Math.round(
                              ((char.lines || 0) / totalDialogue) * 100,
                            );

                            return (
                              <div
                                key={char.name}
                                className="px-6 py-2.5 flex items-center justify-between gap-4 hover:bg-muted/35 transition-colors [content-visibility:auto] [contain-intrinsic-size:auto_44px]"
                              >
                                <div className="flex items-center gap-3 min-w-0 flex-1">
                                  <CharacterAvatar
                                    name={char.name}
                                    gender={char.gender}
                                    className="h-6 w-6 rounded-full shrink-0"
                                  />
                                  <span className="text-[13px] font-medium text-foreground truncate">
                                    {char.name}
                                  </span>
                                </div>

                                <span className="text-xs text-muted-foreground capitalize w-16 shrink-0 hidden sm:inline">
                                  {char.gender}
                                </span>

                                <span className="text-xs font-medium text-foreground tabular-nums w-20 text-right shrink-0">
                                  {(char.lines || 0).toLocaleString()}
                                  <span className="text-muted-foreground font-normal ml-1">
                                    {char.lines === 1 ? "line" : "lines"}
                                  </span>
                                </span>

                                <div className="flex items-center gap-2 w-24 justify-end shrink-0">
                                  <div className="w-14 h-1 rounded-full bg-muted overflow-hidden">
                                    <div
                                      className="h-full bg-foreground/75 rounded-full"
                                      style={{
                                        width: `${Math.min(100, Math.max(3, sharePct))}%`,
                                      }}
                                    />
                                  </div>
                                  <span className="text-[11px] font-mono text-muted-foreground tabular-nums w-7 text-right">
                                    {sharePct}%
                                  </span>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {/* TAB 2: USAGE & COST */}
                {activeTab === "usage" && (
                  <div className="flex-1 min-h-0 overflow-y-auto px-6 py-5 space-y-6">
                    {report ? (
                      <>
                        {/* Token Breakdown */}
                        <section className="space-y-3">
                          <div className="flex items-baseline justify-between">
                            <div>
                              <h4 className="text-xs font-semibold text-foreground">
                                Token Breakdown
                              </h4>
                              <p className="text-[11px] text-muted-foreground mt-0.5">
                                Shared character context stays cached across chapters to lower input cost.
                              </p>
                            </div>
                            <span className="text-xs font-medium text-emerald-600 dark:text-emerald-400 tabular-nums">
                              {cacheHitPct}% cached
                            </span>
                          </div>

                          <div className="h-2 rounded-full bg-muted overflow-hidden flex">
                            <div
                              className="bg-emerald-500 h-full"
                              style={{
                                width: `${
                                  report.tokens?.total_tokens
                                    ? ((report.tokens.cache_hit_tokens || 0) /
                                        report.tokens.total_tokens) *
                                      100
                                    : 0
                                }%`,
                              }}
                            />
                            <div
                              className="bg-blue-500 h-full"
                              style={{
                                width: `${
                                  report.tokens?.total_tokens
                                    ? ((report.tokens.cache_miss_tokens || 0) /
                                        report.tokens.total_tokens) *
                                      100
                                    : 0
                                }%`,
                              }}
                            />
                            <div
                              className="bg-violet-500 h-full"
                              style={{
                                width: `${
                                  report.tokens?.total_tokens
                                    ? ((report.tokens.completion_tokens || 0) /
                                        report.tokens.total_tokens) *
                                      100
                                    : 0
                                }%`,
                              }}
                            />
                          </div>

                          <div className="grid grid-cols-3 gap-4 pt-1 border-b border-border pb-5">
                            <div>
                              <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                                <span className="h-2 w-2 rounded-full bg-emerald-500" aria-hidden="true" />
                                <span>Cached input</span>
                              </div>
                              <div className="mt-1 text-base font-semibold text-foreground tabular-nums">
                                {formatCompact(report.tokens?.cache_hit_tokens)}
                              </div>
                            </div>
                            <div>
                              <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                                <span className="h-2 w-2 rounded-full bg-blue-500" aria-hidden="true" />
                                <span>Uncached input</span>
                              </div>
                              <div className="mt-1 text-base font-semibold text-foreground tabular-nums">
                                {formatCompact(report.tokens?.cache_miss_tokens)}
                              </div>
                            </div>
                            <div>
                              <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                                <span className="h-2 w-2 rounded-full bg-violet-500" aria-hidden="true" />
                                <span>Output</span>
                              </div>
                              <div className="mt-1 text-base font-semibold text-foreground tabular-nums">
                                {formatCompact(report.tokens?.completion_tokens)}
                              </div>
                            </div>
                          </div>
                        </section>

                        {/* Flat Key-Value Specs List */}
                        <section className="divide-y divide-border/70 text-xs">
                          {[
                            { label: "Model", value: report.model || "—", mono: true },
                            {
                              label: "Duration",
                              value: formatDuration(report.duration_seconds),
                            },
                            {
                              label: "Throughput",
                              value: report.duration_seconds
                                ? `${(
                                    (report.breakdown?.total_segments || 0) /
                                    report.duration_seconds
                                  ).toFixed(1)} lines / sec`
                                : "—",
                            },
                            {
                              label: "API requests",
                              value: (report.total_api_calls || 0).toLocaleString(),
                            },
                            {
                              label: "Estimated cost",
                              value: `$${(report.cost?.estimated_cost_usd || 0).toFixed(4)} USD`,
                            },
                            {
                              label: "Account balance",
                              value: report.account?.balance_remaining
                                ? `$${report.account.balance_remaining} ${report.account.currency}`
                                : "Active",
                            },
                          ].map((row) => (
                            <div
                              key={row.label}
                              className="py-2.5 flex items-center justify-between gap-4"
                            >
                              <span className="text-muted-foreground">{row.label}</span>
                              <span
                                className={cn(
                                  "font-medium text-foreground tabular-nums",
                                  row.mono && "font-mono text-[11px]",
                                )}
                              >
                                {row.value}
                              </span>
                            </div>
                          ))}
                        </section>
                      </>
                    ) : (
                      <div className="py-14 text-center text-xs text-muted-foreground">
                        No usage report is available for this run.
                      </div>
                    )}
                  </div>
                )}

                {/* TAB 3: RAW JSON */}
                {activeTab === "json" && (
                  <div className="flex-1 min-h-0 overflow-y-auto p-6">
                    {report ? (
                      <pre className="p-4 rounded-lg bg-muted/40 text-foreground font-mono text-[11px] leading-relaxed overflow-x-auto border border-border">
                        {JSON.stringify(report, null, 2)}
                      </pre>
                    ) : (
                      <div className="py-14 text-center text-xs text-muted-foreground">
                        No JSON report was saved for this run.
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
