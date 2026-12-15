import uuid
from datetime import UTC, datetime
from typing import Any

from app.db.base import Base
from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(UTC)


class ContinuityAuditRunModel(Base):
    """Tracks a project-wide or chapter-range continuity checking background run."""

    __tablename__ = "continuity_audit_runs"
    __table_args__ = (
        Index("ix_continuity_audit_runs_project_created", "project_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="deterministic"
    )  # "deterministic" | "hybrid" | "deep"
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )  # "pending" | "running" | "completed" | "failed" | "cancelled"

    chapter_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chapter_end: Mapped[int | None] = mapped_column(Integer, nullable=True)

    progress_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stage: Mapped[str] = mapped_column(String(64), nullable=False, default="queued")
    stage_label: Mapped[str] = mapped_column(String(255), nullable=False, default="Queued")

    chapters_scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    segments_scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    issues_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    warnings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    info_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    llm_usage_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class ContinuityIssueModel(Base):
    """A detected cross-chapter continuity anomaly with evidence and 1-click resolution metadata."""

    __tablename__ = "continuity_issues"
    __table_args__ = (
        Index("ix_continuity_issues_project_status", "project_id", "status"),
        Index("ix_continuity_issues_project_fingerprint", "project_id", "fingerprint"),
        Index("ix_continuity_issues_project_category", "project_id", "category"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    run_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("continuity_audit_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    category: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # "identity" | "gender" | "relationship" | "attribution"
    severity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="warning"
    )  # "error" | "warning" | "info"
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)

    character_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("characters.id", ondelete="SET NULL"), nullable=True, index=True
    )
    secondary_character_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("characters.id", ondelete="SET NULL"), nullable=True
    )
    chapter_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True
    )
    chapter_number: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    segment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("script_segments.id", ondelete="SET NULL"), nullable=True
    )

    evidence_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    suggested_action_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    llm_verdict: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unreviewed"
    )  # "unreviewed" | "confirmed" | "false_positive" | "plot_event"
    llm_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open"
    )  # "open" | "resolved" | "dismissed"
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class ContinuityFactModel(Base):
    """Normalized cross-chapter continuity fact ledger (identity, gender, relationships, status)."""

    __tablename__ = "continuity_facts"
    __table_args__ = (
        Index("ix_continuity_facts_project_subject", "project_id", "subject_name"),
        Index("ix_continuity_facts_project_chapter", "project_id", "chapter_number"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject_character_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("characters.id", ondelete="SET NULL"), nullable=True, index=True
    )
    subject_name: Mapped[str] = mapped_column(String(255), nullable=False)

    fact_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # "gender" | "alias" | "relationship" | "status" | "title"
    predicate: Mapped[str] = mapped_column(String(64), nullable=False)
    object_value: Mapped[str] = mapped_column(String(255), nullable=False)
    object_character_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("characters.id", ondelete="SET NULL"), nullable=True
    )

    chapter_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True
    )
    chapter_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    segment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("script_segments.id", ondelete="SET NULL"), nullable=True
    )
    evidence_quote: Mapped[str | None] = mapped_column(Text, nullable=True)

    source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="deterministic"
    )  # "deterministic" | "dossier" | "llm_deep" | "tagging_hook" | "manual"
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.8)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
