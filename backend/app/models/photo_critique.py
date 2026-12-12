"""AI 摄影小助教（Photo Coach）按需点评缓存模型。

每张作品最多缓存一份最新点评（UNIQUE photo_id），包含：
- Pillow 客观直方图与影调指标（平均亮度、高光溢出%、暗部欠曝%、饱和度、主色板）
- VLM 生成的结构化点评（优点、构图建议、用光建议、后期调色参数建议）
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, Float, ForeignKey, JSON, String

from app.core.database import Base


class PhotoCritique(Base):
    __tablename__ = "photo_critiques"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    photo_id = Column(
        String(36),
        ForeignKey("photos.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    requested_by_id = Column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    metrics = Column(JSON, nullable=False, default=dict)
    critique = Column(JSON, nullable=False, default=dict)
    model_id = Column(String(120), nullable=True)
    cost_usd = Column(Float, nullable=False, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )
