import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import {
  RiArrowLeftLine,
  RiArrowRightLine,
  RiBookOpenLine,
  RiCheckDoubleLine,
  RiCheckLine,
  RiCloseLine,
  RiEditLine,
  RiListCheck2,
  RiLoader4Line,
  RiMagicLine,
  RiPlayFill,
  RiSparklingLine,
  RiStackLine,
  RiVolumeUpLine,
} from "@remixicon/react";
import { toast } from "sonner";
import { getProjects } from "@/services/projects";
import {
  applyNovelAudit,
  auditionPronunciation,
  bulkApproveAudit,
  decideAuditItem,
  getNovelAudit,
  listGlossaries,
  listNovelAudits,
  playBase64Wav,
  playBeforeAfterSequence,
  startNovelAudit,
  stopLabAudio,
  type AuditApplyResponse,
  type AuditCandidateItem,
  type AuditJob,
  type EngineAuditionClip,
} from "@/services/pronunciation-lab";

function HighlightPhrase({ sentence, phrase }: { sentence: string; phrase: string }) {
  if (!sentence || !phrase) return <span>{sentence}</span>;
  const escaped = phrase.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = sentence.split(new RegExp(`(${escaped})`, "gi"));
  return (
    <span>
      {parts.map((part, idx) =>
        part.toLowerCase() === phrase.toLowerCase() ? (
          <mark
            key={idx}
            className="rounded bg-amber-500/20 px-1 py-0.5 text-foreground font-medium not-italic"
          >
            {part}
          </mark>
        ) : (
          <span key={idx}>{part}</span>
        ),
      )}
    </span>
  );
}

interface NovelAuditFlowProps {
  onOpenInSandbox?: (item: AuditCandidateItem) => void;
  onGlossariesChanged?: () => void;
}

