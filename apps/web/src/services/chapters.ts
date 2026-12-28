import { apiClient } from "./api-client";
import type {
  ApiResponse,
  BatchAtmosphereDto,
  BatchAudioStatusResponse,
  CancelBatchAudioResponse,
  Chapter,
  ChapterCursorPage,
  ParseJob,
  ChapterAudioStream,
  ChapterGenerateAudioDto,
  ChapterGenerateAudioResponse,
  ChapterPreflightAudioDto,
  ChapterPreflightAudioResponse,
  ChapterQualityReport,
  ExtendProjectOptionsDto,
  ExtendProjectPreviewData,
  ExtendProjectResponseData,
  FormatOptionsDto,
  FormatResponseData,
  GenerateBatchAudioDto,
  GenerateBatchAudioResponse,
  ParseOptionsDto,
  ParseResponseData,
  ScriptSegment,
  ScriptSegmentMergeDto,
  ScriptSegmentSplitDto,
  ScriptSegmentUpdateDto,
  SegmentRegenerateAudioDto,
  SegmentRegenerateAudioResponse,
  SegmentTake,
  SegmentTakeEditHistoryResponse,
  SegmentTakeEditRevisionCreateDto,
  SegmentTakeListResponse,
  TaggingJob,
  TaggingJobOptionsDto,
  TelegramSendBatchRequestDto,
  TelegramSendBatchResponse,
  TelegramSendChapterResponse,
  UrlImportResponseDto,
  VerifyChapterTakesDto,
  VerifyChapterTakesResponse,
} from "@novelova/shared-types";

export async function parseProject(
  projectId: string,
  options?: ParseOptionsDto,
): Promise<ParseResponseData> {
  const response = await apiClient.post<ApiResponse<ParseResponseData>>(
    `/projects/${projectId}/parse`,
    options || {},
  );
  return response.data.data;
}

export async function formatProjectScript(
  projectId: string,
  options: FormatOptionsDto,
): Promise<FormatResponseData> {
  const response = await apiClient.post<ApiResponse<FormatResponseData>>(
    `/projects/${projectId}/format`,
    options,
  );
  return response.data.data;
}


export async function startParseJob(
  projectId: string,
  options?: ParseOptionsDto,
): Promise<ParseJob> {
  const response = await apiClient.post<ApiResponse<ParseJob>>(
    `/projects/${projectId}/parse?background=true`,
    options || {},
  );
  return response.data.data;
}

export async function getParseJobStatus(
  projectId: string,
): Promise<ParseJob | null> {
  const response = await apiClient.get<ApiResponse<ParseJob | null>>(
    `/projects/${projectId}/parse/status`,
  );
  return response.data.data;
}

export async function startFormatJob(
  projectId: string,
  options?: FormatOptionsDto,
): Promise<ParseJob> {
  const response = await apiClient.post<ApiResponse<ParseJob>>(
    `/projects/${projectId}/format?background=true`,
    options || {},
  );
  return response.data.data;
}

export async function getFormatJobStatus(
  projectId: string,
): Promise<ParseJob | null> {
  const response = await apiClient.get<ApiResponse<ParseJob | null>>(
    `/projects/${projectId}/format/status`,
  );
  return response.data.data;
}

export async function previewExtendProject(
  projectId: string,
  options: ExtendProjectOptionsDto,
): Promise<ExtendProjectPreviewData> {
  const response = await apiClient.post<ApiResponse<ExtendProjectPreviewData>>(
    `/projects/${projectId}/extend/preview`,
    options,
    { timeout: 180_000 },
  );
  return response.data.data;
}

export async function extendProject(
  projectId: string,
  options: ExtendProjectOptionsDto,
): Promise<ExtendProjectResponseData> {
  const response = await apiClient.post<ApiResponse<ExtendProjectResponseData>>(
    `/projects/${projectId}/extend`,
    options,
    { timeout: 300_000 },
  );
  return response.data.data;
}

export async function startExtendJob(
  projectId: string,
  options: ExtendProjectOptionsDto,
): Promise<ParseJob> {
  const response = await apiClient.post<ApiResponse<ParseJob>>(
    `/projects/${projectId}/extend?background=true`,
    options,
  );
  return response.data.data;
}

export async function getExtendJobStatus(
  projectId: string,
): Promise<ParseJob | null> {
  const response = await apiClient.get<ApiResponse<ParseJob | null>>(
    `/projects/${projectId}/extend/status`,
  );
  return response.data.data;
}

