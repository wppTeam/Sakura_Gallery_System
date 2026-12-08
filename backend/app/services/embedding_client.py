"""百炼多模态 embedding（图文同一向量空间，1024 维）。

以图搜图 / 视觉相似 / 聚类的向量来源。设计约束与 ``ai_client`` 一致：

- 走 DashScope **原生** API（多模态 embedding 不支持 OpenAI 兼容模式）；
- 图片用 base64 data URI 输入，私有图不依赖会过期的预签名 URL；
- 输出统一 **L2 归一化**，余弦相似度即点积；
- 用量与成本落 ``ai_usage_events``（operation=embedding.image / embedding.text）；
- 任何异常返回 ``None``，由调用方降级（签名打分 / 跳过），绝不阻塞上传与检索；
- 换模型必须全量回填：库内向量按 ``model`` 列区分，检索只取同模型向量。
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.services.ai_client import (
    AIBudgetExceeded,
    _enforce_budget,
    _estimate_cost,
    _record_usage,
    _Target,
)

logger = logging.getLogger(__name__)
settings = get_settings()

EMBEDDING_ENDPOINT = (
    "https://dashscope.aliyuncs.com/api/v1/services/embeddings/"
    "multimodal-embedding/multimodal-embedding"
)


def embedding_enabled() -> bool:
    return bool(settings.VISUAL_EMBEDDING_ENABLED and settings.DASHSCOPE_API_KEY)


def _normalize(vector: list[float]) -> list[float]:
    norm = sum(x * x for x in vector) ** 0.5
    if norm <= 0:
        return vector
    return [x / norm for x in vector]


async def embed_contents(
    db: AsyncSession | None,
    *,
    contents: list[dict[str, str]],
    operation: str,
    ref_type: str | None = None,
    ref_id: str | None = None,
) -> list[list[float]] | None:
    """调用一次多模态 embedding，返回归一化向量列表；失败返回 None。

    ``contents`` 形如 ``[{"image": "data:image/jpeg;base64,..."}]`` 或
    ``[{"text": "..."}]``。v1 单请求只支持 1 条内容。
    """
    if not embedding_enabled():
        return None
    model = settings.MULTIMODAL_EMBEDDING_MODEL
    target = _Target(
        provider_type="dashscope",
        base_url=EMBEDDING_ENDPOINT,
        model_id=model,
        api_key=settings.DASHSCOPE_API_KEY,
        headers={},
        timeout_seconds=float(settings.MULTIMODAL_EMBEDDING_TIMEOUT),
        max_retries=0,
        source="env",
    )
    started = time.monotonic()
    tokens = 0
    error: str | None = None
    vectors: list[list[float]] | None = None
    try:
        await _enforce_budget(db, operation)
        payload: dict[str, Any] = {
            "model": model,
            "input": {"contents": contents},
        }
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.MULTIMODAL_EMBEDDING_TIMEOUT)
        ) as client:
            response = await client.post(
                EMBEDDING_ENDPOINT,
                json=payload,
                headers={
                    "Authorization": f"Bearer {settings.DASHSCOPE_API_KEY}",
                    "Content-Type": "application/json",
                },
            )
        if response.status_code != 200:
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200]}")
        body = response.json()
        embeddings = (body.get("output") or {}).get("embeddings") or []
        if not embeddings:
            raise RuntimeError(f"empty embeddings: {str(body)[:200]}")
        embeddings.sort(key=lambda item: item.get("index", 0))
        vectors = [_normalize([float(x) for x in item["embedding"]]) for item in embeddings]
        usage = body.get("usage") or {}
        tokens = int(usage.get("total_tokens") or 0)
    except AIBudgetExceeded as exc:
        error = str(exc)
        logger.warning("embedding budget exceeded operation=%s", operation)
    except Exception as exc:  # noqa: BLE001 - 向量化是增强能力，失败必须可降级
        error = str(exc)[:300]
        logger.warning("embedding failed operation=%s: %s", operation, error)
    latency_ms = int((time.monotonic() - started) * 1000)
    await _record_usage(
        db,
        operation=operation,
        target=target,
        ref_type=ref_type,
        ref_id=ref_id,
        prompt_tokens=tokens,
        completion_tokens=0,
        cost_usd=_estimate_cost(model, tokens, 0),
        latency_ms=latency_ms,
        success=vectors is not None,
        error=error,
    )
    return vectors


async def embed_image(
    db: AsyncSession | None,
    *,
    image_base64: str,
    image_mime: str = "image/jpeg",
    ref_type: str | None = "photo",
    ref_id: str | None = None,
) -> list[float] | None:
    vectors = await embed_contents(
        db,
        contents=[{"image": f"data:{image_mime};base64,{image_base64}"}],
        operation="embedding.image",
        ref_type=ref_type,
        ref_id=ref_id,
    )
    return vectors[0] if vectors else None


async def embed_text(
    db: AsyncSession | None,
    *,
    text: str,
    ref_type: str | None = None,
    ref_id: str | None = None,
) -> list[float] | None:
    vectors = await embed_contents(
        db,
        contents=[{"text": text[:2000]}],
        operation="embedding.text",
        ref_type=ref_type,
        ref_id=ref_id,
    )
    return vectors[0] if vectors else None