import { apiClient } from "./api-client";
import type { ApiResponse, SFXItem } from "@novelova/shared-types";

export interface SfxModelOption {
  id: string;
  name: string;
  hf_repo: string;
  tagline: string;
  sample_rate: number;
  max_duration_seconds: number;
  vram_gb: string;
  channels: number;
  license: string;
  guidance_label: string;
  requires_hf_token: boolean;
  is_default: boolean;
}

export interface StandaloneSfxVariation {
  index: number;
  label: string;
  seed: number;
  storage_key: string;
  duration_seconds?: number | null;
  sample_rate?: number | null;
  is_looping?: boolean;
  gen_seconds?: number | null;
  draft_sfx_id?: string | null;
  is_favorite?: boolean;
}

export interface StandaloneSfxJob {
  job_id: string;
  model_id: string;
  model_name?: string | null;
  hf_repo?: string | null;
  prompt: string;
  original_prompt?: string | null;
  category: "foley" | "atmosphere" | string;
  duration_seconds: number;
  duration_auto: boolean;
  looping: boolean;
  prompt_influence: number;
  sampling_params: {
    prompt_influence?: number;
    guidance_scale?: number;
    steps?: number;
    temperature?: number;
    top_p?: number;
    top_k?: number;
  };
  seeds: number[];
  status: "queued" | "running" | "complete" | "failed";
  stage?: string | null;
  variations: StandaloneSfxVariation[];
  auto_drafted?: boolean;
  error?: string | null;
  created_at: string;
  updated_at?: string | null;
}

export async function listSfxCreationModels(): Promise<SfxModelOption[]> {
  const res = await apiClient.get<ApiResponse<{ models: SfxModelOption[]; total: number }>>(
    "/sfx-creation/models",
  );
  return res.data.data.models;
}

export async function sharpenSfxPrompt(
  prompt: string,
  looping = false,
): Promise<{
  sharpened_prompt: string;
  suggested_duration: number;
  suggested_category: "foley" | "atmosphere";
}> {
  const res = await apiClient.post<
    ApiResponse<{
      sharpened_prompt: string;
      suggested_duration: number;
      suggested_category: "foley" | "atmosphere";
    }>
  >("/sfx-creation/sharpen-prompt", { prompt, looping });
  return res.data.data;
}

export async function startStandaloneSfxCreation(payload: {
  prompt: string;
  original_prompt?: string | null;
  model_id?: string;
  duration_seconds?: number | null;
  duration_auto: boolean;
  looping: boolean;
  prompt_influence: number;
  category?: "foley" | "atmosphere" | null;
  colab_account_id?: string | null;
  allow_dev_offline?: boolean;
}): Promise<StandaloneSfxJob> {
  const res = await apiClient.post<ApiResponse<StandaloneSfxJob>>(
    "/sfx-creation/standalone",
    payload,
  );
  return res.data.data;
}

export async function listStandaloneSfxJobs(limit = 15): Promise<StandaloneSfxJob[]> {
  const res = await apiClient.get<ApiResponse<{ jobs: StandaloneSfxJob[]; total: number }>>(
    "/sfx-creation/standalone/jobs",
    { params: { limit } },
  );
  return res.data.data.jobs;
}

export async function getStandaloneSfxJob(jobId: string): Promise<StandaloneSfxJob> {
  const res = await apiClient.get<ApiResponse<StandaloneSfxJob>>(
    `/sfx-creation/standalone/${jobId}`,
  );
  return res.data.data;
}

export async function cancelStandaloneSfxJob(jobId: string): Promise<StandaloneSfxJob> {
  const res = await apiClient.post<ApiResponse<StandaloneSfxJob>>(
    `/sfx-creation/standalone/${jobId}/cancel`,
  );
  return res.data.data;
}

export async function fetchStandaloneSfxVariationArrayBuffer(
  jobId: string,
  variationIndex: number,
): Promise<ArrayBuffer> {
  const res = await apiClient.get<ArrayBuffer>(
    `/sfx-creation/standalone/${jobId}/audio/${variationIndex}`,
    { responseType: "arraybuffer" },
  );
  return res.data;
}

export async function saveStandaloneSfxVariations(
  jobId: string,
  payload: {
    variation_indices: number[];
    name: string;
    category: "foley" | "atmosphere";
    destination: "bank" | "draft";
    is_global?: boolean;
  },
): Promise<{ items: SFXItem[]; count: number }> {
  const res = await apiClient.post<ApiResponse<{ items: SFXItem[]; count: number }>>(
    `/sfx-creation/standalone/${jobId}/save`,
    payload,
  );
  return res.data.data;
}
