"""add segment_take_edit_revisions table for non-destructive waveform editing

Revision ID: a1c3e5f7b9d2
Revises: d4f8a2b1c9e3
Create Date: 2026-12-03 14:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1c3e5f7b9d2"
down_revision: str | None = "d4f8a2b1c9e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "segment_take_edit_revisions",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "take_id",
            sa.String(length=36),
            sa.ForeignKey("segment_takes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "segment_id",
            sa.String(length=36),
            sa.ForeignKey("script_segments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.String(length=36),
            sa.ForeignKey("chapters.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(length=36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("revision_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("label", sa.String(length=255), nullable=False, server_default="Edit"),
        sa.Column("ops_json", sa.JSON(), nullable=False),
        sa.Column("resulting_duration_ms", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_segment_take_edit_revisions_take_id",
        "segment_take_edit_revisions",
        ["take_id"],
    )
    op.create_index(
        "ix_segment_take_edit_revisions_segment_id",
        "segment_take_edit_revisions",
        ["segment_id"],
    )
    op.create_index(
        "ix_segment_take_edit_revisions_chapter_id",
        "segment_take_edit_revisions",
        ["chapter_id"],
    )
    op.create_index(
        "ix_segment_take_edit_revisions_project_id",
        "segment_take_edit_revisions",
        ["project_id"],
    )
    op.create_index(
        "ix_take_edit_revisions_take_rev",
        "segment_take_edit_revisions",
        ["take_id", "revision_number"],
    )
    op.create_index(
        "ix_take_edit_revisions_take_active",
        "segment_take_edit_revisions",
        ["take_id", "is_active"],
    )


def downgrade() -> None:
    op.drop_index("ix_take_edit_revisions_take_active", table_name="segment_take_edit_revisions")
    op.drop_index("ix_take_edit_revisions_take_rev", table_name="segment_take_edit_revisions")
    op.drop_index(
        "ix_segment_take_edit_revisions_project_id", table_name="segment_take_edit_revisions"
    )
    op.drop_index(
        "ix_segment_take_edit_revisions_chapter_id", table_name="segment_take_edit_revisions"
    )
    op.drop_index(
        "ix_segment_take_edit_revisions_segment_id", table_name="segment_take_edit_revisions"
    )
    op.drop_index(
        "ix_segment_take_edit_revisions_take_id", table_name="segment_take_edit_revisions"
    )
    op.drop_table("segment_take_edit_revisions")
