from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

EMOTION_VECTOR_LABELS: tuple[str, ...] = (
    "happy",
    "angry",
    "sad",
    "afraid",
    "disgusted",
    "melancholic",
    "surprised",
    "calm",
)


class EmotionProfileSchema(BaseModel):
    """Structured 8-dimensional emotion vector + intensity & pacing for IndexTTS 2.5."""

    label: str = Field(
        default="neutral",
        min_length=1,
        max_length=80,
        description="Short human-readable emotion label (e.g. 'bitter_frustrated', 'quiet_sorrow')",
    )
    vector: list[float] = Field(
        default_factory=lambda: [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.5],
        min_length=8,
        max_length=8,
        description="8-dim vector: [happy, angry, sad, afraid, disgusted, melancholic, surprised, calm]",
    )
    emo_alpha: float = Field(
        default=0.55,
        ge=0.0,
        le=1.0,
        description="Emotion conditioning intensity (0.0 - 1.0)",
    )
    duration_factor: float = Field(
        default=1.0,
        ge=0.85,
        le=1.15,
        description="Speaking pacing multiplier (>1.0 slower, <1.0 faster)",
    )
    vocal_direction: str | None = Field(
        default=None,
        max_length=160,
        description="Concise, self-contained acoustic direction (tone, delivery, and/or vocal quality; never physical stage actions)",
    )

    @field_validator("vector")
    @classmethod
    def validate_and_round_vector(cls, values: list[float]) -> list[float]:
        if len(values) != 8:
            raise ValueError("Emotion vector must contain exactly 8 floats")
        return [round(max(0.0, min(1.0, float(v))), 2) for v in values]

    @field_validator("emo_alpha", "duration_factor")
    @classmethod
    def round_scalars(cls, value: float) -> float:
        return round(float(value), 2)


class ParseOptionsSchema(BaseModel):
    remove_whitespace: bool = Field(default=True, description="Remove extra whitespace")
    normalize_paragraphs: bool = Field(default=True, description="Normalize paragraph breaks")
    separate_sentence_wise: bool = Field(
        default=True, description="Separate the novel sentence-wise"
    )
    detect_chapter_headings: bool = Field(default=True, description="Detect chapter headings")
    preserve_italics: bool = Field(default=True, description="Preserve italics and emphasis")
    fix_punctuation_spacing: bool = Field(
        default=False, description="Fix common punctuation spacing"
    )
    speak_unambiguous_numbers: bool = Field(
        default=True, description="Convert numbers to spoken words for audio via inflect"
    )
    preserve_existing_tags: bool = Field(
        default=True,
        description="Preserve already tagged dialogue speakers and characters across re-parse",
    )


class FormatScriptSchema(BaseModel):
    remove_whitespace: bool = Field(default=True, description="Clean extra whitespace")
    normalize_paragraphs: bool = Field(
        default=True, description="Normalize line and paragraph breaks"
    )
    fix_punctuation_spacing: bool = Field(
        default=True, description="Fix spacing around punctuation and em-dashes"
    )
    speak_unambiguous_numbers: bool = Field(
        default=True, description="Convert numbers to spoken words via inflect"
    )
    normalize_dialogue_quotes: bool = Field(
        default=True, description="Normalize non-standard quotes"
    )
    chapter_id: str | None = Field(
        default=None, description="Optional specific chapter ID to format (formats all if None)"
    )


class FormatScriptResponse(BaseModel):
    project_id: str
    formatted_segments_count: int
    affected_chapters_count: int
    message: str


class ExtendProjectOptionsSchema(BaseModel):
    attachment_id: str = Field(..., min_length=1, description="Uploaded manuscript attachment ID")
    parse_options: ParseOptionsSchema = Field(default_factory=ParseOptionsSchema)
    deduplicate_mode: Literal["auto", "append_all"] = Field(
        default="auto",
        description="'auto' skips chapters already present in the project; 'append_all' appends every parsed chapter sequentially",
    )
    start_after_chapter_number: int | None = Field(
        default=None,
        ge=0,
        description="Optional explicit cutoff: skip any chapter whose parsed number is <= this value",
    )
    include_front_matter: bool = Field(
        default=False,
        description="Whether to include unnumbered front matter from the uploaded file when extending",
    )
    auto_format: bool = Field(
        default=True,
        description="Automatically run TTS script formatting on newly appended chapters only",
    )
    format_options: FormatScriptSchema = Field(default_factory=FormatScriptSchema)


