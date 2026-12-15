"""add_packaging_jobs_and_volumes

Revision ID: f2a8c4e1b9d7
Revises: e9b4f2a1c6d3
Create Date: 2026-12-02 13:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2a8c4e1b9d7"
down_revision: str | Sequence[str] | None = "e9b4f2a1c6d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "packaging_jobs" not in existing_tables:
        op.create_table(
            "packaging_jobs",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "project_id",
                sa.String(length=36),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("status", sa.String(length=30), nullable=False, server_default="pending"),
            sa.Column("format", sa.String(length=20), nullable=False, server_default="m4b"),
            sa.Column(
                "mode", sa.String(length=30), nullable=False, server_default="all_synthesized"
            ),
            sa.Column(
                "split_strategy", sa.String(length=30), nullable=False, server_default="single"
            ),
            sa.Column("chapters_per_volume", sa.Integer(), nullable=True),
            sa.Column("max_duration_minutes", sa.Integer(), nullable=True),
            sa.Column("aac_bitrate", sa.String(length=16), nullable=False, server_default="96k"),
            sa.Column("total_volumes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("completed_volumes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("progress_percentage", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("current_step", sa.String(length=500), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        op.create_index(
            "ix_packaging_jobs_project_created", "packaging_jobs", ["project_id", "created_at"]
        )
        op.create_index("ix_packaging_jobs_status", "packaging_jobs", ["status"])

    if "packaging_volumes" not in existing_tables:
        op.create_table(
            "packaging_volumes",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "job_id",
                sa.String(length=36),
                sa.ForeignKey("packaging_jobs.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "project_id",
                sa.String(length=36),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("volume_index", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("status", sa.String(length=30), nullable=False, server_default="pending"),
            sa.Column("chapter_start", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("chapter_end", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("chapter_ids", sa.JSON(), nullable=False),
            sa.Column("volume_content_hash", sa.String(length=64), nullable=True),
            sa.Column("expected_duration_ms", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("actual_duration_ms", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column(
                "exceeds_target_duration", sa.Boolean(), nullable=False, server_default=sa.false()
            ),
            sa.Column("cache_hit", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("filename", sa.String(length=500), nullable=False, server_default=""),
            sa.Column("storage_key", sa.String(length=1000), nullable=True),
            sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("verification_report", sa.JSON(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        op.create_index(
            "ix_packaging_volumes_job_index", "packaging_volumes", ["job_id", "volume_index"]
        )
        op.create_index(
            "ix_packaging_volumes_content_hash", "packaging_volumes", ["volume_content_hash"]
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "packaging_volumes" in existing_tables:
        op.drop_table("packaging_volumes")
    if "packaging_jobs" in existing_tables:
        op.drop_table("packaging_jobs")
