"""作品聚类分配（离线 KMeans 脚本产出，后台浏览 / agent 策展用）。

只保留最近一次聚类的结果：脚本整表替换。cluster_id 从 0 起，
distance 是作品向量到所属簇心的余弦距离（越小越典型）。
"""

from datetime import datetime

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String

from app.core.database import Base


class PhotoCluster(Base):
    __tablename__ = "photo_clusters"

    photo_id = Column(
        String(36),
        ForeignKey("photos.id", ondelete="CASCADE"),
        primary_key=True,
    )
    cluster_id = Column(Integer, nullable=False, index=True)
    distance = Column(Float, nullable=False, default=0.0)
    model = Column(String(120), nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def __repr__(self) -> str:
        return f"<PhotoCluster(photo={self.photo_id}, cluster={self.cluster_id})>"