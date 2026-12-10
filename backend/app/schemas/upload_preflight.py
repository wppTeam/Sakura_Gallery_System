"""投稿预审响应。"""
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel


class UploadPreflightResponse(BaseModel):
    id: str
    status: str
    suggestions: Optional[dict[str, Any]] = None
    model_id: Optional[str] = None
    latency_ms: int = 0
    expires_at: datetime
    error: Optional[str] = None
