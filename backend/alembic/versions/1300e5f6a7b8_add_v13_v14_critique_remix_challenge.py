"""add v1.3 photo_critiques and v1.4 remix/challenge columns

Revision ID: 1300e5f6a7b8
Revises: 1200a1b2c3d4
Create Date: 2026-12-13
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "1300e5f6a7b8"
down_revision = "1200a1b2c3d4"
branch_labels = None
depends_on = None


def _has_table(conn, name: str) -> bool:
    return sa.inspect(conn).has_table(name)


def _has_column(conn, table: str, column: str) -> bool:
    if not _has_table(conn, table):
        return False
    return any(col["name"] == column for col in sa.inspect(conn).get_columns(table))


def upgrade() -> None:
    conn = op.get_bind()

    if not _has_table(conn, "photo_critiques"):
        op.create_table(
            "photo_critiques",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column(
                "photo_id",
                sa.String(length=36),
                sa.ForeignKey("photos.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column(
                "requested_by_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("metrics", sa.JSON(), nullable=False),
            sa.Column("critique", sa.JSON(), nullable=False),
            sa.Column("model_id", sa.String(length=120), nullable=True),
            sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_photo_critiques_photo_id", "photo_critiques", ["photo_id"], unique=True)
        op.create_index(
            "ix_photo_critiques_requested_by_id", "photo_critiques", ["requested_by_id"]
        )

    if _has_table(conn, "aigc_generations"):
        if not _has_column(conn, "aigc_generations", "source_photo_id"):
            op.add_column(
                "aigc_generations",
                sa.Column(
                    "source_photo_id",
                    sa.String(length=36),
                    sa.ForeignKey("photos.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            )
            op.create_index(
                "ix_aigc_generations_source_photo_id",
                "aigc_generations",
                ["source_photo_id"],
            )
        if not _has_column(conn, "aigc_generations", "style_preset"):
            op.add_column(
                "aigc_generations",
                sa.Column("style_preset", sa.String(length=40), nullable=True),
            )

    if _has_table(conn, "collections"):
        if not _has_column(conn, "collections", "challenge_starts_at"):
            op.add_column(
                "collections",
                sa.Column("challenge_starts_at", sa.DateTime(), nullable=True),
            )
        if not _has_column(conn, "collections", "challenge_ends_at"):
            op.add_column(
                "collections",
                sa.Column("challenge_ends_at", sa.DateTime(), nullable=True),
            )
        if not _has_column(conn, "collections", "challenge_rules"):
            op.add_column(
                "collections",
                sa.Column("challenge_rules", sa.Text(), nullable=True),
            )


def downgrade() -> None:
    conn = op.get_bind()
    if _has_table(conn, "collections"):
        for col in ("challenge_rules", "challenge_ends_at", "challenge_starts_at"):
            if _has_column(conn, "collections", col):
                op.drop_column("collections", col)
    if _has_table(conn, "aigc_generations"):
        if _has_column(conn, "aigc_generations", "style_preset"):
            op.drop_column("aigc_generations", "style_preset")
        if _has_column(conn, "aigc_generations", "source_photo_id"):
            op.drop_index("ix_aigc_generations_source_photo_id", table_name="aigc_generations")
            op.drop_column("aigc_generations", "source_photo_id")
    if _has_table(conn, "photo_critiques"):
        op.drop_table("photo_critiques")