export async function getChaptersPaginated(
  projectId: string,
  cursor: number = 0,
  limit: number = 50,
  search?: string,
): Promise<ChapterCursorPage> {
  const params = new URLSearchParams({
    cursor: String(cursor),
    limit: String(limit),
    paginated: "true",
  });
  if (search && search.trim()) {
    params.set("search", search.trim());
  }
  const response = await apiClient.get<ApiResponse<ChapterCursorPage>>(
    `/projects/${projectId}/chapters?${params.toString()}`,
  );
  return response.data.data;
}

export async function getChapters(projectId: string): Promise<Chapter[]> {
  const response = await apiClient.get<ApiResponse<Chapter[]>>(
    `/projects/${projectId}/chapters`,
  );
  return response.data.data;
}

export async function getChapterDetail(
  projectId: string,
  chapterId: string,
): Promise<Chapter> {
  const response = await apiClient.get<ApiResponse<Chapter>>(
    `/projects/${projectId}/chapters/${chapterId}`,
  );
  return response.data.data;
}

export async function getChapterAudioStream(
  projectId: string,
  chapterId: string,
): Promise<ChapterAudioStream> {
  const response = await apiClient.get<ApiResponse<ChapterAudioStream>>(
    `/projects/${projectId}/chapters/${chapterId}/audio-stream`,
  );
  return response.data.data;
}

export async function preflightChapterAudio(
  projectId: string,
  chapterId: string,
  payload?: ChapterPreflightAudioDto,
): Promise<ChapterPreflightAudioResponse> {
  const response = await apiClient.post<ApiResponse<ChapterPreflightAudioResponse>>(
    `/projects/${projectId}/chapters/${chapterId}/preflight-audio`,
    payload || {},
  );
  return response.data.data;
}

export async function generateChapterAudio(
  projectId: string,
  chapterId: string,
  payload?: ChapterGenerateAudioDto,
): Promise<ChapterGenerateAudioResponse> {
  const response = await apiClient.post<ApiResponse<ChapterGenerateAudioResponse>>(
    `/projects/${projectId}/chapters/${chapterId}/generate-audio`,
    payload || {},
  );
  return response.data.data;
}

export async function resetChapterAudio(
  projectId: string,
  chapterId: string,
): Promise<Chapter> {
  const response = await apiClient.post<ApiResponse<Chapter>>(
    `/projects/${projectId}/chapters/${chapterId}/reset-audio`,
  );
  return response.data.data;
}

export async function verifyChapterTakes(
  projectId: string,
  chapterId: string,
  payload?: VerifyChapterTakesDto,
): Promise<VerifyChapterTakesResponse> {
  const response = await apiClient.post<ApiResponse<VerifyChapterTakesResponse>>(
    `/projects/${projectId}/chapters/${chapterId}/verify-takes`,
    payload || {},
  );
  return response.data.data;
}

export async function rebuildChapterMaster(
  projectId: string,
  chapterId: string,
): Promise<Chapter> {
  const response = await apiClient.post<ApiResponse<Chapter>>(
    `/projects/${projectId}/chapters/${chapterId}/rebuild-master`,
  );
  return response.data.data;
}

export async function getChapterQualityReport(
  projectId: string,
  chapterId: string,
): Promise<ChapterQualityReport> {
  const response = await apiClient.get<ApiResponse<ChapterQualityReport>>(
    `/projects/${projectId}/chapters/${chapterId}/quality-report`,
  );
  return response.data.data;
}

export async function generateBatchAudio(
  projectId: string,
  payload?: GenerateBatchAudioDto,
): Promise<GenerateBatchAudioResponse> {
  const response = await apiClient.post<ApiResponse<GenerateBatchAudioResponse>>(
    `/projects/${projectId}/generate-batch-audio`,
    payload || {},
  );
  return response.data.data;
}

export async function getBatchAudioStatus(
  projectId: string,
): Promise<BatchAudioStatusResponse> {
  const response = await apiClient.get<ApiResponse<BatchAudioStatusResponse>>(
    `/projects/${projectId}/batch-audio-status`,
  );
  return response.data.data;
}

export async function cancelBatchAudio(
  projectId: string,
): Promise<CancelBatchAudioResponse> {
  const response = await apiClient.post<ApiResponse<CancelBatchAudioResponse>>(
    `/projects/${projectId}/cancel-batch-audio`,
  );
  return response.data.data;
}

export async function sendChapterToTelegram(
  projectId: string,
  chapterId: string,
  forcePreview: boolean = false,
): Promise<TelegramSendChapterResponse> {
  const response = await apiClient.post<ApiResponse<TelegramSendChapterResponse>>(
    `/projects/${projectId}/chapters/${chapterId}/send-telegram`,
    { force_preview: forcePreview },
  );
  return response.data.data;
}

