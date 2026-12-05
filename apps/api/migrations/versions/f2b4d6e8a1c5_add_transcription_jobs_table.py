"""add transcription_jobs table for Speech to Text Studio

Revision ID: f2b4d6e8a1c5
Revises: e7a1c3f5b8d2
Create Date: 2026-12-05 14:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2b4d6e8a1c5"
down_revision: str | None = "e7a1c3f5b8d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "transcription_jobs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("source_storage_key", sa.String(length=500), nullable=False),
        sa.Column("model_id", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=True),
        sa.Column("hf_repo", sa.String(length=255), nullable=True),
        sa.Column("language", sa.String(length=32), nullable=True),
        sa.Column("detected_language", sa.String(length=32), nullable=True),
        sa.Column("diarize", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("word_timestamps", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="running"),
        sa.Column("stage", sa.String(length=255), nullable=True),
        sa.Column("full_text", sa.Text(), nullable=True),
        sa.Column("segments_json", sa.JSON(), nullable=False),
        sa.Column("speaker_names_json", sa.JSON(), nullable=False),
        sa.Column("colab_account_id", sa.String(length=36), nullable=True),
        sa.Column("colab_endpoint", sa.String(length=255), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_transcription_jobs_user_id", "transcription_jobs", ["user_id"])
    op.create_index("ix_transcription_jobs_model_id", "transcription_jobs", ["model_id"])
    op.create_index("ix_transcription_jobs_status", "transcription_jobs", ["status"])
    op.create_index("ix_transcription_jobs_created_at", "transcription_jobs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_transcription_jobs_created_at", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_status", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_model_id", table_name="transcription_jobs")
    op.drop_index("ix_transcription_jobs_user_id", table_name="transcription_jobs")
    op.drop_table("transcription_jobs")
