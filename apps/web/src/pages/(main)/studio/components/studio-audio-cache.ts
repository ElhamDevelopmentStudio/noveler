import type { ScriptSegment } from "@novelova/shared-types";
import { fetchSegmentAudioArrayBuffer } from "@/services/chapters";

export interface DecodedTakeEntry {
  buffer: AudioBuffer;
  peaks: number[];
  rawBytes: ArrayBuffer;
}

const MAX_CACHED_BUFFERS = 24;

/**
 * Compute normalized peak amplitudes in [0, 1] for a window of an AudioBuffer.
 * Matches audio.cpp's waveformEnvelope strategy while returning compact bar peaks.
 */
export function computeWaveformPeaks(
  buffer: AudioBuffer,
  fromSeconds = 0,
  durationSeconds?: number,
  bins = 120,
): number[] {
  const sr = buffer.sampleRate;
  const start = Math.max(0, Math.min(buffer.length, Math.round(fromSeconds * sr)));
  const maxLen = Math.max(0, buffer.length - start);
  const length =
    durationSeconds !== undefined
      ? Math.min(maxLen, Math.max(0, Math.round(durationSeconds * sr)))
      : maxLen;
  if (length === 0) return [];

  const actualBins = Math.max(1, Math.min(bins, length));
  const channel = buffer.getChannelData(0);
  const peaks: number[] = new Array(actualBins);

  for (let i = 0; i < actualBins; i++) {
    const bStart = start + Math.floor((i * length) / actualBins);
    const bEnd = start + Math.floor(((i + 1) * length) / actualBins);
    let maxAbs = 0;
    for (let f = bStart; f < bEnd; f++) {
      const v = Math.abs(channel[f]);
      if (v > maxAbs) maxAbs = v;
    }
    peaks[i] = maxAbs;
  }
  return peaks;
}

/**
 * LRU cache of decoded AudioBuffers so 400+ segment chapters never exhaust browser RAM.
 */
export class StudioAudioCache {
  private map = new Map<string, DecodedTakeEntry>();
  private inflight = new Map<string, Promise<DecodedTakeEntry>>();
  private context: AudioContext | null = null;

  getContext(): AudioContext {
    if (!this.context || this.context.state === "closed") {
      this.context = new AudioContext();
    }
    return this.context;
  }

  private key(projectId: string, segmentId: string, takeId?: string, raw = false): string {
    return `${projectId}:${segmentId}:${takeId || "active"}:${raw ? "raw" : "edited"}`;
  }

  invalidate(projectId: string, segmentId: string, takeId?: string): void {
    const prefix = `${projectId}:${segmentId}:`;
    for (const k of Array.from(this.map.keys())) {
      if (k.startsWith(prefix) && (!takeId || k.includes(`:${takeId}:`))) {
        this.map.delete(k);
      }
    }
  }

  getCached(
    projectId: string,
    segmentId: string,
    takeId?: string,
    raw = false,
  ): DecodedTakeEntry | undefined {
    const k = this.key(projectId, segmentId, takeId, raw);
    const hit = this.map.get(k);
    if (!hit) return undefined;
    // Refresh LRU order
    this.map.delete(k);
    this.map.set(k, hit);
    return hit;
  }

  async load(
    projectId: string,
    segmentId: string,
    takeId?: string,
    raw = false,
  ): Promise<DecodedTakeEntry> {
    const k = this.key(projectId, segmentId, takeId, raw);
    const existing = this.getCached(projectId, segmentId, takeId, raw);
    if (existing) return existing;

    const pending = this.inflight.get(k);
    if (pending) return pending;

    const promise = (async () => {
      const rawBytes = await fetchSegmentAudioArrayBuffer(projectId, segmentId, takeId, raw);
      const ctx = this.getContext();
      // decodeAudioData detaches the passed ArrayBuffer, so pass a slice copy
      const buffer = await ctx.decodeAudioData(rawBytes.slice(0));
      const peaks = computeWaveformPeaks(buffer, 0, buffer.duration, 120);
      const entry: DecodedTakeEntry = { buffer, peaks, rawBytes };
      this.map.set(k, entry);
      if (this.map.size > MAX_CACHED_BUFFERS) {
        const oldestKey = this.map.keys().next().value;
        if (oldestKey) this.map.delete(oldestKey);
      }
      return entry;
    })().finally(() => {
      this.inflight.delete(k);
    });

    this.inflight.set(k, promise);
    return promise;
  }

  dispose() {
    this.map.clear();
    this.inflight.clear();
    if (this.context && this.context.state !== "closed") {
      void this.context.close();
    }
    this.context = null;
  }
}

export interface AudioPacingDefaults {
  continuation_ms: number;
  same_speaker_ms: number;
  speaker_change_ms: number;
  scene_break_ms: number;
  chapter_title_ms: number;
  pacing_multiplier: number;
}

export const DEFAULT_PACING: AudioPacingDefaults = {
  continuation_ms: 140,
  same_speaker_ms: 240,
  speaker_change_ms: 440,
  scene_break_ms: 750,
  chapter_title_ms: 900,
  pacing_multiplier: 1.0,
};

/**
 * Mirrors Novelova's backend `resolve_pause_after_ms` in `apps/api/app/core/audio_pacing.py`.
 */
export function resolveSemanticPauseMs(
  seg: ScriptSegment,
  nextSeg: ScriptSegment | undefined,
  pacing?: Partial<AudioPacingDefaults> | null,
): { pauseMs: number; isCustom: boolean; ruleLabel: string } {
  if (seg.pause_after_ms !== null && seg.pause_after_ms !== undefined) {
    return {
      pauseMs: Math.max(0, Math.min(10000, Math.round(seg.pause_after_ms))),
      isCustom: true,
      ruleLabel: "custom override",
    };
  }
  if (!nextSeg) {
    return { pauseMs: 0, isCustom: false, ruleLabel: "end of chapter" };
  }

  const cfg: AudioPacingDefaults = {
    continuation_ms: pacing?.continuation_ms ?? DEFAULT_PACING.continuation_ms,
    same_speaker_ms: pacing?.same_speaker_ms ?? DEFAULT_PACING.same_speaker_ms,
    speaker_change_ms: pacing?.speaker_change_ms ?? DEFAULT_PACING.speaker_change_ms,
    scene_break_ms: pacing?.scene_break_ms ?? DEFAULT_PACING.scene_break_ms,
    chapter_title_ms: pacing?.chapter_title_ms ?? DEFAULT_PACING.chapter_title_ms,
    pacing_multiplier: pacing?.pacing_multiplier ?? DEFAULT_PACING.pacing_multiplier,
  };

  let base: number;
  let ruleLabel: string;
  if (
    seg.continuation_type === "starts_phrase" ||
    nextSeg.continuation_type === "completes_phrase"
  ) {
    base = cfg.continuation_ms;
    ruleLabel = "continuation";
  } else {
    const curSpk = (seg.speaker || "Narrator").trim().toLowerCase();
    const nxtSpk = (nextSeg.speaker || "Narrator").trim().toLowerCase();
    if (curSpk === nxtSpk) {
      base = cfg.same_speaker_ms;
      ruleLabel = "same speaker";
    } else {
      base = cfg.speaker_change_ms;
      ruleLabel = "speaker change";
    }
  }

  return {
    pauseMs: Math.max(0, Math.round(base * cfg.pacing_multiplier)),
    isCustom: false,
    ruleLabel,
  };
}
