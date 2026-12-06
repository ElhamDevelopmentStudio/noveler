import { apiClient, ApiClientError } from "./api-client";
import type { ApiResponse, Attachment } from "@novelova/shared-types";

export interface PreflightSkippedSectionItem {
  section_index: number;
  title: string;
  reason: string;
  word_count: number;
  preview: string;
  category: "front_matter" | "back_matter" | "empty" | "non_chapter";
  enabled: boolean;
}

export interface PreflightBoilerplateRule {
  rule_id: string;
  label: string;
  pattern_type: "exact_normalized" | "regex";
  pattern: string;
  match_count: number;
  sample_lines: string[];
  source: "deterministic" | "ai";
  enabled: boolean;
}

export interface PreflightDuplicateChapterItem {
  drop_section_index: number;
  keep_section_index: number;
  chapter_number?: number | null;
  drop_title: string;
  keep_title: string;
  drop_word_count: number;
  keep_word_count: number;
  reason: string;
  enabled: boolean;
}

export interface PreflightTitleFixItem {
  section_index: number;
  original_title: string;
  fixed_title: string;
  reason: string;
  source: "deterministic" | "ai";
  enabled: boolean;
}

export interface PreflightReflowPreview {
  chapter_title: string;
  before_snippet: string;
  after_snippet: string;
  before_paragraph_count: number;
  after_paragraph_count: number;
}

export interface PreflightCleanupPlan {
  skip_section_indices: number[];
  enabled_boilerplate_rule_ids: string[];
  boilerplate_rules: PreflightBoilerplateRule[];
  drop_duplicate_indices: number[];
  title_fixes: PreflightTitleFixItem[];
  strip_duplicate_in_body_headings: boolean;
  strip_inline_footnotes: boolean;
  strip_stray_urls: boolean;
  reflow_wall_of_text: boolean;
  normalize_chapter_headings: boolean;
}

export interface PreflightStats {
  source_format: string;
  detected_encoding: string;
  total_raw_sections: number;
  estimated_final_chapters: number;
  total_words: number;
  first_chapter_title?: string | null;
  last_chapter_title?: string | null;
  skipped_sections_count: number;
  boilerplate_matches_count: number;
  duplicate_chapters_count: number;
  duplicate_in_body_headings_count: number;
  title_fixes_count: number;
  inline_footnotes_count: number;
  stray_urls_count: number;
  wall_of_text_chapters_count: number;
}

export interface PreflightReport {
  attachment_id: string;
  filename: string;
  stats: PreflightStats;
  skipped_sections: PreflightSkippedSectionItem[];
  boilerplate_rules: PreflightBoilerplateRule[];
  duplicate_chapters: PreflightDuplicateChapterItem[];
  title_fixes: PreflightTitleFixItem[];
  reflow_preview?: PreflightReflowPreview | null;
  ai_status: "completed" | "skipped" | "fallback";
  ai_summary?: string | null;
  ai_warning?: string | null;
  ai_retryable: boolean;
  warnings: string[];
  default_plan: PreflightCleanupPlan;
}

export interface PreflightApplyMetrics {
  chapters_written: number;
  sections_skipped: number;
  duplicates_removed: number;
  boilerplate_lines_removed: number;
  in_body_headings_stripped: number;
  footnotes_stripped: number;
  urls_stripped: number;
  wall_of_text_chapters_reflowed: number;
  titles_fixed: number;
  original_body_words: number;
  cleaned_body_words: number;
  word_retention_ratio: number;
}

export interface PreflightApplyResult {
  original_attachment_id: string;
  cleaned_attachment: Attachment;
  metrics: PreflightApplyMetrics;
  warnings: string[];
}

export async function analyzeManuscriptPreflight(
  attachmentId: string,
  runAiDiagnosis = true,
): Promise<PreflightReport> {
  try {
    const res = await apiClient.post<ApiResponse<PreflightReport>>(
      "/preflight/analyze",
      {
        attachment_id: attachmentId,
        run_ai_diagnosis: runAiDiagnosis,
      },
      { timeout: 120_000 },
    );
    if (!res.data.success || !res.data.data) {
      throw new ApiClientError(res.data.message || "Pre-flight analysis failed");
    }
    return res.data.data;
  } catch (error) {
    if (error instanceof ApiClientError) throw error;
    throw new ApiClientError("Failed to analyze manuscript for pre-flight cleanup.");
  }
}

export async function applyManuscriptPreflight(
  attachmentId: string,
  plan: PreflightCleanupPlan,
  outputFilename?: string,
): Promise<PreflightApplyResult> {
  try {
    const res = await apiClient.post<ApiResponse<PreflightApplyResult>>(
      "/preflight/apply",
      {
        attachment_id: attachmentId,
        plan,
        output_filename: outputFilename || null,
      },
      { timeout: 120_000 },
    );
    if (!res.data.success || !res.data.data) {
      throw new ApiClientError(res.data.message || "Pre-flight cleanup failed");
    }
    return res.data.data;
  } catch (error) {
    if (error instanceof ApiClientError) throw error;
    throw new ApiClientError("Failed to apply manuscript cleanup plan.");
  }
}
