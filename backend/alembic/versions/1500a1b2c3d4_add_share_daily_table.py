"""Daily anonymous share counters.

Revision ID: 1500a1b2c3d4
Revises: 1400a1b2c3d4
"""
from alembic import op
import sqlalchemy as sa

revision = "1500a1b2c3d4"
down_revision = "1400a1b2c3d4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "share_daily",
        sa.Column("day_cn", sa.Date(), primary_key=True),
        sa.Column("source", sa.String(24), primary_key=True),
        sa.Column("medium", sa.String(24), primary_key=True),
        sa.Column("campaign", sa.String(32), primary_key=True),
        sa.Column("content", sa.String(32), primary_key=True),
        sa.Column("target_kind", sa.String(24), primary_key=True),
        sa.Column("event", sa.String(32), primary_key=True),
        sa.Column("n", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_table("share_daily")
