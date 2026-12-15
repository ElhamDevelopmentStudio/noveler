import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.api_token import ApiTokenModel
    from app.models.attachment import AttachmentModel
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(UTC)


class UserRole(StrEnum):
    ADMIN = "admin"
    USER = "user"


class UserModel(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    handle: Mapped[str] = mapped_column(String(50), unique=True, index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(20), default=UserRole.USER.value, nullable=False)
    social: Mapped[str | None] = mapped_column(String(255), nullable=True)
    avatar_attachment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("attachments.id", ondelete="SET NULL"), nullable=True
    )
    avatar_attachment: Mapped["AttachmentModel | None"] = relationship(
        "AttachmentModel", lazy="selectin"
    )
    # Telegram Bot Delivery Settings
    telegram_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    telegram_bot_token: Mapped[str | None] = mapped_column(String(255), nullable=True)
    telegram_chat_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Developer / External Model Hub Credentials (Encrypted at rest)
    hf_token_encrypted: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # Stage C Audio Model Configuration & Synced Studio Preferences
    preferred_tts_model: Mapped[str] = mapped_column(
        String(50), default="qwen3-tts", nullable=False
    )
    preferences: Mapped[dict | None] = mapped_column(JSON, default=dict, nullable=True)

    api_tokens: Mapped[list["ApiTokenModel"]] = relationship(
        "ApiTokenModel", back_populates="user", cascade="all, delete-orphan", lazy="select"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )
