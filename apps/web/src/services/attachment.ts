import { apiClient } from "./api-client";
import type { AxiosProgressEvent } from "axios";
import type { ApiResponse, Attachment } from "@novelova/shared-types";

export const ATTACHMENT_UPLOAD_TIMEOUT_MS = 5 * 60 * 1000; // 5 minutes

export interface UploadProgress {
  percent: number;
  loaded: number;
  total: number;
}

export interface UploadAttachmentOptions {
  onProgress?: (progress: UploadProgress) => void;
  timeoutMs?: number;
  signal?: AbortSignal;
}

export async function uploadAttachment(
  file: File,
  options?: UploadAttachmentOptions,
): Promise<Attachment> {
  const formData = new FormData();
  formData.append("file", file);

  const response = await apiClient.post<ApiResponse<Attachment>>(
    "/attachments/upload",
    formData,
    {
      timeout: options?.timeoutMs ?? ATTACHMENT_UPLOAD_TIMEOUT_MS,
      signal: options?.signal,
      headers: {
        "Content-Type": "multipart/form-data",
      },
      onUploadProgress: options?.onProgress
        ? (event: AxiosProgressEvent) => {
            const total = event.total ?? file.size;
            const loaded =
              total > 0 ? Math.min(event.loaded, total) : event.loaded;
            const percent =
              total > 0
                ? Math.min(100, Math.round((loaded * 100) / total))
                : 0;
            options.onProgress?.({ percent, loaded, total });
          }
        : undefined,
    },
  );

  return response.data.data;
}

export async function getAttachment(id: string): Promise<Attachment> {
  const response = await apiClient.get<ApiResponse<Attachment>>(
    `/attachments/${id}`,
  );
  return response.data.data;
}
