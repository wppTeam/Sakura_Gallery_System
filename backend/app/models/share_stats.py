"""仅保存渠道维度的计数，不保存单次访问记录。"""
from sqlalchemy import Column, Date, Integer, String

from app.core.database import Base


class ShareDaily(Base):
    __tablename__ = "share_daily"

    day_cn = Column(Date, primary_key=True)
    source = Column(String(24), primary_key=True)
    medium = Column(String(24), primary_key=True)
    campaign = Column(String(32), primary_key=True)
    content = Column(String(32), primary_key=True)
    target_kind = Column(String(24), primary_key=True)
    event = Column(String(32), primary_key=True)
    n = Column(Integer, nullable=False, server_default="0")
