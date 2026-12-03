import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RegionsPlugin, { type Region } from "wavesurfer.js/dist/plugins/regions.esm.js";
import TimelinePlugin from "wavesurfer.js/dist/plugins/timeline.esm.js";
import {
  RiArrowGoBackLine,
  RiArrowGoForwardLine,
  RiCheckLine,
  RiCloseLine,
  RiHistoryLine,
  RiLoader4Line,
  RiPauseFill,
  RiPlayFill,
  RiRestartLine,
  RiScissorsLine,
  RiSpace,
  RiZoomInLine,
  RiZoomOutLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type {
  ScriptSegment,
  SegmentTake,
  SegmentTakeEditHistoryResponse,
  SegmentTakeEditOp,
} from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import {
  activateSegmentTake,
  activateTakeEditRevision,
  createTakeEditRevision,
  listSegmentTakes,
  listTakeEditRevisions,
  revertTakeEdits,
} from "@/services/chapters";
import type { StudioAudioCache } from "./studio-audio-cache";
import { cn } from "@/lib/utils";

interface StudioClipInspectorProps {
  projectId: string;
  segment: ScriptSegment;
  segmentIndex: number;
  audioCache: StudioAudioCache;
  onTakeActivated: () => void;
}

const SILENCE_PRESETS_MS = [200, 350, 500, 1000] as const;

/**
 * Selected Clip Inspector + Non-Destructive Waveform Editor (Phase 2B):
 * - WaveSurfer v7 + RegionsPlugin + TimelinePlugin for drag-select Cut & playhead Insert Silence.
 * - Raised-cosine 4ms micro-crossfade DSP applied server-side on preview, stem export, and master rebuild.
 * - Undo / Redo, Original vs. Edited A/B preview toggle, full Revision History, and 1-click Revert to Original.
 * - Take History variations stack (ElevenLabs Studio pattern) with 1-click active take switching.
 */
export function StudioClipInspector({
  projectId,
  segment,
  segmentIndex,
  audioCache,
  onTakeActivated,
}: StudioClipInspectorProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const timelineRef = useRef<HTMLDivElement | null>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const regionsRef = useRef<ReturnType<typeof RegionsPlugin.create> | null>(null);
  const activeRegionRef = useRef<Region | null>(null);
  const objectUrlRef = useRef<string | null>(null);

  const [loadingWave, setLoadingWave] = useState(false);
  const [waveError, setWaveError] = useState<string | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [zoomPxPerSec, setZoomPxPerSec] = useState(70);

  // Drag-selected waveform region for Cut
  const [selectionRange, setSelectionRange] = useState<{ start: number; end: number } | null>(null);
  const [silenceDurationMs, setSilenceDurationMs] = useState<number>(350);
  const [previewRaw, setPreviewRaw] = useState(false);
  const [waveReloadToken, setWaveReloadToken] = useState(0);

  // Takes & Non-destructive edit revision state
  const [takes, setTakes] = useState<SegmentTake[]>([]);
  const [loadingTakes, setLoadingTakes] = useState(false);
  const [activatingTakeId, setActivatingTakeId] = useState<string | null>(null);

  const [editHistory, setEditHistory] = useState<SegmentTakeEditHistoryResponse | null>(null);
  const [loadingEdits, setLoadingEdits] = useState(false);
  const [mutatingEdit, setMutatingEdit] = useState(false);

  const resolvedTakeId = useMemo(() => {
    if (segment.active_take_id) return segment.active_take_id;
    const active = takes.find((t) => t.is_active);
    return active?.id ?? takes[0]?.id ?? null;
  }, [segment.active_take_id, takes]);

  const activeOps: SegmentTakeEditOp[] = editHistory?.active_ops ?? [];
  const revisions = editHistory?.revisions ?? [];
  const activeRevisionId = editHistory?.active_revision_id ?? null;
  const hasActiveEdits = activeOps.length > 0;

  // Ordered oldest -> newest for intuitive Undo / Redo stepping
  const chronologicalRevisions = useMemo(
    () => [...revisions].sort((a, b) => a.revision_number - b.revision_number),
    [revisions],
  );
  const activeChronoIndex = useMemo(
    () =>
      activeRevisionId
        ? chronologicalRevisions.findIndex((r) => r.id === activeRevisionId)
        : -1,
    [chronologicalRevisions, activeRevisionId],
  );
  const canUndo = activeChronoIndex >= 0; // Rev #1 can undo back to Original (-1)
  const canRedo = activeChronoIndex < chronologicalRevisions.length - 1;

  // Reset A/B preview & selection when switching segments/takes
  useEffect(() => {
    setPreviewRaw(false);
    setSelectionRange(null);
  }, [segment.id, resolvedTakeId]);

  // Load take provenance history for this segment
  useEffect(() => {
    let cancelled = false;
    setLoadingTakes(true);
    listSegmentTakes(projectId, segment.id)
      .then((res) => {
        if (!cancelled) setTakes(res.takes || []);
      })
      .catch(() => {
        if (!cancelled) setTakes([]);
      })
      .finally(() => {
        if (!cancelled) setLoadingTakes(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, segment.id, segment.active_take_id]);

  // Load non-destructive edit revision history for active take
  useEffect(() => {
    if (!resolvedTakeId) {
      setEditHistory(null);
      return;
    }
    let cancelled = false;
    setLoadingEdits(true);
    listTakeEditRevisions(projectId, segment.id, resolvedTakeId)
      .then((res) => {
        if (!cancelled) setEditHistory(res);
      })
      .catch(() => {
        if (!cancelled) setEditHistory(null);
      })
      .finally(() => {
        if (!cancelled) setLoadingEdits(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, segment.id, resolvedTakeId]);

  const clearSelection = useCallback(() => {
    if (activeRegionRef.current) {
      try {
        activeRegionRef.current.remove();
      } catch {
        // ignore
      }
      activeRegionRef.current = null;
    }
    setSelectionRange(null);
  }, []);

  // Load WaveSurfer v7 + RegionsPlugin + TimelinePlugin
  useEffect(() => {
    let cancelled = false;
    setWaveError(null);
    setIsPlaying(false);
    setCurrentTime(0);
    setDuration(0);
    setSelectionRange(null);
    activeRegionRef.current = null;

    if (wsRef.current) {
      wsRef.current.destroy();
      wsRef.current = null;
    }
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    }

    if (!segment.audio_url || !containerRef.current) return;

    const mount = async () => {
      setLoadingWave(true);
      try {
        const entry = await audioCache.load(
          projectId,
          segment.id,
          resolvedTakeId || undefined,
          previewRaw,
        );
        if (cancelled || !containerRef.current) return;

        const blob = new Blob([entry.rawBytes], { type: "audio/wav" });
        const url = URL.createObjectURL(blob);
        objectUrlRef.current = url;

        const regions = RegionsPlugin.create();
        const plugins: Array<
          ReturnType<typeof RegionsPlugin.create> | ReturnType<typeof TimelinePlugin.create>
        > = [regions];
        if (timelineRef.current) {
          plugins.push(
            TimelinePlugin.create({
              container: timelineRef.current,
              height: 18,
              style: {
                fontSize: "9px",
                color: "rgba(148, 163, 184, 0.9)",
              },
            }),
          );
        }

        const ws = WaveSurfer.create({
          container: containerRef.current,
          height: 76,
          waveColor: previewRaw ? "rgba(148, 163, 184, 0.45)" : "rgba(115, 115, 115, 0.48)",
          progressColor: previewRaw ? "#f59e0b" : "#10b981",
          cursorColor: previewRaw ? "#f59e0b" : "#10b981",
          cursorWidth: 2,
          barWidth: 2,
          barGap: 1.5,
          barRadius: 2,
          normalize: true,
          minPxPerSec: zoomPxPerSec,
          plugins,
          url,
        });

        regions.enableDragSelection({
          color: "rgba(239, 68, 68, 0.24)",
        });

        regions.on("region-created", (region) => {
          // Keep a single active selection region at a time
          if (activeRegionRef.current && activeRegionRef.current.id !== region.id) {
            try {
              activeRegionRef.current.remove();
            } catch {
              // ignore
            }
          }
          activeRegionRef.current = region;
          if (!cancelled) {
            setSelectionRange({ start: region.start, end: region.end });
          }
        });

        regions.on("region-updated", (region) => {
          activeRegionRef.current = region;
          if (!cancelled) {
            setSelectionRange({ start: region.start, end: region.end });
          }
        });

        ws.on("ready", () => {
          if (!cancelled) {
            setDuration(ws.getDuration());
            setLoadingWave(false);
          }
        });
        ws.on("timeupdate", (t) => {
          if (!cancelled) setCurrentTime(t);
        });
        ws.on("play", () => {
          if (!cancelled) setIsPlaying(true);
        });
        ws.on("pause", () => {
          if (!cancelled) setIsPlaying(false);
        });
        ws.on("finish", () => {
          if (!cancelled) setIsPlaying(false);
        });
        ws.on("error", (err) => {
          if (!cancelled) {
            setWaveError(String(err));
            setLoadingWave(false);
          }
        });

        regionsRef.current = regions;
        wsRef.current = ws;
      } catch (err: unknown) {
        if (!cancelled) {
          setWaveError(err instanceof Error ? err.message : "Failed to load clip audio.");
          setLoadingWave(false);
        }
      }
    };

    void mount();

    return () => {
      cancelled = true;
      if (wsRef.current) {
        wsRef.current.destroy();
        wsRef.current = null;
      }
      regionsRef.current = null;
      activeRegionRef.current = null;
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = null;
      }
    };
  }, [
    projectId,
    segment.id,
    segment.audio_url,
    resolvedTakeId,
    previewRaw,
    waveReloadToken,
    audioCache,
  ]);

  // Apply zoom smoothly when user adjusts zoom
  useEffect(() => {
    if (wsRef.current && duration > 0) {
      try {
        wsRef.current.zoom(zoomPxPerSec);
      } catch {
        // ignore if not ready
      }
    }
  }, [zoomPxPerSec, duration]);

  const applyNewEditHistory = useCallback(
    (next: SegmentTakeEditHistoryResponse, toastMsg: string) => {
      setEditHistory(next);
      setPreviewRaw(false);
      clearSelection();
      audioCache.invalidate(projectId, segment.id, resolvedTakeId || undefined);
      setWaveReloadToken((t) => t + 1);
      onTakeActivated();
      toast.success(toastMsg);
    },
    [audioCache, clearSelection, onTakeActivated, projectId, resolvedTakeId, segment.id],
  );

  const handleCutSelection = async () => {
    if (!resolvedTakeId || !selectionRange || mutatingEdit) return;
    const startMs = Math.max(0, Math.round(selectionRange.start * 1000));
    const endMs = Math.max(startMs, Math.round(selectionRange.end * 1000));
    if (endMs - startMs < 20) {
      toast.error("Select at least 20ms to cut.");
      return;
    }

    setMutatingEdit(true);
    try {
      const nextOps: SegmentTakeEditOp[] = [
        ...activeOps,
        { op: "cut", start_ms: startMs, end_ms: endMs, crossfade_ms: 4 },
      ];
      const estDurationMs = Math.max(0, Math.round(duration * 1000) - (endMs - startMs));
      const res = await createTakeEditRevision(projectId, segment.id, resolvedTakeId, {
        ops: nextOps,
        label: `Cut ${(startMs / 1000).toFixed(2)}s–${(endMs / 1000).toFixed(2)}s`,
        resulting_duration_ms: estDurationMs,
      });
      applyNewEditHistory(res, `Cut ${endMs - startMs}ms with 4ms micro-crossfade`);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to apply cut.");
    } finally {
      setMutatingEdit(false);
    }
  };

  const handleInsertSilence = async () => {
    if (!resolvedTakeId || mutatingEdit) return;
    const atMs = Math.max(0, Math.round(currentTime * 1000));

    setMutatingEdit(true);
    try {
      const nextOps: SegmentTakeEditOp[] = [
        ...activeOps,
        { op: "insert_silence", at_ms: atMs, duration_ms: silenceDurationMs, crossfade_ms: 4 },
      ];
      const estDurationMs = Math.round(duration * 1000) + silenceDurationMs;
      const res = await createTakeEditRevision(projectId, segment.id, resolvedTakeId, {
        ops: nextOps,
        label: `Insert +${silenceDurationMs}ms @ ${(atMs / 1000).toFixed(2)}s`,
        resulting_duration_ms: estDurationMs,
      });
      applyNewEditHistory(res, `Inserted ${silenceDurationMs}ms silence at ${(atMs / 1000).toFixed(2)}s`);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to insert silence.");
    } finally {
      setMutatingEdit(false);
    }
  };

  const handleUndo = async () => {
    if (!resolvedTakeId || !canUndo || mutatingEdit) return;
    setMutatingEdit(true);
    try {
      if (activeChronoIndex === 0) {
        const res = await revertTakeEdits(projectId, segment.id, resolvedTakeId);
        applyNewEditHistory(res, "Undid to original audio");
      } else {
        const prevRev = chronologicalRevisions[activeChronoIndex - 1];
        const res = await activateTakeEditRevision(projectId, segment.id, resolvedTakeId, prevRev.id);
        applyNewEditHistory(res, `Undid to Rev #${prevRev.revision_number}`);
      }
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Undo failed.");
    } finally {
      setMutatingEdit(false);
    }
  };

  const handleRedo = async () => {
    if (!resolvedTakeId || !canRedo || mutatingEdit) return;
    const nextRev = chronologicalRevisions[activeChronoIndex + 1];
    if (!nextRev) return;
    setMutatingEdit(true);
    try {
      const res = await activateTakeEditRevision(projectId, segment.id, resolvedTakeId, nextRev.id);
      applyNewEditHistory(res, `Redid to Rev #${nextRev.revision_number}`);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Redo failed.");
    } finally {
      setMutatingEdit(false);
    }
  };

  // Keyboard shortcuts: Cmd/Ctrl+Z = Undo, Cmd/Ctrl+Shift+Z or Ctrl+Y = Redo
  const undoRedoRef = useRef({ handleUndo, handleRedo });
  undoRedoRef.current = { handleUndo, handleRedo };
  useEffect(() => {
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
      const mod = e.metaKey || e.ctrlKey;
      if (!mod) return;
      if (e.key.toLowerCase() === "z" && !e.shiftKey) {
        e.preventDefault();
        void undoRedoRef.current.handleUndo();
      } else if ((e.key.toLowerCase() === "z" && e.shiftKey) || e.key.toLowerCase() === "y") {
        e.preventDefault();
        void undoRedoRef.current.handleRedo();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleRestoreRevision = async (revisionId: string, revNum: number) => {
    if (!resolvedTakeId || mutatingEdit) return;
    setMutatingEdit(true);
    try {
      const res = await activateTakeEditRevision(projectId, segment.id, resolvedTakeId, revisionId);
      applyNewEditHistory(res, `Restored Rev #${revNum}`);
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to restore revision.");
    } finally {
      setMutatingEdit(false);
    }
  };

  const handleRevertToOriginal = async () => {
    if (!resolvedTakeId || !hasActiveEdits || mutatingEdit) return;
    setMutatingEdit(true);
    try {
      const res = await revertTakeEdits(projectId, segment.id, resolvedTakeId);
      applyNewEditHistory(res, "Reverted to original untouched audio");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to revert take.");
    } finally {
      setMutatingEdit(false);
    }
  };

  const handleActivateTake = async (take: SegmentTake) => {
    if (take.is_active || activatingTakeId) return;
    setActivatingTakeId(take.id);
    try {
      await activateSegmentTake(projectId, segment.id, take.id);
      audioCache.invalidate(projectId, segment.id);
      toast.success(`Switched to Take #${take.take_number}`);
      onTakeActivated();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to switch take.");
    } finally {
      setActivatingTakeId(null);
    }
  };

  const selectionMs = selectionRange
    ? Math.max(0, Math.round((selectionRange.end - selectionRange.start) * 1000))
    : 0;

  return (
    <div className="p-4 space-y-4">
      {/* Header */}
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
            Clip & Waveform Editor
          </div>
          <h3 className="text-sm font-semibold text-foreground mt-0.5 truncate">
            Line {segmentIndex + 1} · {segment.speaker || "Narrator"}
          </h3>
          <div className="flex items-center gap-1.5 mt-1 flex-wrap">
            {segment.delivery_type && (
              <span className="px-1.5 py-0.5 rounded bg-muted text-[10px] text-muted-foreground capitalize">
                {segment.delivery_type.replace("_", " ")}
              </span>
            )}
            {segment.emotion && (
              <span className="px-1.5 py-0.5 rounded bg-muted text-[10px] italic text-muted-foreground">
                {segment.emotion.replace(/^\[|\]$/g, "")}
              </span>
            )}
            {hasActiveEdits && (
              <span className="px-1.5 py-0.5 rounded-full bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 text-[10px] font-medium">
                Edited ({activeOps.length} {activeOps.length === 1 ? "op" : "ops"})
              </span>
            )}
            {segment.take_freshness === "stale" && (
              <span className="px-1.5 py-0.5 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-300 text-[10px] font-medium">
                Stale
              </span>
            )}
          </div>
        </div>

        {/* Undo / Redo quick controls (Descript + Riverside pattern) */}
        {resolvedTakeId && (
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              disabled={!canUndo || mutatingEdit}
              onClick={handleUndo}
              className="p-1.5 rounded-md border border-border/70 text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-35 cursor-pointer"
              title="Undo edit"
            >
              <RiArrowGoBackLine className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              disabled={!canRedo || mutatingEdit}
              onClick={handleRedo}
              className="p-1.5 rounded-md border border-border/70 text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-35 cursor-pointer"
              title="Redo edit"
            >
              <RiArrowGoForwardLine className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* WaveSurfer v7 Interactive Editor */}
      <div className="rounded-xl border border-border/80 bg-muted/20 p-3 space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={!segment.audio_url || loadingWave}
            onClick={() => wsRef.current?.playPause()}
            className="h-7 px-2.5 text-xs gap-1"
          >
            {loadingWave ? (
              <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
            ) : isPlaying ? (
              <RiPauseFill className="h-3.5 w-3.5" />
            ) : (
              <RiPlayFill className="h-3.5 w-3.5" />
            )}
            <span>{isPlaying ? "Pause" : "Play"}</span>
          </Button>

          <span className="text-[11px] font-mono text-muted-foreground tabular-nums">
            {currentTime.toFixed(2)}s / {duration.toFixed(2)}s
          </span>

          <div className="flex items-center gap-1">
            {hasActiveEdits && (
              <button
                type="button"
                onClick={() => setPreviewRaw((r) => !r)}
                className={cn(
                  "px-2 py-0.5 rounded text-[10px] font-medium transition-colors cursor-pointer",
                  previewRaw
                    ? "bg-amber-500/20 text-amber-700 dark:text-amber-300"
                    : "bg-muted text-muted-foreground hover:text-foreground",
                )}
                title="Toggle between edited audio and untouched original take"
              >
                {previewRaw ? "Raw" : "Edited"}
              </button>
            )}
            <button
              type="button"
              onClick={() => setZoomPxPerSec((z) => Math.max(25, z - 35))}
              className="p-1 rounded hover:bg-muted text-muted-foreground hover:text-foreground cursor-pointer"
              title="Zoom out"
            >
              <RiZoomOutLine className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setZoomPxPerSec((z) => Math.min(350, z + 35))}
              className="p-1 rounded hover:bg-muted text-muted-foreground hover:text-foreground cursor-pointer"
              title="Zoom in"
            >
              <RiZoomInLine className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* Waveform + Time Ruler */}
        <div className="relative rounded-lg bg-background border border-border/60 px-2 py-1.5 overflow-x-auto">
          {!segment.audio_url ? (
            <div className="h-[88px] flex items-center justify-center text-xs text-muted-foreground">
              No audio synthesized for this line yet.
            </div>
          ) : (
            <>
              <div ref={timelineRef} className="w-full" />
              <div ref={containerRef} className="w-full" />
            </>
          )}
        </div>

        {/* Contextual Selection Readout or Helper Hint */}
        {segment.audio_url && (
          <div className="flex items-center justify-between gap-2 text-[10px] text-muted-foreground">
            {selectionRange ? (
              <div className="flex items-center gap-2 text-red-600 dark:text-red-400 font-mono">
                <span>
                  Selected {selectionRange.start.toFixed(2)}s – {selectionRange.end.toFixed(2)}s (
                  {selectionMs}ms)
                </span>
                <button
                  type="button"
                  onClick={() => activeRegionRef.current?.play()}
                  className="underline hover:opacity-80 cursor-pointer"
                >
                  Audition
                </button>
                <button
                  type="button"
                  onClick={clearSelection}
                  className="p-0.5 rounded hover:bg-muted cursor-pointer"
                  title="Clear selection"
                >
                  <RiCloseLine className="h-3 w-3" />
                </button>
              </div>
            ) : (
              <span>Drag across waveform to select a region to cut, or click to place playhead.</span>
            )}
          </div>
        )}

        {/* Non-Destructive Edit Actions */}
        {resolvedTakeId && segment.audio_url && !previewRaw && (
          <div className="pt-2 border-t border-border/60 space-y-2">
            <div className="flex items-center gap-1.5 flex-wrap">
              <Button
                type="button"
                size="sm"
                variant={selectionRange ? "destructive" : "outline"}
                disabled={!selectionRange || selectionMs < 20 || mutatingEdit}
                onClick={handleCutSelection}
                className="h-7 px-2.5 text-xs gap-1"
                title="Non-destructively cut the selected waveform region with 4ms micro-crossfade"
              >
                {mutatingEdit ? (
                  <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <RiScissorsLine className="h-3.5 w-3.5" />
                )}
                <span>Cut Selection</span>
              </Button>

              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={mutatingEdit || loadingWave}
                onClick={handleInsertSilence}
                className="h-7 px-2.5 text-xs gap-1"
                title={`Insert ${silenceDurationMs}ms of silence at playhead (${currentTime.toFixed(2)}s)`}
              >
                <RiSpace className="h-3.5 w-3.5" />
                <span>+{silenceDurationMs}ms Silence</span>
              </Button>

              {hasActiveEdits && (
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  disabled={mutatingEdit}
                  onClick={handleRevertToOriginal}
                  className="h-7 px-2 text-xs gap-1 text-muted-foreground hover:text-foreground ml-auto"
                  title="Restore untouched original R2 take audio"
                >
                  <RiRestartLine className="h-3.5 w-3.5" />
                  <span>Revert</span>
                </Button>
              )}
            </div>

            {/* Silence preset pills */}
            <div className="flex items-center gap-1 text-[10px] text-muted-foreground">
              <span>Silence length:</span>
              {SILENCE_PRESETS_MS.map((ms) => (
                <button
                  key={ms}
                  type="button"
                  onClick={() => setSilenceDurationMs(ms)}
                  className={cn(
                    "px-1.5 py-0.5 rounded font-mono transition-colors cursor-pointer",
                    silenceDurationMs === ms
                      ? "bg-foreground text-background"
                      : "bg-muted/70 hover:bg-muted text-muted-foreground",
                  )}
                >
                  {ms}ms
                </button>
              ))}
            </div>
          </div>
        )}

        {waveError && (
          <p className="text-[11px] text-red-600 dark:text-red-400">{waveError}</p>
        )}
      </div>

      {/* Script text preview */}
      <div className="rounded-lg bg-muted/30 border border-border/50 px-3 py-2 text-xs leading-relaxed text-foreground/90">
        {segment.text}
      </div>

      {/* Non-Destructive Edit Revision History */}
      {resolvedTakeId && (revisions.length > 0 || loadingEdits) && (
        <div className="space-y-2 pt-2 border-t border-border/60">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-semibold text-foreground flex items-center gap-1.5">
              <RiHistoryLine className="h-3.5 w-3.5 text-muted-foreground" />
              Edit History ({revisions.length})
            </span>
            {loadingEdits && <RiLoader4Line className="h-3 w-3 animate-spin text-muted-foreground" />}
          </div>

          <div className="space-y-1 max-h-40 overflow-y-auto pr-0.5">
            {revisions.map((rev) => (
              <div
                key={rev.id}
                className={cn(
                  "rounded-lg border px-2.5 py-1.5 flex items-center justify-between gap-2 text-xs transition-colors",
                  rev.is_active
                    ? "border-emerald-500/50 bg-emerald-500/5"
                    : "border-border/60 bg-background/60",
                )}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono text-[10px] text-muted-foreground">
                      Rev #{rev.revision_number}
                    </span>
                    <span className="text-[11px] font-medium text-foreground truncate">
                      {rev.label}
                    </span>
                  </div>
                  <div className="text-[10px] text-muted-foreground font-mono">
                    {rev.ops_json.length} {rev.ops_json.length === 1 ? "edit" : "edits"}
                    {rev.resulting_duration_ms ? ` · ${(rev.resulting_duration_ms / 1000).toFixed(2)}s` : ""}
                  </div>
                </div>
                {rev.is_active ? (
                  <span className="text-[10px] font-semibold text-emerald-600 dark:text-emerald-400 shrink-0">
                    Active
                  </span>
                ) : (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={mutatingEdit}
                    onClick={() => handleRestoreRevision(rev.id, rev.revision_number)}
                    className="h-6 px-2 text-[10px] shrink-0"
                  >
                    Restore
                  </Button>
                )}
              </div>
            ))}

            {/* Original untouched take row */}
            <div
              className={cn(
                "rounded-lg border px-2.5 py-1.5 flex items-center justify-between gap-2 text-xs transition-colors",
                !activeRevisionId
                  ? "border-emerald-500/50 bg-emerald-500/5"
                  : "border-border/60 bg-background/60",
              )}
            >
              <div className="min-w-0">
                <span className="text-[11px] font-medium text-foreground">
                  Original (Raw Take)
                </span>
                <div className="text-[10px] text-muted-foreground">
                  Untouched synthesized audio in R2
                </div>
              </div>
              {!activeRevisionId ? (
                <span className="text-[10px] font-semibold text-emerald-600 dark:text-emerald-400 shrink-0">
                  Active
                </span>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={mutatingEdit}
                  onClick={handleRevertToOriginal}
                  className="h-6 px-2 text-[10px] shrink-0"
                >
                  Revert
                </Button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Take History Variations (ElevenLabs Variations pattern) */}
      <div className="space-y-2 pt-2 border-t border-border/60">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-semibold text-foreground">
            Take History ({takes.length})
          </span>
          {loadingTakes && <RiLoader4Line className="h-3 w-3 animate-spin text-muted-foreground" />}
        </div>

        {takes.length === 0 ? (
          <p className="text-[11px] text-muted-foreground">
            No versioned takes recorded yet for this segment.
          </p>
        ) : (
          <div className="space-y-1.5 max-h-48 overflow-y-auto pr-0.5">
            {takes.map((t) => (
              <div
                key={t.id}
                className={cn(
                  "rounded-lg border px-2.5 py-2 flex items-center justify-between gap-2 transition-colors",
                  t.is_active
                    ? "border-emerald-500/50 bg-emerald-500/5"
                    : "border-border/60 bg-background/60 hover:border-border",
                )}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="text-xs font-semibold text-foreground">
                      Take #{t.take_number}
                    </span>
                    {t.is_active && (
                      <span className="inline-flex items-center gap-0.5 text-[10px] font-medium text-emerald-600 dark:text-emerald-400">
                        <RiCheckLine className="h-3 w-3" />
                        Active
                      </span>
                    )}
                  </div>
                  <div className="text-[10px] text-muted-foreground font-mono truncate mt-0.5">
                    {t.tts_model}
                    {t.duration_ms ? ` · ${(t.duration_ms / 1000).toFixed(2)}s` : ""}
                    {t.seed != null ? ` · seed ${t.seed}` : ""}
                  </div>
                </div>

                {!t.is_active && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={activatingTakeId === t.id}
                    onClick={() => handleActivateTake(t)}
                    className="h-6 px-2 text-[11px] shrink-0"
                  >
                    {activatingTakeId === t.id ? (
                      <RiLoader4Line className="h-3 w-3 animate-spin" />
                    ) : (
                      "Use"
                    )}
                  </Button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
