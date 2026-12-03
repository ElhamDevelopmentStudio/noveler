import { useRef, useState } from "react";
import useSWR from "swr";
import {
  RiCpuLine,
  RiPlayFill,
  RiRefreshLine,
  RiShieldCheckLine,
  RiStopFill,
} from "@remixicon/react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  getLocalHardwareStatus,
  recycleLocalSession,
  streamLocalAudition,
} from "@/services/local-inference";
import { cn } from "@/lib/utils";

/**
 * Local Compute & audio.cpp Hardware Guardrail Settings Tab (Phase 5).
 * Styled after Langdock Models Settings & Krea AI Model Access.
 */
export function LocalComputeTab() {
  const { data, isLoading, mutate } = useSWR("local-hardware-status", getLocalHardwareStatus);

  const [auditionText, setAuditionText] = useState(
    "Beneath the shattered citadel, the ash-choked wind carried the hum of an awakening dungeon core.",
  );
  const [auditionModel, setAuditionModel] = useState("pocket-tts-q8");
  const [streaming, setStreaming] = useState(false);
  const [firstChunkMs, setFirstChunkMs] = useState<number | null>(null);
  const [chunksReceived, setChunksReceived] = useState(0);
  const [recycling, setRecycling] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);

  const handleStopStream = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    if (audioCtxRef.current && audioCtxRef.current.state !== "closed") {
      void audioCtxRef.current.close();
      audioCtxRef.current = null;
    }
    setStreaming(false);
  };

  const handleStartStreamAudition = async () => {
    if (streaming) {
      handleStopStream();
      return;
    }
    if (!auditionText.trim()) return;

    const ac = new AbortController();
    abortRef.current = ac;
    setStreaming(true);
    setFirstChunkMs(null);
    setChunksReceived(0);

    try {
      const ctx = new AudioContext({ sampleRate: 24000 });
      audioCtxRef.current = ctx;
      let nextStartTime = ctx.currentTime + 0.04;
      let sampleRate = 24000;

      await streamLocalAudition(
        auditionText.trim(),
        auditionModel,
        {
          onMeta: (m) => {
            sampleRate = m.sample_rate || 24000;
          },
          onChunk: ({ pcm, first_chunk_ms }) => {
            if (first_chunk_ms != null) setFirstChunkMs(first_chunk_ms);
            setChunksReceived((c) => c + 1);

            const buf = ctx.createBuffer(1, pcm.length, sampleRate);
            const ch = buf.getChannelData(0);
            for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768.0;

            const src = ctx.createBufferSource();
            src.buffer = buf;
            src.connect(ctx.destination);
            const when = Math.max(ctx.currentTime + 0.01, nextStartTime);
            src.start(when);
            nextStartTime = when + buf.duration;
          },
          onDone: (summary) => {
            if (summary.first_chunk_ms != null) setFirstChunkMs(summary.first_chunk_ms);
            void mutate();
          },
        },
        ac.signal,
      );
    } catch (err: unknown) {
      if ((err as Error)?.name !== "AbortError") {
        toast.error(err instanceof Error ? err.message : "Streaming audition failed.");
      }
    } finally {
      setStreaming(false);
    }
  };

  const handleRecycle = async () => {
    setRecycling(true);
    try {
      await recycleLocalSession();
      await mutate();
      toast.success("Local session_drift guard recycled.");
    } catch (err: unknown) {
      toast.error(err instanceof Error ? err.message : "Failed to recycle session.");
    } finally {
      setRecycling(false);
    }
  };

  if (isLoading || !data) {
    return (
      <div className="py-12 text-center text-xs text-muted-foreground shimmer-text">
        Probing local hardware....
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-base font-semibold text-foreground">
          Local Compute & Hybrid `audio.cpp` Routing
        </h2>
        <p className="text-xs text-muted-foreground mt-1">
          Inspect detected GPU/Metal memory, 80% VRAM safety guardrails, and test low-latency SSE
          streaming auditions. Full chapters always stay on Python batched Google Colab workers.
        </p>
      </div>

      {/* Detected Hardware + Drift Guard */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div className="rounded-xl border border-border/80 bg-card p-4 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
              <RiCpuLine className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
              <span>Detected Hardware</span>
            </span>
            <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-muted text-muted-foreground">
              {data.audiocpp_binary_found
                ? `audiocpp ${data.pinned_release}`
                : `Colab Fallback (${data.pinned_release})`}
            </span>
          </div>
          {data.devices.map((d) => (
            <div key={d.name} className="text-xs space-y-0.5">
              <div className="font-medium text-foreground">{d.name}</div>
              <div className="text-[11px] font-mono text-muted-foreground">
                Backend: {d.backend.toUpperCase()} · {Math.round(d.total_vram_mb / 102.4) / 10} GB
                total · {Math.round(d.free_vram_mb / 102.4) / 10} GB usable
              </div>
            </div>
          ))}
        </div>

        <div className="rounded-xl border border-border/80 bg-card p-4 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
              <RiShieldCheckLine className="h-4 w-4 text-sky-600 dark:text-sky-400" />
              <span>Session Drift Guard</span>
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={recycling}
              onClick={handleRecycle}
              className="h-6 px-2 text-[10px] gap-1"
            >
              <RiRefreshLine className={cn("h-3 w-3", recycling && "animate-spin")} />
              <span>Recycle</span>
            </Button>
          </div>
          <div className="text-[11px] font-mono text-muted-foreground space-y-0.5">
            <div>
              Generations: {data.drift_guard.generations_in_session} /{" "}
              {data.drift_guard.max_generations_per_session} · Recycles:{" "}
              {data.drift_guard.recycle_count}
            </div>
            <div>
              Hybrid local limit: ≤ {data.hybrid_max_local_segments} segments (full chapters → Colab)
            </div>
          </div>
        </div>
      </div>

      {/* 80% VRAM Guardrail Matrix */}
      <div className="rounded-xl border border-border/80 bg-card overflow-hidden">
        <div className="px-4 py-3 border-b border-border/70 flex items-center justify-between">
          <span className="text-xs font-semibold text-foreground">
            Local Model Compatibility (80% VRAM Guardrail)
          </span>
          <span className="text-[10px] font-mono text-muted-foreground">
            Source: {data.probe_source}
          </span>
        </div>
        <div className="divide-y divide-border/50">
          {data.model_fits.map((m) => (
            <div
              key={m.model_id}
              className="px-4 py-2.5 flex items-center justify-between gap-3 text-xs"
            >
              <div className="min-w-0">
                <div className="font-medium text-foreground">{m.display_name}</div>
                <div className="text-[10px] font-mono text-muted-foreground">
                  Est. peak ~{(m.estimated_peak_vram_mb / 1024).toFixed(1)} GB (
                  {Math.round(m.utilization_ratio * 100)}% of usable memory)
                </div>
              </div>
              <span
                className={cn(
                  "px-2 py-0.5 rounded-full text-[10px] font-medium shrink-0",
                  m.verdict === "fits_comfortably"
                    ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400"
                    : m.verdict === "tight"
                      ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                      : "bg-red-500/15 text-red-700 dark:text-red-400",
                )}
              >
                {m.badge_label}
              </span>
            </div>
          ))}
        </div>
      </div>

      {/* SSE Streaming Audition Tester */}
      <div className="rounded-xl border border-border/80 bg-card p-4 space-y-3">
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <div>
            <div className="text-xs font-semibold text-foreground">
              SSE StreamPlayback Audition Tester
            </div>
            <p className="text-[11px] text-muted-foreground">
              Tests real-time chunked 24 kHz PCM16 streaming directly into Web Audio.
            </p>
          </div>
          {firstChunkMs != null && (
            <span className="text-[11px] font-mono text-emerald-600 dark:text-emerald-400">
              TTFA: {firstChunkMs}ms · {chunksReceived} chunks
            </span>
          )}
        </div>

        <textarea
          rows={2}
          value={auditionText}
          onChange={(e) => setAuditionText(e.target.value)}
          className="w-full rounded-lg border border-border bg-background px-3 py-2 text-xs text-foreground"
        />

        <div className="flex items-center justify-between gap-2 flex-wrap">
          <select
            value={auditionModel}
            onChange={(e) => setAuditionModel(e.target.value)}
            className="h-8 rounded-md border border-border bg-background px-2 text-xs text-foreground"
          >
            {data.model_fits.map((m) => (
              <option key={m.model_id} value={m.model_id}>
                {m.display_name}
              </option>
            ))}
          </select>

          <Button
            type="button"
            size="sm"
            onClick={handleStartStreamAudition}
            className="h-8 px-3 text-xs gap-1.5"
          >
            {streaming ? (
              <>
                <RiStopFill className="h-3.5 w-3.5" />
                <span>Stop Stream</span>
              </>
            ) : (
              <>
                <RiPlayFill className="h-3.5 w-3.5" />
                <span>Stream Audition (SSE)</span>
              </>
            )}
          </Button>
        </div>
      </div>
    </div>
  );
}
