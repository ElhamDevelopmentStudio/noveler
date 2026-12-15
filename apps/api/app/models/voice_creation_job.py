"""Persistent database model for Standalone Voice Creation Studio jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.db.base import Base
from novelova_core.models import utc_now
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column


class VoiceCreationJobModel(Base):
    """Tracks standalone Voice Design jobs persistently across page refreshes & restarts."""

    __tablename__ = "voice_creation_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    model_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    hf_repo: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    preview_text: Mapped[str] = mapped_column(Text, nullable=False)
    generate_preview_text: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sampling_params_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    seeds_json: Mapped[list[int]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="running", nullable=False, index=True)
    variations_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    auto_drafted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    colab_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    def to_payload(self) -> dict[str, Any]:
        raw_sp = self.sampling_params_json or {}
        public_sp = {k: v for k, v in raw_sp.items() if not str(k).startswith("_")}
        return {
            "job_id": self.id,
            "user_id": self.user_id,
            "model_id": self.model_id,
            "model_name": self.model_name,
            "hf_repo": self.hf_repo,
            "prompt": self.prompt,
            "preview_text": self.preview_text,
            "generate_preview_text": self.generate_preview_text,
            "sampling_params": public_sp,
            "seeds": self.seeds_json or [],
            "status": self.status,
            "stage": raw_sp.get("_stage"),
            "variations": self.variations_json or [],
            "auto_drafted": self.auto_drafted,
            "colab_account_id": self.colab_account_id,
            "error": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
