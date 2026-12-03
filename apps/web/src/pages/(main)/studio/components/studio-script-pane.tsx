import { useEffect, useRef } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { RiVolumeUpLine } from "@remixicon/react";
import type { ScriptSegment } from "@novelova/shared-types";
import {
  resolveSemanticPauseMs,
  type AudioPacingDefaults,
} from "./studio-audio-cache";
import { cn } from "@/lib/utils";

interface StudioScriptPaneProps {
  segments: ScriptSegment[];
  selectedSegmentId: string | null;
  selectedJoinLeftId: string | null;
  activePlaybackSegmentId: string | null;
  pacingConfig?: Partial<AudioPacingDefaults> | null;
  onSelectSegment: (segmentId: string) => void;
  onSelectJoin: (leftSegmentId: string) => void;
}

const SPEAKER_COLORS = [
  "bg-emerald-500",
  "bg-sky-500",
  "bg-violet-500",
  "bg-amber-500",
  "bg-rose-500",
  "bg-cyan-500",
];

function getSpeakerDotClass(speaker?: string | null): string {
  const s = (speaker || "Narrator").trim().toLowerCase();
  if (s === "narrator") return "bg-neutral-400 dark:bg-neutral-500";
  let hash = 0;
  for (let i = 0; i < s.length; i++) hash = (hash * 31 + s.charCodeAt(i)) | 0;
  return SPEAKER_COLORS[Math.abs(hash) % SPEAKER_COLORS.length];
}

/**
 * 60fps virtualized Synced Script Pane (@tanstack/react-virtual).
 * Clicking a line selects its clip; clicking the pause pill between lines opens the Join Inspector.
 */
export function StudioScriptPane({
  segments,
  selectedSegmentId,
  selectedJoinLeftId,
  activePlaybackSegmentId,
  pacingConfig,
  onSelectSegment,
  onSelectJoin,
}: StudioScriptPaneProps) {
  const parentRef = useRef<HTMLDivElement | null>(null);

  const virtualizer = useVirtualizer({
    count: segments.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 92,
    overscan: 8,
  });

  // Auto-scroll smoothly to active playback segment
  useEffect(() => {
    if (!activePlaybackSegmentId) return;
    const idx = segments.findIndex((s) => s.id === activePlaybackSegmentId);
    if (idx >= 0) {
      virtualizer.scrollToIndex(idx, { align: "auto" });
    }
  }, [activePlaybackSegmentId, segments, virtualizer]);

  if (segments.length === 0) {
    return (
      <div className="h-full flex items-center justify-center text-xs text-muted-foreground p-6">
        This chapter has no parsed segments yet.
      </div>
    );
  }

  return (
    <div ref={parentRef} className="h-full overflow-y-auto px-4 py-3">
      <div
        style={{
          height: `${virtualizer.getTotalSize()}px`,
          width: "100%",
          position: "relative",
        }}
      >
        {virtualizer.getVirtualItems().map((vRow) => {
          const seg = segments[vRow.index];
          const nextSeg = segments[vRow.index + 1];
          const isSelected = seg.id === selectedSegmentId;
          const isPlayingNow = seg.id === activePlaybackSegmentId;
          const isJoinSelected = seg.id === selectedJoinLeftId;
          const pause = resolveSemanticPauseMs(seg, nextSeg, pacingConfig);

          return (
            <div
              key={seg.id}
              data-index={vRow.index}
              ref={virtualizer.measureElement}
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                width: "100%",
                transform: `translateY(${vRow.start}px)`,
              }}
              className="pb-1"
            >
              {/* Segment Row */}
              <button
                type="button"
                onClick={() => onSelectSegment(seg.id)}
                className={cn(
                  "w-full text-left rounded-xl border px-3 py-2 transition-colors cursor-pointer",
                  isPlayingNow
                    ? "border-emerald-500/70 bg-emerald-500/8 shadow-2xs"
                    : isSelected
                      ? "border-foreground/30 bg-muted/60"
                      : "border-transparent hover:border-border/70 hover:bg-muted/30",
                )}
              >
                <div className="flex items-center justify-between gap-2 mb-1">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span className="text-[10px] font-mono text-muted-foreground tabular-nums w-6 shrink-0">
                      {String(vRow.index + 1).padStart(2, "0")}
                    </span>
                    <span
                      className={cn(
                        "h-2 w-2 rounded-full shrink-0",
                        getSpeakerDotClass(seg.speaker),
                      )}
                    />
                    <span className="text-xs font-medium text-foreground truncate">
                      {seg.speaker || "Narrator"}
                    </span>
                    {seg.emotion && (
                      <span className="text-[11px] italic text-muted-foreground truncate">
                        ({seg.emotion.replace(/^\[|\]$/g, "")})
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    {seg.take_freshness === "stale" && (
                      <span className="px-1.5 py-0.2 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-300 text-[10px] font-medium">
                        Stale
                      </span>
                    )}
                    {seg.take_freshness === "unverified" && (
                      <span className="px-1.5 py-0.2 rounded-full bg-muted text-muted-foreground text-[10px] font-medium">
                        Unverified
                      </span>
                    )}
                    {seg.audio_url ? (
                      <span className="inline-flex items-center gap-1 text-[10px] font-mono text-emerald-700 dark:text-emerald-400">
                        <RiVolumeUpLine className="h-3 w-3" />
                        {seg.duration_ms ? `${(seg.duration_ms / 1000).toFixed(1)}s` : "Ready"}
                      </span>
                    ) : (
                      <span className="text-[10px] font-mono text-muted-foreground/60">
                        Missing
                      </span>
                    )}
                  </div>
                </div>

                <p className="text-xs text-foreground/85 leading-relaxed pl-7 line-clamp-2">
                  {seg.text}
                </p>
              </button>

              {/* Interactive Join Pause Pill between Line N and Line N+1 */}
              {nextSeg && (
                <div className="flex items-center justify-center my-0.5">
                  <button
                    type="button"
                    onClick={() => onSelectJoin(seg.id)}
                    className={cn(
                      "inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-[10px] font-mono border transition-colors cursor-pointer",
                      isJoinSelected
                        ? "border-amber-500 bg-amber-500/15 text-amber-800 dark:text-amber-300 font-semibold"
                        : pause.isCustom
                          ? "border-amber-300/70 dark:border-amber-800/70 bg-amber-50/60 dark:bg-amber-950/30 text-amber-700 dark:text-amber-400 hover:bg-amber-100/70"
                          : "border-transparent text-muted-foreground/70 hover:border-border hover:bg-muted/60 hover:text-foreground",
                    )}
                    title={`Inspect join between line ${vRow.index + 1} and ${vRow.index + 2} (${pause.pauseMs}ms · ${pause.ruleLabel})`}
                  >
                    <span>{pause.pauseMs}ms</span>
                    <span className="opacity-70">· {pause.ruleLabel}</span>
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
