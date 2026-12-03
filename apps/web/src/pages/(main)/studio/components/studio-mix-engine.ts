import * as Tone from "tone";
import type { ScriptSegment } from "@novelova/shared-types";
import { fetchSfxAudioArrayBuffer } from "@/services/sfx";
import type { StudioAudioCache } from "./studio-audio-cache";

export type MixTrackId = "speech" | "foley" | "atmosphere";

export interface TrackMixState {
  volume: number; // 0.0 to 1.5 (1.0 = 0 dB)
  muted: boolean;
  solo: boolean;
}

export interface StudioMixerState {
  speech: TrackMixState;
  foley: TrackMixState;
  atmosphere: TrackMixState;
  autoDuckAtmosphere: boolean;
}

export const DEFAULT_MIXER_STATE: StudioMixerState = {
  speech: { volume: 1.0, muted: false, solo: false },
  foley: { volume: 0.85, muted: false, solo: false },
  atmosphere: { volume: 0.35, muted: false, solo: false },
  autoDuckAtmosphere: true,
};

export interface MixTimelineClip {
  segment: ScriptSegment;
  index: number;
  startSec: number;
  durationSec: number;
  pauseAfterSec: number;
}

const LOOKAHEAD_SEC = 8.0;
const MAX_SFX_CACHE = 16;

function linearToDb(vol: number): number {
  if (vol <= 0.001) return -60;
  return Tone.gainToDb(vol);
}

/**
 * Tone.js Live Multi-Track Mix Engine (Phase 2C):
 * - Three independent Tone.Channel buses (Speech, Foley/SFX, Atmosphere) with real-time
 *   Solo, Mute, Volume (dB), and automatic Atmosphere ducking when Speech is active.
 * - Sliding-window lookahead scheduler (only decodes/schedules clips within +8s of playhead)
 *   so 400+ segment chapters stay lightweight in browser memory.
 * - Uses StudioAudioCache for speech takes so Phase 2B non-destructive edits are heard live.
 */
export class StudioMixEngine {
  private speechChannel: Tone.Channel | null = null;
  private foleyChannel: Tone.Channel | null = null;
  private atmosphereChannel: Tone.Channel | null = null;
  private atmosphereDuckGain: Tone.Gain | null = null;
  private masterChannel: Tone.Channel | null = null;
  private masterMeter: Tone.Meter | null = null;

  private activePlayers = new Set<Tone.Player>();
  private scheduledClipKeys = new Set<string>();
  private sfxBufferCache = new Map<string, AudioBuffer>();
  private sfxInflight = new Map<string, Promise<AudioBuffer | null>>();

  private activeAtmoId: string | null = null;
  private activeAtmoPlayer: Tone.Player | null = null;
  private isAtmoDucked = false;

  private isPlaying = false;
  private rafId: number | null = null;
  private anchorWallMs = 0;
  private anchorTimelineSec = 0;
  private currentTimeSec = 0;
  private totalSec = 0;
  private playbackRate = 1.0;

  private projectId = "";
  private clips: MixTimelineClip[] = [];
  private mixerState: StudioMixerState = DEFAULT_MIXER_STATE;
  private playSessionId = 0;

  private onTimeUpdate?: (sec: number) => void;
  private onMeterUpdate?: (db: number) => void;
  private onEnded?: () => void;

  private ensureGraph(): void {
    if (this.masterChannel) return;

    this.masterMeter = new Tone.Meter({ smoothing: 0.7 });
    this.masterChannel = new Tone.Channel(0, 0).connect(this.masterMeter).toDestination();

    this.speechChannel = new Tone.Channel(0, 0).connect(this.masterChannel);
    this.foleyChannel = new Tone.Channel(0, 0).connect(this.masterChannel);
    this.atmosphereDuckGain = new Tone.Gain(1.0);
    this.atmosphereChannel = new Tone.Channel(0, 0).connect(this.masterChannel);
    this.atmosphereDuckGain.connect(this.atmosphereChannel);

    this.applyMixerState(this.mixerState);
  }

