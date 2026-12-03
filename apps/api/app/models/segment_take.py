import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.db.base import Base
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from app.models.chapter import ScriptSegmentModel


def utc_now() -> datetime:
    return datetime.now(UTC)


class SegmentTakeModel(Base):
    """Immutable generation provenance record for an individual segment audio take."""

    __tablename__ = "segment_takes"
    __table_args__ = (
        Index("ix_segment_takes_segment_number", "segment_id", "take_number"),
        Index("ix_segment_takes_chapter_created", "chapter_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    segment_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("script_segments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chapter_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )

    take_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Generation provenance
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tts_model: Mapped[str] = mapped_column(String(100), nullable=False, default="qwen3-tts")
    tts_model_version: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tts_engine_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    voice_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    voice_audio_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    instruction_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    generation_config: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    # Speech staleness provenance (Layer 1: speech-only signature)
    source_signature_sha256: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    source_signature_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Audio artifact reference
    audio_storage_key: Mapped[str | None] = mapped_column(String(500), nullable=True)
    audio_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    num_samples: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    segment: Mapped["ScriptSegmentModel"] = relationship(
        "ScriptSegmentModel",
        foreign_keys=[segment_id],
        back_populates="takes",
        lazy="select",
    )
