"""Persistent database model for Speech to Text Studio transcription jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.db.base import Base
from novelova_core.models import utc_now
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column


class TranscriptionJobModel(Base):
    """Persists Speech to Text jobs, speaker labels, and word-level transcripts across reloads."""

    __tablename__ = "transcription_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    model_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    hf_repo: Mapped[str | None] = mapped_column(String(255), nullable=True)
    language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    detected_language: Mapped[str | None] = mapped_column(String(32), nullable=True)
    diarize: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    word_timestamps: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False, index=True)
    stage: Mapped[str | None] = mapped_column(String(255), nullable=True)
    full_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    segments_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    speaker_names_json: Mapped[dict[str, str]] = mapped_column(JSON, default=dict, nullable=False)
    colab_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    colab_endpoint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    def to_payload(self, include_segments: bool = True) -> dict[str, Any]:
        segs = self.segments_json or []
        speakers = sorted({str(s.get("speaker") or "SPEAKER_00") for s in segs}) if segs else []
        payload: dict[str, Any] = {
            "job_id": self.id,
            "user_id": self.user_id,
            "title": self.title,
            "source_storage_key": self.source_storage_key,
            "model_id": self.model_id,
            "model_name": self.model_name,
            "hf_repo": self.hf_repo,
            "language": self.language,
            "detected_language": self.detected_language,
            "diarize": self.diarize,
            "word_timestamps": self.word_timestamps,
            "duration_seconds": self.duration_seconds,
            "status": self.status,
            "stage": self.stage,
            "full_text": self.full_text or "",
            "segment_count": len(segs),
            "speaker_count": len(speakers),
            "speaker_names": self.speaker_names_json or {},
            "error": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_segments:
            payload["segments"] = segs
        return payload