  applyMixerState(state: StudioMixerState): void {
    this.mixerState = state;
    if (!this.speechChannel || !this.foleyChannel || !this.atmosphereChannel) return;

    const applyTrack = (ch: Tone.Channel, t: TrackMixState) => {
      ch.mute = t.muted || t.volume <= 0.001;
      ch.solo = t.solo;
      ch.volume.rampTo(linearToDb(t.volume), 0.04);
    };

    applyTrack(this.speechChannel, state.speech);
    applyTrack(this.foleyChannel, state.foley);
    applyTrack(this.atmosphereChannel, state.atmosphere);

    if (!state.autoDuckAtmosphere && this.atmosphereDuckGain) {
      this.isAtmoDucked = false;
      this.atmosphereDuckGain.gain.rampTo(1.0, 0.12);
    }
  }

  setPlaybackRate(rate: number): void {
    if (this.isPlaying) {
      this.anchorTimelineSec = this.currentTimeSec;
      this.anchorWallMs = performance.now();
    }
    this.playbackRate = rate;
    for (const p of this.activePlayers) {
      try {
        p.playbackRate = rate;
      } catch {
        // ignore disposed player
      }
    }
  }

  private async loadSfxBuffer(sfxId: string, audioCache: StudioAudioCache): Promise<AudioBuffer | null> {
    const cached = this.sfxBufferCache.get(sfxId);
    if (cached) return cached;

    const pending = this.sfxInflight.get(sfxId);
    if (pending) return pending;

    const promise = (async () => {
      try {
        const rawBytes = await fetchSfxAudioArrayBuffer(sfxId);
        const ctx = audioCache.getContext();
        const decoded = await ctx.decodeAudioData(rawBytes.slice(0));
        this.sfxBufferCache.set(sfxId, decoded);
        if (this.sfxBufferCache.size > MAX_SFX_CACHE) {
          const oldest = this.sfxBufferCache.keys().next().value;
          if (oldest) this.sfxBufferCache.delete(oldest);
        }
        return decoded;
      } catch {
        return null;
      } finally {
        this.sfxInflight.delete(sfxId);
      }
    })();

    this.sfxInflight.set(sfxId, promise);
    return promise;
  }

  private stopAllPlayers(): void {
    for (const p of this.activePlayers) {
      try {
        p.stop();
        p.dispose();
      } catch {
        // ignore
      }
    }
    this.activePlayers.clear();
    this.scheduledClipKeys.clear();

    if (this.activeAtmoPlayer) {
      try {
        this.activeAtmoPlayer.stop();
        this.activeAtmoPlayer.dispose();
      } catch {
        // ignore
      }
      this.activeAtmoPlayer = null;
    }
    this.activeAtmoId = null;
  }

  async play(opts: {
    startSec: number;
    totalSec: number;
    playbackRate: number;
    projectId: string;
    clips: MixTimelineClip[];
    mixerState: StudioMixerState;
    audioCache: StudioAudioCache;
    onTimeUpdate: (sec: number) => void;
    onMeterUpdate?: (db: number) => void;
    onEnded: () => void;
  }): Promise<void> {
    await Tone.start();
    this.ensureGraph();
    this.stop();

    const sessionId = ++this.playSessionId;
    this.projectId = opts.projectId;
    this.clips = opts.clips;
    this.totalSec = opts.totalSec;
    this.playbackRate = opts.playbackRate;
    this.currentTimeSec = Math.max(0, Math.min(opts.totalSec, opts.startSec));
    this.anchorTimelineSec = this.currentTimeSec;
    this.anchorWallMs = performance.now();
    this.onTimeUpdate = opts.onTimeUpdate;
    this.onMeterUpdate = opts.onMeterUpdate;
    this.onEnded = opts.onEnded;
    this.applyMixerState(opts.mixerState);
    this.isPlaying = true;

    const tick = () => {
      if (!this.isPlaying || this.playSessionId !== sessionId) return;

      const elapsedWallSec = (performance.now() - this.anchorWallMs) / 1000;
      const nowTimeline = this.anchorTimelineSec + elapsedWallSec * this.playbackRate;
      this.currentTimeSec = nowTimeline;

      if (nowTimeline >= this.totalSec) {
        this.stop();
        this.onTimeUpdate?.(this.totalSec);
        this.onEnded?.();
        return;
      }

      this.onTimeUpdate?.(nowTimeline);

      if (this.masterMeter && this.onMeterUpdate) {
        const val = this.masterMeter.getValue();
        const db = Array.isArray(val) ? val[0] : val;
        this.onMeterUpdate(Number.isFinite(db) ? db : -60);
      }

      // Schedule any clips entering the sliding lookahead window
      this.scheduleWindow(nowTimeline, sessionId, opts.audioCache);

      // Update Atmosphere bed & auto-ducking
      this.syncAtmosphereAndDucking(nowTimeline, sessionId, opts.audioCache);

      this.rafId = requestAnimationFrame(tick);
    };

    this.scheduleWindow(this.currentTimeSec, sessionId, opts.audioCache);
    this.syncAtmosphereAndDucking(this.currentTimeSec, sessionId, opts.audioCache);
    this.rafId = requestAnimationFrame(tick);
  }