export async function sendBatchChaptersToTelegram(
  projectId: string,
  payload: TelegramSendBatchRequestDto = {},
): Promise<TelegramSendBatchResponse> {
  const response = await apiClient.post<ApiResponse<TelegramSendBatchResponse>>(
    `/projects/${projectId}/send-batch-telegram`,
    payload,
  );
  return response.data.data;
}

export async function startTaggingJob(
  projectId: string,
  options?: TaggingJobOptionsDto | boolean,
  allowOfflineHeuristic?: boolean,
): Promise<TaggingJob> {
  let body: TaggingJobOptionsDto = {};
  if (typeof options === "boolean") {
    body = {
      resume: options,
      allow_offline_heuristic: allowOfflineHeuristic || false,
    };
  } else if (options) {
    body = options;
  }
  const response = await apiClient.post<ApiResponse<TaggingJob>>(
    `/projects/${projectId}/tag`,
    body,
  );
  return response.data.data;
}

export async function getTaggingJobStatus(
  projectId: string,
): Promise<TaggingJob | null> {
  const response = await apiClient.get<ApiResponse<TaggingJob | null>>(
    `/projects/${projectId}/tag/status`,
  );
  return response.data.data;
}

export async function getTaggingJobHistory(
  projectId: string,
): Promise<TaggingJob[]> {
  const response = await apiClient.get<ApiResponse<TaggingJob[]>>(
    `/projects/${projectId}/tag/history`,
  );
  return response.data.data;
}

export async function cancelTaggingJob(
  projectId: string,
): Promise<TaggingJob> {
  const response = await apiClient.post<ApiResponse<TaggingJob>>(
    `/projects/${projectId}/tag/cancel`,
  );
  return response.data.data;
}

export async function updateSegment(
  projectId: string,
  segmentId: string,
  payload: ScriptSegmentUpdateDto,
): Promise<ScriptSegment> {
  const response = await apiClient.patch<ApiResponse<ScriptSegment>>(
    `/projects/${projectId}/segments/${segmentId}`,
    payload,
  );
  return response.data.data;
}

export async function batchSetAtmosphere(
  projectId: string,
  payload: BatchAtmosphereDto,
): Promise<ScriptSegment[]> {
  const response = await apiClient.post<ApiResponse<ScriptSegment[]>>(
    `/projects/${projectId}/segments/batch-atmosphere`,
    payload,
  );
  return response.data.data;
}

export async function regenerateSegmentAudio(
  projectId: string,
  segmentId: string,
  payload?: SegmentRegenerateAudioDto,
): Promise<SegmentRegenerateAudioResponse> {
  const response = await apiClient.post<ApiResponse<SegmentRegenerateAudioResponse>>(
    `/projects/${projectId}/segments/${segmentId}/regenerate-audio`,
    payload || {},
  );
  return response.data.data;
}

export async function listSegmentTakes(
  projectId: string,
  segmentId: string,
): Promise<SegmentTakeListResponse> {
  const response = await apiClient.get<ApiResponse<SegmentTakeListResponse>>(
    `/projects/${projectId}/segments/${segmentId}/takes`,
  );
  return response.data.data;
}

export async function activateSegmentTake(
  projectId: string,
  segmentId: string,
  takeId: string,
): Promise<SegmentTake> {
  const response = await apiClient.post<ApiResponse<SegmentTake>>(
    `/projects/${projectId}/segments/${segmentId}/takes/${takeId}/activate`,
  );
  return response.data.data;
}

export async function fetchSegmentAudioArrayBuffer(
  projectId: string,
  segmentId: string,
  takeId?: string,
  raw = false,
): Promise<ArrayBuffer> {
  const params: Record<string, string | boolean> = {};
  if (takeId) params.take_id = takeId;
  if (raw) params.raw = true;
  const response = await apiClient.get<ArrayBuffer>(
    `/projects/${projectId}/segments/${segmentId}/audio-bytes`,
    {
      params: Object.keys(params).length > 0 ? params : undefined,
      responseType: "arraybuffer",
    },
  );
  return response.data;
}

export async function listTakeEditRevisions(
  projectId: string,
  segmentId: string,
  takeId: string,
): Promise<SegmentTakeEditHistoryResponse> {
  const response = await apiClient.get<ApiResponse<SegmentTakeEditHistoryResponse>>(
    `/projects/${projectId}/segments/${segmentId}/takes/${takeId}/edits`,
  );
  return response.data.data;
}

export async function createTakeEditRevision(
  projectId: string,
  segmentId: string,
  takeId: string,
  payload: SegmentTakeEditRevisionCreateDto,
): Promise<SegmentTakeEditHistoryResponse> {
  const response = await apiClient.post<ApiResponse<SegmentTakeEditHistoryResponse>>(
    `/projects/${projectId}/segments/${segmentId}/takes/${takeId}/edits`,
    payload,
  );
  return response.data.data;
}