class ExtendChapterPreviewItem(BaseModel):
    source_index: int
    parsed_chapter_number: int | None = None
    assigned_chapter_number: int | None = None
    title: str
    word_count: int
    action: Literal["append", "skip"]
    skip_reason: str | None = None


class ExtendProjectPreviewResponse(BaseModel):
    project_id: str
    attachment_id: str
    filename: str
    existing_chapters_count: int
    existing_max_chapter_number: int
    parsed_chapters_count: int
    to_append_count: int
    to_skip_count: int
    first_new_chapter_number: int | None = None
    last_new_chapter_number: int | None = None
    first_new_chapter_title: str | None = None
    last_new_chapter_title: str | None = None
    chapters_preview: list[ExtendChapterPreviewItem] = Field(default_factory=list)


class ExtendProjectResponse(BaseModel):
    project_id: str
    attachment_id: str
    existing_chapters_count: int
    appended_chapters_count: int
    skipped_chapters_count: int
    appended_segments_count: int
    formatted_segments_count: int
    total_chapters_count: int
    first_new_chapter_number: int | None = None
    last_new_chapter_number: int | None = None
    appended_chapter_ids: list[str] = Field(default_factory=list)
    message: str


class ScriptSegmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    chapter_id: str
    order_index: int
    text: str
    delivery_type: str = "narration"
    continuation_type: str = "none"
    parent_turn_id: str | None = None
    dialogue_chain_id: str | None = None
    raw_speaker_tag: str | None = None
    is_dialogue: bool
    is_internal_thought: bool = False
    speaker: str | None = None
    speaker_gender: str | None = None
    emotion: str | None = None
    emotion_profile: EmotionProfileSchema | None = None
    audio_status: str = "pending"
    audio_url: str | None = None
    duration_ms: int | None = None
    character_id: str | None = None
    sfx_cues: list[dict] | None = Field(default_factory=list)
    atmosphere_id: str | None = None
    atmosphere_name: str | None = None
    atmosphere_volume: float | None = None
    voice_filter_id: str | None = None
    pause_after_ms: int | None = None
    active_take_id: str | None = None
    take_freshness: Literal["current", "stale", "unverified", "missing"] = "missing"
    stale_reasons: list[str] = Field(default_factory=list)


class ScriptSegmentUpdateSchema(BaseModel):
    text: str | None = None
    speaker: str | None = None
    speaker_gender: str | None = None
    delivery_type: str | None = None  # dialogue, internal_thought, system_prompt, narration
    emotion: str | None = None
    emotion_profile: EmotionProfileSchema | None = None
    is_dialogue: bool | None = None
    is_internal_thought: bool | None = None
    character_id: str | None = None
    raw_speaker_tag: str | None = None
    sfx_cues: list[dict] | None = None
    atmosphere_id: str | None = None
    atmosphere_name: str | None = None
    atmosphere_volume: float | None = None
    voice_filter_id: str | None = None
    pause_after_ms: int | None = Field(
        default=None,
        ge=0,
        le=10000,
        description="Explicit pause after segment in ms (0 is valid; null clears override)",
    )


class BatchAtmosphereSchema(BaseModel):
    segment_ids: list[str] = Field(..., min_length=1)
    atmosphere_id: str | None = None
    atmosphere_name: str | None = None
    atmosphere_volume: float | None = 0.2


class ScriptSegmentSplitSchema(BaseModel):
    split_index: int = Field(
        ..., ge=1, description="Character index in text where segment is split into two"
    )


class ScriptSegmentMergeSchema(BaseModel):
    direction: str = Field(
        default="next",
        description="'next' to merge with succeeding segment, or 'previous' to merge with preceding",
    )


class ScriptSegmentBatchMergeSchema(BaseModel):
    segment_ids: list[str] = Field(
        ..., min_length=2, description="Contiguous segment IDs to merge into the first segment"
    )
    target_speaker: str | None = Field(default=None, description="Optional override speaker name")
    target_delivery_type: str | None = Field(
        default=None,
        description="Optional override delivery type ('system_prompt', 'narration', 'dialogue')",
    )


class ChapterSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    chapter_number: int
    batch_number: int = 1
    title: str
    order_index: int
    word_count: int
    estimated_duration_seconds: int
    status: str
    audio_url: str | None = None
    audio_job_status: str | None = "none"
    audio_job_error: str | None = None
    audio_account_used: str | None = None
    audio_job_id: str | None = None
    gdrive_file_id: str | None = None
    packaging_metadata: dict | None = None
    created_at: datetime
    updated_at: datetime


class ChapterProductionSpeechStatusSchema(BaseModel):
    state: str
    total_segments: int = 0
    current_count: int = 0
    stale_count: int = 0
    unverified_count: int = 0
    missing_count: int = 0


class ChapterProductionQaStatusSchema(BaseModel):
    state: str = "not_run"
    issues_count: int = 0


class ChapterProductionEditsStatusSchema(BaseModel):
    state: str = "none"
    edited_takes_count: int = 0


class ChapterProductionMixStatusSchema(BaseModel):
    state: str
    reasons: list[str] = Field(default_factory=list)


class ChapterProductionMasterStatusSchema(BaseModel):
    state: str
    has_audio: bool = False
    reasons: list[str] = Field(default_factory=list)


class ChapterProductionStatusResponse(BaseModel):
    overall_state: str
    recommended_action: str = "none"
    speech: ChapterProductionSpeechStatusSchema
    speech_qa: ChapterProductionQaStatusSchema
    waveform_edits: ChapterProductionEditsStatusSchema
    foley_and_mixing: ChapterProductionMixStatusSchema
    final_master: ChapterProductionMasterStatusSchema


class ChapterDetailResponse(ChapterSummaryResponse):
    alignment_json: str | None = None
    segments: list[ScriptSegmentResponse] = []
    production_status: ChapterProductionStatusResponse | None = None


class SegmentAlignmentSchema(BaseModel):
    segment_id: str
    order_index: int
    speaker: str | None = None
    is_chapter_title: bool = False
    start_ms: int
    end_ms: int
    duration_ms: int
    start_sample: int | None = None
    end_sample: int | None = None
    num_samples: int | None = None
    sample_rate: int | None = None
    chapter_total_samples: int | None = None
    storage_key: str | None = None
    audio_url: str | None = None


class ChapterAudioStreamResponse(BaseModel):
    chapter_id: str
    chapter_title: str
    audio_url: str | None = None
    total_duration_seconds: int
    is_synthesized: bool
    audio_job_status: str | None = "none"
    audio_job_error: str | None = None
    audio_account_used: str | None = None
    audio_job_id: str | None = None
    gdrive_file_id: str | None = None
    alignments: list[SegmentAlignmentSchema]


class ChapterPreflightAudioRequest(BaseModel):
    preferred_tts_model: str | None = Field(
        default=None, description="Preferred TTS model engine ID"
    )
    kaggle_account_id: str | None = Field(
        default=None, description="Specific Kaggle account ID to test"
    )


class ChapterPreflightAudioResponse(BaseModel):
    model_id: str
    model_name: str
    dataset_slug: str
    size_mb: int
    is_cached: bool
    requires_decision: bool
    kaggle_account_id: str | None = None
    kaggle_account_username: str | None = None
    message: str


class ChapterGenerateAudioSchema(BaseModel):
    kaggle_account_id: str | None = Field(
        default=None, description="Specific Kaggle account ID to dispatch to"
    )
    colab_account_id: str | None = Field(
        default=None, description="Specific Google Colab account ID to dispatch to"
    )
    allow_dev_offline: bool = Field(
        default=False,
        description="Allow offline developer synthesis fallback if GPU quota is exhausted",
    )
    preferred_tts_model: str | None = Field(
        default=None, description="TTS model engine to synthesize with"
    )
    cache_to_dataset: bool = Field(
        default=True,
        description="Whether to mount/cache model in Kaggle dataset (True) or run ephemeral single-run download (False)",
    )
    scope: Literal["all", "missing_and_stale"] = Field(
        default="all",
        description="'all' regenerates every segment; 'missing_and_stale' only generates missing and stale speech takes while preserving current approved takes",
    )
    include_unverified: bool = Field(
        default=False,
        description="When scope='missing_and_stale', also include legacy unverified takes",
    )


