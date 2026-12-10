"""add upload preflights

Revision ID: a1b2c3d4e5f7
Revises: 9bbc3ce53261
Create Date: 2026-12-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1b2c3d4e5f7"
down_revision: Union[str, None] = "9bbc3ce53261"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "upload_preflights",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("photo_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("dhash", sa.String(length=64), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=True),
        sa.Column("model_id", sa.String(length=120), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["photo_id"], ["photos.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_upload_preflights_user_id", "upload_preflights", ["user_id"])
    op.create_index("ix_upload_preflights_photo_id", "upload_preflights", ["photo_id"])
    op.create_index("ix_upload_preflights_status", "upload_preflights", ["status"])
    op.create_index("ix_upload_preflights_created_at", "upload_preflights", ["created_at"])
    op.create_index("ix_upload_preflights_expires_at", "upload_preflights", ["expires_at"])
    op.create_index(
        "ix_upload_preflights_user_created", "upload_preflights", ["user_id", "created_at"]
    )
    op.create_index(
        "ix_upload_preflights_status_expires", "upload_preflights", ["status", "expires_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_upload_preflights_status_expires", table_name="upload_preflights")
    op.drop_index("ix_upload_preflights_user_created", table_name="upload_preflights")
    op.drop_index("ix_upload_preflights_expires_at", table_name="upload_preflights")
    op.drop_index("ix_upload_preflights_created_at", table_name="upload_preflights")
    op.drop_index("ix_upload_preflights_status", table_name="upload_preflights")
    op.drop_index("ix_upload_preflights_photo_id", table_name="upload_preflights")
    op.drop_index("ix_upload_preflights_user_id", table_name="upload_preflights")
    op.drop_table("upload_preflights")
