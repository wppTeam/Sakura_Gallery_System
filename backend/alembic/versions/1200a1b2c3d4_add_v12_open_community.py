"""add v1.2 open license, downloads, palette colors, BUCT badge, and community tables

Revision ID: 1200a1b2c3d4
Revises: b2c3d4e5f6a8
Create Date: 2026-12-13 01:55:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "1200a1b2c3d4"
down_revision = "b2c3d4e5f6a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "photos",
        sa.Column("downloads", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "photos",
        sa.Column("likes_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "photos",
        sa.Column("license", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "photos",
        sa.Column("palette_colors", sa.JSON(), nullable=True),
    )
    op.create_index("ix_photos_license", "photos", ["license"], unique=False, if_not_exists=True)

    op.add_column(
        "users",
        sa.Column("buct_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "users",
        sa.Column("buct_verified_at", sa.DateTime(), nullable=True),
    )

    op.create_table(
        "photo_likes",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("photo_id", sa.String(length=36), sa.ForeignKey("photos.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "photo_id", name="uq_photo_likes_user_photo"),
    )
    op.create_index("ix_photo_likes_user_id", "photo_likes", ["user_id"], unique=False, if_not_exists=True)
    op.create_index("ix_photo_likes_photo_id", "photo_likes", ["photo_id"], unique=False, if_not_exists=True)

    op.create_table(
        "photo_comments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("photo_id", sa.String(length=36), sa.ForeignKey("photos.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_id", sa.String(length=36), sa.ForeignKey("photo_comments.id", ondelete="CASCADE"), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="visible"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_photo_comments_photo_id", "photo_comments", ["photo_id"], unique=False, if_not_exists=True)
    op.create_index("ix_photo_comments_user_id", "photo_comments", ["user_id"], unique=False, if_not_exists=True)
    op.create_index("ix_photo_comments_parent_id", "photo_comments", ["parent_id"], unique=False, if_not_exists=True)
    op.create_index("ix_photo_comments_status", "photo_comments", ["status"], unique=False, if_not_exists=True)
    op.create_index("ix_photo_comments_photo_created", "photo_comments", ["photo_id", "created_at"], unique=False, if_not_exists=True)

    op.create_table(
        "user_follows",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("follower_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("following_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("follower_id", "following_id", name="uq_user_follows_pair"),
    )
    op.create_index("ix_user_follows_follower_id", "user_follows", ["follower_id"], unique=False, if_not_exists=True)
    op.create_index("ix_user_follows_following_id", "user_follows", ["following_id"], unique=False, if_not_exists=True)


def downgrade() -> None:
    op.drop_table("user_follows")
    op.drop_table("photo_comments")
    op.drop_table("photo_likes")
    op.drop_column("users", "buct_verified_at")
    op.drop_column("users", "buct_verified")
    op.drop_index("ix_photos_license", table_name="photos", if_exists=True)
    op.drop_column("photos", "palette_colors")
    op.drop_column("photos", "license")
    op.drop_column("photos", "likes_count")
    op.drop_column("photos", "downloads")
