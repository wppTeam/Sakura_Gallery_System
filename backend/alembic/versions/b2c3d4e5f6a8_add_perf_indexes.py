"""add performance indexes for tags, search_document, notifications, feed, and aigc worker

Revision ID: b2c3d4e5f6a8
Revises: a1b2c3d4e5f7
Create Date: 2026-12-12 23:58:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "b2c3d4e5f6a8"
down_revision = "a1b2c3d4e5f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    op.create_index(
        "ix_photo_tags_tag_id",
        "photo_tags",
        ["tag_id"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "ix_notifications_user_created",
        "notifications",
        ["user_id", sa.text("created_at DESC")],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "ix_aigc_generations_status_updated",
        "aigc_generations",
        ["status", "updated_at"],
        unique=False,
        if_not_exists=True,
    )

    if dialect == "postgresql":
        op.execute(
            """
            CREATE INDEX IF NOT EXISTS ix_photos_public_created
            ON photos (created_at DESC)
            WHERE status = 'approved'
              AND (privacy_level IS NULL OR privacy_level != 'sensitive')
            """
        )
        has_trgm = bind.execute(
            sa.text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
        ).scalar()
        if has_trgm:
            op.execute(
                """
                CREATE INDEX IF NOT EXISTS ix_photos_search_document_trgm
                ON photos USING gin (search_document gin_trgm_ops)
                """
            )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    if dialect == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_photos_search_document_trgm")
        op.execute("DROP INDEX IF EXISTS ix_photos_public_created")

    op.drop_index(
        "ix_aigc_generations_status_updated",
        table_name="aigc_generations",
        if_exists=True,
    )
    op.drop_index(
        "ix_notifications_user_created",
        table_name="notifications",
        if_exists=True,
    )
    op.drop_index(
        "ix_photo_tags_tag_id",
        table_name="photo_tags",
        if_exists=True,
    )
