"""add voice and model arena tables (sessions, candidates, votes)

Revision ID: b4d6f8a0c2e4
Revises: a1c3e5f7b9d2
Create Date: 2026-12-03 14:52:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4d6f8a0c2e4"
down_revision: str | None = "a1c3e5f7b9d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "arena_sessions",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.String(length=36),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("title", sa.String(length=255), nullable=False, server_default="Model A/B Arena"),
        sa.Column("pack_id", sa.String(length=64), nullable=False, server_default="litrpg_fantasy"),
        sa.Column("lines_json", sa.JSON(), nullable=False),
        sa.Column("blind_mode", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("revealed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("winner_candidate_id", sa.String(length=36), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_arena_sessions_user_id", "arena_sessions", ["user_id"])
    op.create_index("ix_arena_sessions_project_id", "arena_sessions", ["project_id"])
    op.create_index("ix_arena_sessions_user_created", "arena_sessions", ["user_id", "created_at"])

    op.create_table(
        "arena_candidates",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "session_id",
            sa.String(length=36),
            sa.ForeignKey("arena_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("slot_label", sa.String(length=8), nullable=False, server_default="A"),
        sa.Column("tts_model", sa.String(length=100), nullable=False),
        sa.Column("voice_id", sa.String(length=36), nullable=True),
        sa.Column("voice_name", sa.String(length=255), nullable=True),
        sa.Column("colab_account_id", sa.String(length=36), nullable=True),
        sa.Column("job_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("cold_start_ms", sa.Integer(), nullable=True),
        sa.Column("total_gen_ms", sa.Integer(), nullable=True),
        sa.Column("audio_duration_ms", sa.Integer(), nullable=True),
        sa.Column("rtf", sa.Float(), nullable=True),
        sa.Column("samples_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_arena_candidates_session_id", "arena_candidates", ["session_id"])
    op.create_index("ix_arena_candidates_job_id", "arena_candidates", ["job_id"])
    op.create_index(
        "ix_arena_candidates_session_slot", "arena_candidates", ["session_id", "slot_label"]
    )

    op.create_table(
        "arena_votes",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "session_id",
            sa.String(length=36),
            sa.ForeignKey("arena_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("winner_candidate_id", sa.String(length=36), nullable=True),
        sa.Column("loser_candidate_id", sa.String(length=36), nullable=True),
        sa.Column("criterion", sa.String(length=32), nullable=False, server_default="overall"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_arena_votes_session_id", "arena_votes", ["session_id"])
    op.create_index("ix_arena_votes_user_id", "arena_votes", ["user_id"])
    op.create_index("ix_arena_votes_user_created", "arena_votes", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_arena_votes_user_created", table_name="arena_votes")
    op.drop_index("ix_arena_votes_user_id", table_name="arena_votes")
    op.drop_index("ix_arena_votes_session_id", table_name="arena_votes")
    op.drop_table("arena_votes")

    op.drop_index("ix_arena_candidates_session_slot", table_name="arena_candidates")
    op.drop_index("ix_arena_candidates_job_id", table_name="arena_candidates")
    op.drop_index("ix_arena_candidates_session_id", table_name="arena_candidates")
    op.drop_table("arena_candidates")

    op.drop_index("ix_arena_sessions_user_created", table_name="arena_sessions")
    op.drop_index("ix_arena_sessions_project_id", table_name="arena_sessions")
    op.drop_index("ix_arena_sessions_user_id", table_name="arena_sessions")
    op.drop_table("arena_sessions")
