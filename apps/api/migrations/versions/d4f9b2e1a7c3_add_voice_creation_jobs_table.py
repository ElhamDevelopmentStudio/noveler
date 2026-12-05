"""add voice_creation_jobs table for persistent Voice Creation Studio jobs

Revision ID: d4f9b2e1a7c3
Revises: c8e2a4f6b1d9
Create Date: 2026-12-05 11:15:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4f9b2e1a7c3"
down_revision: str | None = "c8e2a4f6b1d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "voice_creation_jobs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("model_id", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=True),
        sa.Column("hf_repo", sa.String(length=255), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("preview_text", sa.Text(), nullable=False),
        sa.Column("generate_preview_text", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sampling_params_json", sa.JSON(), nullable=False),
        sa.Column("seeds_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="running"),
        sa.Column("variations_json", sa.JSON(), nullable=False),
        sa.Column("auto_drafted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("colab_account_id", sa.String(length=36), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_voice_creation_jobs_user_id", "voice_creation_jobs", ["user_id"])
    op.create_index("ix_voice_creation_jobs_model_id", "voice_creation_jobs", ["model_id"])
    op.create_index("ix_voice_creation_jobs_status", "voice_creation_jobs", ["status"])
    op.create_index("ix_voice_creation_jobs_created_at", "voice_creation_jobs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_voice_creation_jobs_created_at", table_name="voice_creation_jobs")
    op.drop_index("ix_voice_creation_jobs_status", table_name="voice_creation_jobs")
    op.drop_index("ix_voice_creation_jobs_model_id", table_name="voice_creation_jobs")
    op.drop_index("ix_voice_creation_jobs_user_id", table_name="voice_creation_jobs")
    op.drop_table("voice_creation_jobs")
