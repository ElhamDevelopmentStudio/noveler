from datetime import datetime

from novelova_core.models import PaginationMeta
from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    author: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=255)
    source: str | None = Field(default=None, max_length=50)
    status: str = Field(default="ready_to_parse", max_length=50)
    rating: int | None = Field(default=None, ge=1, le=5)
    language: str | None = Field(default=None, max_length=100)
    genre: str | None = Field(default=None, max_length=100)
    publication_date: str | None = Field(default=None, max_length=100)
    created_date: str | None = Field(default=None, max_length=100)
    isbn: str | None = Field(default=None, max_length=50)
    thumbnail_attachment_id: str | None = None
    manuscript_attachment_id: str | None = None


class ProjectUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    author: str | None = Field(default=None, max_length=255)
    owner: str | None = Field(default=None, max_length=255)
    source: str | None = Field(default=None, max_length=50)
    status: str | None = Field(default=None, max_length=50)
    rating: int | None = Field(default=None, ge=0, le=5)
    language: str | None = Field(default=None, max_length=100)
    genre: str | None = Field(default=None, max_length=100)
    publication_date: str | None = Field(default=None, max_length=100)
    created_date: str | None = Field(default=None, max_length=100)
    isbn: str | None = Field(default=None, max_length=50)
    thumbnail_attachment_id: str | None = None
    manuscript_attachment_id: str | None = None


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    author: str | None = None
    owner: str | None = None
    source: str | None = None
    status: str
    status_label: str
    rating: int | None = None
    language: str | None = None
    genre: str | None = None
    publication_date: str | None = None
    created_date: str | None = None
    isbn: str | None = None
    thumbnail_attachment_id: str | None = None
    thumbnail_url: str | None = None
    manuscript_attachment_id: str | None = None
    manuscript_filename: str | None = None
    manuscript_size: int | None = None
    manuscript_url: str | None = None
    settings: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class AudioPacingConfigSchema(BaseModel):
    continuation_ms: int | None = Field(default=None, ge=0, le=5000)
    same_speaker_ms: int | None = Field(default=None, ge=0, le=5000)
    speaker_change_ms: int | None = Field(default=None, ge=0, le=5000)
    scene_break_ms: int | None = Field(default=None, ge=0, le=5000)
    chapter_title_ms: int | None = Field(default=None, ge=0, le=5000)
    pacing_multiplier: float | None = Field(default=None, ge=0.5, le=2.0)


class ProjectSettingsUpdate(BaseModel):
    paralinguistic_tags_enabled: bool | None = None
    active_paralinguistic_tags: dict[str, bool] | None = None
    audio_pacing: AudioPacingConfigSchema | None = None
    extract_continuity_facts_on_tag: bool | None = None


class ProjectCounts(BaseModel):
    all: int = 0
    ready_to_parse: int = 0
    parsed: int = 0
    tagged: int = 0
    in_production: int = 0
    needs_review: int = 0
    complete: int = 0


class ProjectListResponse(BaseModel):
    items: list[ProjectResponse]
    counts: ProjectCounts
    meta: PaginationMeta


class RawContentResponse(BaseModel):
    project_id: str
    offset: int
    limit: int
    chunk_size: int
    total_characters: int
    has_more: bool
    next_offset: int | None = None
    content: str


class UrlImportRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)


class UrlImportResponse(BaseModel):
    url: str
    title: str | None = None
    text: str


class ProjectArchivePreviewResponse(BaseModel):
    title: str
    author: str | None = None
    genre: str | None = None
    language: str | None = None
    status: str = "in_production"
    total_chapters: int
    tagged_chapters_count: int
    untagged_chapters_count: int
    total_segments: int
    total_words: int
    total_characters: int
    has_cover: bool = False
    has_manuscript: bool = False
    exported_at: str | None = None
    schema_version: str = "1.0"
    total_voices: int = 0
    total_sfx: int = 0
    total_foley_cues: int = 0



