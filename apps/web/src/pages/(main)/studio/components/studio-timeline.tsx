import { useEffect, useMemo, useRef, useState } from "react";
import {
  RiFocus3Line,
  RiPauseFill,
  RiPlayFill,
  RiSkipBackLine,
  RiSkipForwardLine,
  RiZoomInLine,
  RiZoomOutLine,
} from "@remixicon/react";
import type { ScriptSegment, SegmentAlignment } from "@novelova/shared-types";
import {
  resolveSemanticPauseMs,
  type AudioPacingDefaults,
} from "./studio-audio-cache";
import { cn } from "@/lib/utils";

interface TimelineClip {
  segment: ScriptSegment;
  index: number;
  startSec: number;
  durationSec: number;
  pauseAfterSec: number;
}

interface StudioTimelineProps {
  segments: ScriptSegment[];
  alignments: SegmentAlignment[];
  masterAudioUrl?: string | null;
  pacingConfig?: Partial<AudioPacingDefaults> | null;
  selectedSegmentId: string | null;
  selectedJoinLeftId: string | null;
  onSelectSegment: (segmentId: string) => void;
  onSelectJoin: (leftSegmentId: string) => void;
  onActivePlaybackSegmentChange?: (segmentId: string | null) => void;
}

function formatTimecode(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return "00:00.0";
  const mins = Math.floor(sec / 60);
  const rem = sec - mins * 60;
  return `${String(mins).padStart(2, "0")}:${rem.toFixed(1).padStart(4, "0")}`;
}

/**
 * Multi-Track Chapter Timeline (ElevenLabs Dubbing + Descript + Riverside style):
 * - Transport bar with Master WAV playback, speed toggle, zoom, and Follow Playhead.
 * - Speech lane (clickable clips + clickable Join gap markers), Foley/SFX lane, and Atmosphere lane.
 */
