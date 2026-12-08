"""add photo_embeddings for visual vector search

以图搜图 / 视觉相似 / 聚类的向量存储：百炼多模态 embedding（1024 维，
L2 归一化 float32 存 bytea）。photo_id 主键 + CASCADE，作品删除自动清理。

Revision ID: 310ceb7b45ec
Revises: b2c3d4e5f6a7
Create Date: 2026-11-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "310ceb7b45ec"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "photo_embeddings",
        sa.Column("photo_id", sa.String(length=36), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["photo_id"], ["photos.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("photo_id"),
    )
    op.create_index("ix_photo_embeddings_model", "photo_embeddings", ["model"])


def downgrade() -> None:
    op.drop_index("ix_photo_embeddings_model", table_name="photo_embeddings")
    op.drop_table("photo_embeddings")