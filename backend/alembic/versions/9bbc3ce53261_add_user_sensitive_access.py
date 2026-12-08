"""add users.sensitive_access portrait whitelist

人像隐私三级：匿名不可见 / 登录脱敏 / 白名单原图。
sensitive_access 由管理员在用户管理授予（PUT /admin/users/{id}/sensitive-access）。

Revision ID: 9bbc3ce53261
Revises: 0e252a508508
Create Date: 2026-11-27
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9bbc3ce53261"
down_revision: Union[str, None] = "0e252a508508"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("sensitive_access", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("users", "sensitive_access")