class VerifyChapterTakesSchema(BaseModel):
    segment_ids: list[str] | None = Field(
        default=None,
        description="Optional specific segment IDs to mark verified; omits to verify all unverified/stale takes with audio in chapter",
    )
    include_stale: bool = Field(
        default=False,
        description="When segment_ids is omitted, also accept stale takes as current (defaults to unverified legacy takes only)",
    )
    verify_master: bool = Field(
        default=True,
        description="Also stamp mix_signature_sha256 on the chapter master if audio exists and has no signature",
    )


class VerifyChapterTakesResponse(BaseModel):
    chapter_id: str
    verified_segments_count: int = 0
    verified_master: bool = False
    production_status: ChapterProductionStatusResponse
    message: str


class ChapterGenerateAudioResponse(BaseModel):
    chapter_id: str
    status: str
    kaggle_account_used: str | None = None
    audio_url: str | None = None
    estimated_duration_seconds: int = 0
    message: str


class BatchAudioLaneSchema(BaseModel):
    lane_index: int
    provider: str = "kaggle"
    account_username: str
    account_id: str
    job_id: str
    total_chapters: int
    completed_chapters: int = 0
    current_chapter_id: str | None = None
    current_chapter_title: str | None = None
    current_chapter_number: int | None = None
    status: str = "queued"
    chapter_ids: list[str] = []


class BatchAudioStatusResponse(BaseModel):
    is_active: bool
    total_chapters: int
    completed_chapters: int
    queued_chapters: int = 0
    progress_percent: float = 0.0
    quota_exhausted: bool = False
    remaining_chapters: int = 0
    error_message: str | None = None
    lanes: list[BatchAudioLaneSchema] = []


class GenerateBatchAudioSchema(BaseModel):
    chapter_ids: list[str] | None = Field(
        default=None,
        description="Optional list of specific chapter IDs to synthesize; defaults to all un-synthesized chapters",
    )
    allow_dev_offline: bool = Field(
        default=False,
        description="Allow offline developer synthesis fallback if GPU quota is exhausted",
    )
    preferred_tts_model: str | None = Field(
        default=None,
        description="Stage C TTS model override (kokoro-82m, chatterbox-turbo, system-native)",
    )
    cache_to_dataset: bool = Field(
        default=True,
        description="Whether to mount/cache model in Kaggle dataset (True) or run ephemeral single-run download (False)",
    )


class GenerateBatchAudioResponse(BaseModel):
    project_id: str
    total_chapters: int
    queued_chapters: int = 0
    lanes: list[BatchAudioLaneSchema] = []
    message: str


class PrepareWorkerJobSchema(BaseModel):
    chapter_ids: list[str] = Field(
        ...,
        min_length=1,
        description="Chapter IDs to assign to an external GPU worker (e.g. Google Colab Pro)",
    )
    preferred_tts_model: str | None = Field(
        default=None,
        description="Stage C TTS model override (qwen3-tts, cosyvoice-3, indextts-2.5, chatterbox-turbo, kokoro-82m)",
    )
    worker_label: str = Field(
        default="colab-pro",
        description="Display label for the external GPU worker (e.g. colab-acct1, colab-acct2)",
    )
    lane_index: int = Field(default=0, ge=0)
    cache_to_dataset: bool = Field(default=False)


class PrepareWorkerJobResponse(BaseModel):
    job_id: str
    project_id: str
    tts_model: str
    worker_label: str
    chapters_count: int
    chapter_ids: list[str]
    worker_script: str
    message: str


class CancelBatchAudioResponse(BaseModel):
    success: bool = True
    cancelled_jobs_count: int = 0
    cancelled_chapters_count: int = 0
    message: str


class ChapterCursorPageResponse(BaseModel):
    items: list[ChapterSummaryResponse]
    next_cursor: int | None = None
    prev_cursor: int | None = None
    has_more: bool = False
    total_chapters: int = 0
    total_words: int = 0


class ParseResponse(BaseModel):
    project_id: str
    status: str
    total_chapters: int
    total_batches: int = 1
    total_words: int
    chapters: list[ChapterSummaryResponse]