export function StudioTimeline({
  segments,
  alignments,
  masterAudioUrl,
  pacingConfig,
  selectedSegmentId,
  selectedJoinLeftId,
  onSelectSegment,
  onSelectJoin,
  onActivePlaybackSegmentChange,
}: StudioTimelineProps) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [playbackRate, setPlaybackRate] = useState(1.0);
  const [pxPerSec, setPxPerSec] = useState(32);
  const [followPlayhead, setFollowPlayhead] = useState(true);

  // Build deterministic, strictly non-overlapping timeline coordinates.
  // Only trust alignment_json timestamps directly when it covers all segments in monotonic order;
  // partial runs (e.g. missing_and_stale before Rebuild Master) fall back to sequential layout
  // using each clip's actual duration + semantic pause so clips can never stack on top of each other.
  const { clips, totalSec, isPartialAlignment } = useMemo(() => {
    const alignMap = new Map<string, SegmentAlignment>();
    for (const a of alignments) {
      if (a.segment_id) alignMap.set(a.segment_id, a);
    }

    let canTrustAlignmentStarts = segments.length > 0 && alignMap.size >= segments.length;
    if (canTrustAlignmentStarts) {
      let prevStart = -1;
      for (const seg of segments) {
        const a = alignMap.get(seg.id);
        if (!a || !Number.isFinite(a.start_ms) || a.start_ms < prevStart) {
          canTrustAlignmentStarts = false;
          break;
        }
        prevStart = a.start_ms;
      }
    }

    const out: TimelineClip[] = [];
    let cursorSec = 1.0; // 1s lead-in

    for (let i = 0; i < segments.length; i++) {
      const seg = segments[i];
      const nextSeg = segments[i + 1];
      const a = alignMap.get(seg.id);

      const durationSec = a && a.duration_ms > 0
        ? Math.max(0.2, a.duration_ms / 1000)
        : Math.max(
            0.4,
            (seg.duration_ms || Math.max(800, seg.text.split(/\s+/).length * 380)) / 1000,
          );

      const startSec = canTrustAlignmentStarts && a
        ? Math.max(cursorSec, a.start_ms / 1000)
        : cursorSec;

      let pauseAfterSec = nextSeg
        ? resolveSemanticPauseMs(seg, nextSeg, pacingConfig).pauseMs / 1000
        : 0;

      // When alignment is complete and monotonic, derive the actual rendered gap to the next clip
      if (canTrustAlignmentStarts && nextSeg) {
        const nextAlign = alignMap.get(nextSeg.id);
        if (nextAlign && nextAlign.start_ms / 1000 >= startSec + durationSec) {
          pauseAfterSec = nextAlign.start_ms / 1000 - (startSec + durationSec);
        }
      }

      out.push({
        segment: seg,
        index: i,
        startSec,
        durationSec,
        pauseAfterSec,
      });
      cursorSec = startSec + durationSec + pauseAfterSec;
    }

    const maxEndSec = out.reduce(
      (acc, c) => Math.max(acc, c.startSec + c.durationSec + c.pauseAfterSec),
      cursorSec,
    );

    return {
      clips: out,
      totalSec: Math.max(10, maxEndSec + 1.0),
      isPartialAlignment: alignMap.size > 0 && !canTrustAlignmentStarts,
    };
  }, [segments, alignments, pacingConfig]);

  // Notify parent which segment the playhead is currently over
  useEffect(() => {
    if (!onActivePlaybackSegmentChange) return;
    if (!isPlaying && currentTime === 0) {
      onActivePlaybackSegmentChange(null);
      return;
    }
    const active = clips.find(
      (c) => currentTime >= c.startSec && currentTime <= c.startSec + c.durationSec + c.pauseAfterSec,
    );
    onActivePlaybackSegmentChange(active ? active.segment.id : null);
  }, [currentTime, isPlaying, clips, onActivePlaybackSegmentChange]);

  // Keep playhead visible when Follow Playhead is enabled
  useEffect(() => {
    if (!followPlayhead || !isPlaying || !scrollRef.current) return;
    const playheadX = currentTime * pxPerSec;
    const el = scrollRef.current;
    if (playheadX < el.scrollLeft || playheadX > el.scrollLeft + el.clientWidth - 80) {
      el.scrollLeft = Math.max(0, playheadX - el.clientWidth * 0.3);
    }
  }, [currentTime, pxPerSec, followPlayhead, isPlaying]);

  // Center timeline on selected clip when user clicks a script row
  useEffect(() => {
    if (!selectedSegmentId || !scrollRef.current) return;
    const target = clips.find((c) => c.segment.id === selectedSegmentId);
    if (!target) return;
    const x = target.startSec * pxPerSec;
    const el = scrollRef.current;
    if (x < el.scrollLeft || x > el.scrollLeft + el.clientWidth - 100) {
      el.scrollTo({ left: Math.max(0, x - 120), behavior: "smooth" });
    }
  }, [selectedSegmentId, clips, pxPerSec]);

  const togglePlay = () => {
    const audio = audioRef.current;
    if (!audio || !masterAudioUrl) return;
    if (audio.paused) {
      audio.playbackRate = playbackRate;
      void audio.play();
    } else {
      audio.pause();
    }
  };

  const seekTo = (sec: number) => {
    const clamped = Math.max(0, Math.min(totalSec, sec));
    setCurrentTime(clamped);
    if (audioRef.current) {
      audioRef.current.currentTime = clamped;
    }
  };

  const cycleSpeed = () => {
    const speeds = [0.8, 1.0, 1.25, 1.5, 2.0];
    const next = speeds[(speeds.indexOf(playbackRate) + 1) % speeds.length];
    setPlaybackRate(next);
    if (audioRef.current) audioRef.current.playbackRate = next;
  };

  const skipRelative = (delta: number) => {
    const idx = clips.findIndex((c) => c.segment.id === selectedSegmentId);
    const nextIdx = Math.max(0, Math.min(clips.length - 1, (idx >= 0 ? idx : 0) + delta));
    const target = clips[nextIdx];
    if (target) {
      onSelectSegment(target.segment.id);
      seekTo(target.startSec);
    }
  };

  const timelineWidthPx = Math.max(600, Math.ceil(totalSec * pxPerSec));

  // Build time ruler ticks
  const tickStepSec = pxPerSec >= 60 ? 2 : pxPerSec >= 25 ? 5 : 15;
  const ticks: number[] = [];
  for (let t = 0; t <= totalSec; t += tickStepSec) ticks.push(t);

  const hasAnyFoley = clips.some((c) => (c.segment.sfx_cues?.length ?? 0) > 0);
  const hasAnyAtmosphere = clips.some((c) => Boolean(c.segment.atmosphere_id));

  return (
    <div className="h-full flex flex-col bg-background select-none">
      <audio
        ref={audioRef}
        src={masterAudioUrl || undefined}
        onTimeUpdate={() => {
          if (audioRef.current) setCurrentTime(audioRef.current.currentTime);
        }}
        onPlay={() => setIsPlaying(true)}
        onPause={() => setIsPlaying(false)}
        onEnded={() => setIsPlaying(false)}
        className="hidden"
      />

      {/* Transport & Zoom Bar */}
      <div className="h-10 px-3 border-b border-border/70 flex items-center justify-between gap-3 bg-muted/20 shrink-0">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => skipRelative(-1)}
            className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted cursor-pointer"
            title="Previous segment"
          >
            <RiSkipBackLine className="h-4 w-4" />
          </button>
          <button
            type="button"
            disabled={!masterAudioUrl}
            onClick={togglePlay}
            className="h-7 w-7 rounded-full bg-foreground text-background flex items-center justify-center hover:opacity-90 disabled:opacity-35 cursor-pointer transition-opacity"
            title={masterAudioUrl ? (isPlaying ? "Pause master" : "Play chapter master") : "Rebuild master to play full timeline"}
          >
            {isPlaying ? <RiPauseFill className="h-4 w-4" /> : <RiPlayFill className="h-4 w-4 ml-0.5" />}
          </button>
          <button
            type="button"
            onClick={() => skipRelative(1)}
            className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted cursor-pointer"
            title="Next segment"
          >
            <RiSkipForwardLine className="h-4 w-4" />
          </button>

          <span className="ml-2 text-xs font-mono text-foreground tabular-nums">
            {formatTimecode(currentTime)}
            <span className="text-muted-foreground"> / {formatTimecode(totalSec)}</span>
          </span>

          <button
            type="button"
            onClick={cycleSpeed}
            className="ml-1 px-1.5 py-0.5 rounded bg-muted text-[11px] font-mono text-foreground hover:bg-muted/80 cursor-pointer"
            title="Playback speed"
          >
            {playbackRate.toFixed(1)}x
          </button>

          {isPartialAlignment && (
            <span
              className="ml-2 px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-400 text-[10px] font-medium"
              title="Master audio alignment only covers part of this chapter. Click Rebuild Master in the top bar to stitch all clips into a synced master WAV."
            >
              Master out of sync ({alignments.length}/{segments.length}) — Rebuild Master
            </span>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setFollowPlayhead((f) => !f)}
            className={cn(
              "inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-medium transition-colors cursor-pointer",
              followPlayhead
                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
                : "text-muted-foreground hover:text-foreground hover:bg-muted",
            )}
            title="Auto-scroll timeline with playhead"
          >
            <RiFocus3Line className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Follow</span>
          </button>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => setPxPerSec((z) => Math.max(8, Math.round(z * 0.75)))}
              className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted cursor-pointer"
              title="Zoom out timeline"
            >
              <RiZoomOutLine className="h-3.5 w-3.5" />
            </button>
            <input
              type="range"
              min={8}
              max={120}
              value={pxPerSec}
              onChange={(e) => setPxPerSec(Number(e.target.value))}
              className="w-20 accent-foreground cursor-pointer"
              aria-label="Timeline zoom"
            />
            <button
              type="button"
              onClick={() => setPxPerSec((z) => Math.min(120, Math.round(z * 1.3)))}
              className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted cursor-pointer"
              title="Zoom in timeline"
            >
              <RiZoomInLine className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Multi-Track Body: Fixed Track Headers + Horizontally Scrollable Lanes */}
      <div className="flex-1 min-h-0 flex overflow-hidden">
        {/* Left Track Headers */}
        <div className="w-32 shrink-0 border-r border-border/70 bg-muted/15 flex flex-col">
          <div className="h-6 border-b border-border/60 px-2.5 flex items-center text-[10px] font-mono text-muted-foreground">
            TIME
          </div>
          <div className="h-14 border-b border-border/50 px-2.5 flex flex-col justify-center">
            <span className="text-[11px] font-semibold text-foreground">Speech</span>
            <span className="text-[10px] text-muted-foreground tabular-nums">
              {clips.length} clips
            </span>
          </div>
          <div className="h-9 border-b border-border/50 px-2.5 flex items-center justify-between">
            <span className="text-[11px] font-medium text-muted-foreground">Foley / SFX</span>
            {!hasAnyFoley && <span className="text-[9px] text-muted-foreground/60">Empty</span>}
          </div>
          <div className="h-9 border-b border-border/50 px-2.5 flex items-center justify-between">
            <span className="text-[11px] font-medium text-muted-foreground">Atmosphere</span>
            {!hasAnyAtmosphere && <span className="text-[9px] text-muted-foreground/60">Empty</span>}
          </div>
        </div>

        {/* Scrollable Multi-Track Canvas */}
        <div ref={scrollRef} className="flex-1 overflow-x-auto overflow-y-hidden relative">
          <div style={{ width: timelineWidthPx }} className="relative h-full">
            {/* Time Ruler (click anywhere to seek) */}
            <div
              onClick={(e) => {
                const rect = e.currentTarget.getBoundingClientRect();
                seekTo((e.clientX - rect.left) / pxPerSec);
              }}
              className="h-6 border-b border-border/60 relative cursor-pointer bg-muted/10"
            >
              {ticks.map((t) => (
                <div
                  key={t}
                  style={{ left: t * pxPerSec }}
                  className="absolute top-0 bottom-0 border-l border-border/70 pl-1 flex items-center text-[9px] font-mono text-muted-foreground pointer-events-none"
                >
                  {formatTimecode(t).slice(0, 5)}
                </div>
              ))}
            </div>

            {/* Lane 1: Speech Clips + Clickable Join Gaps */}
            <div className="h-14 border-b border-border/50 relative">
              {clips.map((c, idx) => {
                const nextClip = clips[idx + 1];
                const left = c.startSec * pxPerSec;
                const nextLeft = nextClip ? nextClip.startSec * pxPerSec : Infinity;
                const rawWidth = Math.max(2, c.durationSec * pxPerSec);
                const maxAllowedWidth = Number.isFinite(nextLeft)
                  ? Math.max(2, nextLeft - left - 1)
                  : rawWidth;
                const width = Math.min(rawWidth, maxAllowedWidth);
                const gapLeft = left + width;
                const rawGapWidth = Number.isFinite(nextLeft)
                  ? Math.max(0, nextLeft - gapLeft)
                  : c.pauseAfterSec * pxPerSec;
                const gapWidth = Math.max(0, rawGapWidth);
                const isSelected = c.segment.id === selectedSegmentId;
                const isJoinSelected = c.segment.id === selectedJoinLeftId;
                const hasAudio = Boolean(c.segment.audio_url);

                return (
                  <div key={c.segment.id}>
                    <button
                      type="button"
                      onClick={() => {
                        onSelectSegment(c.segment.id);
                        seekTo(c.startSec);
                      }}
                      style={{ left, width }}
                      className={cn(
                        "absolute top-1.5 bottom-1.5 rounded-md border px-1.5 flex flex-col justify-center text-left overflow-hidden transition-colors cursor-pointer",
                        isSelected
                          ? "border-emerald-500 bg-emerald-500/20 text-foreground z-10 shadow-xs"
                          : hasAudio
                            ? "border-emerald-500/35 bg-emerald-500/10 hover:bg-emerald-500/18 text-foreground/90"
                            : "border-dashed border-border bg-muted/40 text-muted-foreground",
                      )}
                      title={`#${c.index + 1} ${c.segment.speaker || "Narrator"} (${c.durationSec.toFixed(1)}s): ${c.segment.text.slice(0, 80)}`}
                    >
                      <span className="text-[10px] font-medium truncate leading-tight">
                        {c.index + 1}. {c.segment.speaker || "Narrator"}
                      </span>
                      {width > 64 && (
                        <span className="text-[9px] text-muted-foreground truncate leading-tight">
                          {c.segment.text}
                        </span>
                      )}
                    </button>

                    {/* Clickable Join Gap Handle (strictly bounded between clips) */}
                    {c.pauseAfterSec > 0 && gapWidth >= 3 && (
                      <button
                        type="button"
                        onClick={() => onSelectJoin(c.segment.id)}
                        style={{ left: gapLeft, width: gapWidth }}
                        className={cn(
                          "absolute top-2.5 bottom-2.5 rounded-sm transition-colors cursor-pointer",
                          isJoinSelected
                            ? "bg-amber-500/45 border border-amber-500 z-10"
                            : "bg-amber-500/12 hover:bg-amber-500/30",
                        )}
                        title={`Inspect join #${c.index + 1} → #${c.index + 2} (${Math.round(c.pauseAfterSec * 1000)}ms)`}
                      />
                    )}
                  </div>
                );
              })}
            </div>

            {/* Lane 2: Foley / SFX Cue Markers */}
            <div className="h-9 border-b border-border/50 relative">
              {clips.map((c) => {
                const cues = c.segment.sfx_cues || [];
                if (cues.length === 0) return null;
                return (
                  <button
                    key={`foley-${c.segment.id}`}
                    type="button"
                    onClick={() => onSelectSegment(c.segment.id)}
                    style={{
                      left: c.startSec * pxPerSec,
                      width: Math.max(24, c.durationSec * pxPerSec),
                    }}
                    className="absolute top-1.5 bottom-1.5 rounded bg-violet-500/15 border border-violet-500/40 px-1.5 flex items-center text-[9px] font-medium text-violet-700 dark:text-violet-300 truncate cursor-pointer hover:bg-violet-500/25"
                    title={cues.map((q) => q.sfx_name || q.target_text || "Foley").join(", ")}
                  >
                    {cues[0]?.sfx_name || cues[0]?.target_text || "SFX"}
                  </button>
                );
              })}
            </div>

            {/* Lane 3: Background Atmosphere Spans */}
            <div className="h-9 border-b border-border/50 relative">
              {clips.map((c) => {
                if (!c.segment.atmosphere_id) return null;
                return (
                  <button
                    key={`atmo-${c.segment.id}`}
                    type="button"
                    onClick={() => onSelectSegment(c.segment.id)}
                    style={{
                      left: c.startSec * pxPerSec,
                      width: Math.max(16, (c.durationSec + c.pauseAfterSec) * pxPerSec),
                    }}
                    className="absolute top-1.5 bottom-1.5 rounded bg-sky-500/15 border border-sky-500/35 px-1.5 flex items-center text-[9px] font-medium text-sky-700 dark:text-sky-300 truncate cursor-pointer"
                    title={`Atmosphere: ${c.segment.atmosphere_name || c.segment.atmosphere_id}`}
                  >
                    {c.segment.atmosphere_name || "Atmosphere"}
                  </button>
                );
              })}
            </div>

            {/* Live Vertical Playhead */}
            <div
              style={{ left: currentTime * pxPerSec }}
              className="absolute top-0 bottom-0 w-0.5 bg-foreground pointer-events-none z-20"
            >
              <div className="w-2.5 h-2.5 -ml-[4px] -mt-0.5 rounded-full bg-foreground" />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
