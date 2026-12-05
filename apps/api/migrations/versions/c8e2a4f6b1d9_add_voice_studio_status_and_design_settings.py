"""add voice studio status, source_type, and design_settings_json columns to voices

Revision ID: c8e2a4f6b1d9
Revises: b4d6f8a0c2e4
Create Date: 2026-12-05 10:42:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8e2a4f6b1d9"
down_revision: str | None = "b4d6f8a0c2e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "voices",
        sa.Column("status", sa.String(length=32), nullable=False, server_default="bank"),
    )
    op.add_column(
        "voices",
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="upload"),
    )
    op.add_column(
        "voices",
        sa.Column("design_settings_json", sa.JSON(), nullable=True),
    )
    op.create_index("ix_voices_status", "voices", ["status"])


def downgrade() -> None:
    op.drop_index("ix_voices_status", table_name="voices")
    op.drop_column("voices", "design_settings_json")
    op.drop_column("voices", "source_type")
    op.drop_column("voices", "status")