export function NovelAuditFlow({ onOpenInSandbox, onGlossariesChanged }: NovelAuditFlowProps) {
  const { data: projectsPage } = useSWR("pronunciation-audit-projects", () => getProjects());
  const projects = projectsPage?.items || [];

  const { data: recentAudits = [], mutate: mutateAudits } = useSWR("pronunciation-audits-list", () =>
    listNovelAudits(),
  );
  const { data: glossaries = [], mutate: mutateGlossaries } = useSWR(
    "pronunciation-glossaries-list",
    () => listGlossaries(),
  );

  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [useLlm, setUseLlm] = useState<boolean>(true);
  const [starting, setStarting] = useState<boolean>(false);
  const [activeAuditId, setActiveAuditId] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<"focus" | "list">("focus");
  const [showApplyStep, setShowApplyStep] = useState<boolean>(false);

  // Focus-card local editing state
  const [editingCustom, setEditingCustom] = useState<boolean>(false);
  const [customReplacement, setCustomReplacement] = useState<string>("");
  const [playPhase, setPlayPhase] = useState<"idle" | "before" | "after">("idle");
  const [loadingAudioId, setLoadingAudioId] = useState<string | null>(null);
  const [busyDecision, setBusyDecision] = useState<boolean>(false);

  // Apply step state
  const [applyToProject, setApplyToProject] = useState<boolean>(true);
  const [glossaryChoice, setGlossaryChoice] = useState<string>("none"); // "none" | "new" | <glossary_id>
  const [newGlossaryName, setNewGlossaryName] = useState<string>("");
  const [applying, setApplying] = useState<boolean>(false);
  const [applyResult, setApplyResult] = useState<AuditApplyResponse | null>(null);

  // Client-side prefetched audio cache: `${item_id}::${replacement}` -> EngineAuditionClip
  const audioCacheRef = useRef<Map<string, EngineAuditionClip>>(new Map());
  const [audioCacheTick, setAudioCacheTick] = useState(0);

  // Auto-select first project
  useEffect(() => {
    if (!selectedProjectId && projects.length > 0) {
      setSelectedProjectId(projects[0].id);
    }
  }, [projects, selectedProjectId]);

  const { data: activeAudit, mutate: mutateActiveAudit } = useSWR<AuditJob | null>(
    activeAuditId ? `pronunciation-audit-${activeAuditId}` : null,
    () => (activeAuditId ? getNovelAudit(activeAuditId) : null),
    {
      refreshInterval: (latest) =>
        latest && (latest.status === "running" || latest.status === "pending") ? 1500 : 0,
    },
  );

  // Pending items ordered: "needs_ear" first (so user hears ambiguous ones) or all pending
  const pendingItems = useMemo(() => {
    if (!activeAudit) return [];
    return activeAudit.items.filter((i) => i.status === "pending");
  }, [activeAudit]);

  const [cursorIndex, setCursorIndex] = useState<number>(0);
  const currentItem: AuditCandidateItem | undefined = pendingItems[cursorIndex] || pendingItems[0];

  // Keep cursor in bounds as items are approved/skipped
  useEffect(() => {
    if (cursorIndex >= pendingItems.length && pendingItems.length > 0) {
      setCursorIndex(pendingItems.length - 1);
    }
  }, [cursorIndex, pendingItems.length]);

  // Reset inline edit whenever current item changes
  useEffect(() => {
    setEditingCustom(false);
    setCustomReplacement(currentItem?.replacement || "");
  }, [currentItem?.item_id, currentItem?.replacement]);

  // Cleanup audio on unmount
  useEffect(() => () => stopLabAudio(), []);

  const fetchClipFor = useCallback(
    async (item: AuditCandidateItem, replacementOverride?: string): Promise<EngineAuditionClip | null> => {
      const repl = (replacementOverride ?? item.replacement).trim();
      const cacheKey = `${item.item_id}::${repl}`;
      const cached = audioCacheRef.current.get(cacheKey);
      if (cached) return cached;

      try {
        const sentence = item.example_sentence || `${item.phrase} appeared in the story.`;
        const res = await auditionPronunciation({
          sentence,
          phrase: item.phrase,
          replacement: repl,
          override_type: "respelling",
          match_case: item.match_case,
          engine_ids: ["qwen3-tts"],
        });
        const clip = res.clips[0] || null;
        if (clip) {
          audioCacheRef.current.set(cacheKey, clip);
          setAudioCacheTick((t) => t + 1);
        }
        return clip;
      } catch {
        return null;
      }
    },
    [],
  );

  // Background prefetch for current + next 2 cards for 0ms instant playback!
  useEffect(() => {
    if (!activeAudit || activeAudit.status !== "ready" || viewMode !== "focus") return;
    const toPrefetch = pendingItems.slice(cursorIndex, cursorIndex + 3);
    for (const item of toPrefetch) {
      const key = `${item.item_id}::${item.replacement}`;
      if (!audioCacheRef.current.has(key)) {
        void fetchClipFor(item);
      }
    }
  }, [activeAudit, cursorIndex, fetchClipFor, pendingItems, viewMode]);

  const handleStartAudit = async () => {
    if (!selectedProjectId) {
      toast.error("Please select a project first.");
      return;
    }
    setStarting(true);
    setApplyResult(null);
    setShowApplyStep(false);
    try {
      const job = await startNovelAudit({
        project_id: selectedProjectId,
        max_candidates: 120,
        use_llm: useLlm,
        include_starter_matches: true,
      });
      setActiveAuditId(job.id);
      setCursorIndex(0);
      await mutateAudits();
    } catch {
      toast.error("Could not start novel pronunciation audit.");
    } finally {
      setStarting(false);
    }
  };

  const handlePlayBoth = useCallback(
    async (item: AuditCandidateItem, replacementOverride?: string) => {
      const repl = (replacementOverride ?? item.replacement).trim();
      setLoadingAudioId(item.item_id);
      const clip = await fetchClipFor(item, repl);
      setLoadingAudioId(null);
      if (!clip) {
        toast.error("Audio preview unavailable.");
        return;
      }
      await playBeforeAfterSequence(clip.before_audio_base64, clip.after_audio_base64, setPlayPhase);
    },
    [fetchClipFor],
  );

  const handlePlaySide = useCallback(
    async (item: AuditCandidateItem, side: "before" | "after", replacementOverride?: string) => {
      const repl = (replacementOverride ?? item.replacement).trim();
      setLoadingAudioId(item.item_id);
      const clip = await fetchClipFor(item, repl);
      setLoadingAudioId(null);
      if (!clip) {
        toast.error("Audio preview unavailable.");
        return;
      }
      setPlayPhase(side);
      await playBase64Wav(side === "before" ? clip.before_audio_base64 : clip.after_audio_base64);
      setPlayPhase("idle");
    },
    [fetchClipFor],
  );

  const handleDecision = useCallback(
    async (
      item: AuditCandidateItem,
      status: "approved" | "skipped" | "pending",
      replacementOverride?: string,
    ) => {
      if (!activeAudit || busyDecision) return;
      stopLabAudio();
      setPlayPhase("idle");
      setBusyDecision(true);
      try {
        const updated = await decideAuditItem(activeAudit.id, item.item_id, {
          status,
          replacement: replacementOverride?.trim() || item.replacement,
        });
        await mutateActiveAudit(updated, false);
        setEditingCustom(false);
      } catch {
        toast.error("Failed to save decision.");
      } finally {
        setBusyDecision(false);
      }
    },
    [activeAudit, busyDecision, mutateActiveAudit],
  );

  const handleBulkApproveHigh = async () => {
    if (!activeAudit) return;
    setBusyDecision(true);
    try {
      const updated = await bulkApproveAudit(activeAudit.id, "high");
      await mutateActiveAudit(updated, false);
      toast.success("Approved all high-confidence pronunciation fixes!");
    } catch {
      toast.error("Failed to bulk approve.");
    } finally {
      setBusyDecision(false);
    }
  };

  const handleApplyAll = async () => {
    if (!activeAudit) return;
    setApplying(true);
    try {
      const res = await applyNovelAudit(activeAudit.id, {
        apply_to_project: applyToProject,
        save_to_glossary_id:
          glossaryChoice !== "none" && glossaryChoice !== "new" ? glossaryChoice : null,
        create_glossary_name:
          glossaryChoice === "new" ? newGlossaryName.trim() || `${activeAudit.project_title} Glossary` : null,
      });
      setApplyResult(res);
      await Promise.all([mutateActiveAudit(), mutateAudits(), mutateGlossaries()]);
      onGlossariesChanged?.();
      toast.success(
        `Applied ${res.rules_created + res.rules_updated} pronunciation rules!`,
      );
    } catch {
      toast.error("Failed to apply rules.");
    } finally {
      setApplying(false);
    }
  };

  // Keyboard shortcuts in Focus Card mode: Space = play Before->After, Enter = Approve, S = Skip, E = Edit
  useEffect(() => {
    if (!activeAudit || activeAudit.status !== "ready" || viewMode !== "focus" || showApplyStep) {
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (!currentItem) return;
      if (e.code === "Space") {
        e.preventDefault();
        void handlePlayBoth(currentItem, customReplacement || currentItem.replacement);
      } else if (e.key === "Enter") {
        e.preventDefault();
        void handleDecision(currentItem, "approved", customReplacement || currentItem.replacement);
      } else if (e.key.toLowerCase() === "s" || e.key === "Backspace") {
        e.preventDefault();
        void handleDecision(currentItem, "skipped");
      } else if (e.key.toLowerCase() === "e") {
        e.preventDefault();
        setEditingCustom(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    activeAudit,
    currentItem,
    customReplacement,
    handleDecision,
    handlePlayBoth,
    showApplyStep,
    viewMode,
  ]);

  // ── View 1: Pick a Novel & Scan ────────────────────────────────────────────
  if (!activeAuditId) {
    return (
      <div className="space-y-8">
        <div className="rounded-2xl border border-border/60 bg-card/50 p-6 sm:p-8 space-y-6">
          <div className="space-y-1.5">
            <div className="inline-flex items-center gap-1.5 rounded-full bg-primary/10 px-2.5 py-0.5 text-[11px] font-medium text-primary">
              <RiSparklingLine className="size-3.5" />
              Hybrid Full-Novel Scanner + AI Director
            </div>
            <h2 className="font-display text-xl font-medium tracking-tight text-foreground">
              Scan an entire novel in one click
            </h2>
            <p className="text-xs text-muted-foreground leading-relaxed max-w-xl">
              Novelova scans every chapter for rare fantasy names, loanwords, acronyms, and TTS
              pitfalls, then lets you approve fixes one calm card at a time with instant Before /
              After audio.
            </p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-[1fr_auto] gap-3 items-end">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-foreground">Novel Project</label>
              <select
                value={selectedProjectId}
                onChange={(e) => setSelectedProjectId(e.target.value)}
                className="w-full h-10 rounded-lg border border-border bg-background px-3 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/30"
              >
                {projects.length === 0 ? (
                  <option value="">No projects yet — create one in Projects first</option>
                ) : (
                  projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title} {p.author ? `— ${p.author}` : ""}
                    </option>
                  ))
                )}
              </select>
            </div>

            <button
              type="button"
              disabled={!selectedProjectId || starting}
              onClick={() => void handleStartAudit()}
              className="h-10 px-5 rounded-lg bg-foreground text-background text-sm font-medium hover:opacity-90 disabled:opacity-40 transition-opacity inline-flex items-center justify-center gap-2 cursor-pointer"
            >
              {starting ? (
                <RiLoader4Line className="size-4 animate-spin" />
              ) : (
                <RiMagicLine className="size-4" />
              )}
              Scan Entire Novel
            </button>
          </div>

          <label className="inline-flex items-center gap-2 text-xs text-muted-foreground cursor-pointer select-none">
            <input
              type="checkbox"
              checked={useLlm}
              onChange={(e) => setUseLlm(e.target.checked)}
              className="rounded border-border accent-primary"
            />
            Refine candidates with AI Pronunciation Director (filters false positives &amp; suggests
            alternatives)
          </label>
        </div>

        {/* Recent Audits */}
        {recentAudits.length > 0 && (
          <section className="space-y-2.5">
            <div className="flex items-center justify-between border-b border-border/50 pb-2">
              <h3 className="text-xs font-medium text-foreground">Recent Novel Audits</h3>
              <span className="text-[11px] font-mono text-muted-foreground">
                {recentAudits.length}
              </span>
            </div>
            <div className="divide-y divide-border/40">
              {recentAudits.map((audit) => (
                <button
                  key={audit.id}
                  type="button"
                  onClick={() => {
                    setActiveAuditId(audit.id);
                    setShowApplyStep(false);
                    setApplyResult(null);
                    setCursorIndex(0);
                  }}
                  className="w-full py-3 px-2 -mx-2 rounded-lg hover:bg-muted/40 transition-colors flex items-center justify-between text-left cursor-pointer"
                >
                  <div className="space-y-0.5 min-w-0">
                    <div className="flex items-center gap-2">
                      <RiBookOpenLine className="size-4 text-muted-foreground shrink-0" />
                      <span className="text-sm font-medium text-foreground truncate">
                        {audit.project_title || "Untitled Project"}
                      </span>
                      <span className="text-[11px] px-2 py-0.5 rounded-full bg-muted text-muted-foreground capitalize">
                        {audit.status}
                      </span>
                    </div>
                    <p className="text-xs text-muted-foreground pl-6">
                      {audit.total_chapters} chapters · {audit.flagged_count} flagged ·{" "}
                      {audit.approved_count} approved
                    </p>
                  </div>
                  <RiArrowRightLine className="size-4 text-muted-foreground shrink-0" />
                </button>
              ))}
            </div>
          </section>
        )}
      </div>
    );
  }

  // ── View 2: Scanning Progress ──────────────────────────────────────────────
  if (!activeAudit || activeAudit.status === "running" || activeAudit.status === "pending") {
    const pct = Math.max(8, Math.round(activeAudit?.progress_percent ?? 12));
    return (
      <div className="rounded-2xl border border-border/60 bg-card/50 p-10 text-center space-y-5 max-w-xl mx-auto my-8">
        <RiLoader4Line className="size-7 mx-auto animate-spin text-primary" />
        <div className="space-y-1.5">
          <h3 className="font-display text-lg font-medium text-foreground">
            Analyzing your novel…
          </h3>
          <p className="text-xs text-muted-foreground">
            {activeAudit?.current_step || "Scanning chapters for tricky names and loanwords…"}
          </p>
        </div>
        <div className="h-1.5 w-full rounded-full bg-muted overflow-hidden">
          <div
            className="h-full bg-primary transition-all duration-500"
            style={{ width: `${pct}%` }}
          />
        </div>
        <button
          type="button"
          onClick={() => setActiveAuditId(null)}
          className="text-xs text-muted-foreground hover:text-foreground cursor-pointer"
        >
          Back to audits
        </button>
      </div>
    );
  }

  if (activeAudit.status === "failed") {
    return (
      <div className="rounded-2xl border border-destructive/40 bg-destructive/5 p-8 text-center space-y-4 max-w-xl mx-auto">
        <p className="text-sm font-medium text-foreground">Audit failed</p>
        <p className="text-xs text-muted-foreground">
          {activeAudit.error_message || "Something went wrong while scanning the manuscript."}
        </p>
        <button
          type="button"
          onClick={() => setActiveAuditId(null)}
          className="px-4 py-2 rounded-lg border border-border text-xs font-medium hover:bg-muted cursor-pointer"
        >
          Try Again
        </button>
      </div>
    );
  }

  // ── View 3: Apply & Save Completion Step ───────────────────────────────────
  const allReviewed = pendingItems.length === 0;
  if (showApplyStep || (allReviewed && activeAudit.flagged_count > 0)) {
    const approvedItems = activeAudit.items.filter((i) => i.status === "approved");
    const totalOcc = approvedItems.reduce((acc, i) => acc + i.occurrences_count, 0);

    return (
      <div className="max-w-xl mx-auto rounded-2xl border border-border/60 bg-card/50 p-6 sm:p-8 space-y-6">
        <div className="space-y-1.5">
          <div className="inline-flex items-center gap-1.5 text-xs font-medium text-emerald-500">
            <RiCheckDoubleLine className="size-4" />
            {applyResult ? "Rules Applied!" : "Review Complete"}
          </div>
          <h3 className="font-display text-xl font-medium text-foreground">
            {approvedItems.length} pronunciation{" "}
            {approvedItems.length === 1 ? "fix" : "fixes"} ready
          </h3>
          <p className="text-xs text-muted-foreground">
            Covers{" "}
            <span className="font-medium text-foreground">{totalOcc.toLocaleString()}</span>{" "}
            occurrences across {activeAudit.total_chapters} chapters of{" "}
            <span className="font-medium text-foreground">{activeAudit.project_title}</span>.
          </p>
        </div>

        {applyResult ? (
          <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4 text-xs space-y-1.5">
            <p className="font-medium text-foreground">
              Saved {applyResult.rules_created} new and updated {applyResult.rules_updated} rules on
              your project.
            </p>
            {applyResult.glossary_name && (
              <p className="text-muted-foreground">
                Also saved {applyResult.glossary_entries_saved} entries to reusable glossary{" "}
                <span className="text-foreground font-medium">"{applyResult.glossary_name}"</span>.
              </p>
            )}
          </div>
        ) : (
          <div className="space-y-4">
            <label className="flex items-start gap-2.5 text-xs cursor-pointer">
              <input
                type="checkbox"
                checked={applyToProject}
                onChange={(e) => setApplyToProject(e.target.checked)}
                className="mt-0.5 rounded border-border accent-primary"
              />
              <span>
                <span className="font-medium text-foreground block">
                  Activate immediately on "{activeAudit.project_title}"
                </span>
                <span className="text-muted-foreground">
                  Applied automatically during synthesis without changing visible manuscript text.
                </span>
              </span>
            </label>

            <div className="space-y-2 pt-2 border-t border-border/50">
              <label className="text-xs font-medium text-foreground block">
                Also save to a reusable glossary (optional)
              </label>
              <select
                value={glossaryChoice}
                onChange={(e) => setGlossaryChoice(e.target.value)}
                className="w-full h-9 rounded-lg border border-border bg-background px-3 text-xs text-foreground"
              >
                <option value="none">Don't save to a reusable glossary</option>
                <option value="new">+ Create a new reusable glossary…</option>
                {glossaries.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.name} ({g.entries_count} entries)
                  </option>
                ))}
              </select>

              {glossaryChoice === "new" && (
                <input
                  type="text"
                  value={newGlossaryName}
                  onChange={(e) => setNewGlossaryName(e.target.value)}
                  placeholder={`${activeAudit.project_title} Series Bible`}
                  className="w-full h-9 rounded-lg border border-border bg-background px-3 text-xs text-foreground"
                />
              )}
            </div>
          </div>
        )}

        <div className="flex items-center justify-between pt-2">
          <button
            type="button"
            onClick={() => {
              setShowApplyStep(false);
              setViewMode("list");
            }}
            className="text-xs text-muted-foreground hover:text-foreground inline-flex items-center gap-1 cursor-pointer"
          >
            <RiArrowLeftLine className="size-3.5" />
            Review list
          </button>

          <div className="flex items-center gap-2">
            {applyResult ? (
              <button
                type="button"
                onClick={() => {
                  setActiveAuditId(null);
                  setApplyResult(null);
                  setShowApplyStep(false);
                }}
                className="h-9 px-4 rounded-lg bg-foreground text-background text-xs font-medium hover:opacity-90 cursor-pointer"
              >
                Done
              </button>
            ) : (
              <button
                type="button"
                disabled={applying || approvedItems.length === 0}
                onClick={() => void handleApplyAll()}
                className="h-9 px-5 rounded-lg bg-foreground text-background text-xs font-medium hover:opacity-90 disabled:opacity-40 inline-flex items-center gap-1.5 cursor-pointer"
              >
                {applying ? (
                  <RiLoader4Line className="size-3.5 animate-spin" />
                ) : (
                  <RiCheckLine className="size-3.5" />
                )}
                Apply {approvedItems.length} Rules
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  // ── View 4: Rapid Focus-Card Review (or List View) ─────────────────────────
  const reviewedCount = activeAudit.approved_count + activeAudit.skipped_count;
  const totalCount = Math.max(1, activeAudit.flagged_count);
  const progressPct = Math.round((reviewedCount / totalCount) * 100);
  const activeRepl = editingCustom ? customReplacement : customReplacement || currentItem?.replacement || "";
  const isAudioReady =
    currentItem &&
    audioCacheTick >= 0 &&
    audioCacheRef.current.has(`${currentItem.item_id}::${activeRepl}`);

  return (
    <div className="space-y-6">
      {/* Calm Top Control Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border/50 pb-4">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => {
              stopLabAudio();
              setActiveAuditId(null);
            }}
            className="text-xs text-muted-foreground hover:text-foreground inline-flex items-center gap-1 cursor-pointer"
          >
            <RiArrowLeftLine className="size-3.5" />
            All Audits
          </button>
          <span className="text-border">/</span>
          <div>
            <div className="text-sm font-medium text-foreground">{activeAudit.project_title}</div>
            <div className="text-[11px] text-muted-foreground">
              {activeAudit.approved_count} approved · {activeAudit.skipped_count} skipped ·{" "}
              {pendingItems.length} remaining
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {activeAudit.high_confidence_pending_count > 0 && (
            <button
              type="button"
              disabled={busyDecision}
              onClick={() => void handleBulkApproveHigh()}
              className="h-8 px-3 rounded-lg border border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 text-xs font-medium hover:bg-emerald-500/15 inline-flex items-center gap-1.5 cursor-pointer"
            >
              <RiCheckDoubleLine className="size-3.5" />
              Approve {activeAudit.high_confidence_pending_count} High-Confidence
            </button>
          )}

          <div className="inline-flex rounded-lg border border-border p-0.5 bg-muted/40">
            <button
              type="button"
              onClick={() => setViewMode("focus")}
              className={`px-2.5 py-1 rounded-md text-xs font-medium inline-flex items-center gap-1 cursor-pointer ${
                viewMode === "focus"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <RiStackLine className="size-3.5" />
              Cards
            </button>
            <button
              type="button"
              onClick={() => setViewMode("list")}
              className={`px-2.5 py-1 rounded-md text-xs font-medium inline-flex items-center gap-1 cursor-pointer ${
                viewMode === "list"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <RiListCheck2 className="size-3.5" />
              List
            </button>
          </div>

          {activeAudit.approved_count > 0 && (
            <button
              type="button"
              onClick={() => setShowApplyStep(true)}
              className="h-8 px-3.5 rounded-lg bg-foreground text-background text-xs font-medium hover:opacity-90 cursor-pointer"
            >
              Finish &amp; Apply ({activeAudit.approved_count})
            </button>
          )}
        </div>
      </div>

      {/* Subtle Progress Bar */}
      <div className="space-y-1">
        <div className="h-1 w-full rounded-full bg-muted overflow-hidden">
          <div
            className="h-full bg-primary transition-all duration-300"
            style={{ width: `${progressPct}%` }}
          />
        </div>
      </div>

      {activeAudit.flagged_count === 0 ? (
        <div className="py-16 text-center space-y-2">
          <RiCheckDoubleLine className="size-6 mx-auto text-emerald-500" />
          <p className="text-sm font-medium text-foreground">Your novel looks super clean!</p>
          <p className="text-xs text-muted-foreground">
            No tricky out-of-vocabulary words or TTS pitfalls were found.
          </p>
        </div>
      ) : viewMode === "focus" && currentItem ? (
        /* ── Calm Rapid Focus Card ─────────────────────────────────────────── */
        <div className="max-w-2xl mx-auto space-y-4">
          <div className="rounded-2xl border border-border/70 bg-card/60 p-6 sm:p-8 shadow-sm space-y-6">
            {/* Card Header */}
            <div className="flex items-start justify-between gap-4">
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-muted text-muted-foreground">
                    {currentItem.category}
                  </span>
                  <span className="text-[11px] font-mono text-muted-foreground">
                    {currentItem.occurrences_count}× in novel
                  </span>
                  <span
                    className={`text-[11px] px-2 py-0.5 rounded-full font-medium ${
                      currentItem.confidence === "high"
                        ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
                        : "bg-amber-500/10 text-amber-600 dark:text-amber-400"
                    }`}
                  >
                    {currentItem.confidence === "high" ? "High Confidence" : "Needs Your Ear"}
                  </span>
                </div>

                <h3 className="font-display text-3xl font-medium tracking-tight text-foreground">
                  {currentItem.phrase}
                </h3>
                {currentItem.ipa && (
                  <p className="text-xs font-mono text-muted-foreground">{currentItem.ipa}</p>
                )}
              </div>

              <span className="text-xs font-mono text-muted-foreground shrink-0">
                {reviewedCount + 1} / {activeAudit.flagged_count}
              </span>
            </div>

            {/* Real Sentence Context */}
            {currentItem.example_sentence && (
              <blockquote className="rounded-xl bg-muted/40 border border-border/40 px-4 py-3 text-sm text-muted-foreground italic leading-relaxed">
                “
                <HighlightPhrase
                  sentence={currentItem.example_sentence}
                  phrase={currentItem.phrase}
                />
                ”
              </blockquote>
            )}

            {/* Suggested Pronunciation + Alternatives */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-foreground">
                  Pronounce as (TTS-friendly)
                </span>
                {currentItem.reason && (
                  <span className="text-[11px] text-muted-foreground truncate max-w-xs">
                    {currentItem.reason}
                  </span>
                )}
              </div>

              {editingCustom ? (
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    autoFocus
                    value={customReplacement}
                    onChange={(e) => setCustomReplacement(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        setEditingCustom(false);
                        void handlePlayBoth(currentItem, customReplacement);
                      }
                    }}
                    className="flex-1 h-10 rounded-lg border border-primary/50 bg-background px-3 text-sm text-foreground focus:outline-none"
                    placeholder="Type phonetic respelling (e.g. Deh-kyoo-lane)"
                  />
                  <button
                    type="button"
                    onClick={() => {
                      setEditingCustom(false);
                      void handlePlayBoth(currentItem, customReplacement);
                    }}
                    className="h-10 px-3.5 rounded-lg border border-border text-xs font-medium hover:bg-muted cursor-pointer"
                  >
                    Hear It
                  </button>
                </div>
              ) : (
                <div className="flex flex-wrap items-center gap-2">
                  {[currentItem.replacement, ...currentItem.alternatives].map((opt) => {
                    const selected = activeRepl.toLowerCase() === opt.toLowerCase();
                    return (
                      <button
                        key={opt}
                        type="button"
                        onClick={() => {
                          setCustomReplacement(opt);
                          void handlePlaySide(currentItem, "after", opt);
                        }}
                        className={`h-9 px-3.5 rounded-lg text-sm font-medium transition-all inline-flex items-center gap-1.5 cursor-pointer ${
                          selected
                            ? "bg-primary/15 border border-primary/50 text-foreground"
                            : "bg-background border border-border/70 text-muted-foreground hover:text-foreground hover:border-border"
                        }`}
                      >
                        <RiVolumeUpLine className="size-3.5 opacity-70" />
                        {opt}
                      </button>
                    );
                  })}

                  <button
                    type="button"
                    onClick={() => setEditingCustom(true)}
                    className="h-9 px-3 rounded-lg border border-dashed border-border text-xs text-muted-foreground hover:text-foreground inline-flex items-center gap-1 cursor-pointer"
                  >
                    <RiEditLine className="size-3.5" />
                    Custom (E)
                  </button>
                </div>
              )}
            </div>

            {/* Before / After Audio Strip */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-1">
              <button
                type="button"
                onClick={() => void handlePlaySide(currentItem, "before", activeRepl)}
                className={`h-11 px-4 rounded-xl border text-left flex items-center justify-between transition-colors cursor-pointer ${
                  playPhase === "before"
                    ? "border-amber-500/60 bg-amber-500/10"
                    : "border-border/60 bg-background/60 hover:bg-muted/40"
                }`}
              >
                <div className="flex items-center gap-2.5">
                  <RiPlayFill className="size-4 text-muted-foreground" />
                  <div>
                    <div className="text-xs font-medium text-foreground">Original</div>
                    <div className="text-[11px] text-muted-foreground truncate max-w-[160px]">
                      {currentItem.phrase}
                    </div>
                  </div>
                </div>
                <span className="text-[10px] font-mono text-muted-foreground">Before</span>
              </button>

              <button
                type="button"
                onClick={() => void handlePlaySide(currentItem, "after", activeRepl)}
                className={`h-11 px-4 rounded-xl border text-left flex items-center justify-between transition-colors cursor-pointer ${
                  playPhase === "after"
                    ? "border-emerald-500/60 bg-emerald-500/10"
                    : "border-border/60 bg-background/60 hover:bg-muted/40"
                }`}
              >
                <div className="flex items-center gap-2.5">
                  {loadingAudioId === currentItem.item_id ? (
                    <RiLoader4Line className="size-4 animate-spin text-primary" />
                  ) : (
                    <RiPlayFill className="size-4 text-emerald-500" />
                  )}
                  <div>
                    <div className="text-xs font-medium text-foreground">With Override</div>
                    <div className="text-[11px] text-muted-foreground truncate max-w-[160px]">
                      {activeRepl}
                    </div>
                  </div>
                </div>
                <span className="text-[10px] font-mono text-emerald-600 dark:text-emerald-400">
                  {isAudioReady ? "Instant" : "After"}
                </span>
              </button>
            </div>

            {/* Primary Decision Bar */}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-border/50">
              <button
                type="button"
                disabled={busyDecision}
                onClick={() => void handleDecision(currentItem, "skipped")}
                className="h-10 px-4 rounded-lg border border-border text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-muted/50 inline-flex items-center gap-1.5 cursor-pointer"
              >
                <RiCloseLine className="size-4" />
                Skip — Sounds Fine
                <kbd className="ml-1 text-[10px] opacity-60 font-mono">S</kbd>
              </button>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => void handlePlayBoth(currentItem, activeRepl)}
                  className="h-10 px-4 rounded-lg border border-border bg-background text-xs font-medium hover:bg-muted/50 inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <RiVolumeUpLine className="size-4" />
                  Compare
                  <kbd className="ml-1 text-[10px] opacity-60 font-mono">Space</kbd>
                </button>

                <button
                  type="button"
                  disabled={busyDecision || !activeRepl.trim()}
                  onClick={() => void handleDecision(currentItem, "approved", activeRepl)}
                  className="h-10 px-5 rounded-lg bg-foreground text-background text-xs font-medium hover:opacity-90 disabled:opacity-40 inline-flex items-center gap-1.5 cursor-pointer"
                >
                  <RiCheckLine className="size-4" />
                  Approve
                  <kbd className="ml-1 text-[10px] opacity-70 font-mono">↵</kbd>
                </button>
              </div>
            </div>
          </div>

          {onOpenInSandbox && (
            <div className="text-center">
              <button
                type="button"
                onClick={() => onOpenInSandbox(currentItem)}
                className="text-[11px] text-muted-foreground hover:text-foreground underline underline-offset-4 cursor-pointer"
              >
                Open "{currentItem.phrase}" in full Phoneme &amp; IPA Sandbox →
              </button>
            </div>
          )}
        </div>
      ) : (
        /* ── Clean List View for Power Users ──────────────────────────────── */
        <div className="divide-y divide-border/40 rounded-xl border border-border/60 bg-card/40 overflow-hidden">
          {activeAudit.items.map((item) => (
            <div
              key={item.item_id}
              className="p-3.5 flex flex-wrap items-center justify-between gap-3 hover:bg-muted/25 transition-colors"
            >
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium text-foreground">{item.phrase}</span>
                  <span className="text-xs text-muted-foreground">→</span>
                  <span className="text-sm font-medium text-primary">{item.replacement}</span>
                  <span className="text-[11px] font-mono text-muted-foreground">
                    ({item.occurrences_count}×)
                  </span>
                </div>
                <p className="text-xs text-muted-foreground truncate">{item.example_sentence}</p>
              </div>

              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => void handlePlayBoth(item)}
                  className="h-7 px-2.5 rounded-md border border-border text-xs hover:bg-muted inline-flex items-center gap-1 cursor-pointer"
                  title="Play Before → After"
                >
                  <RiPlayFill className="size-3.5" />
                  Hear
                </button>
                <button
                  type="button"
                  onClick={() =>
                    void handleDecision(
                      item,
                      item.status === "approved" ? "pending" : "approved",
                    )
                  }
                  className={`h-7 px-2.5 rounded-md text-xs font-medium cursor-pointer ${
                    item.status === "approved"
                      ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border border-emerald-500/40"
                      : "border border-border text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {item.status === "approved" ? "Approved" : "Approve"}
                </button>
                <button
                  type="button"
                  onClick={() =>
                    void handleDecision(item, item.status === "skipped" ? "pending" : "skipped")
                  }
                  className={`h-7 px-2.5 rounded-md text-xs cursor-pointer ${
                    item.status === "skipped"
                      ? "bg-muted text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  Skip
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