  private scheduleWindow(nowTimeline: number, sessionId: number, audioCache: StudioAudioCache): void {
    const windowEnd = nowTimeline + LOOKAHEAD_SEC * this.playbackRate;

    for (const clip of this.clips) {
      const clipEnd = clip.startSec + clip.durationSec;
      if (clipEnd < nowTimeline - 0.05) continue;
      if (clip.startSec > windowEnd) break;

      // 1. Schedule Speech Clip
      const speechKey = `speech:${clip.segment.id}`;
      if (clip.segment.audio_url && !this.scheduledClipKeys.has(speechKey)) {
        this.scheduledClipKeys.add(speechKey);
        void this.scheduleSpeechClip(clip, sessionId, audioCache);
      }

      // 2. Schedule Foley / SFX Cues attached to this clip
      const cues = clip.segment.sfx_cues || [];
      for (let i = 0; i < cues.length; i++) {
        const cue = cues[i];
        if (!cue.sfx_id) continue;
        const foleyKey = `foley:${clip.segment.id}:${i}:${cue.sfx_id}`;
        if (this.scheduledClipKeys.has(foleyKey)) continue;
        this.scheduledClipKeys.add(foleyKey);
        void this.scheduleFoleyCue(clip, cue.sfx_id, cue.action, cue.volume, sessionId, audioCache);
      }
    }
  }

  private async scheduleSpeechClip(
    clip: MixTimelineClip,
    sessionId: number,
    audioCache: StudioAudioCache,
  ): Promise<void> {
    try {
      const entry = await audioCache.load(
        this.projectId,
        clip.segment.id,
        clip.segment.active_take_id || undefined,
        false,
      );
      if (!this.isPlaying || this.playSessionId !== sessionId || !this.speechChannel) return;

      const deltaTimeline = clip.startSec - this.currentTimeSec;
      let startWhen = Tone.now();
      let offsetInBuffer = 0;

      if (deltaTimeline >= 0) {
        startWhen += deltaTimeline / this.playbackRate;
      } else {
        offsetInBuffer = -deltaTimeline;
        if (offsetInBuffer >= entry.buffer.duration - 0.02) return;
      }

      const player = new Tone.Player(entry.buffer).connect(this.speechChannel);
      player.playbackRate = this.playbackRate;
      this.activePlayers.add(player);

      const remainingDur = Math.max(0.02, entry.buffer.duration - offsetInBuffer);
      player.onstop = () => {
        this.activePlayers.delete(player);
        try {
          player.dispose();
        } catch {
          // ignore
        }
      };
      player.start(startWhen, offsetInBuffer, remainingDur);
    } catch {
      // Skip missing/unplayable clip gracefully
    }
  }

