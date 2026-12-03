import { apiClient, API_BASE_URL } from "./api-client";
import type { ApiResponse } from "@novelova/shared-types";

export interface LocalHardwareDevice {
  name: string;
  backend: string;
  total_vram_mb: number;
  free_vram_mb: number;
  is_unified_memory: boolean;
}

export interface LocalModelFit {
  model_id: string;
  display_name: string;
  estimated_peak_vram_mb: number;
  verdict: "fits_comfortably" | "tight" | "too_large";
  badge_label: string;
  utilization_ratio: number;
}

export interface DriftGuardStatus {
  generations_in_session: number;
  max_generations_per_session: number;
  session_age_seconds: number;
  max_session_age_seconds: number;
  recycle_count: number;
  needs_recycle: boolean;
  reason?: string | null;
}

export interface LocalHardwareStatusResponse {
  probe_source: string;
  audiocpp_binary_found: boolean;
  pinned_release: string;
  devices: LocalHardwareDevice[];
  model_fits: LocalModelFit[];
  hybrid_max_local_segments: number;
  drift_guard: DriftGuardStatus;
}

export async function getLocalHardwareStatus(): Promise<LocalHardwareStatusResponse> {
  const res = await apiClient.get<ApiResponse<LocalHardwareStatusResponse>>(
    "/local-inference/hardware",
  );
  return res.data.data;
}

export async function recycleLocalSession(): Promise<DriftGuardStatus> {
  const res = await apiClient.post<ApiResponse<DriftGuardStatus>>(
    "/local-inference/session/recycle",
  );
  return res.data.data;
}

export interface StreamAuditionCallbacks {
  onMeta?: (meta: { sample_rate: number; total_chunks: number; mode: string }) => void;
  onChunk?: (chunk: { index: number; pcm: Int16Array; first_chunk_ms: number | null }) => void;
  onDone?: (summary: { total_elapsed_ms: number; first_chunk_ms: number | null }) => void;
}

/**
 * Low-latency SSE `StreamPlayback` client for Phase 5 streaming auditions.
 */
export async function streamLocalAudition(
  text: string,
  modelId: string,
  callbacks: StreamAuditionCallbacks,
  signal?: AbortSignal,
): Promise<void> {
  const token = localStorage.getItem("token");
  const resp = await fetch(`${API_BASE_URL}/local-inference/audition-stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({
      text,
      model_id: modelId,
      allow_dev_offline: true,
    }),
    signal,
  });

  if (!resp.ok || !resp.body) {
    throw new Error(`Streaming audition failed (${resp.status})`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const processBlock = (block: string) => {
    const lines = block.split("\n").filter(Boolean);
    let eventName = "message";
    let dataStr = "";
    for (const line of lines) {
      if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
    }
    if (!dataStr) return;
    const parsed = JSON.parse(dataStr);

    if (eventName === "meta") {
      callbacks.onMeta?.(parsed);
    } else if (eventName === "audio_chunk" && parsed.pcm_base64) {
      const bin = atob(parsed.pcm_base64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      const pcm = new Int16Array(bytes.buffer);
      callbacks.onChunk?.({
        index: parsed.index,
        pcm,
        first_chunk_ms: parsed.first_chunk_ms ?? null,
      });
    } else if (eventName === "done") {
      callbacks.onDone?.(parsed);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx = buffer.indexOf("\n\n");
    while (idx !== -1) {
      const block = buffer.slice(0, idx).trim();
      buffer = buffer.slice(idx + 2);
      if (block) processBlock(block);
      idx = buffer.indexOf("\n\n");
    }
  }
}
