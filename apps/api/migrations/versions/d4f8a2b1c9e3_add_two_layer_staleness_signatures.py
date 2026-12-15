"""add_two_layer_staleness_signatures

Revision ID: d4f8a2b1c9e3
Revises: f2a8c4e1b9d7
Create Date: 2026-12-03 11:25:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4f8a2b1c9e3"
down_revision: str | Sequence[str] | None = "f2a8c4e1b9d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "segment_takes" in existing_tables:
        take_cols = {c["name"] for c in insp.get_columns("segment_takes")}
        if "source_signature_sha256" not in take_cols:
            op.add_column(
                "segment_takes",
                sa.Column("source_signature_sha256", sa.String(length=64), nullable=True),
            )
        if "source_signature_snapshot" not in take_cols:
            op.add_column(
                "segment_takes",
                sa.Column("source_signature_snapshot", sa.JSON(), nullable=True),
            )
        if "verified_at" not in take_cols:
            op.add_column(
                "segment_takes",
                sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
            )
        existing_indexes = {idx["name"] for idx in insp.get_indexes("segment_takes")}
        if "ix_segment_takes_source_signature_sha256" not in existing_indexes:
            op.create_index(
                "ix_segment_takes_source_signature_sha256",
                "segment_takes",
                ["source_signature_sha256"],
            )

    if "chapters" in existing_tables:
        chapter_cols = {c["name"] for c in insp.get_columns("chapters")}
        if "mix_signature_sha256" not in chapter_cols:
            op.add_column(
                "chapters",
                sa.Column("mix_signature_sha256", sa.String(length=64), nullable=True),
            )
        if "mix_signature_snapshot" not in chapter_cols:
            op.add_column(
                "chapters",
                sa.Column("mix_signature_snapshot", sa.JSON(), nullable=True),
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "chapters" in existing_tables:
        chapter_cols = {c["name"] for c in insp.get_columns("chapters")}
        if "mix_signature_snapshot" in chapter_cols:
            op.drop_column("chapters", "mix_signature_snapshot")
        if "mix_signature_sha256" in chapter_cols:
            op.drop_column("chapters", "mix_signature_sha256")

    if "segment_takes" in existing_tables:
        existing_indexes = {idx["name"] for idx in insp.get_indexes("segment_takes")}
        if "ix_segment_takes_source_signature_sha256" in existing_indexes:
            op.drop_index("ix_segment_takes_source_signature_sha256", table_name="segment_takes")
        take_cols = {c["name"] for c in insp.get_columns("segment_takes")}
        if "verified_at" in take_cols:
            op.drop_column("segment_takes", "verified_at")
        if "source_signature_snapshot" in take_cols:
            op.drop_column("segment_takes", "source_signature_snapshot")
        if "source_signature_sha256" in take_cols:
            op.drop_column("segment_takes", "source_signature_sha256")
