import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from app.db.base import Base
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from app.models.project import ProjectModel
    from app.models.user import UserModel


def utc_now() -> datetime:
    return datetime.now(UTC)


class SFXModel(Base):
    __tablename__ = "sfx"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False, default="foley")  # "foley" | "atmosphere"
    is_global: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    audio_storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    default_volume: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    triggers: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="bank", index=True
    )  # "bank" | "draft"
    is_favorite: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    is_looping: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="upload"
    )  # "upload" | "design"
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    design_settings_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )

    user: Mapped["UserModel"] = relationship("UserModel", lazy="select")
    project: Mapped["ProjectModel | None"] = relationship(
        "ProjectModel", back_populates="sfx_items", lazy="select"
    )
