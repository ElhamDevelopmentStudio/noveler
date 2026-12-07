import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.db.base import Base
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from app.models.project import ProjectModel
    from app.models.user import UserModel


def utc_now() -> datetime:
    return datetime.now(UTC)


class PronunciationGlossaryModel(Base):
    """User-owned reusable pronunciation glossary that can be attached to multiple projects."""

    __tablename__ = "pronunciation_glossaries"
    __table_args__ = (
        Index("ix_pronunciation_glossaries_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    genre_tag: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    user: Mapped["UserModel"] = relationship("UserModel", lazy="select")
    entries: Mapped[list["GlossaryEntryModel"]] = relationship(
        "GlossaryEntryModel",
        back_populates="glossary",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    project_links: Mapped[list["ProjectGlossaryLinkModel"]] = relationship(
        "ProjectGlossaryLinkModel",
        back_populates="glossary",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class GlossaryEntryModel(Base):
    """Individual pronunciation entry inside a reusable glossary."""

    __tablename__ = "pronunciation_glossary_entries"
    __table_args__ = (
        Index("ix_glossary_entries_glossary_phrase", "glossary_id", "phrase"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    glossary_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("pronunciation_glossaries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    phrase: Mapped[str] = mapped_column(String(255), nullable=False)
    override_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="respelling"
    )  # "respelling" | "ipa" | "cmu" | "ssml"
    replacement: Mapped[str] = mapped_column(String(255), nullable=False)
    ipa_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cmu_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    match_case: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sample_sentence: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_models: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    glossary: Mapped["PronunciationGlossaryModel"] = relationship(
        "PronunciationGlossaryModel", back_populates="entries"
    )


class ProjectGlossaryLinkModel(Base):
    """Links a reusable pronunciation glossary to a Novelova project."""

    __tablename__ = "project_glossary_links"
    __table_args__ = (
        UniqueConstraint("project_id", "glossary_id", name="uq_project_glossary_link"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    glossary_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("pronunciation_glossaries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )

    glossary: Mapped["PronunciationGlossaryModel"] = relationship(
        "PronunciationGlossaryModel", back_populates="project_links"
    )
    project: Mapped["ProjectModel"] = relationship("ProjectModel", lazy="select")


class PronunciationAuditJobModel(Base):
    """Full-novel pronunciation audit session with candidate items and review progress."""

    __tablename__ = "pronunciation_audit_jobs"
    __table_args__ = (
        Index("ix_pronunciation_audit_jobs_project_created", "project_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )  # "pending" | "running" | "ready" | "applied" | "failed"

    total_chapters: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_segments: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_unique_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    raw_candidates_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    flagged_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    approved_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    progress_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    current_step: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    items_json: Mapped[list[dict]] = mapped_column(JSON, default=list, nullable=False)
    usage_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
