import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  RiAddLine,
  RiLoader4Line,
  RiPlayFill,
  RiRestartLine,
  RiStopFill,
  RiSubtractLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { ScriptSegment } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { StaticWaveform } from "@/components/ui/waveform";
import { updateSegment } from "@/services/chapters";
import {
  computeWaveformPeaks,
  resolveSemanticPauseMs,
  type AudioPacingDefaults,
  type StudioAudioCache,
} from "./studio-audio-cache";

interface StudioJoinInspectorProps {
  projectId: string;
  leftSegment: ScriptSegment;
  rightSegment?: ScriptSegment;
  leftIndex: number;
  pacingConfig?: Partial<AudioPacingDefaults> | null;
  audioCache: StudioAudioCache;
  onPauseSaved: (segmentId: string, pauseAfterMs: number | null) => void;
}

const PREVIEW_WINDOW_SEC = 2.0;

/**
 * Inspect Join Editor (Phase 2A):
 * Renders [last 2s of Segment N] + [visual pause gap] + [first 2s of Segment N+1],
 * plays only that ~4s transition seam via Web Audio API, and lets the user nudge
 * `pause_after_ms` or reset to Novelova's semantic default.
 */
export function StudioJoinInspector({
  projectId,
  leftSegment,
  rightSegment,
  leftIndex,
  pacingConfig,
  audioCache,
  onPauseSaved,
}: StudioJoinInspectorProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [leftBuf, setLeftBuf] = useState<AudioBuffer | null>(null);
  const [rightBuf, setRightBuf] = useState<AudioBuffer | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [playProgressSec, setPlayProgressSec] = useState(0);
  const [saving, setSaving] = useState(false);
  const [stepMs, setStepMs] = useState<50 | 100>(50);

  const sourcesRef = useRef<AudioBufferSourceNode[]>([]);
  const rafRef = useRef<number>(0);

  const resolved = useMemo(
    () => resolveSemanticPauseMs(leftSegment, rightSegment, pacingConfig),
    [leftSegment, rightSegment, pacingConfig],
  );
  const [draftPauseMs, setDraftPauseMs] = useState<number>(resolved.pauseMs);

  useEffect(() => {
    setDraftPauseMs(resolved.pauseMs);
  }, [resolved.pauseMs, leftSegment.id]);

  const stopPlayback = useCallback(() => {
    cancelAnimationFrame(rafRef.current);
    for (const src of sourcesRef.current) {
      try {
        src.onended = null;
        src.stop();
        src.disconnect();
      } catch {
        // ignore already stopped
      }
    }
    sourcesRef.current = [];
    setIsPlaying(false);
    setPlayProgressSec(0);
  }, []);

  useEffect(() => {
    let cancelled = false;
    stopPlayback();
    setLeftBuf(null);
    setRightBuf(null);
    setError(null);

    const loadBuffers = async () => {
      if (!leftSegment.audio_url && !rightSegment?.audio_url) return;
      setLoading(true);
      try {
        const [lEntry, rEntry] = await Promise.all([
          leftSegment.audio_url
            ? audioCache.load(projectId, leftSegment.id, leftSegment.active_take_id || undefined)
            : Promise.resolve(null),
          rightSegment?.audio_url
            ? audioCache.load(projectId, rightSegment.id, rightSegment.active_take_id || undefined)
            : Promise.resolve(null),
        ]);
        if (cancelled) return;
        setLeftBuf(lEntry?.buffer ?? null);
        setRightBuf(rEntry?.buffer ?? null);
      } catch (err: unknown) {
        if (!cancelled) {
          setError(
            err instanceof Error
              ? err.message
              : "Could not decode segment audio for join preview.",
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void loadBuffers();
    return () => {
      cancelled = true;
      stopPlayback();
    };
  }, [
    projectId,
    leftSegment.id,
    leftSegment.audio_url,
    leftSegment.active_take_id,
    rightSegment?.id,
    rightSegment?.audio_url,
    rightSegment?.active_take_id,
    audioCache,
    stopPlayback,
  ]);

  const leftWindowSec = leftBuf ? Math.min(PREVIEW_WINDOW_SEC, leftBuf.duration) : 0;
  const rightWindowSec = rightBuf ? Math.min(PREVIEW_WINDOW_SEC, rightBuf.duration) : 0;
  const gapSec = rightSegment ? draftPauseMs / 1000 : 0;
  const totalSec = Math.max(0.01, leftWindowSec + gapSec + rightWindowSec);

  const leftPeaks = useMemo(() => {
    if (!leftBuf) return [];
    const from = Math.max(0, leftBuf.duration - leftWindowSec);
    return computeWaveformPeaks(leftBuf, from, leftWindowSec, 64);
  }, [leftBuf, leftWindowSec]);

  const rightPeaks = useMemo(() => {
    if (!rightBuf) return [];
    return computeWaveformPeaks(rightBuf, 0, rightWindowSec, 64);
  }, [rightBuf, rightWindowSec]);

  const playJoin = async () => {
    if (!leftBuf || (rightSegment && !rightBuf)) return;
    stopPlayback();
    try {
      const ctx = audioCache.getContext();
      await ctx.resume();
      const startAt = ctx.currentTime + 0.03;

      const s1 = ctx.createBufferSource();
      s1.buffer = leftBuf;
      s1.connect(ctx.destination);
      const leftOffset = Math.max(0, leftBuf.duration - leftWindowSec);
      s1.start(startAt, leftOffset, leftWindowSec);

      const created: AudioBufferSourceNode[] = [s1];
      if (rightSegment && rightBuf) {
        const s2 = ctx.createBufferSource();
        s2.buffer = rightBuf;
        s2.connect(ctx.destination);
        s2.start(startAt + leftWindowSec + gapSec, 0, rightWindowSec);
        created.push(s2);
      }

      sourcesRef.current = created;
      setIsPlaying(true);

      const lastNode = created[created.length - 1];
      lastNode.onended = () => {
        stopPlayback();
      };

      const tick = () => {
        const elapsed = Math.max(0, Math.min(totalSec, ctx.currentTime - startAt));
        setPlayProgressSec(elapsed);
        if (elapsed < totalSec && sourcesRef.current.length > 0) {
          rafRef.current = requestAnimationFrame(tick);
        }
      };
      rafRef.current = requestAnimationFrame(tick);
    } catch (err: unknown) {
      stopPlayback();
      setError(err instanceof Error ? err.message : "Could not play audio join.");
    }
  };

  const persistPause = async (nextMs: number | null) => {
    setSaving(true);
    try {
      await updateSegment(projectId, leftSegment.id, { pause_after_ms: nextMs });
      onPauseSaved(leftSegment.id, nextMs);
      toast.success(
        nextMs === null
          ? "Pause reset to semantic default"
          : `Join pause saved (${nextMs} ms)`,
      );
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to save pause override.");
    } finally {
      setSaving(false);
    }
  };

  const nudgePause = (delta: number) => {
    stopPlayback();
    const clamped = Math.max(0, Math.min(10000, draftPauseMs + delta));
    setDraftPauseMs(clamped);
  };

  const leftPct = (leftWindowSec / totalSec) * 100;
  const gapPct = (gapSec / totalSec) * 100;
  const rightPct = (rightWindowSec / totalSec) * 100;
  const playheadPct = Math.max(0, Math.min(100, (playProgressSec / totalSec) * 100));

  const isDirty =
    draftPauseMs !== resolved.pauseMs ||
    (!resolved.isCustom && draftPauseMs !== resolved.pauseMs);

  return (
    <div className="p-4 space-y-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
            {rightSegment ? "Inspect Audio Join" : "End of Chapter"}
          </div>
          <h3 className="text-sm font-semibold text-foreground mt-0.5">
            {rightSegment
              ? `Line ${leftIndex + 1} → Line ${leftIndex + 2}`
              : `Line ${leftIndex + 1} · Final line`}
          </h3>
          <p className="text-[11px] text-muted-foreground mt-0.5">
            {leftSegment.speaker || "Narrator"}
            {rightSegment ? ` → ${rightSegment.speaker || "Narrator"}` : ""}
            {" · "}
            <span className="capitalize">{resolved.ruleLabel}</span>
          </p>
        </div>

        <Button
          size="sm"
          variant={isPlaying ? "destructive" : "default"}
          disabled={loading || !leftBuf || (Boolean(rightSegment) && !rightBuf)}
          onClick={() => (isPlaying ? stopPlayback() : void playJoin())}
          className="h-8 px-3 text-xs gap-1.5 shrink-0"
        >
          {loading ? (
            <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
          ) : isPlaying ? (
            <RiStopFill className="h-3.5 w-3.5" />
          ) : (
            <RiPlayFill className="h-3.5 w-3.5" />
          )}
          <span>{isPlaying ? "Stop" : "Listen to Join"}</span>
        </Button>
      </div>

      {/* Visual [Last 2s] + [Gap] + [First 2s] Seam Waveform */}
      <div className="rounded-xl border border-border/80 bg-muted/20 p-3 space-y-2">
        <div className="flex items-center justify-between text-[10px] font-mono text-muted-foreground">
          <span>End of #{leftIndex + 1} ({leftWindowSec.toFixed(1)}s)</span>
          {rightSegment && (
            <span className="text-amber-600 dark:text-amber-400 font-semibold">
              Gap {draftPauseMs}ms
            </span>
          )}
          {rightSegment && <span>Start of #{leftIndex + 2} ({rightWindowSec.toFixed(1)}s)</span>}
        </div>

        <div className="relative h-14 w-full rounded-lg bg-background border border-border/60 overflow-hidden flex items-center">
          {loading ? (
            <div className="w-full flex items-center justify-center gap-2 text-xs text-muted-foreground">
              <RiLoader4Line className="h-3.5 w-3.5 animate-spin" />
              <span>Decoding seam audio…</span>
            </div>
          ) : !leftBuf ? (
            <div className="w-full text-center text-[11px] text-muted-foreground px-2">
              Synthesize both adjacent takes to preview the audio join.
            </div>
          ) : (
            <>
              <div
                style={{ width: `${leftPct}%` }}
                className="h-full px-1 flex items-center bg-emerald-500/5 border-r border-dashed border-border"
              >
                <StaticWaveform
                  peaks={leftPeaks}
                  height={42}
                  barColor="rgba(16, 185, 129, 0.55)"
                  progressColor="rgba(16, 185, 129, 0.95)"
                  progress={leftWindowSec > 0 ? Math.min(1, playProgressSec / leftWindowSec) : 0}
                />
              </div>

              {rightSegment && (
                <div
                  style={{ width: `${gapPct}%`, minWidth: gapSec > 0 ? 6 : 0 }}
                  className="h-full bg-amber-500/10 flex items-center justify-center border-r border-dashed border-border"
                >
                  {gapPct >= 10 && (
                    <span className="text-[9px] font-mono text-amber-700 dark:text-amber-300 truncate px-0.5">
                      {draftPauseMs}ms
                    </span>
                  )}
                </div>
              )}

              {rightSegment && rightBuf && (
                <div
                  style={{ width: `${rightPct}%` }}
                  className="h-full px-1 flex items-center bg-sky-500/5"
                >
                  <StaticWaveform
                    peaks={rightPeaks}
                    height={42}
                    barColor="rgba(14, 165, 233, 0.55)"
                    progressColor="rgba(14, 165, 233, 0.95)"
                    progress={
                      rightWindowSec > 0
                        ? Math.max(0, Math.min(1, (playProgressSec - leftWindowSec - gapSec) / rightWindowSec))
                        : 0
                    }
                  />
                </div>
              )}

              {isPlaying && (
                <div
                  style={{ left: `${playheadPct}%` }}
                  className="absolute top-0 bottom-0 w-0.5 bg-foreground pointer-events-none"
                />
              )}
            </>
          )}
        </div>

        <p className="text-[10px] text-muted-foreground">
          Dry speech join preview · Adjusting pauses only marks the final master for CPU rebuild (no GPU speech regeneration).
        </p>
      </div>

      {error && (
        <div className="text-xs text-red-600 dark:text-red-400 bg-red-50 dark:bg-red-950/30 border border-red-200/70 dark:border-red-900/50 rounded-lg px-3 py-2">
          {error}
        </div>
      )}

      {/* Pause Nudge Controls */}
      {rightSegment && (
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-foreground">Pause duration (ms)</span>
            <div className="inline-flex rounded-md border border-border overflow-hidden text-[10px]">
              {([50, 100] as const).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setStepMs(s)}
                  className={`px-2 py-0.5 cursor-pointer transition-colors ${
                    stepMs === s
                      ? "bg-foreground text-background font-semibold"
                      : "bg-background text-muted-foreground hover:text-foreground"
                  }`}
                >
                  ±{s}ms
                </button>
              ))}
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="icon"
              variant="outline"
              className="h-8 w-8 shrink-0"
              onClick={() => nudgePause(-stepMs)}
              disabled={draftPauseMs <= 0}
              title={`Decrease pause by ${stepMs}ms`}
            >
              <RiSubtractLine className="h-4 w-4" />
            </Button>

            <input
              type="number"
              min={0}
              max={10000}
              step={10}
              value={draftPauseMs}
              onChange={(e) => {
                stopPlayback();
                const parsed = Number(e.target.value);
                if (Number.isFinite(parsed)) {
                  setDraftPauseMs(Math.max(0, Math.min(10000, Math.round(parsed))));
                }
              }}
              className="h-8 flex-1 rounded-md border border-border bg-background px-2.5 text-center font-mono text-xs text-foreground"
            />

            <Button
              type="button"
              size="icon"
              variant="outline"
              className="h-8 w-8 shrink-0"
              onClick={() => nudgePause(stepMs)}
              disabled={draftPauseMs >= 10000}
              title={`Increase pause by ${stepMs}ms`}
            >
              <RiAddLine className="h-4 w-4" />
            </Button>
          </div>

          <div className="flex items-center gap-2 pt-1">
            <Button
              type="button"
              size="sm"
              disabled={saving || !isDirty}
              onClick={() => void persistPause(draftPauseMs)}
              className="flex-1 h-8 text-xs"
            >
              {saving ? <RiLoader4Line className="h-3.5 w-3.5 animate-spin mr-1.5" /> : null}
              Save Pause
            </Button>

            {resolved.isCustom && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={saving}
                onClick={() => void persistPause(null)}
                className="h-8 text-xs gap-1"
                title="Reset to Novelova semantic pacing default"
              >
                <RiRestartLine className="h-3.5 w-3.5" />
                <span>Default</span>
              </Button>
            )}
          </div>
        </div>
      )}

      {/* Adjacent script snippets for context */}
      <div className="space-y-2 pt-2 border-t border-border/60">
        <div className="rounded-lg bg-muted/30 px-2.5 py-2 text-[11px] leading-relaxed">
          <span className="font-semibold text-foreground">#{leftIndex + 1} </span>
          <span className="text-muted-foreground line-clamp-2">{leftSegment.text}</span>
        </div>
        {rightSegment && (
          <div className="rounded-lg bg-muted/30 px-2.5 py-2 text-[11px] leading-relaxed">
            <span className="font-semibold text-foreground">#{leftIndex + 2} </span>
            <span className="text-muted-foreground line-clamp-2">{rightSegment.text}</span>
          </div>
        )}
      </div>
    </div>
  );
}
