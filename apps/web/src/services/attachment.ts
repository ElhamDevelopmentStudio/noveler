import { ApiClientError, apiClient } from "./api-client";
import type { AxiosProgressEvent } from "axios";
import type { ApiResponse, Attachment } from "@novelova/shared-types";

export const ATTACHMENT_UPLOAD_TIMEOUT_MS = 5 * 60 * 1000; // 5 minutes
export const CHUNK_UPLOAD_TIMEOUT_MS = 2 * 60 * 1000; // 2 minutes per chunk
export const CHUNKED_UPLOAD_THRESHOLD_BYTES = 4 * 1024 * 1024; // 4 MB
export const DEFAULT_UPLOAD_CHUNK_SIZE_BYTES = 2 * 1024 * 1024; // 2 MB
const MAX_CHUNK_RETRIES = 3;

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

interface ChunkedUploadInitResponse {
  upload_id: string;
  chunk_size: number;
}

function isRetryableUploadError(err: unknown): boolean {
  if (err instanceof ApiClientError) {
    if (err.code === "ERR_CANCELED") return false;
    if (err.status && [408, 429, 502, 503, 504].includes(err.status)) {
      return true;
    }
    if (!err.status && (err.code === "ERR_NETWORK" || err.code === "ECONNABORTED")) {
      return true;
    }
  }
  return false;
}

function sleepWithAbort(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new ApiClientError("Upload canceled", { code: "ERR_CANCELED" }));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new ApiClientError("Upload canceled", { code: "ERR_CANCELED" }));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

async function uploadSingleAttachment(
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
      skipMaintenanceRedirect: true,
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

async function uploadChunkedAttachment(
  file: File,
  options?: UploadAttachmentOptions,
): Promise<Attachment> {
  const chunkSize = DEFAULT_UPLOAD_CHUNK_SIZE_BYTES;
  const totalChunks = Math.ceil(file.size / chunkSize);

  const initRes = await apiClient.post<ApiResponse<ChunkedUploadInitResponse>>(
    "/attachments/uploads/init",
    {
      filename: file.name,
      content_type: file.type || "application/octet-stream",
      total_size: file.size,
      total_chunks: totalChunks,
    },
    {
      signal: options?.signal,
      skipMaintenanceRedirect: true,
    },
  );

  const uploadId = initRes.data.data.upload_id;
  let uploadedBytes = 0;

  try {
    for (let chunkIndex = 0; chunkIndex < totalChunks; chunkIndex += 1) {
      if (options?.signal?.aborted) {
        throw new ApiClientError("Upload canceled", { code: "ERR_CANCELED" });
      }

      const start = chunkIndex * chunkSize;
      const end = Math.min(start + chunkSize, file.size);
      const chunkBlob = file.slice(start, end);

      let attempt = 0;
      while (true) {
        attempt += 1;
        const formData = new FormData();
        formData.append("file", chunkBlob, `${file.name}.part${chunkIndex}`);

        try {
          await apiClient.post(
            `/attachments/uploads/${uploadId}/chunks/${chunkIndex}`,
            formData,
            {
              timeout: CHUNK_UPLOAD_TIMEOUT_MS,
              signal: options?.signal,
              skipMaintenanceRedirect: true,
              headers: {
                "Content-Type": "multipart/form-data",
              },
              onUploadProgress: options?.onProgress
                ? (event: AxiosProgressEvent) => {
                    const chunkLoaded = Math.min(event.loaded, chunkBlob.size);
                    const loaded = Math.min(
                      file.size,
                      uploadedBytes + chunkLoaded,
                    );
                    const percent =
                      file.size > 0
                        ? Math.min(99, Math.round((loaded * 100) / file.size))
                        : 0;
                    options.onProgress?.({
                      percent,
                      loaded,
                      total: file.size,
                    });
                  }
                : undefined,
            },
          );
          break;
        } catch (err) {
          if (attempt < MAX_CHUNK_RETRIES && isRetryableUploadError(err)) {
            await sleepWithAbort(1000 * 2 ** (attempt - 1), options?.signal);
            continue;
          }
          throw err;
        }
      }

      uploadedBytes += chunkBlob.size;
      options?.onProgress?.({
        percent:
          chunkIndex + 1 === totalChunks
            ? 100
            : Math.min(99, Math.round((uploadedBytes * 100) / file.size)),
        loaded: uploadedBytes,
        total: file.size,
      });
    }

    const completeRes = await apiClient.post<ApiResponse<Attachment>>(
      `/attachments/uploads/${uploadId}/complete`,
      undefined,
      {
        timeout: options?.timeoutMs ?? ATTACHMENT_UPLOAD_TIMEOUT_MS,
        signal: options?.signal,
        skipMaintenanceRedirect: true,
      },
    );

    return completeRes.data.data;
  } catch (err) {
    // Best-effort cleanup of server-side temporary chunks on cancel or failure
    void apiClient
      .delete(`/attachments/uploads/${uploadId}`, {
        skipMaintenanceRedirect: true,
      })
      .catch(() => undefined);
    throw err;
  }
}

export async function uploadAttachment(
  file: File,
  options?: UploadAttachmentOptions,
): Promise<Attachment> {
  if (file.size > CHUNKED_UPLOAD_THRESHOLD_BYTES) {
    return uploadChunkedAttachment(file, options);
  }
  return uploadSingleAttachment(file, options);
}

export async function getAttachment(id: string): Promise<Attachment> {
  const response = await apiClient.get<ApiResponse<Attachment>>(
    `/attachments/${id}`,
  );
  return response.data.data;
}
