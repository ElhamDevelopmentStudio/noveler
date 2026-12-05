import { apiClient } from "./api-client";
import type { ApiResponse, Voice } from "@novelova/shared-types";

export interface VoiceDesignModelOption {
  id: string;
  name: string;
  hf_repo: string;
  tagline: string;
  sample_rate: number;
  vram_gb: string;
  languages: string;
  license: string;
  guidance_kind: "sampling" | "cfg" | "diffusion_cfg" | string;
  guidance_label: string;
  inline_tags: string[];
  is_default: boolean;
}

export interface StandaloneVoiceDesignVariation {
  index: number;
  label: string;
  seed: number;
  storage_key: string;
  duration_seconds?: number | null;
  sample_rate?: number | null;
  gen_seconds?: number | null;
  draft_voice_id?: string | null;
}

export interface StandaloneVoiceDesignJob {
  job_id: string;
  model_id: string;
  model_name?: string | null;
  hf_repo?: string | null;
  prompt: string;
  preview_text: string;
  generate_preview_text: boolean;
  sampling_params: {
    guidance_scale: number;
    temperature?: number;
    top_p?: number;
    top_k?: number;
    repetition_penalty?: number;
    cfg_value?: number;
    inference_timesteps?: number;
    num_step?: number;
  };
  seeds: number[];
  status: "queued" | "running" | "complete" | "failed";
  stage?: string | null;
  variations: StandaloneVoiceDesignVariation[];
  auto_drafted?: boolean;
  error?: string | null;
  created_at: string;
  updated_at?: string | null;
}

export async function listVoiceDesignModels(): Promise<VoiceDesignModelOption[]> {
  const res = await apiClient.get<ApiResponse<{ models: VoiceDesignModelOption[]; total: number }>>(
    "/voice-design/models",
  );
  return res.data.data.models;
}

export async function generateVoiceDesignPreviewText(prompt: string): Promise<string> {
  const res = await apiClient.post<ApiResponse<{ preview_text: string }>>(
    "/voice-design/preview-text",
    { prompt },
  );
  return res.data.data.preview_text;
}

export async function startStandaloneVoiceDesign(payload: {
  prompt: string;
  preview_text?: string | null;
  generate_preview_text: boolean;
  guidance_scale: number;
  model_id?: string;
  colab_account_id?: string | null;
  allow_dev_offline?: boolean;
}): Promise<StandaloneVoiceDesignJob> {
  const res = await apiClient.post<ApiResponse<StandaloneVoiceDesignJob>>(
    "/voice-design/standalone",
    payload,
  );
  return res.data.data;
}

export async function listStandaloneVoiceDesignJobs(
  limit = 15,
): Promise<StandaloneVoiceDesignJob[]> {
  const res = await apiClient.get<
    ApiResponse<{ jobs: StandaloneVoiceDesignJob[]; total: number }>
  >(`/voice-design/standalone/jobs`, { params: { limit } });
  return res.data.data.jobs;
}

export async function getStandaloneVoiceDesignJob(
  jobId: string,
): Promise<StandaloneVoiceDesignJob> {
  const res = await apiClient.get<ApiResponse<StandaloneVoiceDesignJob>>(
    `/voice-design/standalone/${jobId}`,
  );
  return res.data.data;
}

export async function cancelStandaloneVoiceDesignJob(
  jobId: string,
): Promise<StandaloneVoiceDesignJob> {
  const res = await apiClient.post<ApiResponse<StandaloneVoiceDesignJob>>(
    `/voice-design/standalone/${jobId}/cancel`,
  );
  return res.data.data;
}

export async function fetchStandaloneVariationArrayBuffer(
  jobId: string,
  variationIndex: number,
): Promise<ArrayBuffer> {
  const res = await apiClient.get<ArrayBuffer>(
    `/voice-design/standalone/${jobId}/audio/${variationIndex}`,
    { responseType: "arraybuffer" },
  );
  return res.data;
}

export async function saveStandaloneVoiceDesignVariations(
  jobId: string,
  payload: {
    variation_indices: number[];
    name: string;
    gender: "male" | "female" | "neutral";
    destination: "bank" | "draft";
    is_global?: boolean;
  },
): Promise<{ voices: Voice[]; count: number }> {
  const res = await apiClient.post<ApiResponse<{ voices: Voice[]; count: number }>>(
    `/voice-design/standalone/${jobId}/save`,
    payload,
  );
  return res.data.data;
}
