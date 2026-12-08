"""add performance indexes for feed/uploader/views

性能优化：补齐热点查询索引。
- uploader_id：创作者主页 / 我的投稿 / 收藏计数按作者过滤，原先全表扫。
- views（approved 部分索引）：热门排序。
- feed 表达式索引：与 photo_navigation 最新流 keyset 完全匹配
  （coalesce(published_at, created_at) DESC, id DESC，approved 且非 sensitive）。

CONCURRENTLY 不锁表、不能在事务内执行，故包在 autocommit_block；
if_not_exists 保证幂等（可重复跑）。仅 PostgreSQL 生效，SQLite 测试用 create_all 不走此迁移。

Revision ID: b2c3d4e5f6a7
Revises: e6f7a8b9c0d1
Create Date: 2026-11-26
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, Sequence[str], None] = "e6f7a8b9c0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_photos_uploader_id",
            "photos",
            ["uploader_id"],
            if_not_exists=True,
            postgresql_concurrently=True,
        )
        op.create_index(
            "ix_photos_views",
            "photos",
            [sa.text("views DESC")],
            if_not_exists=True,
            postgresql_where=sa.text("status = 'approved'"),
            postgresql_concurrently=True,
        )
        op.create_index(
            "ix_photos_feed",
            "photos",
            [sa.text("(COALESCE(published_at, created_at)) DESC"), sa.text("id DESC")],
            if_not_exists=True,
            postgresql_where=sa.text(
                "status = 'approved' AND COALESCE(privacy_level, 'normal') = 'normal'"
            ),
            postgresql_concurrently=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index("ix_photos_feed", table_name="photos", if_exists=True, postgresql_concurrently=True)
        op.drop_index("ix_photos_views", table_name="photos", if_exists=True, postgresql_concurrently=True)
        op.drop_index("ix_photos_uploader_id", table_name="photos", if_exists=True, postgresql_concurrently=True)