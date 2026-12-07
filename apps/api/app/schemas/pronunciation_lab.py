from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# ── G2P Inspection ───────────────────────────────────────────────────────────


class G2PInspectRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1200)
    target_engine: str = Field(default="qwen3-tts", max_length=64)


class G2PTokenInfo(BaseModel):
    word: str
    normalized: str
    ipa: str
    cmu: str
    syllables: list[str] = Field(default_factory=list)
    stress_pattern: list[int] = Field(default_factory=list)
    is_oov: bool = False
    is_heteronym: bool = False
    heteronym_hints: list[str] = Field(default_factory=list)
    difficulty_score: float = 0.0
    difficulty_reasons: list[str] = Field(default_factory=list)
    known_fix: str | None = None


class G2PInspectResponse(BaseModel):
    text: str
    target_engine: str
    backend_engine: str
    tokens: list[G2PTokenInfo] = Field(default_factory=list)
    flagged_count: int = 0


# ── AI Suggestion ────────────────────────────────────────────────────────────


class PronunciationSuggestRequest(BaseModel):
    phrase: str = Field(..., min_length=1, max_length=255)
    context_sentence: str | None = Field(default=None, max_length=1200)
    target_engine: str = Field(default="qwen3-tts", max_length=64)
    hint: str | None = Field(default=None, max_length=300)


class PronunciationCandidateOption(BaseModel):
    replacement: str
    ipa: str = ""
    cmu: str = ""
    style_label: str = "Natural"
    explanation: str = ""


class PronunciationSuggestResponse(BaseModel):
    phrase: str
    options: list[PronunciationCandidateOption] = Field(default_factory=list)
    source: Literal["llm", "heuristic"] = "heuristic"


# ── Live Before / After Audition ─────────────────────────────────────────────


class PronunciationAuditionRequest(BaseModel):
    sentence: str = Field(..., min_length=1, max_length=800)
    phrase: str = Field(default="", max_length=255)
    replacement: str = Field(default="", max_length=255)
    override_type: Literal["respelling", "ipa", "cmu", "ssml"] = "respelling"
    match_case: bool = False
    engine_ids: list[str] = Field(default_factory=lambda: ["qwen3-tts"])
    speed: float = Field(default=1.0, ge=0.6, le=1.6)
    gender: Literal["male", "female"] = "female"


class EngineAuditionClip(BaseModel):
    engine_id: str
    engine_name: str
    compiled_before: str
    compiled_after: str
    before_audio_base64: str
    after_audio_base64: str
    before_duration_ms: int
    after_duration_ms: int
    sample_rate: int = 24000
    runtime_mode: str = "local"


class PronunciationAuditionResponse(BaseModel):
    sentence: str
    phrase: str
    replacement: str
    clips: list[EngineAuditionClip] = Field(default_factory=list)


# ── Reusable Glossaries ──────────────────────────────────────────────────────


class GlossaryEntryCreateSchema(BaseModel):
    phrase: str = Field(..., min_length=1, max_length=255)
    override_type: Literal["respelling", "ipa", "cmu", "ssml"] = "respelling"
    replacement: str = Field(..., min_length=1, max_length=255)
    ipa_value: str | None = Field(default=None, max_length=255)
    cmu_value: str | None = Field(default=None, max_length=255)
    match_case: bool = True
    category: str | None = Field(default=None, max_length=64)
    sample_sentence: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=500)
    verified_models: list[str] = Field(default_factory=list)


class GlossaryEntryUpdateSchema(BaseModel):
    phrase: str | None = Field(default=None, min_length=1, max_length=255)
    override_type: Literal["respelling", "ipa", "cmu", "ssml"] | None = None
    replacement: str | None = Field(default=None, min_length=1, max_length=255)
    ipa_value: str | None = None
    cmu_value: str | None = None
    match_case: bool | None = None
    category: str | None = None
    sample_sentence: str | None = None
    notes: str | None = None
    verified_models: list[str] | None = None


class GlossaryEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    glossary_id: str
    phrase: str
    override_type: str
    replacement: str
    ipa_value: str | None = None
    cmu_value: str | None = None
    match_case: bool
    category: str | None = None
    sample_sentence: str | None = None
    notes: str | None = None
    verified_models: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class GlossaryCreateSchema(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=600)
    genre_tag: str | None = Field(default=None, max_length=64)
    seed_starter_pack: bool = False


class GlossaryUpdateSchema(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=600)
    genre_tag: str | None = Field(default=None, max_length=64)


class GlossaryResponse(BaseModel):
    id: str
    user_id: str
    name: str
    description: str | None = None
    genre_tag: str | None = None
    entries_count: int = 0
    attached_project_ids: list[str] = Field(default_factory=list)
    entries: list[GlossaryEntryResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class GlossaryAttachRequest(BaseModel):
    project_id: str = Field(..., min_length=1)
    sync_to_project_rules: bool = True


class GlossaryImportRequest(BaseModel):
    entries: list[GlossaryEntryCreateSchema] = Field(default_factory=list)


# ── Full-Novel Pronunciation Audit ───────────────────────────────────────────


class NovelAuditStartRequest(BaseModel):
    project_id: str = Field(..., min_length=1)
    max_candidates: int = Field(default=120, ge=10, le=300)
    use_llm: bool = True
    include_starter_matches: bool = True


class AuditCandidateItem(BaseModel):
    item_id: str
    phrase: str
    replacement: str
    alternatives: list[str] = Field(default_factory=list)
    ipa: str = ""
    cmu: str = ""
    match_case: bool = True
    category: str = "Proper Noun"
    confidence: Literal["high", "needs_ear"] = "needs_ear"
    reason: str = ""
    occurrences_count: int = 0
    is_character_name: bool = False
    example_sentence: str = ""
    status: Literal["pending", "approved", "skipped"] = "pending"


class AuditJobResponse(BaseModel):
    id: str
    project_id: str
    project_title: str = ""
    status: str
    total_chapters: int
    total_segments: int
    total_unique_tokens: int
    raw_candidates_count: int
    flagged_count: int
    approved_count: int
    skipped_count: int
    high_confidence_pending_count: int = 0
    needs_ear_pending_count: int = 0
    progress_percent: float
    current_step: str | None = None
    error_message: str | None = None
    items: list[AuditCandidateItem] = Field(default_factory=list)
    usage: dict[str, int] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class AuditItemDecisionRequest(BaseModel):
    status: Literal["pending", "approved", "skipped"]
    replacement: str | None = Field(default=None, min_length=1, max_length=255)
    ipa: str | None = Field(default=None, max_length=255)
    match_case: bool | None = None


class AuditBulkApproveRequest(BaseModel):
    confidence: Literal["high", "all"] = "high"


class AuditApplyRequest(BaseModel):
    apply_to_project: bool = True
    save_to_glossary_id: str | None = None
    create_glossary_name: str | None = Field(default=None, max_length=160)


class AuditApplyResponse(BaseModel):
    audit_id: str
    project_id: str
    rules_created: int
    rules_updated: int
    total_occurrences_covered: int
    glossary_id: str | None = None
    glossary_name: str | None = None
    glossary_entries_saved: int = 0
