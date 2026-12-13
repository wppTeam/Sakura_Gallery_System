"""站内 AI 生图（AI 创作台）请求 / 响应模型。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class AigcSizeOption(BaseModel):
    """一个尺寸档位。"""

    key: str
    label: str
    width: int
    height: int
    ratio: str


class AigcQuotaResponse(BaseModel):
    """当前用户的生图额度：每日基础 + 管理员赠送池。"""

    unlimited: bool = False
    daily_limit: int = 0
    daily_used: int = 0
    daily_remaining: int = 0
    bonus_total: int = 0
    bonus_used: int = 0
    bonus_remaining: int = 0
    total_remaining: int = 0


class AigcConfigResponse(BaseModel):
    """创作台配置：前端据此渲染尺寸选择与额度提示。"""

    enabled: bool
    model: str
    sizes: list[AigcSizeOption]
    prompt_max: int = 300
    daily_limit: int
    est_seconds: int = 60
    success_retention_days: int = 7
    failed_retention_days: int = 3


class AigcPromptPolishRequest(BaseModel):
    """润色一段文生图提示词，不创建生成任务。"""

    prompt: str = Field(..., min_length=2, max_length=300)


class AigcPromptPolishResponse(BaseModel):
    """可直接替换到编辑框的提案，以及供用户核对的原意要点。"""

    original_prompt: str
    polished_prompt: str = Field(..., min_length=2, max_length=300)
    preserved_elements: list[str] = Field(default_factory=list, max_length=8)


class AigcGenerationCreate(BaseModel):
    """发起一次生成（支持原始提示词或创作工坊 2.0 校园配方自动组合）。"""

    prompt: str = Field("", max_length=300)
    size: str = Field("square", description="尺寸档位：square / landscape / portrait")
    landmark_key: Optional[str] = Field(None, max_length=60)
    style_key: Optional[str] = Field(None, max_length=60)
    season_key: Optional[str] = Field(None, max_length=20)
    light_key: Optional[str] = Field(None, max_length=20)


class AigcGenerationResponse(BaseModel):
    """生成任务状态。"""

    id: str
    prompt: str
    size: str
    width: Optional[int] = None
    height: Optional[int] = None
    status: Literal["queued", "running", "succeeded", "failed"]
    model: str
    quota_source: Literal["daily", "bonus", "unlimited"] = "daily"
    source_photo_id: Optional[str] = None
    style_preset: Optional[str] = None
    image_url: Optional[str] = None
    error: Optional[str] = None
    latency_ms: Optional[int] = None
    cost_usd: float = 0.0
    created_at: datetime
    finished_at: Optional[datetime] = None


class AigcGenerationListResponse(BaseModel):
    items: list[AigcGenerationResponse]
    total: int
    quota: AigcQuotaResponse


class AigcRemixCreate(BaseModel):
    """C6：基于允许二创的校园作品发起 AI 风格 Remix。"""

    source_photo_id: str = Field(..., min_length=8, max_length=36)
    style_preset: str = Field(
        "anime",
        description="anime / sakura_bloom / first_snow / watercolor / cyber_night / custom",
    )
    custom_prompt: Optional[str] = Field(None, max_length=200)
    size: Optional[str] = Field(None, description="可选覆盖尺寸：square / landscape / portrait")


class AigcDirectPublishRequest(BaseModel):
    """服务端直发 AI 草稿（无需浏览器下载再重传数 MB Blob）。"""

    title: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = Field(None, max_length=500)
    prompt_public: bool = True
    license: Optional[str] = Field("CC-BY-4.0", max_length=32)
    season: Optional[str] = Field(None, max_length=20)
    campus: Optional[str] = Field(None, max_length=40)
    tags: Optional[list[str]] = Field(None, max_length=8)
    consent_confirmed: bool = True
    challenge_slug: Optional[str] = Field(None, max_length=80)


class AigcDirectPublishResponse(BaseModel):
    photo_id: str
    status: str
    license: Optional[str] = None
    source_work_id: Optional[str] = None
    message: str


class LineageWorkBrief(BaseModel):
    id: str
    title: str
    author: str
    author_username: Optional[str] = None
    license: Optional[str] = None
    is_aigc: bool = False
    style_preset: Optional[str] = None
    thumb_url: str
    likes_count: int = 0
    published_at: Optional[datetime] = None


class PhotoLineageResponse(BaseModel):
    photo_id: str
    allows_remix: bool = False
    source_work: Optional[LineageWorkBrief] = None
    remixes: list[LineageWorkBrief] = Field(default_factory=list)
