"""投稿前的小图预审记录。

预审图只在内存中处理并即时丢弃；数据库只保存短期结构化建议、签名和用量，
供作者确认后正式上传时复用，避免同一张图再次调用视觉模型。
"""
import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, Float, ForeignKey, Index, Integer, JSON, String, Text

from app.core.database import Base


class UploadPreflight(Base):
    __tablename__ = "upload_preflights"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = Column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    photo_id = Column(
        String(36), ForeignKey("photos.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status = Column(String(20), nullable=False, default="running", index=True)
    dhash = Column(String(64), nullable=True)
    result = Column(JSON, nullable=True)

    provider = Column(String(50), nullable=True)
    model_id = Column(String(120), nullable=True)
    latency_ms = Column(Integer, nullable=False, default=0)
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    cost_usd = Column(Float, nullable=False, default=0.0)
    error = Column(Text, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )
    expires_at = Column(DateTime, nullable=False, index=True)
    consumed_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_upload_preflights_user_created", "user_id", "created_at"),
        Index("ix_upload_preflights_status_expires", "status", "expires_at"),
    )
