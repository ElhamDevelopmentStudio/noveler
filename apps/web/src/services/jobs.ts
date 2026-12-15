import { apiClient } from "./api-client";
import type { ApiResponse } from "@novelova/shared-types";

export type UnifiedJobStatus = "queued" | "running" | "completed" | "failed" | "cancelled";

export interface UnifiedJobItem {
  id: string;
  source:
    | "background"
    | "parse"
    | "tagging"
    | "packaging"
    | "continuity"
    | "voice_design"
    | "sfx_design"
    | "sfx_cue";
  job_type: string;
  title: string;
  status: UnifiedJobStatus;
  progress_percent: number;
  current_step: string | null;
  project_id: string | null;
  project_title: string | null;
  error_message: string | null;
  download_url: string | null;
  artifact_filename: string | null;
  can_retry: boolean;
  can_cancel: boolean;
  can_dismiss: boolean;
  retry_count: number;
  max_retries: number;
  result: Record<string, unknown> | null;
  created_at: string | null;
  updated_at: string | null;
  completed_at: string | null;
}

export interface UnifiedJobsResponse {
  items: UnifiedJobItem[];
  active_count: number;
  completed_count: number;
  failed_count: number;
  has_active: boolean;
}

export interface FcmStatusResponse {
  fcm_configured: boolean;
  registered_devices: number;
}

export async function listUnifiedJobs(limit = 40): Promise<UnifiedJobsResponse> {
  const response = await apiClient.get<ApiResponse<UnifiedJobsResponse>>(
    `/jobs?limit=${limit}`,
    { skipMaintenanceRedirect: true },
  );
  return response.data.data;
}

export async function retryBackgroundJob(jobId: string): Promise<UnifiedJobItem> {
  const response = await apiClient.post<ApiResponse<UnifiedJobItem>>(`/jobs/${jobId}/retry`);
  return response.data.data;
}

export async function cancelBackgroundJob(
  jobId: string,
  source?: string,
): Promise<UnifiedJobItem> {
  const qs = source ? `?source=${encodeURIComponent(source)}` : "";
  const response = await apiClient.post<ApiResponse<UnifiedJobItem>>(
    `/jobs/${jobId}/cancel${qs}`,
  );
  return response.data.data;
}

export async function dismissBackgroundJob(jobId: string): Promise<void> {
  await apiClient.delete(`/jobs/${jobId}`);
}

export async function clearFinishedBackgroundJobs(): Promise<{ cleared: number }> {
  const response = await apiClient.post<ApiResponse<{ cleared: number }>>("/jobs/clear-finished");
  return response.data.data;
}

export async function downloadBackgroundJobArtifact(
  jobId: string,
  fallbackFilename = "novelova-export.zip",
): Promise<void> {
  const response = await apiClient.get<Blob>(`/jobs/${jobId}/download`, {
    responseType: "blob",
  });

  let filename = fallbackFilename;
  const disposition =
    response.headers?.["content-disposition"] ||
    (typeof response.headers?.get === "function"
      ? response.headers.get("content-disposition")
      : undefined);

  if (disposition && typeof disposition === "string") {
    const match = disposition.match(/filename\*?=['"]?(?:UTF-\d['"]*)?([^;\r\n"']*)['"]?/i);
    if (match && match[1]) {
      filename = decodeURIComponent(match[1]);
    }
  }

  const blob = new Blob([response.data]);
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.setAttribute("download", filename);
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}

export async function getFcmStatus(): Promise<FcmStatusResponse> {
  const response = await apiClient.get<ApiResponse<FcmStatusResponse>>(
    "/notifications/fcm/status",
    { skipMaintenanceRedirect: true },
  );
  return response.data.data;
}

export async function registerFcmToken(
  token: string,
  deviceLabel?: string,
): Promise<{ id: string; registered: boolean; fcm_configured: boolean }> {
  const response = await apiClient.post<
    ApiResponse<{ id: string; registered: boolean; fcm_configured: boolean }>
  >("/notifications/fcm/tokens", {
    token,
    device_label: deviceLabel,
  });
  return response.data.data;
}

export async function unregisterFcmToken(token: string): Promise<void> {
  await apiClient.delete("/notifications/fcm/tokens", {
    data: { token },
  });
}

export async function sendTestFcmNotification(): Promise<{
  sent: number;
  failed: number;
  fcm_configured: boolean;
}> {
  const response = await apiClient.post<
    ApiResponse<{ sent: number; failed: number; fcm_configured: boolean }>
  >("/notifications/fcm/test");
  return response.data.data;
}
