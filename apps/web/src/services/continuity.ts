import type {
  ApiResponse,
  ContinuityAuditRun,
  ContinuityAuditStartDto,
  ContinuityFactListResponse,
  ContinuityIssue,
  ContinuityIssueListResponse,
  ContinuityResolveIssueDto,
  ContinuityResolveIssueResponse,
} from "@novelova/shared-types";
import { apiClient } from "./api-client";

export async function startContinuityAudit(
  projectId: string,
  payload: ContinuityAuditStartDto = {},
): Promise<ContinuityAuditRun> {
  const { data } = await apiClient.post<ApiResponse<ContinuityAuditRun>>(
    `/projects/${projectId}/continuity/audit`,
    payload,
  );
  return data.data;
}

export async function getLatestContinuityAudit(
  projectId: string,
): Promise<ContinuityAuditRun | null> {
  const { data } = await apiClient.get<ApiResponse<ContinuityAuditRun | null>>(
    `/projects/${projectId}/continuity/audit/latest`,
  );
  return data.data;
}

export async function getContinuityAuditRun(
  projectId: string,
  runId: string,
): Promise<ContinuityAuditRun> {
  const { data } = await apiClient.get<ApiResponse<ContinuityAuditRun>>(
    `/projects/${projectId}/continuity/audit/${runId}`,
  );
  return data.data;
}

export async function cancelContinuityAudit(
  projectId: string,
  runId: string,
): Promise<ContinuityAuditRun> {
  const { data } = await apiClient.post<ApiResponse<ContinuityAuditRun>>(
    `/projects/${projectId}/continuity/audit/${runId}/cancel`,
  );
  return data.data;
}

export interface ContinuityIssuesQuery {
  category?: string;
  severity?: string;
  status?: string;
  character_id?: string;
  chapter_number?: number;
  limit?: number;
  offset?: number;
}

export async function listContinuityIssues(
  projectId: string,
  params: ContinuityIssuesQuery = {},
): Promise<ContinuityIssueListResponse> {
  const { data } = await apiClient.get<ApiResponse<ContinuityIssueListResponse>>(
    `/projects/${projectId}/continuity/issues`,
    { params },
  );
  return data.data;
}

export async function resolveContinuityIssue(
  projectId: string,
  issueId: string,
  payload: ContinuityResolveIssueDto = { apply_suggested_action: true },
): Promise<ContinuityResolveIssueResponse> {
  const { data } = await apiClient.post<ApiResponse<ContinuityResolveIssueResponse>>(
    `/projects/${projectId}/continuity/issues/${issueId}/resolve`,
    payload,
  );
  return data.data;
}

export async function dismissContinuityIssue(
  projectId: string,
  issueId: string,
  note?: string,
): Promise<ContinuityIssue> {
  const { data } = await apiClient.post<ApiResponse<ContinuityIssue>>(
    `/projects/${projectId}/continuity/issues/${issueId}/dismiss`,
    { note: note || null },
  );
  return data.data;
}

export async function reopenContinuityIssue(
  projectId: string,
  issueId: string,
): Promise<ContinuityIssue> {
  const { data } = await apiClient.post<ApiResponse<ContinuityIssue>>(
    `/projects/${projectId}/continuity/issues/${issueId}/reopen`,
  );
  return data.data;
}

export async function listContinuityFacts(
  projectId: string,
  params: { fact_type?: string; character_id?: string; limit?: number; offset?: number } = {},
): Promise<ContinuityFactListResponse> {
  const { data } = await apiClient.get<ApiResponse<ContinuityFactListResponse>>(
    `/projects/${projectId}/continuity/facts`,
    { params },
  );
  return data.data;
}