  private async scheduleFoleyCue(
    clip: MixTimelineClip,
    sfxId: string,
    action: string | undefined,
    cueVolume: number | undefined,
    sessionId: number,
    audioCache: StudioAudioCache,
  ): Promise<void> {
    const buffer = await this.loadSfxBuffer(sfxId, audioCache);
    if (!buffer || !this.isPlaying || this.playSessionId !== sessionId || !this.foleyChannel) {
      return;
    }

    let triggerSec = clip.startSec;
    if (action === "after") {
      triggerSec = clip.startSec + clip.durationSec;
    } else if (action === "during" || action === "overlay") {
      triggerSec = clip.startSec + clip.durationSec * 0.2;
    }

    const deltaTimeline = triggerSec - this.currentTimeSec;
    let startWhen = Tone.now();
    let offsetInBuffer = 0;
    if (deltaTimeline >= 0) {
      startWhen += deltaTimeline / this.playbackRate;
    } else {
      offsetInBuffer = -deltaTimeline;
      if (offsetInBuffer >= buffer.duration - 0.02) return;
    }

    const player = new Tone.Player(buffer).connect(this.foleyChannel);
    if (typeof cueVolume === "number" && Number.isFinite(cueVolume)) {
      player.volume.value = linearToDb(Math.max(0.05, Math.min(1.5, cueVolume)));
    }
    this.activePlayers.add(player);
    player.onstop = () => {
      this.activePlayers.delete(player);
      try {
        player.dispose();
      } catch {
        // ignore
      }
    };
    player.start(startWhen, offsetInBuffer);
  }

  private syncAtmosphereAndDucking(
    nowTimeline: number,
    sessionId: number,
    audioCache: StudioAudioCache,
  ): void {
    // Find current clip under playhead
    const activeClip = this.clips.find(
      (c) => nowTimeline >= c.startSec && nowTimeline <= c.startSec + c.durationSec + c.pauseAfterSec,
    );

    // 1. Auto-duck atmosphere while speech is speaking (not during pause gaps)
    if (this.atmosphereDuckGain && this.mixerState.autoDuckAtmosphere) {
      const speechActive = Boolean(
        activeClip &&
          activeClip.segment.audio_url &&
          !this.mixerState.speech.muted &&
          nowTimeline >= activeClip.startSec &&
          nowTimeline <= activeClip.startSec + activeClip.durationSec,
      );
      if (speechActive !== this.isAtmoDucked) {
        this.isAtmoDucked = speechActive;
        this.atmosphereDuckGain.gain.rampTo(speechActive ? 0.35 : 1.0, 0.18);
      }
    }

    // 2. Start/stop/switch looping atmosphere bed
    const targetAtmoId = activeClip?.segment.atmosphere_id || null;
    if (targetAtmoId === this.activeAtmoId) return;

    // Stop previous atmosphere bed
    if (this.activeAtmoPlayer) {
      try {
        this.activeAtmoPlayer.stop();
        this.activeAtmoPlayer.dispose();
      } catch {
        // ignore
      }
      this.activeAtmoPlayer = null;
    }
    this.activeAtmoId = targetAtmoId;

    if (!targetAtmoId) return;

    void this.loadSfxBuffer(targetAtmoId, audioCache).then((buf) => {
      if (
        !buf ||
        !this.isPlaying ||
        this.playSessionId !== sessionId ||
        this.activeAtmoId !== targetAtmoId ||
        !this.atmosphereDuckGain
      ) {
        return;
      }
      const player = new Tone.Player({
        url: buf,
        loop: true,
        fadeIn: 0.25,
        fadeOut: 0.25,
      }).connect(this.atmosphereDuckGain);
      this.activeAtmoPlayer = player;
      player.start(Tone.now());
    });
  }

  stop(): void {
    this.isPlaying = false;
    this.playSessionId++;
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.stopAllPlayers();
    this.onMeterUpdate?.(-60);
  }

  dispose(): void {
    this.stop();
    try {
      this.speechChannel?.dispose();
      this.foleyChannel?.dispose();
      this.atmosphereChannel?.dispose();
      this.atmosphereDuckGain?.dispose();
      this.masterChannel?.dispose();
      this.masterMeter?.dispose();
    } catch {
      // ignore
    }
    this.speechChannel = null;
    this.foleyChannel = null;
    this.atmosphereChannel = null;
    this.atmosphereDuckGain = null;
    this.masterChannel = null;
    this.masterMeter = null;
    this.sfxBufferCache.clear();
  }
}
