"""add collection kind index

Revision ID: 1400a1b2c3d4
Revises: 1300e5f6a7b8
Create Date: 2026-12-25
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "1400a1b2c3d4"
down_revision = "1300e5f6a7b8"
branch_labels = None
depends_on = None


def _has_index(conn, table: str, name: str) -> bool:
    if not sa.inspect(conn).has_table(table):
        return False
    return any(index["name"] == name for index in sa.inspect(conn).get_indexes(table))


def upgrade() -> None:
    conn = op.get_bind()
    if not _has_index(conn, "collections", "ix_collections_kind"):
        op.create_index("ix_collections_kind", "collections", ["kind"])


def downgrade() -> None:
    conn = op.get_bind()
    if _has_index(conn, "collections", "ix_collections_kind"):
        op.drop_index("ix_collections_kind", table_name="collections")
