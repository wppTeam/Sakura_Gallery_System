"""作品视觉向量（百炼多模态 embedding，L2 归一化 float32）。

向量存 bytea（float32 小端），检索时 numpy 一次性读入做余弦（点积）。
当前规模（≤2 万条 × 1024 维 ≈ 80MB）暴力检索 <10ms，不需要 ANN 索引；
``model`` 列记录产出模型，换模型必须全量回填，检索只取同模型向量。
"""

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, LargeBinary, String

from app.core.database import Base


class PhotoEmbedding(Base):
    __tablename__ = "photo_embeddings"

    photo_id = Column(
        String(36),
        ForeignKey("photos.id", ondelete="CASCADE"),
        primary_key=True,
    )
    model = Column(String(120), nullable=False, comment="产出向量的模型 ID")
    dim = Column(Integer, nullable=False)
    vector = Column(LargeBinary, nullable=False, comment="L2 归一化 float32 小端")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def __repr__(self) -> str:
        return f"<PhotoEmbedding(photo={self.photo_id}, model={self.model}, dim={self.dim})>"