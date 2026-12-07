import { useEffect, useMemo, useRef, useState } from "react";
import { WaveRangeSlider } from "@/components/ui/wave-range-slider";
import {
  RiEqualizerLine,
  RiFocus3Line,
  RiPauseFill,
  RiPlayFill,
  RiSkipBackLine,
  RiSkipForwardLine,
  RiVolumeMuteLine,
  RiVolumeUpLine,
  RiZoomInLine,
  RiZoomOutLine,
} from "@remixicon/react";
import type { ScriptSegment, SegmentAlignment } from "@novelova/shared-types";
import {
  resolveSemanticPauseMs,
  type AudioPacingDefaults,
  type StudioAudioCache,
} from "./studio-audio-cache";
import {
  DEFAULT_MIXER_STATE,
  StudioMixEngine,
  type MixTimelineClip,
  type MixTrackId,
  type StudioMixerState,
} from "./studio-mix-engine";
import { cn } from "@/lib/utils";

interface StudioTimelineProps {
  projectId: string;
  audioCache: StudioAudioCache;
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

type PlaybackMode = "live_mix" | "master_wav";

function formatTimecode(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return "00:00.0";
  const mins = Math.floor(sec / 60);
  const rem = sec - mins * 60;
  return `${String(mins).padStart(2, "0")}:${rem.toFixed(1).padStart(4, "0")}`;
}

/**
 * Lightweight deterministic mini-waveform bars for Speech clips on the timeline.
 * Uses real decoded AudioBuffer peaks when cached in StudioAudioCache, falling back
 * to a fast syllable-cadence envelope so 400+ segment chapters stay 60fps with zero RAM bloat.
 */
function buildClipMiniBars(seed: string, cachedPeaks: number[] | undefined, barCount: number): number[] {
  const n = Math.max(6, Math.min(48, barCount));
  if (cachedPeaks && cachedPeaks.length > 0) {
    const out: number[] = new Array(n);
    for (let i = 0; i < n; i++) {
      const idx = Math.min(cachedPeaks.length - 1, Math.floor((i * cachedPeaks.length) / n));
      out[i] = Math.max(0.12, Math.min(1, cachedPeaks[idx]));
    }
    return out;
  }
  let h = 2166136261;
  for (let i = 0; i < seed.length; i++) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  const out: number[] = new Array(n);
  for (let i = 0; i < n; i++) {
    h = Math.imul(h ^ (i * 2654435761), 16777619) >>> 0;
    const raw = (h % 1000) / 1000;
    // Natural speech envelope taper at edges
    const edge = i === 0 || i === n - 1 ? 0.45 : 1.0;
    out[i] = Math.max(0.14, (0.22 + raw * 0.72) * edge);
  }
  return out;
}

/**
 * Multi-Track Chapter Timeline + Tone.js Live Mix Preview (Phase 2A + 2C):
 * - Dual playback modes:
 *   1. Live Mix (Tone.js): real-time Speech + Foley/SFX + Atmosphere mixing with Solo/Mute,
 *      volume sliders, auto-ducking, and Phase 2B non-destructive edits heard live.
 *   2. Master WAV: direct playback of the stitched chapter master WAV.
 * - Track headers (ElevenLabs Dubbing + Riverside pattern) with M (Mute), S (Solo), and Volume.
 */
export function StudioTimeline({
  projectId,
  audioCache,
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
  const mixEngineRef = useRef<StudioMixEngine | null>(null);

  if (!mixEngineRef.current) {
    mixEngineRef.current = new StudioMixEngine();
  }

  useEffect(() => {
    return () => {
      mixEngineRef.current?.dispose();
    };
  }, []);

  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [playbackRate, setPlaybackRate] = useState(1.0);
  const [pxPerSec, setPxPerSec] = useState(32);
  const [followPlayhead, setFollowPlayhead] = useState(true);
  const [playbackMode, setPlaybackMode] = useState<PlaybackMode>("live_mix");
  const [mixerState, setMixerState] = useState<StudioMixerState>(DEFAULT_MIXER_STATE);
  const [meterDb, setMeterDb] = useState(-60);

  // Build deterministic, strictly non-overlapping timeline coordinates.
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

    const out: MixTimelineClip[] = [];
    let cursorSec = 1.0; // 1s lead-in

    for (let i = 0; i < segments.length; i++) {
      const seg = segments[i];
      const nextSeg = segments[i + 1];
      const a = alignMap.get(seg.id);

      const durationSec =
        a && a.duration_ms > 0
          ? Math.max(0.2, a.duration_ms / 1000)
          : Math.max(
              0.4,
              (seg.duration_ms || Math.max(800, seg.text.split(/\s+/).length * 380)) / 1000,
            );

      const startSec =
        canTrustAlignmentStarts && a ? Math.max(cursorSec, a.start_ms / 1000) : cursorSec;

      let pauseAfterSec = nextSeg
        ? resolveSemanticPauseMs(seg, nextSeg, pacingConfig).pauseMs / 1000
        : 0;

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

  // Apply live mixer changes immediately to Tone.js channels
  useEffect(() => {
    mixEngineRef.current?.applyMixerState(mixerState);
  }, [mixerState]);

  // Stop playback cleanly if chapter changes
  useEffect(() => {
    mixEngineRef.current?.stop();
    if (audioRef.current) {
      audioRef.current.pause();
    }
    setIsPlaying(false);
    setCurrentTime(0);
  }, [projectId, masterAudioUrl]);

  // Notify parent which segment the playhead is currently over
  useEffect(() => {
    if (!onActivePlaybackSegmentChange) return;
    if (!isPlaying && currentTime === 0) {
      onActivePlaybackSegmentChange(null);
      return;
    }
    const active = clips.find(
      (c) =>
        currentTime >= c.startSec &&
        currentTime <= c.startSec + c.durationSec + c.pauseAfterSec,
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

  const stopPlayback = () => {
    mixEngineRef.current?.stop();
    if (audioRef.current) audioRef.current.pause();
    setIsPlaying(false);
    setMeterDb(-60);
  };

  const startLiveMixAt = async (startSec: number) => {
    if (audioRef.current) audioRef.current.pause();
    setIsPlaying(true);
    await mixEngineRef.current?.play({
      startSec,
      totalSec,
      playbackRate,
      projectId,
      clips,
      mixerState,
      audioCache,
      onTimeUpdate: (sec) => setCurrentTime(sec),
      onMeterUpdate: (db) => setMeterDb(db),
      onEnded: () => setIsPlaying(false),
    });
  };

  const togglePlay = () => {
    if (isPlaying) {
      stopPlayback();
      return;
    }

    if (playbackMode === "master_wav" && masterAudioUrl && !isPartialAlignment) {
      const audio = audioRef.current;
      if (!audio) return;
      audio.currentTime = currentTime;
      audio.playbackRate = playbackRate;
      void audio.play();
      return;
    }

    // Default / Live Multi-Track Mix (Tone.js)
    const startAt = currentTime >= totalSec - 0.1 ? 0 : currentTime;
    void startLiveMixAt(startAt);
  };

  const seekTo = (sec: number) => {
    const clamped = Math.max(0, Math.min(totalSec, sec));
    setCurrentTime(clamped);
    if (playbackMode === "master_wav" && audioRef.current) {
      audioRef.current.currentTime = clamped;
    } else if (isPlaying) {
      void startLiveMixAt(clamped);
    }
  };

  const cycleSpeed = () => {
    const speeds = [0.8, 1.0, 1.25, 1.5, 2.0];
    const next = speeds[(speeds.indexOf(playbackRate) + 1) % speeds.length];
    setPlaybackRate(next);
    if (audioRef.current) audioRef.current.playbackRate = next;
    mixEngineRef.current?.setPlaybackRate(next);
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

  // DAW Keyboard Shortcuts: Space (Play/Pause), Left/Right arrows (Prev/Next clip)
  const shortcutHandlersRef = useRef({ togglePlay, skipRelative });
  shortcutHandlersRef.current = { togglePlay, skipRelative };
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
      if (e.code === "Space" && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        shortcutHandlersRef.current.togglePlay();
      } else if (e.key === "ArrowLeft" && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        shortcutHandlersRef.current.skipRelative(-1);
      } else if (e.key === "ArrowRight" && !e.metaKey && !e.ctrlKey && !e.altKey) {
        e.preventDefault();
        shortcutHandlersRef.current.skipRelative(1);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const updateTrack = (
    track: MixTrackId,
    updater: (prev: StudioMixerState[MixTrackId]) => StudioMixerState[MixTrackId],
  ) => {
    // Adjusting mixer controls automatically switches to Live Mix mode
    if (playbackMode !== "live_mix") {
      if (isPlaying) {
        stopPlayback();
      }
      setPlaybackMode("live_mix");
    }
    setMixerState((prev) => ({
      ...prev,
      [track]: updater(prev[track]),
    }));
  };

  const anySolo =
    mixerState.speech.solo || mixerState.foley.solo || mixerState.atmosphere.solo;
  const isTrackAudible = (track: MixTrackId) => {
    const t = mixerState[track];
    if (t.muted || t.volume <= 0.001) return false;
    if (anySolo) return t.solo;
    return true;
  };

  const hasAnySpeechAudio = clips.some((c) => Boolean(c.segment.audio_url));
  const hasAnyFoley = clips.some((c) => (c.segment.sfx_cues?.length ?? 0) > 0);
  const hasAnyAtmosphere = clips.some((c) => Boolean(c.segment.atmosphere_id));
  const canPlay =
    playbackMode === "live_mix" ? hasAnySpeechAudio || hasAnyFoley || hasAnyAtmosphere : Boolean(masterAudioUrl);

  const timelineWidthPx = Math.max(600, Math.ceil(totalSec * pxPerSec));
  const tickStepSec = pxPerSec >= 60 ? 2 : pxPerSec >= 25 ? 5 : 15;
  const ticks: number[] = [];
  for (let t = 0; t <= totalSec; t += tickStepSec) ticks.push(t);

  // Normalized 0..100% level bar from dB (-48dB .. 0dB)
  const meterPct = Math.max(0, Math.min(100, ((meterDb + 48) / 48) * 100));

  return (
    <div className="h-full flex flex-col bg-background select-none">
      <audio
        ref={audioRef}
        src={masterAudioUrl || undefined}
        onTimeUpdate={() => {
          if (playbackMode === "master_wav" && audioRef.current) {
            setCurrentTime(audioRef.current.currentTime);
          }
        }}
        onPlay={() => setIsPlaying(true)}
        onPause={() => {
          if (playbackMode === "master_wav") setIsPlaying(false);
        }}
        onEnded={() => {
          if (playbackMode === "master_wav") setIsPlaying(false);
        }}
        className="hidden"
      />

      {/* Transport, Mode Switch, Meter & Zoom Bar */}
      <div className="h-10 px-3 border-b border-border/70 flex items-center justify-between gap-3 bg-muted/20 shrink-0">
        <div className="flex items-center gap-1.5 min-w-0">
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
            disabled={!canPlay}
            onClick={togglePlay}
            className="h-7 w-7 rounded-full bg-foreground text-background flex items-center justify-center hover:opacity-90 disabled:opacity-35 cursor-pointer transition-opacity shrink-0"
            title={
              playbackMode === "live_mix"
                ? isPlaying
                  ? "Pause live multi-track mix"
                  : "Play live multi-track mix (Tone.js)"
                : isPlaying
                  ? "Pause chapter master WAV"
                  : "Play chapter master WAV"
            }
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

          <span className="ml-1.5 text-xs font-mono text-foreground tabular-nums shrink-0">
            {formatTimecode(currentTime)}
            <span className="text-muted-foreground"> / {formatTimecode(totalSec)}</span>
          </span>

          <button
            type="button"
            onClick={cycleSpeed}
            className="ml-1 px-1.5 py-0.5 rounded bg-muted text-[11px] font-mono text-foreground hover:bg-muted/80 cursor-pointer shrink-0"
            title="Playback speed"
          >
            {playbackRate.toFixed(1)}x
          </button>

          {/* Live Mix vs Master WAV mode switch */}
          <div className="ml-2 inline-flex items-center rounded-md border border-border/70 bg-background p-0.5 shrink-0">
            <button
              type="button"
              onClick={() => {
                if (isPlaying) stopPlayback();
                setPlaybackMode("live_mix");
              }}
              className={cn(
                "px-2 py-0.5 rounded text-[10px] font-medium transition-colors cursor-pointer flex items-center gap-1",
                playbackMode === "live_mix"
                  ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
                  : "text-muted-foreground hover:text-foreground",
              )}
              title="Real-time Tone.js mix of Speech (with edits) + Foley + Atmosphere"
            >
              <RiEqualizerLine className="h-3 w-3" />
              <span>Live Mix</span>
            </button>
            <button
              type="button"
              disabled={!masterAudioUrl || isPartialAlignment}
              onClick={() => {
                if (isPlaying) stopPlayback();
                setPlaybackMode("master_wav");
              }}
              className={cn(
                "px-2 py-0.5 rounded text-[10px] font-medium transition-colors cursor-pointer disabled:opacity-35",
                playbackMode === "master_wav"
                  ? "bg-foreground text-background"
                  : "text-muted-foreground hover:text-foreground",
              )}
              title={
                isPartialAlignment
                  ? "Rebuild Master to enable synced Master WAV playback"
                  : "Play stitched chapter Master WAV"
              }
            >
              Master
            </button>
          </div>

          {/* Subtle Live Output Level Meter */}
          {playbackMode === "live_mix" && (
            <div
              className="hidden md:flex items-center gap-1 ml-1.5 shrink-0"
              title="Live Tone.js output level"
            >
              <div className="w-14 h-1.5 rounded-full bg-muted overflow-hidden">
                <div
                  className={cn(
                    "h-full transition-[width] duration-75",
                    meterPct > 88 ? "bg-red-500" : meterPct > 70 ? "bg-amber-500" : "bg-emerald-500",
                  )}
                  style={{ width: `${isPlaying ? meterPct : 0}%` }}
                />
              </div>
            </div>
          )}

          {isPartialAlignment && (
            <span
              className="ml-1.5 px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-700 dark:text-amber-400 text-[10px] font-medium truncate"
              title="Master audio alignment only covers part of this chapter. Live Mix plays all takes cleanly; click Rebuild Master to sync Master WAV."
            >
              Master out of sync ({alignments.length}/{segments.length})
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <span
            className="hidden xl:inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-muted/70 text-[9px] font-mono text-muted-foreground"
            title="Keyboard shortcuts: Space = Play/Pause, Left/Right = Prev/Next clip, Cmd+Z = Undo edit"
          >
            Space · ←/→
          </span>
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

      {/* Multi-Track Body: Fixed Mixer Track Headers + Horizontally Scrollable Lanes */}
      <div className="flex-1 min-h-0 flex overflow-hidden">
        {/* Left Mixer Track Headers (Solo / Mute / Volume) */}
        <div className="w-48 shrink-0 border-r border-border/70 bg-muted/15 flex flex-col">
          <div className="h-6 border-b border-border/60 px-2.5 flex items-center justify-between text-[10px] font-mono text-muted-foreground">
            <span>TRACKS</span>
            <span>M / S / VOL</span>
          </div>

          {/* Speech Track Header */}
          <div className="h-14 border-b border-border/50 px-2.5 py-1 flex flex-col justify-center gap-1">
            <div className="flex items-center justify-between gap-1">
              <div className="min-w-0 flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-emerald-500 shrink-0" />
                <span className="text-[11px] font-semibold text-foreground truncate">Speech</span>
                <span className="text-[9px] text-muted-foreground tabular-nums">
                  ({clips.length})
                </span>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  onClick={() => updateTrack("speech", (t) => ({ ...t, muted: !t.muted }))}
                  className={cn(
                    "h-4 w-4 rounded text-[9px] font-bold flex items-center justify-center cursor-pointer transition-colors",
                    mixerState.speech.muted
                      ? "bg-amber-500 text-white"
                      : "bg-muted text-muted-foreground hover:text-foreground",
                  )}
                  title="Mute Speech"
                >
                  M
                </button>
                <button
                  type="button"
                  onClick={() => updateTrack("speech", (t) => ({ ...t, solo: !t.solo }))}
                  className={cn(
                    "h-4 w-4 rounded text-[9px] font-bold flex items-center justify-center cursor-pointer transition-colors",
                    mixerState.speech.solo
                      ? "bg-emerald-600 text-white"
                      : "bg-muted text-muted-foreground hover:text-foreground",
                  )}
                  title="Solo Speech"
                >
                  S
                </button>
              </div>
            </div>
            <div className="flex items-center gap-1.5">
              {mixerState.speech.muted || mixerState.speech.volume <= 0.01 ? (
                <RiVolumeMuteLine className="h-3 w-3 text-muted-foreground shrink-0" />
              ) : (
                <RiVolumeUpLine className="h-3 w-3 text-muted-foreground shrink-0" />
              )}
              <WaveRangeSlider
                min={0}
                max={1.5}
                step={0.05}
                value={mixerState.speech.volume}
                onValueChange={(val) =>
                  updateTrack("speech", (t) => ({ ...t, volume: val }))
                }
                size="sm"
                bars={14}
                filledClassName="bg-emerald-500"
                className="flex-1 h-5"
                aria-label="Speech volume"
                formatValueText={(v) => `${Math.round(v * 100)}%`}
              />
              <span className="text-[9px] font-mono text-muted-foreground w-7 text-right tabular-nums">
                {Math.round(mixerState.speech.volume * 100)}%
              </span>
            </div>
          </div>

          {/* Foley / SFX Track Header */}
          <div className="h-12 border-b border-border/50 px-2.5 py-1 flex flex-col justify-center gap-1">
            <div className="flex items-center justify-between gap-1">
              <div className="min-w-0 flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-violet-500 shrink-0" />
                <span className="text-[11px] font-medium text-foreground truncate">Foley / SFX</span>
                {!hasAnyFoley && <span className="text-[9px] text-muted-foreground/60">Empty</span>}
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  onClick={() => updateTrack("foley", (t) => ({ ...t, muted: !t.muted }))}
                  className={cn(
                    "h-4 w-4 rounded text-[9px] font-bold flex items-center justify-center cursor-pointer transition-colors",
                    mixerState.foley.muted
                      ? "bg-amber-500 text-white"
                      : "bg-muted text-muted-foreground hover:text-foreground",
                  )}
                  title="Mute Foley / SFX"
                >
                  M
                </button>
                <button
                  type="button"
                  onClick={() => updateTrack("foley", (t) => ({ ...t, solo: !t.solo }))}
                  className={cn(
                    "h-4 w-4 rounded text-[9px] font-bold flex items-center justify-center cursor-pointer transition-colors",
                    mixerState.foley.solo
                      ? "bg-violet-600 text-white"
                      : "bg-muted text-muted-foreground hover:text-foreground",
                  )}
                  title="Solo Foley / SFX"
                >
                  S
                </button>
              </div>
            </div>
            <div className="flex items-center gap-1.5">
              <WaveRangeSlider
                min={0}
                max={1.5}
                step={0.05}
                value={mixerState.foley.volume}
                onValueChange={(val) =>
                  updateTrack("foley", (t) => ({ ...t, volume: val }))
                }
                size="sm"
                bars={14}
                filledClassName="bg-violet-500"
                className="flex-1 h-5"
                aria-label="Foley volume"
                formatValueText={(v) => `${Math.round(v * 100)}%`}
              />
              <span className="text-[9px] font-mono text-muted-foreground w-7 text-right tabular-nums">
                {Math.round(mixerState.foley.volume * 100)}%
              </span>
            </div>
          </div>

          {/* Atmosphere Track Header */}
          <div className="h-12 border-b border-border/50 px-2.5 py-1 flex flex-col justify-center gap-1">
            <div className="flex items-center justify-between gap-1">
              <div className="min-w-0 flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-sky-500 shrink-0" />
                <span className="text-[11px] font-medium text-foreground truncate">Atmosphere</span>
              </div>
              <div className="flex items-center gap-1 shrink-0">
                <button
                  type="button"
                  onClick={() =>
                    setMixerState((prev) => ({
                      ...prev,
                      autoDuckAtmosphere: !prev.autoDuckAtmosphere,
                    }))
                  }
                  className={cn(
                    "px-1 h-4 rounded text-[8px] font-semibold cursor-pointer transition-colors",
                    mixerState.autoDuckAtmosphere
                      ? "bg-sky-500/20 text-sky-700 dark:text-sky-300"
                      : "bg-muted text-muted-foreground",
                  )}
                  title="Auto-duck Atmosphere under Speech"
                >
                  Duck
                </button>
                <button
                  type="button"
                  onClick={() => updateTrack("atmosphere", (t) => ({ ...t, muted: !t.muted }))}
                  className={cn(
                    "h-4 w-4 rounded text-[9px] font-bold flex items-center justify-center cursor-pointer transition-colors",
                    mixerState.atmosphere.muted
                      ? "bg-amber-500 text-white"
                      : "bg-muted text-muted-foreground hover:text-foreground",
                  )}
                  title="Mute Atmosphere"
                >
                  M
                </button>
                <button
                  type="button"
                  onClick={() => updateTrack("atmosphere", (t) => ({ ...t, solo: !t.solo }))}
                  className={cn(
                    "h-4 w-4 rounded text-[9px] font-bold flex items-center justify-center cursor-pointer transition-colors",
                    mixerState.atmosphere.solo
                      ? "bg-sky-600 text-white"
                      : "bg-muted text-muted-foreground hover:text-foreground",
                  )}
                  title="Solo Atmosphere"
                >
                  S
                </button>
              </div>
            </div>
            <div className="flex items-center gap-1.5">
              <WaveRangeSlider
                min={0}
                max={1.5}
                step={0.05}
                value={mixerState.atmosphere.volume}
                onValueChange={(val) =>
                  updateTrack("atmosphere", (t) => ({ ...t, volume: val }))
                }
                size="sm"
                bars={14}
                filledClassName="bg-sky-500"
                className="flex-1 h-5"
                aria-label="Atmosphere volume"
                formatValueText={(v) => `${Math.round(v * 100)}%`}
              />
              <span className="text-[9px] font-mono text-muted-foreground w-7 text-right tabular-nums">
                {Math.round(mixerState.atmosphere.volume * 100)}%
              </span>
            </div>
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
            <div
              className={cn(
                "h-14 border-b border-border/50 relative transition-opacity",
                !isTrackAudible("speech") && "opacity-35",
              )}
            >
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
                const cachedEntry = hasAudio
                  ? audioCache.getCached(projectId, c.segment.id, c.segment.active_take_id || undefined)
                  : undefined;
                const miniBars =
                  hasAudio && width >= 28
                    ? buildClipMiniBars(c.segment.id, cachedEntry?.peaks, Math.floor(width / 5))
                    : null;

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
                      {/* Subtle Mini-Waveform Backdrop */}
                      {miniBars && (
                        <svg
                          viewBox={`0 0 ${miniBars.length * 4} 24`}
                          preserveAspectRatio="none"
                          className="absolute inset-x-1 bottom-0.5 h-5 w-[calc(100%-8px)] opacity-25 pointer-events-none"
                          aria-hidden="true"
                        >
                          {miniBars.map((amp, bi) => {
                            const h = Math.max(2, amp * 20);
                            return (
                              <rect
                                key={bi}
                                x={bi * 4 + 0.5}
                                y={(24 - h) / 2}
                                width={2.4}
                                height={h}
                                rx={1}
                                className="fill-emerald-500 dark:fill-emerald-400"
                              />
                            );
                          })}
                        </svg>
                      )}
                      <span className="relative z-10 text-[10px] font-medium truncate leading-tight">
                        {c.index + 1}. {c.segment.speaker || "Narrator"}
                      </span>
                      {width > 64 && (
                        <span className="relative z-10 text-[9px] text-muted-foreground truncate leading-tight">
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
            <div
              className={cn(
                "h-12 border-b border-border/50 relative transition-opacity",
                !isTrackAudible("foley") && "opacity-35",
              )}
            >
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
                    className="absolute top-2 bottom-2 rounded bg-violet-500/15 border border-violet-500/40 px-1.5 flex items-center text-[9px] font-medium text-violet-700 dark:text-violet-300 truncate cursor-pointer hover:bg-violet-500/25"
                    title={cues.map((q) => q.sfx_name || q.target_text || "Foley").join(", ")}
                  >
                    {cues[0]?.sfx_name || cues[0]?.target_text || "SFX"}
                  </button>
                );
              })}
            </div>

            {/* Lane 3: Background Atmosphere Spans */}
            <div
              className={cn(
                "h-12 border-b border-border/50 relative transition-opacity",
                !isTrackAudible("atmosphere") && "opacity-35",
              )}
            >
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
                    className="absolute top-2 bottom-2 rounded bg-sky-500/15 border border-sky-500/35 px-1.5 flex items-center text-[9px] font-medium text-sky-700 dark:text-sky-300 truncate cursor-pointer"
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
