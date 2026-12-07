import { useEffect, useRef, useState } from "react";
import {
  RiSparkling2Line,
  RiLoader4Line,
  RiCheckLine,
  RiArrowGoBackLine,
  RiRefreshLine,
  RiAlertLine,
  RiFileList3Line,
  RiCloseLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { Attachment } from "@novelova/shared-types";
import {
  cancelPreflightJob,
  getPreflightJobStatus,
  startPreflightAnalyzeJob,
  startPreflightApplyJob,
  type PreflightApplyResult,
  type PreflightCleanupPlan,
  type PreflightJobStatus,
  type PreflightReport,
} from "@/services/preflight";

interface ManuscriptPreflightPanelProps {
  originalAttachment: Attachment;
  activeAttachment: Attachment;
  onCleanedApplied: (cleaned: Attachment, result: PreflightApplyResult) => void;
  onRollbackToOriginal: () => void;
}

function formatDurationShort(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}m ${rem}s`;
}

export function ManuscriptPreflightPanel({
  originalAttachment,
  activeAttachment,
  onCleanedApplied,
  onRollbackToOriginal,
}: ManuscriptPreflightPanelProps) {
  const [report, setReport] = useState<PreflightReport | null>(null);
  const [plan, setPlan] = useState<PreflightCleanupPlan | null>(null);
  const [appliedResult, setAppliedResult] = useState<PreflightApplyResult | null>(null);
  const [activeJob, setActiveJob] = useState<PreflightJobStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showReflowPreview, setShowReflowPreview] = useState(false);

  const pollTimerRef = useRef<number | null>(null);
  const activeJobIdRef = useRef<string | null>(null);

  const isAnalyzing =
    activeJob !== null &&
    activeJob.kind === "analyze" &&
    (activeJob.status === "queued" || activeJob.status === "running");

  const isApplying =
    activeJob !== null &&
    activeJob.kind === "apply" &&
    (activeJob.status === "queued" || activeJob.status === "running");

  const isCleanedActive =
    appliedResult !== null && activeAttachment.id === appliedResult.cleaned_attachment.id;

  const stopPolling = () => {
    if (pollTimerRef.current !== null) {
      window.clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    activeJobIdRef.current = null;
  };

  useEffect(() => {
    return () => {
      stopPolling();
    };
  }, []);

  const beginPollingJob = (
    initialJob: PreflightJobStatus,
    onDone: (finalJob: PreflightJobStatus) => void,
  ) => {
    stopPolling();
    activeJobIdRef.current = initialJob.job_id;
    setActiveJob(initialJob);

    const pollOnce = async () => {
      if (activeJobIdRef.current !== initialJob.job_id) return;
      try {
        const latest = await getPreflightJobStatus(initialJob.job_id);
        if (activeJobIdRef.current !== initialJob.job_id) return;
        setActiveJob(latest);

        if (latest.status === "completed") {
          stopPolling();
          setActiveJob(null);
          onDone(latest);
        } else if (latest.status === "failed") {
          stopPolling();
          setActiveJob(null);
          setError(latest.error || "Pre-flight background job failed.");
        } else if (latest.status === "cancelled") {
          stopPolling();
          setActiveJob(null);
        }
      } catch (err) {
        // Keep polling through brief transient network hiccups unless job was explicitly stopped
        console.warn("Pre-flight poll warning:", err);
      }
    };

    pollTimerRef.current = window.setInterval(() => {
      void pollOnce();
    }, 900);
  };

  const runAnalysis = async (withAi = true) => {
    stopPolling();
    setError(null);
    try {
      const job = await startPreflightAnalyzeJob(originalAttachment.id, withAi);
      beginPollingJob(job, (finalJob) => {
        if (finalJob.report) {
          setReport(finalJob.report);
          setPlan(finalJob.report.default_plan);
        }
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Pre-flight analysis failed.";
      setError(msg);
      setActiveJob(null);
    }
  };

  useEffect(() => {
    stopPolling();
    setReport(null);
    setPlan(null);
    setAppliedResult(null);
    setActiveJob(null);
    setError(null);
    void runAnalysis(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [originalAttachment.id]);

  const handleCancelActiveJob = async () => {
    const jid = activeJobIdRef.current;
    stopPolling();
    setActiveJob(null);
    if (jid) {
      try {
        await cancelPreflightJob(jid);
      } catch {
        // best-effort cancel
      }
    }
    toast.info("Pre-flight job cancelled.");
  };

  const toggleSkipIndex = (idx: number) => {
    if (!plan) return;
    const exists = plan.skip_section_indices.includes(idx);
    setPlan({
      ...plan,
      skip_section_indices: exists
        ? plan.skip_section_indices.filter((i) => i !== idx)
        : [...plan.skip_section_indices, idx].sort((a, b) => a - b),
    });
  };

  const toggleBoilerplateRule = (ruleId: string) => {
    if (!plan) return;
    const exists = plan.enabled_boilerplate_rule_ids.includes(ruleId);
    setPlan({
      ...plan,
      enabled_boilerplate_rule_ids: exists
        ? plan.enabled_boilerplate_rule_ids.filter((id) => id !== ruleId)
        : [...plan.enabled_boilerplate_rule_ids, ruleId],
      boilerplate_rules: plan.boilerplate_rules.map((r) =>
        r.rule_id === ruleId ? { ...r, enabled: !exists } : r,
      ),
    });
  };

  const toggleDuplicateIndex = (idx: number) => {
    if (!plan) return;
    const exists = plan.drop_duplicate_indices.includes(idx);
    setPlan({
      ...plan,
      drop_duplicate_indices: exists
        ? plan.drop_duplicate_indices.filter((i) => i !== idx)
        : [...plan.drop_duplicate_indices, idx].sort((a, b) => a - b),
    });
  };

  const toggleTitleFix = (sectionIndex: number) => {
    if (!plan) return;
    setPlan({
      ...plan,
      title_fixes: plan.title_fixes.map((tf) =>
        tf.section_index === sectionIndex ? { ...tf, enabled: !tf.enabled } : tf,
      ),
    });
  };

  const handleApply = async () => {
    if (!plan) return;
    stopPolling();
    setError(null);
    try {
      const job = await startPreflightApplyJob(originalAttachment.id, plan);
      beginPollingJob(job, (finalJob) => {
        if (finalJob.apply_result) {
          setAppliedResult(finalJob.apply_result);
          onCleanedApplied(finalJob.apply_result.cleaned_attachment, finalJob.apply_result);
          toast.success(
            `Cleaned ${finalJob.apply_result.metrics.chapters_written.toLocaleString()} chapter(s) ready for TTS.`,
          );
        }
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to start cleanup job.";
      setError(msg);
      toast.error(msg);
      setActiveJob(null);
    }
  };

  const handleRollback = () => {
    setAppliedResult(null);
    onRollbackToOriginal();
    toast.info("Restored original uploaded manuscript.");
  };

  return (
    <div className="rounded-xl border border-neutral-200 dark:border-neutral-800 bg-neutral-50/60 dark:bg-neutral-900/40 p-4 space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="h-8 w-8 rounded-lg bg-neutral-900 dark:bg-neutral-100 text-white dark:text-neutral-900 flex items-center justify-center shrink-0">
            <RiSparkling2Line className="h-4 w-4" />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-neutral-900 dark:text-neutral-100">
              Manuscript Pre-Flight &amp; TTS Cleanup
            </h3>
            <p className="text-xs text-neutral-500 dark:text-neutral-400">
              Runs in the background on the full assembled file — strips front/back matter, boilerplate, duplicates &amp; footnotes, and reflows walls of text.
            </p>
          </div>
        </div>

        {isCleanedActive ? (
          <button
            type="button"
            onClick={handleRollback}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-neutral-300 dark:border-neutral-700 bg-white dark:bg-black text-xs font-medium text-neutral-700 dark:text-neutral-200 hover:bg-neutral-100 dark:hover:bg-neutral-800 transition-colors cursor-pointer shrink-0"
          >
            <RiArrowGoBackLine className="h-3.5 w-3.5" />
            Rollback to Original
          </button>
        ) : (
          <button
            type="button"
            disabled={isAnalyzing || isApplying}
            onClick={() => void runAnalysis(true)}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-neutral-200 dark:border-neutral-800 bg-white dark:bg-black text-xs font-medium text-neutral-600 dark:text-neutral-300 hover:bg-neutral-100 dark:hover:bg-neutral-800 disabled:opacity-50 transition-colors cursor-pointer shrink-0"
          >
            <RiRefreshLine className={`h-3.5 w-3.5 ${isAnalyzing ? "animate-spin" : ""}`} />
            Re-scan
          </button>
        )}
      </div>

      {/* Live Background Job Progress Bar (Analyze or Apply) */}
      {(isAnalyzing || isApplying) && activeJob && (
        <div className="rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 p-3.5 space-y-2.5">
          <div className="flex items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 min-w-0">
              <RiLoader4Line className="h-4 w-4 animate-spin text-neutral-700 dark:text-neutral-300 shrink-0" />
              <span className="font-medium text-neutral-900 dark:text-neutral-100 truncate">
                {activeJob.stage_label ||
                  (isApplying ? "Cleaning & preparing manuscript…" : "Analyzing manuscript…")}
              </span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <span className="font-mono font-semibold text-neutral-900 dark:text-neutral-100 tabular-nums">
                {activeJob.progress_percent}%
              </span>
              <button
                type="button"
                onClick={() => void handleCancelActiveJob()}
                className="p-1 rounded hover:bg-neutral-100 dark:hover:bg-neutral-800 text-neutral-400 hover:text-neutral-700 dark:hover:text-neutral-200 cursor-pointer"
                title="Cancel background job"
              >
                <RiCloseLine className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <div className="h-2 w-full rounded-full bg-neutral-100 dark:bg-neutral-800 overflow-hidden">
            <div
              className="h-full rounded-full bg-neutral-900 dark:bg-neutral-100 transition-all duration-300 ease-out"
              style={{ width: `${Math.max(4, Math.min(100, activeJob.progress_percent))}%` }}
            />
          </div>

          <div className="flex items-center justify-between text-[11px] text-neutral-500 dark:text-neutral-400 tabular-nums">
            <span>
              {activeJob.total_items > 0
                ? `${activeJob.processed_items.toLocaleString()} / ${activeJob.total_items.toLocaleString()} sections`
                : `Elapsed: ${formatDurationShort(activeJob.elapsed_seconds)}`}
            </span>
            <span>
              {activeJob.eta_seconds != null
                ? `~${formatDurationShort(activeJob.eta_seconds)} remaining`
                : `Elapsed: ${formatDurationShort(activeJob.elapsed_seconds)}`}
            </span>
          </div>
        </div>
      )}

      {error && (
        <div className="flex items-start justify-between gap-3 p-3 rounded-lg bg-destructive/10 text-destructive text-xs">
          <div className="flex items-start gap-2">
            <RiAlertLine className="h-4 w-4 shrink-0 mt-0.5" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void runAnalysis(false)}
            className="underline font-medium shrink-0 cursor-pointer"
          >
            Scan offline
          </button>
        </div>
      )}

      {isCleanedActive && appliedResult && (
        <div className="rounded-lg border border-emerald-200 dark:border-emerald-900/60 bg-emerald-50/70 dark:bg-emerald-950/30 p-3 space-y-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-emerald-800 dark:text-emerald-300">
            <RiCheckLine className="h-4 w-4" />
            <span>
              TTS-Ready Manuscript Active ({appliedResult.cleaned_attachment.filename})
            </span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] text-emerald-900/80 dark:text-emerald-200/80">
            <div>Chapters: <strong>{appliedResult.metrics.chapters_written.toLocaleString()}</strong></div>
            <div>Skipped: <strong>{appliedResult.metrics.sections_skipped}</strong></div>
            <div>Boilerplate cut: <strong>{appliedResult.metrics.boilerplate_lines_removed}</strong></div>
            <div>Reflowed ch.: <strong>{appliedResult.metrics.wall_of_text_chapters_reflowed}</strong></div>
            <div>Footnotes cut: <strong>{appliedResult.metrics.footnotes_stripped}</strong></div>
            <div>Duplicates cut: <strong>{appliedResult.metrics.duplicates_removed}</strong></div>
            <div>Titles fixed: <strong>{appliedResult.metrics.titles_fixed}</strong></div>
            <div>Words kept: <strong>{Math.round(appliedResult.metrics.word_retention_ratio * 100)}%</strong></div>
          </div>
          {appliedResult.warnings.map((w, i) => (
            <p key={i} className="text-[11px] text-amber-700 dark:text-amber-300">
              {w}
            </p>
          ))}
        </div>
      )}

      {!isAnalyzing && !isApplying && report && plan && !isCleanedActive && (
        <div className="space-y-4">
          {/* AI status & graceful fallback notice */}
          {report.ai_summary && (
            <div className="text-xs text-neutral-700 dark:text-neutral-300 bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 rounded-lg px-3 py-2">
              <span className="font-semibold">AI Inspector:</span> {report.ai_summary}
            </div>
          )}
          {report.ai_warning && (
            <div className="flex items-center justify-between gap-2 text-xs text-amber-800 dark:text-amber-300 bg-amber-50 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-900/50 rounded-lg px-3 py-2">
              <span>{report.ai_warning}</span>
              {report.ai_retryable && (
                <button
                  type="button"
                  onClick={() => void runAnalysis(true)}
                  className="font-semibold underline shrink-0 cursor-pointer"
                >
                  Retry AI
                </button>
              )}
            </div>
          )}

          {/* Compact stats bar */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
            <div className="rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 p-2.5">
              <p className="text-[11px] text-neutral-500">Format</p>
              <p className="font-semibold text-neutral-900 dark:text-neutral-100">
                {report.stats.source_format} · {report.stats.total_words.toLocaleString()} words
              </p>
            </div>
            <div className="rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 p-2.5">
              <p className="text-[11px] text-neutral-500">Clean Chapters</p>
              <p className="font-semibold text-neutral-900 dark:text-neutral-100">
                {Math.max(
                  0,
                  report.stats.total_raw_sections -
                    plan.skip_section_indices.length -
                    plan.drop_duplicate_indices.length,
                ).toLocaleString()}{" "}
                <span className="font-normal text-neutral-400">
                  / {report.stats.total_raw_sections}
                </span>
              </p>
            </div>
            <div className="rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 p-2.5">
              <p className="text-[11px] text-neutral-500">Wall-of-Text Ch.</p>
              <p className="font-semibold text-neutral-900 dark:text-neutral-100">
                {report.stats.wall_of_text_chapters_count}
              </p>
            </div>
            <div className="rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 p-2.5">
              <p className="text-[11px] text-neutral-500">Footnotes / URLs</p>
              <p className="font-semibold text-neutral-900 dark:text-neutral-100">
                {report.stats.inline_footnotes_count} / {report.stats.stray_urls_count}
              </p>
            </div>
          </div>

          {report.stats.first_chapter_title && (
            <p className="text-xs text-neutral-600 dark:text-neutral-400 flex items-center gap-1.5">
              <RiFileList3Line className="h-3.5 w-3.5 shrink-0" />
              <span>
                Starts at <strong>{report.stats.first_chapter_title}</strong>
                {report.stats.last_chapter_title &&
                  report.stats.last_chapter_title !== report.stats.first_chapter_title && (
                    <>
                      {" "}→ ends at <strong>{report.stats.last_chapter_title}</strong>
                    </>
                  )}
              </span>
            </p>
          )}

          {/* Core TTS preparation toggles */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
            <label className="flex items-center gap-2 p-2.5 rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 cursor-pointer">
              <input
                type="checkbox"
                checked={plan.reflow_wall_of_text}
                onChange={(e) => setPlan({ ...plan, reflow_wall_of_text: e.target.checked })}
                className="rounded border-neutral-300"
              />
              <span>
                Reflow wall-of-text chapters ({report.stats.wall_of_text_chapters_count})
              </span>
            </label>

            <label className="flex items-center gap-2 p-2.5 rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 cursor-pointer">
              <input
                type="checkbox"
                checked={plan.strip_inline_footnotes}
                onChange={(e) => setPlan({ ...plan, strip_inline_footnotes: e.target.checked })}
                className="rounded border-neutral-300"
              />
              <span>
                Strip inline footnotes [1], [2] ({report.stats.inline_footnotes_count})
              </span>
            </label>

            <label className="flex items-center gap-2 p-2.5 rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 cursor-pointer">
              <input
                type="checkbox"
                checked={plan.strip_duplicate_in_body_headings}
                onChange={(e) =>
                  setPlan({ ...plan, strip_duplicate_in_body_headings: e.target.checked })
                }
                className="rounded border-neutral-300"
              />
              <span>
                Remove repeated in-body headings ({report.stats.duplicate_in_body_headings_count})
              </span>
            </label>

            <label className="flex items-center gap-2 p-2.5 rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 cursor-pointer">
              <input
                type="checkbox"
                checked={plan.strip_stray_urls}
                onChange={(e) => setPlan({ ...plan, strip_stray_urls: e.target.checked })}
                className="rounded border-neutral-300"
              />
              <span>Strip stray URLs ({report.stats.stray_urls_count})</span>
            </label>
          </div>

          {/* Wall-of-text before/after preview */}
          {report.reflow_preview && (
            <div className="rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 p-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-neutral-800 dark:text-neutral-200">
                  Wall-of-Text Reflow Preview ({report.reflow_preview.chapter_title}:{" "}
                  {report.reflow_preview.before_paragraph_count} →{" "}
                  {report.reflow_preview.after_paragraph_count} paragraphs)
                </span>
                <button
                  type="button"
                  onClick={() => setShowReflowPreview((v) => !v)}
                  className="text-xs text-neutral-500 hover:text-neutral-900 dark:hover:text-neutral-100 underline cursor-pointer"
                >
                  {showReflowPreview ? "Hide preview" : "Show before / after"}
                </button>
              </div>
              {showReflowPreview && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[11px]">
                  <div className="p-2 rounded bg-neutral-50 dark:bg-neutral-900 border border-neutral-200 dark:border-neutral-800">
                    <p className="font-semibold text-neutral-500 mb-1">Before (single block)</p>
                    <p className="text-neutral-700 dark:text-neutral-300 whitespace-pre-wrap">
                      {report.reflow_preview.before_snippet}
                    </p>
                  </div>
                  <div className="p-2 rounded bg-emerald-50/40 dark:bg-emerald-950/20 border border-emerald-200/70 dark:border-emerald-900/50">
                    <p className="font-semibold text-emerald-700 dark:text-emerald-300 mb-1">
                      After (dialogue &amp; paragraph reflow)
                    </p>
                    <p className="text-neutral-800 dark:text-neutral-200 whitespace-pre-wrap">
                      {report.reflow_preview.after_snippet}
                    </p>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Skipped front/back matter checklist */}
          {report.skipped_sections.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-xs font-semibold text-neutral-800 dark:text-neutral-200">
                Front / Back Matter to Skip ({plan.skip_section_indices.length} selected)
              </p>
              <div className="max-h-36 overflow-y-auto space-y-1 pr-1">
                {report.skipped_sections.map((item) => (
                  <label
                    key={item.section_index}
                    className="flex items-start gap-2 p-2 rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 text-xs cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={plan.skip_section_indices.includes(item.section_index)}
                      onChange={() => toggleSkipIndex(item.section_index)}
                      className="mt-0.5 rounded border-neutral-300"
                    />
                    <div className="min-w-0">
                      <span className="font-medium text-neutral-900 dark:text-neutral-100">
                        {item.title}
                      </span>{" "}
                      <span className="text-neutral-400">({item.word_count} words)</span>
                      <p className="text-[11px] text-neutral-500 truncate">{item.reason}</p>
                    </div>
                  </label>
                ))}
              </div>
            </div>
          )}

          {/* Boilerplate rules checklist */}
          {report.boilerplate_rules.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-xs font-semibold text-neutral-800 dark:text-neutral-200">
                Repeated Boilerplate to Remove ({plan.enabled_boilerplate_rule_ids.length} rules)
              </p>
              <div className="max-h-40 overflow-y-auto space-y-1 pr-1">
                {report.boilerplate_rules.map((rule) => (
                  <label
                    key={rule.rule_id}
                    className="flex items-start gap-2 p-2 rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 text-xs cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={plan.enabled_boilerplate_rule_ids.includes(rule.rule_id)}
                      onChange={() => toggleBoilerplateRule(rule.rule_id)}
                      className="mt-0.5 rounded border-neutral-300"
                    />
                    <div className="min-w-0">
                      <span className="font-medium text-neutral-900 dark:text-neutral-100">
                        {rule.label}
                      </span>{" "}
                      <span className="text-neutral-400">({rule.match_count} hits)</span>
                      {rule.sample_lines[0] && (
                        <p className="text-[11px] text-neutral-500 truncate font-mono">
                          “{rule.sample_lines[0]}”
                        </p>
                      )}
                    </div>
                  </label>
                ))}
              </div>
            </div>
          )}

          {/* Duplicate chapters checklist */}
          {report.duplicate_chapters.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-xs font-semibold text-neutral-800 dark:text-neutral-200">
                Duplicate Chapters to Drop ({plan.drop_duplicate_indices.length} selected)
              </p>
              <div className="max-h-32 overflow-y-auto space-y-1 pr-1">
                {report.duplicate_chapters.map((dup) => (
                  <label
                    key={dup.drop_section_index}
                    className="flex items-start gap-2 p-2 rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 text-xs cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={plan.drop_duplicate_indices.includes(dup.drop_section_index)}
                      onChange={() => toggleDuplicateIndex(dup.drop_section_index)}
                      className="mt-0.5 rounded border-neutral-300"
                    />
                    <div className="min-w-0">
                      <span className="font-medium">{dup.drop_title}</span>{" "}
                      <span className="text-neutral-400">
                        ({dup.drop_word_count}w → keeping {dup.keep_word_count}w)
                      </span>
                      <p className="text-[11px] text-neutral-500">{dup.reason}</p>
                    </div>
                  </label>
                ))}
              </div>
            </div>
          )}

          {/* Broken/truncated title fixes */}
          {plan.title_fixes.length > 0 && (
            <div className="space-y-1.5">
              <p className="text-xs font-semibold text-neutral-800 dark:text-neutral-200">
                Broken / Truncated Titles to Fix (
                {plan.title_fixes.filter((t) => t.enabled).length} selected)
              </p>
              <div className="max-h-36 overflow-y-auto space-y-1 pr-1">
                {plan.title_fixes.map((tf) => (
                  <label
                    key={tf.section_index}
                    className="flex items-start gap-2 p-2 rounded-lg bg-white dark:bg-black border border-neutral-200 dark:border-neutral-800 text-xs cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={tf.enabled}
                      onChange={() => toggleTitleFix(tf.section_index)}
                      className="mt-0.5 rounded border-neutral-300"
                    />
                    <div className="min-w-0">
                      <span className="line-through text-neutral-400">{tf.original_title}</span>{" "}
                      → <span className="font-medium text-neutral-900 dark:text-neutral-100">{tf.fixed_title}</span>
                      <p className="text-[11px] text-neutral-500">{tf.reason}</p>
                    </div>
                  </label>
                ))}
              </div>
            </div>
          )}

          {/* Apply CTA */}
          <div className="pt-2 flex items-center justify-end gap-2">
            <button
              type="button"
              disabled={isApplying}
              onClick={() => void handleApply()}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-neutral-900 hover:bg-neutral-800 dark:bg-neutral-100 dark:hover:bg-neutral-200 disabled:opacity-50 text-white dark:text-neutral-900 text-xs font-semibold transition-colors cursor-pointer"
            >
              <RiSparkling2Line className="h-3.5 w-3.5" />
              <span>Clean &amp; Prepare for TTS</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
