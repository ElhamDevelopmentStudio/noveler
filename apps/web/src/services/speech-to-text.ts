import { apiClient } from "./api-client";
import type { ApiResponse } from "@novelova/shared-types";

export interface SttModelOption {
  id: string;
  name: string;
  hf_repo: string;
  tagline: string;
  vram_gb: string;
  languages: string;
  supports_diarization: boolean;
  supports_word_timestamps: boolean;
  requires_hf_token: boolean;
  license: string;
  is_default: boolean;
}

export interface SttWord {
  word: string;
  start: number;
  end: number;
  score?: number;
}

export interface SttSegment {
  id: string;
  speaker: string;
  start: number;
  end: number;
  text: string;
  words: SttWord[];
}

export interface TranscriptionJob {
  job_id: string;
  user_id?: string;
  title: string;
  source_storage_key: string;
  model_id: string;
  model_name?: string | null;
  hf_repo?: string | null;
  language?: string | null;
  detected_language?: string | null;
  diarize: boolean;
  word_timestamps: boolean;
  duration_seconds?: number | null;
  status: "queued" | "running" | "complete" | "failed";
  stage?: string | null;
  full_text: string;
  segment_count: number;
  speaker_count: number;
  speaker_names: Record<string, string>;
  segments?: SttSegment[];
  error?: string | null;
  created_at: string;
  updated_at?: string | null;
}

export async function listSttModels(): Promise<SttModelOption[]> {
  const res = await apiClient.get<ApiResponse<{ models: SttModelOption[]; total: number }>>(
    "/stt/models",
  );
  return res.data.data.models;
}

export async function startSttJob(payload: {
  file: File;
  model_id: string;
  language?: string | null;
  diarize: boolean;
  word_timestamps: boolean;
  title?: string | null;
  colab_account_id?: string | null;
  allow_dev_offline?: boolean;
}): Promise<TranscriptionJob> {
  const form = new FormData();
  form.append("audio_file", payload.file);
  form.append("model_id", payload.model_id);
  if (payload.language) form.append("language", payload.language);
  form.append("diarize", String(payload.diarize));
  form.append("word_timestamps", String(payload.word_timestamps));
  if (payload.title) form.append("title", payload.title);
  if (payload.colab_account_id) form.append("colab_account_id", payload.colab_account_id);
  form.append("allow_dev_offline", String(Boolean(payload.allow_dev_offline)));

  const res = await apiClient.post<ApiResponse<TranscriptionJob>>("/stt/jobs", form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 120_000,
  });
  return res.data.data;
}

export async function listSttJobs(limit = 30): Promise<TranscriptionJob[]> {
  const res = await apiClient.get<ApiResponse<{ jobs: TranscriptionJob[]; total: number }>>(
    "/stt/jobs",
    { params: { limit } },
  );
  return res.data.data.jobs;
}

export async function getSttJob(jobId: string): Promise<TranscriptionJob> {
  const res = await apiClient.get<ApiResponse<TranscriptionJob>>(`/stt/jobs/${jobId}`);
  return res.data.data;
}

export async function updateSttJob(
  jobId: string,
  payload: {
    title?: string;
    speaker_names?: Record<string, string>;
    segments?: SttSegment[];
  },
): Promise<TranscriptionJob> {
  const res = await apiClient.patch<ApiResponse<TranscriptionJob>>(`/stt/jobs/${jobId}`, payload);
  return res.data.data;
}

export async function polishSttJob(jobId: string): Promise<TranscriptionJob> {
  const res = await apiClient.post<ApiResponse<TranscriptionJob>>(`/stt/jobs/${jobId}/polish`);
  return res.data.data;
}

export async function cancelSttJob(jobId: string): Promise<TranscriptionJob> {
  const res = await apiClient.post<ApiResponse<TranscriptionJob>>(`/stt/jobs/${jobId}/cancel`);
  return res.data.data;
}

export async function deleteSttJob(jobId: string): Promise<void> {
  await apiClient.delete(`/stt/jobs/${jobId}`);
}

export async function fetchSttAudioArrayBuffer(jobId: string): Promise<ArrayBuffer> {
  const res = await apiClient.get<ArrayBuffer>(`/stt/jobs/${jobId}/audio`, {
    responseType: "arraybuffer",
  });
  return res.data;
}

export async function downloadSttExport(
  jobId: string,
  format: "txt" | "srt" | "vtt" | "json",
  filenameBase: string,
  options?: { includeSpeakers?: boolean; includeTimestamps?: boolean },
): Promise<void> {
  const res = await apiClient.get<Blob>(`/stt/jobs/${jobId}/export`, {
    params: {
      format,
      include_speakers: options?.includeSpeakers ?? true,
      include_timestamps: options?.includeTimestamps ?? true,
    },
    responseType: "blob",
  });
  const url = URL.createObjectURL(res.data);
  const a = document.createElement("a");
  const slug =
    filenameBase
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "_")
      .replace(/^_+|_+$/g, "") || "transcript";
  a.href = url;
  a.download = `${slug}.${format}`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