class ChapterCreateSchema(BaseModel):
    title: str | None = Field(default=None, description="Optional custom chapter title")


class ChapterUpdateSchema(BaseModel):
    title: str | None = Field(default=None, description="New title for the chapter")


class ChapterReorderSchema(BaseModel):
    chapter_ids: list[str] = Field(
        ..., min_length=1, description="List of chapter IDs in desired order"
    )


class ChapterTextSaveSchema(BaseModel):
    text: str = Field(..., description="Raw text content to populate chapter with")


class SegmentTakeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    segment_id: str
    chapter_id: str
    project_id: str
    take_number: int
    is_active: bool
    seed: int | None = None
    tts_model: str
    tts_model_version: str | None = None
    tts_engine_version: str | None = None
    voice_id: str | None = None
    voice_audio_sha256: str | None = None
    instruction_text: str | None = None
    generation_config: dict | None = None
    source_signature_sha256: str | None = None
    verified_at: datetime | None = None
    audio_storage_key: str | None = None
    audio_url: str | None = None
    sample_rate: int | None = None
    num_samples: int | None = None
    duration_ms: int | None = None
    created_at: datetime


class SegmentTakeListResponse(BaseModel):
    segment_id: str
    active_take_id: str | None = None
    takes: list[SegmentTakeResponse] = Field(default_factory=list)


class SegmentTakeEditOpSchema(BaseModel):
    """Single non-destructive edit operation applied sequentially to a raw take WAV."""

    op: Literal["cut", "insert_silence"]
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    at_ms: int | None = Field(default=None, ge=0)
    duration_ms: int | None = Field(default=None, ge=1, le=30000)
    crossfade_ms: int = Field(default=4, ge=0, le=20)


class SegmentTakeEditRevisionCreateSchema(BaseModel):
    ops: list[SegmentTakeEditOpSchema] = Field(..., min_length=1, max_length=200)
    label: str | None = Field(default=None, max_length=255)
    resulting_duration_ms: int | None = Field(default=None, ge=0)


class SegmentTakeEditRevisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    take_id: str
    segment_id: str
    chapter_id: str
    project_id: str
    revision_number: int
    is_active: bool
    label: str
    ops_json: list[dict] = Field(default_factory=list)
    resulting_duration_ms: int | None = None
    created_at: datetime


class SegmentTakeEditHistoryResponse(BaseModel):
    take_id: str
    segment_id: str
    active_revision_id: str | None = None
    active_ops: list[dict] = Field(default_factory=list)
    revisions: list[SegmentTakeEditRevisionResponse] = Field(default_factory=list)


class SegmentRegenerateAudioSchema(BaseModel):
    speed: float | None = Field(default=1.0, ge=0.5, le=2.0, description="Speech rate multiplier")
    stability: float | None = Field(
        default=0.5, ge=0.0, le=1.0, description="Voice pitch stability"
    )
    similarity: float | None = Field(
        default=0.75, ge=0.0, le=1.0, description="Clarity & similarity boost"
    )
    character_voice_id: str | None = Field(
        default=None, description="Target character voice identifier"
    )
    preferred_tts_model: str | None = Field(
        default=None, description="Preferred neural TTS model (e.g. kokoro-82m, chatterbox-turbo)"
    )
    seed: int | None = Field(
        default=None,
        ge=0,
        le=2147483647,
        description="Optional explicit RNG seed for reproducible take generation",
    )
    allow_dev_offline: bool = Field(
        default=False, description="Run local offline simulation if in development mode"
    )


class SegmentRegenerateAudioResponse(BaseModel):
    segment: ScriptSegmentResponse
    chapter_id: str
    take_number: int = 1
    seed: int | None = None
    take: SegmentTakeResponse | None = None
    duration_ms: int
    audio_url: str
    message: str


class ChapterPackagingGenerateRequest(BaseModel):
    chapter_ids: list[str] = Field(
        ..., min_length=1, description="Chapter IDs to generate packaging metadata for"
    )
    style: str = Field(default="youtube_audiobook", description="Packaging style preset")


class ChapterPackagingGenerateResponse(BaseModel):
    project_id: str
    generated_count: int
    items: list[dict] = Field(default_factory=list)
    usage: dict[str, int] = Field(default_factory=dict)
    message: str