export async function activateTakeEditRevision(
  projectId: string,
  segmentId: string,
  takeId: string,
  revisionId: string,
): Promise<SegmentTakeEditHistoryResponse> {
  const response = await apiClient.post<ApiResponse<SegmentTakeEditHistoryResponse>>(
    `/projects/${projectId}/segments/${segmentId}/takes/${takeId}/edits/${revisionId}/activate`,
  );
  return response.data.data;
}

export async function revertTakeEdits(
  projectId: string,
  segmentId: string,
  takeId: string,
): Promise<SegmentTakeEditHistoryResponse> {
  const response = await apiClient.post<ApiResponse<SegmentTakeEditHistoryResponse>>(
    `/projects/${projectId}/segments/${segmentId}/takes/${takeId}/edits/revert`,
  );
  return response.data.data;
}

export async function splitSegment(
  projectId: string,
  segmentId: string,
  splitIndex: number,
): Promise<ScriptSegment[]> {
  const payload: ScriptSegmentSplitDto = { split_index: splitIndex };
  const response = await apiClient.post<ApiResponse<ScriptSegment[]>>(
    `/projects/${projectId}/segments/${segmentId}/split`,
    payload,
  );
  return response.data.data;
}

export async function mergeSegment(
  projectId: string,
  segmentId: string,
  direction: "next" | "previous" = "next",
): Promise<ScriptSegment> {
  const payload: ScriptSegmentMergeDto = { direction };
  const response = await apiClient.post<ApiResponse<ScriptSegment>>(
    `/projects/${projectId}/segments/${segmentId}/merge`,
    payload,
  );
  return response.data.data;
}

export async function createChapter(
  projectId: string,
  title?: string,
): Promise<Chapter> {
  const response = await apiClient.post<ApiResponse<Chapter>>(
    `/projects/${projectId}/chapters`,
    title ? { title } : {},
  );
  return response.data.data;
}

export async function updateChapter(
  projectId: string,
  chapterId: string,
  title: string,
): Promise<Chapter> {
  const response = await apiClient.patch<ApiResponse<Chapter>>(
    `/projects/${projectId}/chapters/${chapterId}`,
    { title },
  );
  return response.data.data;
}

export async function reorderChapters(
  projectId: string,
  chapterIds: string[],
): Promise<Chapter[]> {
  const response = await apiClient.patch<ApiResponse<Chapter[]>>(
    `/projects/${projectId}/chapters/reorder`,
    { chapter_ids: chapterIds },
  );
  return response.data.data;
}

export async function deleteChapter(
  projectId: string,
  chapterId: string,
): Promise<void> {
  await apiClient.delete<ApiResponse<null>>(
    `/projects/${projectId}/chapters/${chapterId}`,
  );
}

export async function saveChapterText(
  projectId: string,
  chapterId: string,
  text: string,
): Promise<Chapter> {
  const response = await apiClient.post<ApiResponse<Chapter>>(
    `/projects/${projectId}/chapters/${chapterId}/text`,
    { text },
  );
  return response.data.data;
}

export async function importUrlText(
  projectId: string,
  url: string,
): Promise<UrlImportResponseDto> {
  const response = await apiClient.post<ApiResponse<UrlImportResponseDto>>(
    `/projects/${projectId}/import-url`,
    { url },
  );
  return response.data.data;
}





export async function downloadChapterAudacityStems(
  projectId: string,
  chapterId: string,
  fallbackFilename: string = "chapter-stems.zip",
  options?: {
    include_atmosphere?: boolean;
    include_master?: boolean;
    speaker_gains?: Record<string, number>;
  },
): Promise<void> {
  const response = await apiClient.post<Blob>(
    `/projects/${projectId}/chapters/${chapterId}/export-stems`,
    options || {},
    { responseType: "blob" },
  );
  let filename = fallbackFilename;
  const disposition =
    response.headers?.["content-disposition"] ||
    (typeof response.headers?.get === "function" ? response.headers.get("content-disposition") : undefined);
  if (disposition && typeof disposition === "string") {
    const match = disposition.match(/filename\*?=['"]?(?:UTF-\d['"]*)?([^;\r\n"']*)['"]?/i);
    if (match && match[1]) {
      filename = decodeURIComponent(match[1]);
    }
  }
  const blob = new Blob([response.data], { type: "application/zip" });
  const downloadUrl = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = downloadUrl;
  link.setAttribute("download", filename);
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(downloadUrl);
}
