"""add_pauses_seeds_and_segment_takes

Revision ID: e9b4f2a1c6d3
Revises: c4e7a9f2d8b1
Create Date: 2026-12-02 11:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9b4f2a1c6d3"
down_revision: str | Sequence[str] | None = "c4e7a9f2d8b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add pause_after_ms, active_take_id, voice default_seed, and segment_takes table."""
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "script_segments" in existing_tables:
        seg_cols = {c["name"] for c in insp.get_columns("script_segments")}
        if "pause_after_ms" not in seg_cols:
            op.add_column(
                "script_segments",
                sa.Column("pause_after_ms", sa.Integer(), nullable=True),
            )
        if "active_take_id" not in seg_cols:
            op.add_column(
                "script_segments",
                sa.Column("active_take_id", sa.String(length=36), nullable=True),
            )
            op.create_index(
                "ix_script_segments_active_take_id",
                "script_segments",
                ["active_take_id"],
                unique=False,
            )

    if "voices" in existing_tables:
        voice_cols = {c["name"] for c in insp.get_columns("voices")}
        if "default_seed" not in voice_cols:
            op.add_column(
                "voices",
                sa.Column("default_seed", sa.Integer(), nullable=True),
            )

    if "segment_takes" not in existing_tables:
        op.create_table(
            "segment_takes",
            sa.Column("id", sa.String(length=36), primary_key=True),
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
            sa.Column("take_number", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("seed", sa.Integer(), nullable=True),
            sa.Column(
                "tts_model", sa.String(length=100), nullable=False, server_default="qwen3-tts"
            ),
            sa.Column("tts_model_version", sa.String(length=255), nullable=True),
            sa.Column("tts_engine_version", sa.String(length=100), nullable=True),
            sa.Column("voice_id", sa.String(length=36), nullable=True),
            sa.Column("voice_audio_sha256", sa.String(length=64), nullable=True),
            sa.Column("instruction_text", sa.Text(), nullable=True),
            sa.Column("generation_config", sa.JSON(), nullable=True),
            sa.Column("audio_storage_key", sa.String(length=500), nullable=True),
            sa.Column("audio_url", sa.String(length=1000), nullable=True),
            sa.Column("sample_rate", sa.Integer(), nullable=True),
            sa.Column("num_samples", sa.Integer(), nullable=True),
            sa.Column("duration_ms", sa.Integer(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        op.create_index(
            "ix_segment_takes_segment_id", "segment_takes", ["segment_id"], unique=False
        )
        op.create_index(
            "ix_segment_takes_chapter_id", "segment_takes", ["chapter_id"], unique=False
        )
        op.create_index(
            "ix_segment_takes_project_id", "segment_takes", ["project_id"], unique=False
        )
        op.create_index(
            "ix_segment_takes_segment_number",
            "segment_takes",
            ["segment_id", "take_number"],
            unique=False,
        )
        op.create_index(
            "ix_segment_takes_chapter_created",
            "segment_takes",
            ["chapter_id", "created_at"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "segment_takes" in existing_tables:
        op.drop_table("segment_takes")

    if "voices" in existing_tables:
        voice_cols = {c["name"] for c in insp.get_columns("voices")}
        if "default_seed" in voice_cols:
            op.drop_column("voices", "default_seed")

    if "script_segments" in existing_tables:
        seg_cols = {c["name"] for c in insp.get_columns("script_segments")}
        if "active_take_id" in seg_cols:
            op.drop_index("ix_script_segments_active_take_id", table_name="script_segments")
            op.drop_column("script_segments", "active_take_id")
        if "pause_after_ms" in seg_cols:
            op.drop_column("script_segments", "pause_after_ms")
