"""投稿小图预审：校验、一次模型调用、短期结果复用。"""
from __future__ import annotations

import asyncio
import base64
import io
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.upload_preflight import UploadPreflight
from app.prompts.moderation import PREFILTER_SYSTEM, get_prefilter_prompt
from app.services import auto_tagging
from app.services.ai_client import AIJSONResult, chat_json
from app.services.moderation import normalize_prefilter
from app.services.moderation_rules import dhash_from_image, hamming_distance_hex

settings = get_settings()
UPLOAD_PREFLIGHT_OPERATION = "upload.preflight"
MAX_PREVIEW_PIXELS = 40_000_000
SUPPORTED_FORMATS = {"JPEG", "PNG", "WEBP"}


class PreflightInputError(ValueError):
    pass


def prepare_preview(data: bytes) -> tuple[str, str]:
    """返回 (JPEG base64, dHash)；输入图与临时 JPEG 都不落盘。"""
    if not data:
        raise PreflightInputError("请选择一张图片")
    if len(data) > settings.UPLOAD_PREFLIGHT_MAX_BYTES:
        raise PreflightInputError("预审预览图不能超过 2MB，请刷新页面后重试")

    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data)) as source:
            image_format = (source.format or "").upper()
            width, height = source.size
            if image_format not in SUPPORTED_FORMATS:
                raise PreflightInputError("预审仅支持 JPEG / PNG / WebP 图片")
            if min(width, height) < 64:
                raise PreflightInputError("图片尺寸过小，无法进行有效预审")
            if width * height > MAX_PREVIEW_PIXELS:
                raise PreflightInputError("图片像素过大，请压缩后再试")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.load()
    except PreflightInputError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise PreflightInputError("图片无法解析，请换一张试试") from exc

    dhash = dhash_from_image(image)
    image.thumbnail(
        (
            settings.MODERATION_PREFILTER_IMAGE_MAX_EDGE,
            settings.MODERATION_PREFILTER_IMAGE_MAX_EDGE,
        ),
        Image.Resampling.LANCZOS,
    )
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85, optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii"), dhash


async def cleanup_expired_preflights(db: AsyncSession) -> None:
    await db.execute(delete(UploadPreflight).where(UploadPreflight.expires_at < datetime.utcnow()))


async def enforce_user_limit(db: AsyncSession, user_id: str) -> bool:
    since = datetime.utcnow() - timedelta(minutes=10)
    count = await db.scalar(
        select(func.count(UploadPreflight.id)).where(
            UploadPreflight.user_id == user_id,
            UploadPreflight.created_at >= since,
        )
    )
    return int(count or 0) < settings.UPLOAD_PREFLIGHT_USER_LIMIT


@dataclass(slots=True)
class PreviewAnalysis:
    data: dict[str, Any]
    dhash: str
    result: AIJSONResult


async def analyze_preview_data(
    db: AsyncSession,
    data: bytes,
    *,
    operation: str = UPLOAD_PREFLIGHT_OPERATION,
    ref_type: str,
    ref_id: str,
) -> PreviewAnalysis:
    image_base64, dhash = await asyncio.to_thread(prepare_preview, data)
    taxonomy_catalog = await auto_tagging.build_taxonomy_catalog(db)
    result = await chat_json(
        db,
        operation=operation,
        system=PREFILTER_SYSTEM,
        user=get_prefilter_prompt(taxonomy_catalog=taxonomy_catalog),
        model=settings.MODERATION_PREFILTER_MODEL or None,
        image_base64=image_base64,
        image_mime="image/jpeg",
        max_tokens=settings.MODERATION_PREFILTER_MAX_TOKENS,
        temperature=settings.MODERATION_PREFILTER_TEMPERATURE,
        timeout=settings.UPLOAD_PREFLIGHT_TIMEOUT,
        fallback_models=["qwen3-vl-plus"],
        ref_type=ref_type,
        ref_id=ref_id,
    )
    return PreviewAnalysis(data=normalize_prefilter(result.data), dhash=dhash, result=result)


async def run_preflight(
    db: AsyncSession, preflight: UploadPreflight, data: bytes
) -> UploadPreflight:
    try:
        analysis = await analyze_preview_data(
            db, data, ref_type="upload_preflight", ref_id=preflight.id
        )
        result = analysis.result
        preflight.dhash = analysis.dhash
        preflight.result = analysis.data
        preflight.status = "completed"
        preflight.provider = result.provider
        preflight.model_id = result.model_id
        preflight.latency_ms = result.latency_ms
        preflight.prompt_tokens = result.prompt_tokens
        preflight.completion_tokens = result.completion_tokens
        preflight.cost_usd = result.cost_usd
        preflight.error = None
    except PreflightInputError:
        raise
    except Exception as exc:  # noqa: BLE001 - 预审失败必须允许手工投稿
        preflight.status = "failed"
        preflight.error = f"{exc.__class__.__name__}: {exc}"[:500]
    await db.flush()
    return preflight


def preflight_payload(preflight: UploadPreflight) -> dict[str, Any]:
    return {
        "id": preflight.id,
        "status": preflight.status,
        "suggestions": preflight.result if preflight.status == "completed" else None,
        "model_id": preflight.model_id,
        "latency_ms": preflight.latency_ms or 0,
        "expires_at": preflight.expires_at,
        "error": "AI 暂时不可用，可以手工填写或稍后重试" if preflight.status == "failed" else None,
    }


async def reusable_preflight(
    db: AsyncSession,
    preflight_id: str | None,
    *,
    user_id: str,
    formal_dhash: str | None,
) -> UploadPreflight | None:
    if not preflight_id or not formal_dhash:
        return None
    preflight = await db.get(UploadPreflight, preflight_id)
    if (
        preflight is None
        or preflight.user_id != user_id
        or preflight.status != "completed"
        or preflight.consumed_at is not None
        or preflight.expires_at <= datetime.utcnow()
        or not preflight.result
        or not preflight.dhash
    ):
        return None
    distance = hamming_distance_hex(preflight.dhash, formal_dhash)
    if distance > settings.UPLOAD_PREFLIGHT_DHASH_THRESHOLD:
        return None
    return preflight


async def preflight_for_review(
    db: AsyncSession, preflight_id: str | None
) -> UploadPreflight | None:
    if not preflight_id:
        return None
    preflight = await db.get(UploadPreflight, preflight_id)
    if preflight is None or preflight.status != "completed" or not preflight.result:
        return None
    return preflight


async def consume_preflight(
    db: AsyncSession, preflight: UploadPreflight, photo_id: str
) -> None:
    preflight.photo_id = photo_id
    preflight.consumed_at = datetime.utcnow()
    await db.flush()
