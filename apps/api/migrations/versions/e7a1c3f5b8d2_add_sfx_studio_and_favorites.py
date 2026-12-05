"""add sfx studio status/favorites/looping columns and sfx_creation_jobs table

Revision ID: e7a1c3f5b8d2
Revises: d4f9b2e1a7c3
Create Date: 2026-12-05 13:22:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7a1c3f5b8d2"
down_revision: str | None = "d4f9b2e1a7c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sfx",
        sa.Column("status", sa.String(length=32), nullable=False, server_default="bank"),
    )
    op.add_column(
        "sfx",
        sa.Column("is_favorite", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "sfx",
        sa.Column("is_looping", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "sfx",
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="upload"),
    )
    op.add_column("sfx", sa.Column("prompt", sa.Text(), nullable=True))
    op.add_column("sfx", sa.Column("design_settings_json", sa.JSON(), nullable=True))
    op.create_index("ix_sfx_status", "sfx", ["status"])
    op.create_index("ix_sfx_is_favorite", "sfx", ["is_favorite"])

    op.create_table(
        "sfx_creation_jobs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("model_id", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=128), nullable=True),
        sa.Column("hf_repo", sa.String(length=255), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("original_prompt", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="foley"),
        sa.Column("duration_seconds", sa.Float(), nullable=False, server_default="5.0"),
        sa.Column("duration_auto", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("looping", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("prompt_influence", sa.Float(), nullable=False, server_default="0.5"),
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
    op.create_index("ix_sfx_creation_jobs_user_id", "sfx_creation_jobs", ["user_id"])
    op.create_index("ix_sfx_creation_jobs_model_id", "sfx_creation_jobs", ["model_id"])
    op.create_index("ix_sfx_creation_jobs_status", "sfx_creation_jobs", ["status"])
    op.create_index("ix_sfx_creation_jobs_created_at", "sfx_creation_jobs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_sfx_creation_jobs_created_at", table_name="sfx_creation_jobs")
    op.drop_index("ix_sfx_creation_jobs_status", table_name="sfx_creation_jobs")
    op.drop_index("ix_sfx_creation_jobs_model_id", table_name="sfx_creation_jobs")
    op.drop_index("ix_sfx_creation_jobs_user_id", table_name="sfx_creation_jobs")
    op.drop_table("sfx_creation_jobs")

    op.drop_index("ix_sfx_is_favorite", table_name="sfx")
    op.drop_index("ix_sfx_status", table_name="sfx")
    op.drop_column("sfx", "design_settings_json")
    op.drop_column("sfx", "prompt")
    op.drop_column("sfx", "source_type")
    op.drop_column("sfx", "is_looping")
    op.drop_column("sfx", "is_favorite")
    op.drop_column("sfx", "status")
