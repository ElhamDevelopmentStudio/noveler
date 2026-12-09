from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ContinuityAuditMode = Literal["deterministic", "hybrid", "deep"]
ContinuityCategory = Literal["identity", "gender", "relationship", "attribution"]
ContinuitySeverity = Literal["error", "warning", "info"]
ContinuityIssueStatus = Literal["open", "resolved", "dismissed"]
ContinuityLLMVerdict = Literal["unreviewed", "confirmed", "false_positive", "plot_event"]
ContinuityActionType = Literal[
    "merge_characters",
    "update_character_gender",
    "reassign_segment_speaker",
    "sync_segment_gender",
    "manual_review",
]


class ContinuityAuditStartSchema(BaseModel):
    mode: ContinuityAuditMode = Field(
        default="deterministic",
        description="deterministic ($0 offline), hybrid (Tier 1 + LLM verify flags), deep (Tier 1 + per-chapter fact ledger + LLM verify)",
    )
    chapter_start: int | None = Field(default=None, ge=1)
    chapter_end: int | None = Field(default=None, ge=1)
    categories: list[ContinuityCategory] | None = Field(
        default=None,
        description="Optional subset of categories to scan; omit to scan all four",
    )
    max_llm_adjudications: int = Field(
        default=80,
        ge=1,
        le=250,
        description="Upper bound on flagged issues sent to Tier 2 LLM adjudication",
    )
    force_refresh_facts: bool = Field(
        default=False,
        description="In deep mode, re-extract facts even for chapters already in continuity_facts",
    )


class ContinuityEvidenceExcerptSchema(BaseModel):
    chapter_id: str | None = None
    chapter_number: int | None = None
    chapter_title: str | None = None
    segment_id: str | None = None
    order_index: int | None = None
    speaker: str | None = None
    speaker_gender: str | None = None
    text: str
    context_before: list[str] = Field(default_factory=list)
    context_after: list[str] = Field(default_factory=list)
    label: str | None = None


class ContinuitySuggestedActionSchema(BaseModel):
    type: ContinuityActionType
    label: str
    params: dict[str, Any] = Field(default_factory=dict)


class ContinuityAuditRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    user_id: str | None = None
    mode: str
    status: str
    chapter_start: int | None = None
    chapter_end: int | None = None
    progress_percent: int = 0
    stage: str = "queued"
    stage_label: str = "Queued"
    chapters_scanned: int = 0
    segments_scanned: int = 0
    issues_found: int = 0
    errors_count: int = 0
    warnings_count: int = 0
    info_count: int = 0
    llm_usage_json: dict[str, Any] | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ContinuityIssueResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    run_id: str | None = None
    fingerprint: str
    category: str
    severity: str
    rule_code: str
    title: str
    description: str
    character_id: str | None = None
    secondary_character_id: str | None = None
    chapter_id: str | None = None
    chapter_number: int | None = None
    segment_id: str | None = None
    evidence_json: list[dict[str, Any]] = Field(default_factory=list)
    suggested_action_json: dict[str, Any] | None = None
    llm_verdict: str = "unreviewed"
    llm_confidence: float | None = None
    llm_rationale: str | None = None
    status: str = "open"
    resolution_note: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ContinuityIssueSummaryCounts(BaseModel):
    total: int = 0
    open: int = 0
    resolved: int = 0
    dismissed: int = 0
    by_category: dict[str, int] = Field(default_factory=dict)
    by_severity: dict[str, int] = Field(default_factory=dict)


class ContinuityIssueListResponse(BaseModel):
    items: list[ContinuityIssueResponse] = Field(default_factory=list)
    counts: ContinuityIssueSummaryCounts = Field(default_factory=ContinuityIssueSummaryCounts)
    limit: int = 100
    offset: int = 0


class ContinuityResolveIssueSchema(BaseModel):
    apply_suggested_action: bool = Field(
        default=True,
        description="Execute the issue's suggested_action (or action_override) before marking resolved",
    )
    action_override: ContinuitySuggestedActionSchema | None = Field(
        default=None,
        description="Optional override action payload (e.g. custom target speaker or gender)",
    )
    note: str | None = Field(default=None, max_length=1000)


class ContinuityResolveIssueResponse(BaseModel):
    issue: ContinuityIssueResponse
    action_applied: str | None = None
    affected_issues_count: int = 1
    message: str


class ContinuityDismissIssueSchema(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class ContinuityFactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    subject_character_id: str | None = None
    subject_name: str
    fact_type: str
    predicate: str
    object_value: str
    object_character_id: str | None = None
    chapter_id: str | None = None
    chapter_number: int
    segment_id: str | None = None
    evidence_quote: str | None = None
    source: str
    confidence: float
    created_at: datetime


class ContinuityFactListResponse(BaseModel):
    items: list[ContinuityFactResponse] = Field(default_factory=list)
    total: int = 0


# ── Internal LLM Structured Output Schemas ─────────────────────────────────────


class LLMAdjudicationDecisionSchema(BaseModel):
    issue_id: str
    verdict: Literal["confirmed", "false_positive", "plot_event"]
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(..., min_length=3, max_length=600)
    suggested_speaker: str | None = None
    suggested_gender: Literal["male", "female", "neutral"] | None = None


class LLMAdjudicationBatchSchema(BaseModel):
    decisions: list[LLMAdjudicationDecisionSchema] = Field(default_factory=list)


class LLMExtractedFactSchema(BaseModel):
    subject_name: str = Field(..., min_length=1, max_length=120)
    fact_type: Literal["gender", "alias", "relationship", "status", "title"]
    predicate: str = Field(..., min_length=1, max_length=64)
    object_value: str = Field(..., min_length=1, max_length=160)
    evidence_quote: str | None = Field(default=None, max_length=300)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class LLMChapterFactDeltaSchema(BaseModel):
    facts: list[LLMExtractedFactSchema] = Field(default_factory=list)
