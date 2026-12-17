from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class PackageChaptersRequest(BaseModel):
    mode: Literal["all_synthesized", "selected", "range"] = Field(
        default="all_synthesized",
        description="Packaging mode: all_synthesized, selected, or range",
    )
    chapter_ids: list[str] | None = Field(
        default=None,
        description="Explicit list of chapter IDs when mode is 'selected'",
    )
    range_start: int | None = Field(
        default=None,
        description="Starting chapter number when mode is 'range'",
    )
    range_end: int | None = Field(
        default=None,
        description="Ending chapter number when mode is 'range'",
    )


class CreatePackagingJobRequest(PackageChaptersRequest):
    format: Literal["mp3_zip", "m4b", "epub3_readalong"] = Field(
        default="m4b",
        description="Output container format: ZIP of ID3-tagged MP3s, chaptered M4B, or read-along EPUB3 with SMIL Media Overlays.",
    )
    split_strategy: Literal["single", "chapter_count", "max_duration"] = Field(
        default="single",
        description="How to partition large books into downloadable volumes.",
    )
    chapters_per_volume: int | None = Field(
        default=None,
        ge=1,
        le=500,
        description="Chapters per volume when split_strategy='chapter_count' (e.g. 50).",
    )
    max_duration_minutes: int | None = Field(
        default=None,
        ge=15,
        le=2400,
        description="Max volume duration in minutes when split_strategy='max_duration' (e.g. 600 for 10h).",
    )
    aac_bitrate: Literal["64k", "96k", "128k"] = Field(
        default="96k",
        description="AAC bitrate for M4B export.",
    )


class PackagingVolumeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_id: str
    project_id: str
    volume_index: int
    status: str
    chapter_start: int
    chapter_end: int
    chapter_ids: list[str] = Field(default_factory=list)
    volume_content_hash: str | None = None
    expected_duration_ms: int = 0
    actual_duration_ms: int = 0
    exceeds_target_duration: bool = False
    cache_hit: bool = False
    filename: str = ""
    size_bytes: int = 0
    verification_report: dict[str, Any] | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class PackagingJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    user_id: str
    status: str
    format: str
    mode: str
    split_strategy: str
    chapters_per_volume: int | None = None
    max_duration_minutes: int | None = None
    aac_bitrate: str = "96k"
    total_volumes: int = 0
    completed_volumes: int = 0
    progress_percentage: int = 0
    current_step: str | None = None
    error_message: str | None = None
    expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    volumes: list[PackagingVolumeResponse] = Field(default_factory=list)


class PackagingJobListResponse(BaseModel):
    jobs: list[PackagingJobResponse] = Field(default_factory=list)
    total: int = 0


class ExportStemsRequest(BaseModel):
    include_atmosphere: bool = Field(
        default=True,
        description="Include separated 90_atmosphere.wav stem when atmosphere spans exist.",
    )
    include_master: bool = Field(
        default=True,
        description="Include original 00_master.wav reference mix alongside stems.",
    )
    speaker_gains: dict[str, float] | None = Field(
        default=None,
        description="Optional per-speaker linear gain adjustments (default 1.0 uniform).",
    )


class PackageChapterItem(BaseModel):
    id: str
    chapter_number: int
    title: str
    is_synthesized: bool
    duration_seconds: int = 0
    word_count: int = 0
    filename: str


class PackagePreviewResponse(BaseModel):
    project_id: str
    project_title: str
    safe_project_title: str
    author: str
    genre: str
    has_cover_art: bool
    cover_art_url: str | None = None
    total_chapters_count: int
    synthesized_chapters_count: int
    archive_filename: str
    target_download_path: str
    example_filename: str
    format: str = "MP3 (192 kbps CBR, ID3v2.3)"
    chapters: list[PackageChapterItem] = Field(default_factory=list)
