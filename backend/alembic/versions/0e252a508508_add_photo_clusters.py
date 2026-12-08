"""add photo_clusters for offline visual clustering

聚类浏览与 agent 驱动草稿专题的数据底座：离线 KMeans 脚本整表替换，
只保留最近一次运行结果。

Revision ID: 0e252a508508
Revises: 310ceb7b45ec
Create Date: 2026-11-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0e252a508508"
down_revision: Union[str, None] = "310ceb7b45ec"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "photo_clusters",
        sa.Column("photo_id", sa.String(length=36), nullable=False),
        sa.Column("cluster_id", sa.Integer(), nullable=False),
        sa.Column("distance", sa.Float(), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["photo_id"], ["photos.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("photo_id"),
    )
    op.create_index("ix_photo_clusters_cluster", "photo_clusters", ["cluster_id"])


def downgrade() -> None:
    op.drop_index("ix_photo_clusters_cluster", table_name="photo_clusters")
    op.drop_table("photo_clusters")