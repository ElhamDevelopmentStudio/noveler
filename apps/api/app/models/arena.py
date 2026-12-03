import uuid
from datetime import UTC, datetime
from typing import Any

from app.db.base import Base
from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(UTC)


class ArenaSessionModel(Base):
    """Voice & TTS Model A/B Arena comparison session."""

    __tablename__ = "arena_sessions"
    __table_args__ = (Index("ix_arena_sessions_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="Model A/B Arena")
    pack_id: Mapped[str] = mapped_column(String(64), nullable=False, default="litrpg_fantasy")
    lines_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    blind_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    revealed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued"
    )  # queued | running | ready | failed
    winner_candidate_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    candidates: Mapped[list["ArenaCandidateModel"]] = relationship(
        "ArenaCandidateModel",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ArenaCandidateModel.slot_label",
        lazy="selectin",
    )
    votes: Mapped[list["ArenaVoteModel"]] = relationship(
        "ArenaVoteModel",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ArenaVoteModel.created_at.desc()",
        lazy="selectin",
    )


class ArenaCandidateModel(Base):
    """One model/voice contender inside an A/B Arena session (slot A, B, or C)."""

    __tablename__ = "arena_candidates"
    __table_args__ = (Index("ix_arena_candidates_session_slot", "session_id", "slot_label"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("arena_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    slot_label: Mapped[str] = mapped_column(String(8), nullable=False, default="A")
    tts_model: Mapped[str] = mapped_column(String(100), nullable=False)
    voice_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    voice_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    colab_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    cold_start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_gen_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audio_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rtf: Mapped[float | None] = mapped_column(Float, nullable=True)
    samples_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    session: Mapped["ArenaSessionModel"] = relationship(
        "ArenaSessionModel", back_populates="candidates", lazy="select"
    )


class ArenaVoteModel(Base):
    """Recorded user preference vote inside an Arena session for leaderboard aggregation."""

    __tablename__ = "arena_votes"
    __table_args__ = (Index("ix_arena_votes_user_created", "user_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("arena_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    winner_candidate_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # None = tie
    loser_candidate_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    criterion: Mapped[str] = mapped_column(
        String(32), nullable=False, default="overall"
    )  # overall | emotion | pronunciation | consistency
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    session: Mapped["ArenaSessionModel"] = relationship(
        "ArenaSessionModel", back_populates="votes", lazy="select"
    )
