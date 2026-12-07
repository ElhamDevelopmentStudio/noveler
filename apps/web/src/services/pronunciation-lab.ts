import type { ApiResponse } from "@novelova/shared-types";
import { apiClient } from "./api-client";

export interface PronunciationEngineOption {
  id: string;
  name: string;
  description: string;
  is_default: boolean;
  supports_ipa_native: boolean;
}

export interface G2PTokenInfo {
  word: string;
  normalized: string;
  ipa: string;
  cmu: string;
  syllables: string[];
  stress_pattern: number[];
  is_oov: boolean;
  is_heteronym: boolean;
  heteronym_hints: string[];
  difficulty_score: number;
  difficulty_reasons: string[];
  known_fix?: string | null;
}

export interface G2PInspectResponse {
  text: string;
  target_engine: string;
  backend_engine: string;
  tokens: G2PTokenInfo[];
  flagged_count: number;
}

export interface PronunciationCandidateOption {
  replacement: string;
  ipa: string;
  cmu: string;
  style_label: string;
  explanation: string;
}

export interface PronunciationSuggestResponse {
  phrase: string;
  options: PronunciationCandidateOption[];
  source: "llm" | "heuristic";
}

export interface EngineAuditionClip {
  engine_id: string;
  engine_name: string;
  compiled_before: string;
  compiled_after: string;
  before_audio_base64: string;
  after_audio_base64: string;
  before_duration_ms: number;
  after_duration_ms: number;
  sample_rate: number;
  runtime_mode: string;
}

export interface PronunciationAuditionResponse {
  sentence: string;
  phrase: string;
  replacement: string;
  clips: EngineAuditionClip[];
}

export type OverrideType = "respelling" | "ipa" | "cmu" | "ssml";

export interface GlossaryEntry {
  id: string;
  glossary_id: string;
  phrase: string;
  override_type: OverrideType;
  replacement: string;
  ipa_value?: string | null;
  cmu_value?: string | null;
  match_case: boolean;
  category?: string | null;
  sample_sentence?: string | null;
  notes?: string | null;
  verified_models: string[];
  created_at: string;
  updated_at: string;
}

export interface PronunciationGlossary {
  id: string;
  user_id: string;
  name: string;
  description?: string | null;
  genre_tag?: string | null;
  entries_count: number;
  attached_project_ids: string[];
  entries: GlossaryEntry[];
  created_at: string;
  updated_at: string;
}

export interface AuditCandidateItem {
  item_id: string;
  phrase: string;
  replacement: string;
  alternatives: string[];
  ipa: string;
  cmu: string;
  match_case: boolean;
  category: string;
  confidence: "high" | "needs_ear";
  reason: string;
  occurrences_count: number;
  is_character_name: boolean;
  example_sentence: string;
  status: "pending" | "approved" | "skipped";
}

export interface AuditJob {
  id: string;
  project_id: string;
  project_title: string;
  status: "pending" | "running" | "ready" | "applied" | "failed";
  total_chapters: number;
  total_segments: number;
  total_unique_tokens: number;
  raw_candidates_count: number;
  flagged_count: number;
  approved_count: number;
  skipped_count: number;
  high_confidence_pending_count: number;
  needs_ear_pending_count: number;
  progress_percent: number;
  current_step?: string | null;
  error_message?: string | null;
  items: AuditCandidateItem[];
  usage: Record<string, number>;
  created_at: string;
  updated_at: string;
  completed_at?: string | null;
}

export interface AuditApplyResponse {
  audit_id: string;
  project_id: string;
  rules_created: number;
  rules_updated: number;
  total_occurrences_covered: number;
  glossary_id?: string | null;
  glossary_name?: string | null;
  glossary_entries_saved: number;
}

// ── Sandbox API ──────────────────────────────────────────────────────────────

export async function listPronunciationEngines(): Promise<PronunciationEngineOption[]> {
  const res = await apiClient.get<ApiResponse<PronunciationEngineOption[]>>(
    "/pronunciation-lab/engines",
  );
  return res.data.data;
}

export async function inspectG2P(
  text: string,
  targetEngine = "qwen3-tts",
): Promise<G2PInspectResponse> {
  const res = await apiClient.post<ApiResponse<G2PInspectResponse>>("/pronunciation-lab/g2p", {
    text,
    target_engine: targetEngine,
  });
  return res.data.data;
}

export async function suggestPronunciations(payload: {
  phrase: string;
  context_sentence?: string;
  target_engine?: string;
  hint?: string;
}): Promise<PronunciationSuggestResponse> {
  const res = await apiClient.post<ApiResponse<PronunciationSuggestResponse>>(
    "/pronunciation-lab/suggest",
    payload,
  );
  return res.data.data;
}

export async function auditionPronunciation(payload: {
  sentence: string;
  phrase: string;
  replacement: string;
  override_type?: OverrideType;
  match_case?: boolean;
  engine_ids?: string[];
  speed?: number;
  gender?: "male" | "female";
}): Promise<PronunciationAuditionResponse> {
  const res = await apiClient.post<ApiResponse<PronunciationAuditionResponse>>(
    "/pronunciation-lab/audition",
    payload,
  );
  return res.data.data;
}

// ── Reusable Glossaries API ──────────────────────────────────────────────────

export async function listGlossaries(): Promise<PronunciationGlossary[]> {
  const res = await apiClient.get<ApiResponse<PronunciationGlossary[]>>(
    "/pronunciation-lab/glossaries",
  );
  return res.data.data;
}

