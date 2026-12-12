"""社区轻量互动模型：点赞（PhotoLike）、评论（PhotoComment）、关注（UserFollow）。

设计约定：
- 所有外键均带 ``ON DELETE CASCADE``，保证作品删除 / 账号自助注销时不留孤儿记录；
- 点赞与关注用数据库唯一约束防重复，作品表 ``photos.likes_count`` 用原子 UPDATE 维护；
- 评论只对外暴露作者的公开身份（username / display_name / avatar / buct_verified），
  绝不暴露学号或真实姓名。
"""
import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Index, String, Text, UniqueConstraint

from app.core.database import Base


class PhotoLike(Base):
    """作品公开点赞记录。"""

    __tablename__ = "photo_likes"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    photo_id = Column(
        String(36), ForeignKey("photos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "photo_id", name="uq_photo_likes_user_photo"),
    )


class PhotoComment(Base):
    """作品评论与回复。"""

    __tablename__ = "photo_comments"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    photo_id = Column(
        String(36), ForeignKey("photos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id = Column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id = Column(
        String(36), ForeignKey("photo_comments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    content = Column(Text, nullable=False)
    status = Column(
        String(20), nullable=False, default="visible", server_default="visible", index=True
    )
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

    __table_args__ = (
        Index("ix_photo_comments_photo_created", "photo_id", "created_at"),
    )


class UserFollow(Base):
    """创作者关注关系。"""

    __tablename__ = "user_follows"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    follower_id = Column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    following_id = Column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        UniqueConstraint("follower_id", "following_id", name="uq_user_follows_pair"),
    )
