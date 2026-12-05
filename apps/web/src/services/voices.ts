import { apiClient } from "./api-client";
import type {
  ApiResponse,
  MakeDefaultVoiceResponse,
  Voice,
  VoiceListResponse,
} from "@novelova/shared-types";

export async function getVoices(
  projectId?: string,
  status: "bank" | "draft" | "all" = "bank",
): Promise<Voice[]> {
  const params = new URLSearchParams();
  if (projectId) params.set("project_id", projectId);
  if (status && status !== "bank") params.set("status", status);
  const qs = params.toString();
  const url = qs ? `/voices?${qs}` : "/voices";
  const response = await apiClient.get<ApiResponse<VoiceListResponse>>(url);
  return response.data.data.voices;
}

export async function publishVoiceDraft(voiceId: string): Promise<Voice> {
  const response = await apiClient.post<ApiResponse<Voice>>(`/voices/${voiceId}/publish`);
  return response.data.data;
}

export async function getVoice(voiceId: string): Promise<Voice> {
  const response = await apiClient.get<ApiResponse<Voice>>(`/voices/${voiceId}`);
  return response.data.data;
}

export async function createVoice(formData: FormData): Promise<Voice> {
  const response = await apiClient.post<ApiResponse<Voice>>("/voices", formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
  });
  return response.data.data;
}

export async function updateVoice(voiceId: string, formData: FormData): Promise<Voice> {
  const response = await apiClient.patch<ApiResponse<Voice>>(`/voices/${voiceId}`, formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
  });
  return response.data.data;
}

export async function deleteVoice(voiceId: string): Promise<void> {
  await apiClient.delete<ApiResponse<{ deleted_id: string }>>(`/voices/${voiceId}`);
}

export async function makeVoiceDefault(
  voiceId: string,
  projectId: string,
): Promise<MakeDefaultVoiceResponse> {
  const response = await apiClient.post<ApiResponse<MakeDefaultVoiceResponse>>(
    `/voices/${voiceId}/make-default?project_id=${encodeURIComponent(projectId)}`,
  );
  return response.data.data;
}

export interface CleanVoiceReferenceResult {
  cleanedFile: File;
  beforeRmsDbfs: string | null;
  afterRmsDbfs: string | null;
  appliedGainDb: string | null;
}

export async function cleanVoiceReference(audioFile: File): Promise<CleanVoiceReferenceResult> {
  const formData = new FormData();
  formData.append("audio_file", audioFile);
  const response = await apiClient.post<ArrayBuffer>("/voices/clean-reference", formData, {
    headers: { "Content-Type": "multipart/form-data" },
    responseType: "arraybuffer",
  });
  const baseName = audioFile.name.replace(/\.wav$/i, "");
  const cleanedFile = new File([response.data], `${baseName}_cleaned.wav`, {
    type: "audio/wav",
  });
  return {
    cleanedFile,
    beforeRmsDbfs: response.headers["x-before-rms-dbfs"] ?? null,
    afterRmsDbfs: response.headers["x-after-rms-dbfs"] ?? null,
    appliedGainDb: response.headers["x-applied-gain-db"] ?? null,
  };
}
