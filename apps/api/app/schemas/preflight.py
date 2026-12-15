"""Pydantic schemas for the Manuscript Pre-Flight Studio (analyze & apply)."""

from __future__ import annotations

from typing import Literal

from app.schemas.attachment import AttachmentResponse
from pydantic import BaseModel, Field


class PreflightAnalyzeRequest(BaseModel):
    attachment_id: str = Field(
        ..., min_length=1, description="Uploaded raw manuscript attachment ID"
    )
    run_ai_diagnosis: bool = Field(
        default=True,
        description="Run fast AI diagnosis on the compact structural snapshot (gracefully falls back offline)",
    )


class PreflightSkippedSectionItem(BaseModel):
    section_index: int
    title: str
    reason: str
    word_count: int
    preview: str
    category: Literal["front_matter", "back_matter", "empty", "non_chapter"] = "front_matter"
    enabled: bool = True


class PreflightBoilerplateRule(BaseModel):
    rule_id: str
    label: str
    pattern_type: Literal["exact_normalized", "regex"] = "exact_normalized"
    pattern: str
    match_count: int
    sample_lines: list[str] = Field(default_factory=list)
    source: Literal["deterministic", "ai"] = "deterministic"
    enabled: bool = True


class PreflightDuplicateChapterItem(BaseModel):
    drop_section_index: int
    keep_section_index: int
    chapter_number: int | None = None
    drop_title: str
    keep_title: str
    drop_word_count: int
    keep_word_count: int
    reason: str
    enabled: bool = True


class PreflightTitleFixItem(BaseModel):
    section_index: int
    original_title: str
    fixed_title: str
    reason: str
    source: Literal["deterministic", "ai"] = "deterministic"
    enabled: bool = True


class PreflightReflowPreview(BaseModel):
    chapter_title: str
    before_snippet: str
    after_snippet: str
    before_paragraph_count: int
    after_paragraph_count: int


class PreflightCleanupPlan(BaseModel):
    skip_section_indices: list[int] = Field(default_factory=list)
    enabled_boilerplate_rule_ids: list[str] = Field(default_factory=list)
    boilerplate_rules: list[PreflightBoilerplateRule] = Field(default_factory=list)
    drop_duplicate_indices: list[int] = Field(default_factory=list)
    title_fixes: list[PreflightTitleFixItem] = Field(default_factory=list)
    strip_duplicate_in_body_headings: bool = True
    strip_inline_footnotes: bool = True
    strip_stray_urls: bool = True
    reflow_wall_of_text: bool = True
    normalize_chapter_headings: bool = True


class PreflightStats(BaseModel):
    source_format: str
    detected_encoding: str
    total_raw_sections: int
    estimated_final_chapters: int
    total_words: int
    first_chapter_title: str | None = None
    last_chapter_title: str | None = None
    skipped_sections_count: int = 0
    boilerplate_matches_count: int = 0
    duplicate_chapters_count: int = 0
    duplicate_in_body_headings_count: int = 0
    title_fixes_count: int = 0
    inline_footnotes_count: int = 0
    stray_urls_count: int = 0
    wall_of_text_chapters_count: int = 0


class PreflightReportResponse(BaseModel):
    attachment_id: str
    filename: str
    stats: PreflightStats
    skipped_sections: list[PreflightSkippedSectionItem] = Field(default_factory=list)
    boilerplate_rules: list[PreflightBoilerplateRule] = Field(default_factory=list)
    duplicate_chapters: list[PreflightDuplicateChapterItem] = Field(default_factory=list)
    title_fixes: list[PreflightTitleFixItem] = Field(default_factory=list)
    reflow_preview: PreflightReflowPreview | None = None
    ai_status: Literal["completed", "skipped", "fallback"] = "skipped"
    ai_summary: str | None = None
    ai_warning: str | None = None
    ai_retryable: bool = False
    warnings: list[str] = Field(default_factory=list)
    default_plan: PreflightCleanupPlan


class PreflightApplyRequest(BaseModel):
    attachment_id: str = Field(
        ..., min_length=1, description="Original raw manuscript attachment ID"
    )
    plan: PreflightCleanupPlan
    output_filename: str | None = Field(default=None, max_length=255)


class PreflightApplyMetrics(BaseModel):
    chapters_written: int
    sections_skipped: int
    duplicates_removed: int
    boilerplate_lines_removed: int
    in_body_headings_stripped: int
    footnotes_stripped: int
    urls_stripped: int
    wall_of_text_chapters_reflowed: int
    titles_fixed: int
    original_body_words: int
    cleaned_body_words: int
    word_retention_ratio: float


class PreflightApplyResponse(BaseModel):
    original_attachment_id: str
    cleaned_attachment: AttachmentResponse
    metrics: PreflightApplyMetrics
    warnings: list[str] = Field(default_factory=list)


class PreflightJobStatusResponse(BaseModel):
    job_id: str
    kind: Literal["analyze", "apply"]
    attachment_id: str
    status: Literal["queued", "running", "completed", "failed", "cancelled"]
    progress_percent: int = Field(default=0, ge=0, le=100)
    stage: str = "queued"
    stage_label: str = "Queued…"
    processed_items: int = 0
    total_items: int = 0
    elapsed_seconds: float = 0.0
    eta_seconds: float | None = None
    error: str | None = None
    report: PreflightReportResponse | None = None
    apply_result: PreflightApplyResponse | None = None
