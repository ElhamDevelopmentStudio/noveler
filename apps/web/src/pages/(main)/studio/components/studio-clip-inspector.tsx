import { useEffect, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import {
  RiCheckLine,
  RiLoader4Line,
  RiPauseFill,
  RiPlayFill,
  RiZoomInLine,
  RiZoomOutLine,
} from "@remixicon/react";
import { toast } from "sonner";
import type { ScriptSegment, SegmentTake } from "@novelova/shared-types";
import { Button } from "@/components/ui/button";
import { activateSegmentTake, listSegmentTakes } from "@/services/chapters";
import type { StudioAudioCache } from "./studio-audio-cache";
import { cn } from "@/lib/utils";

interface StudioClipInspectorProps {
  projectId: string;
  segment: ScriptSegment;
  segmentIndex: number;
  audioCache: StudioAudioCache;
  onTakeActivated: () => void;
}

/**
 * Selected Clip Inspector:
 * - Interactive WaveSurfer.js v7 waveform with zoom, click-to-seek, and play/pause.
 * - Take History variations stack (ElevenLabs Studio style) with 1-click active take switching.
 */
export function StudioClipInspector({
  projectId,
  segment,
  segmentIndex,
  audioCache,
  onTakeActivated,
}: StudioClipInspectorProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const wsRef = useRef<WaveSurfer | null>(null);
  const objectUrlRef = useRef<string | null>(null);

  const [loadingWave, setLoadingWave] = useState(false);
  const [waveError, setWaveError] = useState<string | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [zoomPxPerSec, setZoomPxPerSec] = useState(60);

  const [takes, setTakes] = useState<SegmentTake[]>([]);
  const [loadingTakes, setLoadingTakes] = useState(false);
  const [activatingTakeId, setActivatingTakeId] = useState<string | null>(null);

  // Load WaveSurfer v7 for active segment take (via CORS-safe StudioAudioCache)
  useEffect(() => {
    let cancelled = false;
    setWaveError(null);
    setIsPlaying(false);
    setCurrentTime(0);
    setDuration(0);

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
          segment.active_take_id || undefined,
        );
        if (cancelled || !containerRef.current) return;

        const blob = new Blob([entry.rawBytes], { type: "audio/wav" });
        const url = URL.createObjectURL(blob);
        objectUrlRef.current = url;

        const ws = WaveSurfer.create({
          container: containerRef.current,
          height: 68,
          waveColor: "rgba(115, 115, 115, 0.45)",
          progressColor: "#10b981",
          cursorColor: "#10b981",
          cursorWidth: 2,
          barWidth: 2,
          barGap: 1.5,
          barRadius: 2,
          normalize: true,
          minPxPerSec: zoomPxPerSec,
          url,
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
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = null;
      }
    };
  }, [projectId, segment.id, segment.audio_url, segment.active_take_id, audioCache]);

  // Apply zoom smoothly when user adjusts zoom slider
  useEffect(() => {
    if (wsRef.current && duration > 0) {
      try {
        wsRef.current.zoom(zoomPxPerSec);
      } catch {
        // ignore if not ready
      }
    }
  }, [zoomPxPerSec, duration]);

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

  const handleActivateTake = async (take: SegmentTake) => {
    if (take.is_active || activatingTakeId) return;
    setActivatingTakeId(take.id);
    try {
      await activateSegmentTake(projectId, segment.id, take.id);
      toast.success(`Switched to Take #${take.take_number}`);
      onTakeActivated();
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to switch take.");
    } finally {
      setActivatingTakeId(null);
    }
  };

  return (
    <div className="p-4 space-y-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
            Clip Inspector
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
            {segment.take_freshness === "stale" && (
              <span className="px-1.5 py-0.5 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-300 text-[10px] font-medium">
                Stale
              </span>
            )}
          </div>
        </div>
      </div>

      {/* WaveSurfer v7 Interactive Clip Waveform */}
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
            <button
              type="button"
              onClick={() => setZoomPxPerSec((z) => Math.max(20, z - 30))}
              className="p-1 rounded hover:bg-muted text-muted-foreground hover:text-foreground cursor-pointer"
              title="Zoom out"
            >
              <RiZoomOutLine className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setZoomPxPerSec((z) => Math.min(300, z + 30))}
              className="p-1 rounded hover:bg-muted text-muted-foreground hover:text-foreground cursor-pointer"
              title="Zoom in"
            >
              <RiZoomInLine className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        <div className="relative min-h-[68px] rounded-lg bg-background border border-border/60 px-2 py-1 overflow-x-auto">
          {!segment.audio_url ? (
            <div className="h-[68px] flex items-center justify-center text-xs text-muted-foreground">
              No audio synthesized for this line yet.
            </div>
          ) : (
            <div ref={containerRef} className="w-full" />
          )}
        </div>

        {waveError && (
          <p className="text-[11px] text-red-600 dark:text-red-400">{waveError}</p>
        )}
      </div>

      {/* Script text preview */}
      <div className="rounded-lg bg-muted/30 border border-border/50 px-3 py-2 text-xs leading-relaxed text-foreground/90">
        {segment.text}
      </div>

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
          <div className="space-y-1.5 max-h-56 overflow-y-auto pr-0.5">
            {takes.map((t) => (
              <div
                key={t.id}
                className={cn(
                  "rounded-lg border px-2.5 py-2 flex items-center justify-between gap-2 transition-colors",
                  t.is_active
                    ? "border-emerald-500/50 bg-emerald-500/5"
                    : "border-border/70 bg-background hover:bg-muted/40",
                )}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="text-xs font-semibold text-foreground">
                      Take #{t.take_number}
                    </span>
                    {t.is_active && (
                      <span className="inline-flex items-center gap-0.5 px-1.5 py-0.2 rounded-full bg-emerald-500/15 text-emerald-700 dark:text-emerald-400 text-[10px] font-medium">
                        <RiCheckLine className="h-2.5 w-2.5" />
                        Active
                      </span>
                    )}
                  </div>
                  <div className="text-[10px] text-muted-foreground font-mono mt-0.5 truncate">
                    {t.tts_model}
                    {t.duration_ms ? ` · ${(t.duration_ms / 1000).toFixed(1)}s` : ""}
                    {t.seed ? ` · seed ${t.seed}` : ""}
                  </div>
                </div>

                {!t.is_active && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={activatingTakeId === t.id}
                    onClick={() => void handleActivateTake(t)}
                    className="h-7 px-2 text-[11px] shrink-0"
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
