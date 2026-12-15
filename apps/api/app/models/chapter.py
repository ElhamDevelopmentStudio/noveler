import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.db.base import Base
from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from app.models.character import CharacterModel
    from app.models.project import ProjectModel
    from app.models.segment_take import SegmentTakeModel


def utc_now() -> datetime:
    return datetime.now(UTC)


class ChapterModel(Base):
    __tablename__ = "chapters"
    __table_args__ = (Index("ix_chapters_project_order", "project_id", "order_index"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chapter_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    batch_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1, index=True)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="parsed"
    )  # "parsed", "in_production", "complete"
    audio_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    alignment_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_job_status: Mapped[str | None] = mapped_column(String(50), nullable=True, default="none")
    audio_job_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_account_used: Mapped[str | None] = mapped_column(String(100), nullable=True)
    audio_job_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    gdrive_file_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    packaging_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # Final mix / master staleness provenance (Layer 2: mix-only signature)
    mix_signature_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mix_signature_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    project: Mapped["ProjectModel"] = relationship(
        "ProjectModel", back_populates="chapters", lazy="select"
    )
    segments: Mapped[list["ScriptSegmentModel"]] = relationship(
        "ScriptSegmentModel",
        back_populates="chapter",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ScriptSegmentModel.order_index",
        lazy="select",
    )


class ScriptSegmentModel(Base):
    __tablename__ = "script_segments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    chapter_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="narration"
    )  # "dialogue", "internal_thought", "system_prompt", "narration"
    continuation_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="none"
    )  # "none", "starts_phrase", "interstitial_beat", "completes_phrase"
    parent_turn_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    dialogue_chain_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    raw_speaker_tag: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_dialogue: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_internal_thought: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    speaker: Mapped[str | None] = mapped_column(String(255), nullable=True)
    speaker_gender: Mapped[str | None] = mapped_column(String(50), nullable=True)
    emotion: Mapped[str | None] = mapped_column(String(100), nullable=True)
    emotion_profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    audio_status: Mapped[str] = mapped_column(String(50), nullable=False, default="pending")
    audio_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    character_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("characters.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sfx_cues: Mapped[list[dict] | None] = mapped_column(JSON, default=list, nullable=True)
    atmosphere_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    atmosphere_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    atmosphere_volume: Mapped[float | None] = mapped_column(Float, nullable=True, default=0.2)
    voice_filter_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    pause_after_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active_take_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    chapter: Mapped["ChapterModel"] = relationship(
        "ChapterModel", back_populates="segments", lazy="select"
    )
    character: Mapped["CharacterModel | None"] = relationship(
        "CharacterModel", back_populates="segments", lazy="select"
    )
    takes: Mapped[list["SegmentTakeModel"]] = relationship(
        "SegmentTakeModel",
        foreign_keys="SegmentTakeModel.segment_id",
        back_populates="segment",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SegmentTakeModel.take_number.desc()",
        lazy="select",
    )

    __table_args__ = (
        Index("ix_script_segments_chapter_order", "chapter_id", "order_index"),
        Index(
            "ix_script_segments_chapter_dialogue_speaker", "chapter_id", "is_dialogue", "speaker"
        ),
        Index("ix_script_segments_speaker", "speaker"),
        Index("ix_script_segments_character_order", "character_id", "order_index"),
    )
