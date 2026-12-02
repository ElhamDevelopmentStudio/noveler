import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.db.base import Base
from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(UTC)


def default_expiry() -> datetime:
    return datetime.now(UTC) + timedelta(days=14)


class PackagingJobModel(Base):
    """Async multi-volume audiobook packaging job (MP3 ZIP or chaptered M4B)."""

    __tablename__ = "packaging_jobs"
    __table_args__ = (
        Index("ix_packaging_jobs_project_created", "project_id", "created_at"),
        Index("ix_packaging_jobs_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="pending"
    )  # pending | running | completed | failed | cancelled
    format: Mapped[str] = mapped_column(String(20), nullable=False, default="m4b")  # mp3_zip | m4b
    mode: Mapped[str] = mapped_column(
        String(30), nullable=False, default="all_synthesized"
    )  # all_synthesized | selected | range
    split_strategy: Mapped[str] = mapped_column(
        String(30), nullable=False, default="single"
    )  # single | chapter_count | max_duration
    chapters_per_volume: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    aac_bitrate: Mapped[str] = mapped_column(String(16), nullable=False, default="96k")

    total_volumes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_volumes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_percentage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_step: Mapped[str | None] = mapped_column(String(500), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=default_expiry, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    volumes: Mapped[list["PackagingVolumeModel"]] = relationship(
        "PackagingVolumeModel",
        back_populates="job",
        cascade="all, delete-orphan",
        order_by="PackagingVolumeModel.volume_index",
        lazy="selectin",
    )


class PackagingVolumeModel(Base):
    """Persisted per-volume state machine for idempotent, resumable packaging."""

    __tablename__ = "packaging_volumes"
    __table_args__ = (
        Index("ix_packaging_volumes_job_index", "job_id", "volume_index"),
        Index("ix_packaging_volumes_content_hash", "volume_content_hash"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("packaging_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    volume_index: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default="pending"
    )  # pending | encoding | verifying | publishing | completed | failed

    chapter_start: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    chapter_end: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    chapter_ids: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    volume_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    expected_duration_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    actual_duration_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    exceeds_target_duration: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    filename: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    storage_key: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    verification_report: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    job: Mapped["PackagingJobModel"] = relationship(
        "PackagingJobModel", back_populates="volumes", lazy="select"
    )