export async function createGlossary(payload: {
  name: string;
  description?: string;
  genre_tag?: string;
  seed_starter_pack?: boolean;
}): Promise<PronunciationGlossary> {
  const res = await apiClient.post<ApiResponse<PronunciationGlossary>>(
    "/pronunciation-lab/glossaries",
    payload,
  );
  return res.data.data;
}

export async function deleteGlossary(glossaryId: string): Promise<void> {
  await apiClient.delete(`/pronunciation-lab/glossaries/${glossaryId}`);
}

export async function addGlossaryEntry(
  glossaryId: string,
  payload: {
    phrase: string;
    override_type?: OverrideType;
    replacement: string;
    ipa_value?: string;
    cmu_value?: string;
    match_case?: boolean;
    category?: string;
    sample_sentence?: string;
    notes?: string;
    verified_models?: string[];
  },
): Promise<GlossaryEntry> {
  const res = await apiClient.post<ApiResponse<GlossaryEntry>>(
    `/pronunciation-lab/glossaries/${glossaryId}/entries`,
    payload,
  );
  return res.data.data;
}

export async function deleteGlossaryEntry(glossaryId: string, entryId: string): Promise<void> {
  await apiClient.delete(`/pronunciation-lab/glossaries/${glossaryId}/entries/${entryId}`);
}

export async function attachGlossaryToProject(
  glossaryId: string,
  projectId: string,
  syncToProjectRules = true,
): Promise<{ glossary_id: string; project_id: string; synced_rules_count: number }> {
  const res = await apiClient.post<
    ApiResponse<{ glossary_id: string; project_id: string; synced_rules_count: number }>
  >(`/pronunciation-lab/glossaries/${glossaryId}/attach`, {
    project_id: projectId,
    sync_to_project_rules: syncToProjectRules,
  });
  return res.data.data;
}

export async function downloadGlossaryPls(glossaryId: string, name: string): Promise<void> {
  const res = await apiClient.get<Blob>(`/pronunciation-lab/glossaries/${glossaryId}/export/pls`, {
    responseType: "blob",
  });
  const url = URL.createObjectURL(res.data);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${name.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "glossary"}.pls`;
  a.click();
  URL.revokeObjectURL(url);
}

// ── Full-Novel Audit API ─────────────────────────────────────────────────────

export async function startNovelAudit(payload: {
  project_id: string;
  max_candidates?: number;
  use_llm?: boolean;
  include_starter_matches?: boolean;
}): Promise<AuditJob> {
  const res = await apiClient.post<ApiResponse<AuditJob>>("/pronunciation-lab/audits", payload);
  return res.data.data;
}

export async function listNovelAudits(projectId?: string): Promise<AuditJob[]> {
  const res = await apiClient.get<ApiResponse<AuditJob[]>>("/pronunciation-lab/audits", {
    params: projectId ? { project_id: projectId } : undefined,
  });
  return res.data.data;
}

export async function getNovelAudit(auditId: string): Promise<AuditJob> {
  const res = await apiClient.get<ApiResponse<AuditJob>>(`/pronunciation-lab/audits/${auditId}`);
  return res.data.data;
}

export async function decideAuditItem(
  auditId: string,
  itemId: string,
  payload: {
    status: "pending" | "approved" | "skipped";
    replacement?: string;
    ipa?: string;
    match_case?: boolean;
  },
): Promise<AuditJob> {
  const res = await apiClient.patch<ApiResponse<AuditJob>>(
    `/pronunciation-lab/audits/${auditId}/items/${itemId}`,
    payload,
  );
  return res.data.data;
}

export async function bulkApproveAudit(
  auditId: string,
  confidence: "high" | "all" = "high",
): Promise<AuditJob> {
  const res = await apiClient.post<ApiResponse<AuditJob>>(
    `/pronunciation-lab/audits/${auditId}/bulk-approve`,
    { confidence },
  );
  return res.data.data;
}

export async function applyNovelAudit(
  auditId: string,
  payload: {
    apply_to_project?: boolean;
    save_to_glossary_id?: string | null;
    create_glossary_name?: string | null;
  },
): Promise<AuditApplyResponse> {
  const res = await apiClient.post<ApiResponse<AuditApplyResponse>>(
    `/pronunciation-lab/audits/${auditId}/apply`,
    payload,
  );
  return res.data.data;
}

// ── Lightweight Browser Audio Playback Helper ────────────────────────────────

let activeAudio: HTMLAudioElement | null = null;
let activeAbort = false;

export function stopLabAudio(): void {
  activeAbort = true;
  if (activeAudio) {
    activeAudio.pause();
    activeAudio.currentTime = 0;
    activeAudio = null;
  }
}

export function playBase64Wav(base64: string): Promise<void> {
  stopLabAudio();
  activeAbort = false;
  return new Promise((resolve) => {
    const audio = new Audio(`data:audio/wav;base64,${base64}`);
    activeAudio = audio;
    audio.onended = () => {
      if (activeAudio === audio) activeAudio = null;
      resolve();
    };
    audio.onerror = () => {
      if (activeAudio === audio) activeAudio = null;
      resolve();
    };
    void audio.play().catch(() => resolve());
  });
}

export async function playBeforeAfterSequence(
  beforeBase64: string,
  afterBase64: string,
  onPhase?: (phase: "before" | "after" | "idle") => void,
): Promise<void> {
  stopLabAudio();
  activeAbort = false;
  onPhase?.("before");
  await playBase64Wav(beforeBase64);
  if (activeAbort) {
    onPhase?.("idle");
    return;
  }
  await new Promise((r) => setTimeout(r, 220));
  if (activeAbort) {
    onPhase?.("idle");
    return;
  }
  onPhase?.("after");
  await playBase64Wav(afterBase64);
  onPhase?.("idle");
}
