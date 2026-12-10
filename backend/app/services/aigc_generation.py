"""站内 AI 生图（AI 创作台）。

数据流：

1. ``POST /api/v1/aigc/generations`` 建一行 ``aigc_generations``（queued）后立即返回 202；
2. BackgroundTasks 或内嵌 worker 跑 :func:`run_generation`：提交 DashScope 异步任务，
   立刻持久化 ``provider_task_id``，再轮询、下载图片并落 ``UPLOAD_DIR/generated``；
3. 前端轮询状态，成功后预览；满意则用现有 ``/photos/upload``（AIGC 声明已填）发布，
   审核、隐式标识、变体生成全部复用既有链路。

约束：
- 生成图是**草稿**，不进作品表、不对外公开，仅作者本人可取；
- 只记提示词与用量元信息，不记录模型原始响应；
- httpx 只在这里用，调用失败一律转成 ``GenerationError``，由调用方落 ``failed``；
- 已有 ``provider_task_id`` 的记录只查询原任务，绝不重新提交；
- 同一轻量 worker 按保留期清理终态草稿，只允许删除对应的 generated 文件。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.models.ai_usage import AIUsageEvent
from app.models.aigc_generation import AIGCGeneration

logger = logging.getLogger(__name__)
settings = get_settings()

_GENERATED_SUBDIR = "generated"
_MAGIC = {
    b"\x89PNG\r\n\x1a\n": ("png", "image/png"),
    b"\xff\xd8\xff": ("jpeg", "image/jpeg"),
}
_MEDIA_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}
_ERROR_MAX_CHARS = 500
_RECOVERY_POLL_SECONDS = 5.0
_RECOVERY_BATCH = 10


class GenerationError(RuntimeError):
    """生图失败（渠道错误、超时、返回不可用图片等）。"""


class GenerationCancelled(GenerationError):
    """生成记录已删除或已被其它执行者终结。"""


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def generation_enabled() -> bool:
    """创作台是否可用：开关打开且配置了百炼 API Key。"""
    return bool(settings.AIGC_GENERATION_ENABLED and settings.DASHSCOPE_API_KEY)


def api_key() -> str:
    key = (settings.DASHSCOPE_API_KEY or "").strip()
    if not key:
        raise GenerationError("未配置 DASHSCOPE_API_KEY，AI 创作台不可用")
    return key


def size_dimensions(size_key: str) -> tuple[int, int]:
    """返回 ``(width, height)``；未知档位抛 ValueError。"""
    raw = settings.AIGC_IMAGE_SIZES.get(size_key)
    if not raw:
        raise ValueError(f"未知尺寸档位：{size_key}")
    try:
        width, height = (int(part) for part in raw.split("*", 1))
    except (TypeError, ValueError) as exc:  # pragma: no cover - 配置错误
        raise ValueError(f"AIGC_IMAGE_SIZES 中的尺寸格式不合法：{raw}") from exc
    return width, height


def generated_dir() -> Path:
    path = Path(settings.UPLOAD_DIR) / _GENERATED_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def image_media_type(image_format: str | None) -> str:
    return _MEDIA_TYPES.get((image_format or "").lower(), "application/octet-stream")


def _detect_format(data: bytes) -> str | None:
    for magic, (fmt, _media) in _MAGIC.items():
        if data.startswith(magic):
            return fmt
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _truncate_error(message: str) -> str:
    text = " ".join((message or "").split())
    return text[:_ERROR_MAX_CHARS]


# ---------------------------------------------------------------------------
# DashScope 调用
# ---------------------------------------------------------------------------
async def _submit_task(client: httpx.AsyncClient, prompt: str, size: str) -> str:
    body: dict[str, Any] = {
        "model": settings.AIGC_IMAGE_MODEL,
        "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
        "parameters": {"size": size, "n": 1, "prompt_extend": True},
    }
    headers = {
        "Authorization": f"Bearer {api_key()}",
        "Content-Type": "application/json",
        "X-DashScope-Async": "enable",
    }
    resp = await client.post(
        f"{settings.AIGC_IMAGE_API_BASE}/api/v1/services/aigc/image-generation/generation",
        headers=headers,
        json=body,
    )
    if resp.status_code >= 400:
        raise GenerationError(f"生图请求被拒绝（HTTP {resp.status_code}）：{resp.text[:200]}")
    try:
        task_id = resp.json()["output"]["task_id"]
    except (KeyError, TypeError, ValueError) as exc:
        raise GenerationError("生图接口返回异常：缺少 task_id") from exc
    return str(task_id)


async def _poll_task(client: httpx.AsyncClient, task_id: str) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {api_key()}"}
    deadline = time.monotonic() + max(10, int(settings.AIGC_IMAGE_TIMEOUT))
    while time.monotonic() < deadline:
        await asyncio.sleep(max(0.5, float(settings.AIGC_IMAGE_POLL_INTERVAL)))
        resp = await client.get(
            f"{settings.AIGC_IMAGE_API_BASE}/api/v1/tasks/{task_id}", headers=headers
        )
        if resp.status_code >= 400:
            raise GenerationError(f"查询生图任务失败（HTTP {resp.status_code}）")
        payload = resp.json()
        output = payload.get("output") or {}
        status = str(output.get("task_status") or "").upper()
        if status == "SUCCEEDED":
            return output
        if status in {"FAILED", "CANCELED", "UNKNOWN"}:
            message = payload.get("message") or output.get("message") or status
            raise GenerationError(f"生图任务失败：{message}")
    raise GenerationError("生图超时：超过等待上限仍未完成")


def _extract_image_url(output: dict[str, Any]) -> str:
    choices = output.get("choices") or []
    if not choices:
        raise GenerationError("生图结果为空：没有返回图片")
    content = (choices[0].get("message") or {}).get("content") or []
    for item in content:
        url = item.get("image") if isinstance(item, dict) else None
        if url:
            return str(url)
    raise GenerationError("生图结果缺少图片地址")


async def _download_image(client: httpx.AsyncClient, url: str) -> bytes:
    resp = await client.get(url, follow_redirects=True)
    if resp.status_code >= 400:
        raise GenerationError(f"下载生成图失败（HTTP {resp.status_code}）")
    data = resp.content
    if not data:
        raise GenerationError("下载生成图失败：内容为空")
    if len(data) > int(settings.AIGC_IMAGE_MAX_BYTES):
        raise GenerationError("生成图超过大小上限，已放弃保存")
    return data


async def generate_image(
    prompt: str,
    size_key: str,
    *,
    provider_task_id: str | None = None,
    on_task_submitted: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """提交（或恢复）任务并等待完成，返回图片与渠道任务元信息。"""
    width, height = size_dimensions(size_key)
    size = settings.AIGC_IMAGE_SIZES[size_key]
    started = time.monotonic()
    timeout = httpx.Timeout(30.0, connect=10.0)
    task_id = (provider_task_id or "").strip()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            if not task_id:
                task_id = await _submit_task(client, prompt, size)
                if on_task_submitted is not None:
                    await on_task_submitted(task_id)
            output = await _poll_task(client, task_id)
            url = _extract_image_url(output)
            data = await _download_image(client, url)
    except GenerationError:
        raise
    except httpx.HTTPError as exc:
        raise GenerationError(f"生图渠道网络错误：{exc.__class__.__name__}") from exc
    fmt = _detect_format(data)
    if fmt is None:
        raise GenerationError("生成图格式无法识别（不是 PNG/JPEG/WebP）")
    return {
        "data": data,
        "format": fmt,
        "task_id": task_id,
        "latency_ms": int((time.monotonic() - started) * 1000),
        "width": width,
        "height": height,
    }


# ---------------------------------------------------------------------------
# 后台任务与持久化恢复
# ---------------------------------------------------------------------------
def _generated_file_relpath(generation_id: str, image_format: str) -> str:
    return f"{_GENERATED_SUBDIR}/{generation_id}.{image_format}"


def _record_usage(
    db: AsyncSession,
    generation: AIGCGeneration,
    *,
    success: bool,
    latency_ms: int,
    error: str | None = None,
) -> float:
    cost = float(settings.AIGC_IMAGE_PRICE_USD or 0.0) if success else 0.0
    db.add(
        AIUsageEvent(
            operation="aigc.generate",
            provider="dashscope",
            model_id=generation.model_id,
            source="env",
            ref_type="aigc_generation",
            ref_id=generation.id,
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            cost_usd=cost,
            latency_ms=max(0, latency_ms),
            success=success,
            error=error,
        )
    )
    return cost


async def _claim_generation(db: AsyncSession, generation_id: str) -> AIGCGeneration | None:
    now = datetime.utcnow()
    result = await db.execute(
        update(AIGCGeneration)
        .where(AIGCGeneration.id == generation_id, AIGCGeneration.status == "queued")
        .values(status="running", error=None, updated_at=now)
    )
    await db.commit()
    if int(result.rowcount or 0) != 1:
        return None
    return await db.get(AIGCGeneration, generation_id)


async def _persist_provider_task_id(
    db: AsyncSession, generation_id: str, provider_task_id: str
) -> None:
    result = await db.execute(
        update(AIGCGeneration)
        .where(
            AIGCGeneration.id == generation_id,
            AIGCGeneration.status == "running",
            or_(
                AIGCGeneration.provider_task_id.is_(None),
                AIGCGeneration.provider_task_id == provider_task_id,
            ),
        )
        .values(provider_task_id=provider_task_id, updated_at=datetime.utcnow())
    )
    await db.commit()
    if int(result.rowcount or 0) != 1:
        raise GenerationCancelled("生成记录已删除或不再运行")


async def _finish_failure(
    db: AsyncSession,
    generation: AIGCGeneration,
    *,
    latency_ms: int,
    error: str,
) -> bool:
    message = _truncate_error(error)
    now = datetime.utcnow()
    result = await db.execute(
        update(AIGCGeneration)
        .where(AIGCGeneration.id == generation.id, AIGCGeneration.status == "running")
        .values(
            status="failed",
            error=message,
            latency_ms=max(0, latency_ms),
            cost_usd=0.0,
            updated_at=now,
            finished_at=now,
        )
    )
    if int(result.rowcount or 0) != 1:
        await db.rollback()
        return False
    _record_usage(db, generation, success=False, latency_ms=latency_ms, error=message)
    await db.commit()
    return True


async def _finish_success(
    db: AsyncSession,
    generation: AIGCGeneration,
    *,
    result_data: dict[str, Any],
    rel_path: str,
    latency_ms: int,
) -> bool:
    now = datetime.utcnow()
    cost = float(settings.AIGC_IMAGE_PRICE_USD or 0.0)
    result = await db.execute(
        update(AIGCGeneration)
        .where(AIGCGeneration.id == generation.id, AIGCGeneration.status == "running")
        .values(
            status="succeeded",
            error=None,
            image_path=rel_path,
            image_format=result_data["format"],
            image_bytes=len(result_data["data"]),
            width=int(result_data.get("width") or 0) or None,
            height=int(result_data.get("height") or 0) or None,
            provider_task_id=result_data.get("task_id"),
            latency_ms=max(0, latency_ms),
            cost_usd=cost,
            updated_at=now,
            finished_at=now,
        )
    )
    if int(result.rowcount or 0) != 1:
        await db.rollback()
        return False
    _record_usage(db, generation, success=True, latency_ms=latency_ms)
    await db.commit()
    return True


async def run_generation(
    generation_id: str,
    *,
    session_factory: Callable[[], Any] | None = None,
) -> bool:
    """原子领取 queued 记录；已有渠道任务 ID 时只轮询，不重新提交。"""
    factory = session_factory or AsyncSessionLocal
    async with factory() as db:
        generation = await _claim_generation(db, generation_id)
        if generation is None:
            return False

        started = time.monotonic()
        prompt = generation.prompt
        size_key = generation.size_key
        provider_task_id = generation.provider_task_id

        async def save_provider_task_id(task_id: str) -> None:
            await _persist_provider_task_id(db, generation_id, task_id)

        try:
            result = await generate_image(
                prompt,
                size_key,
                provider_task_id=provider_task_id,
                on_task_submitted=save_provider_task_id,
            )
        except GenerationCancelled:
            logger.info("aigc generation %s cancelled because its record changed", generation_id)
            return True
        except GenerationError as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            if await _finish_failure(
                db, generation, latency_ms=latency_ms, error=str(exc)
            ):
                logger.warning("aigc generation %s failed: %s", generation_id, exc)
            return True
        except Exception as exc:  # pragma: no cover - 防御性兜底
            latency_ms = int((time.monotonic() - started) * 1000)
            await _finish_failure(
                db,
                generation,
                latency_ms=latency_ms,
                error=f"生成异常：{exc.__class__.__name__}",
            )
            logger.exception("aigc generation %s crashed", generation_id)
            return True

        rel_path = _generated_file_relpath(generation_id, result["format"])
        target = Path(settings.UPLOAD_DIR) / rel_path
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(target.write_bytes, result["data"])
        except OSError as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            await _finish_failure(
                db,
                generation,
                latency_ms=latency_ms,
                error=f"保存生成图失败：{exc}",
            )
            return True

        latency_ms = int(result.get("latency_ms") or int((time.monotonic() - started) * 1000))
        if not await _finish_success(
            db,
            generation,
            result_data=result,
            rel_path=rel_path,
            latency_ms=latency_ms,
        ):
            current = await db.get(AIGCGeneration, generation_id)
            if current is None or current.status == "failed" or (
                current.status == "succeeded" and current.image_path != rel_path
            ):
                await asyncio.to_thread(target.unlink, missing_ok=True)
            return True
        logger.info(
            "aigc generation %s succeeded in %sms (%s bytes)",
            generation_id,
            latency_ms,
            len(result["data"]),
        )
        return True


def _stale_cutoff() -> datetime:
    threshold = max(10, int(settings.AIGC_IMAGE_TIMEOUT)) + 120
    return datetime.utcnow() - timedelta(seconds=threshold)


async def _recover_stale_generations(
    db: AsyncSession, *, recover_running: bool = False
) -> tuple[int, int]:
    now = datetime.utcnow()
    cutoff = _stale_cutoff()
    unrecoverable = await db.execute(
        update(AIGCGeneration)
        .where(
            AIGCGeneration.status == "running",
            AIGCGeneration.provider_task_id.is_(None),
            AIGCGeneration.updated_at < cutoff,
        )
        .values(
            status="failed",
            error="生成任务中断且未保存渠道任务 ID，为避免重复计费未自动重试，请重新生成",
            updated_at=now,
            finished_at=now,
        )
    )
    recoverable_filter = [
        AIGCGeneration.status == "running",
        AIGCGeneration.provider_task_id.is_not(None),
    ]
    if not recover_running:
        recoverable_filter.append(AIGCGeneration.updated_at < cutoff)
    recoverable = await db.execute(
        update(AIGCGeneration)
        .where(*recoverable_filter)
        .values(status="queued", error=None, updated_at=now)
    )
    await db.commit()
    failed_count = int(unrecoverable.rowcount or 0)
    recovered_count = int(recoverable.rowcount or 0)
    if failed_count:
        logger.warning("marked %s ambiguous aigc generation(s) failed", failed_count)
    if recovered_count:
        logger.info("recovered %s interrupted aigc generation(s)", recovered_count)
    return recovered_count, failed_count


async def process_pending_generations(
    *,
    limit: int | None = None,
    session_factory: Callable[[], Any] | None = None,
    recover_running: bool = False,
) -> int:
    """恢复中断记录并消费一批 queued 记录，返回实际领取数量。"""
    if not generation_enabled():
        return 0
    factory = session_factory or AsyncSessionLocal
    batch = max(1, int(limit or _RECOVERY_BATCH))
    async with factory() as db:
        await _recover_stale_generations(db, recover_running=recover_running)
        stmt = (
            select(AIGCGeneration.id)
            .where(AIGCGeneration.status == "queued")
            .order_by(AIGCGeneration.created_at.asc(), AIGCGeneration.id.asc())
            .limit(batch)
        )
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        generation_ids = list((await db.execute(stmt)).scalars().all())

    claimed = 0
    for generation_id in generation_ids:
        try:
            if await run_generation(generation_id, session_factory=factory):
                claimed += 1
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 单条失败不能拖垮恢复循环
            logger.exception("aigc recovery failed generation=%s", generation_id)
    return claimed


@dataclass(frozen=True)
class DraftCleanupResult:
    deleted_records: int = 0
    skipped: int = 0


def draft_cleanup_enabled() -> bool:
    return (
        int(settings.AIGC_DRAFT_SUCCESS_RETENTION_DAYS) > 0
        or int(settings.AIGC_DRAFT_FAILED_RETENTION_DAYS) > 0
    )


def _generated_file_for_cleanup(generation_id: str, image_path: str) -> Path | None:
    normalized = image_path.strip().replace("\\", "/")
    suffix = Path(normalized).suffix.lower().lstrip(".")
    if suffix not in _MEDIA_TYPES:
        return None
    expected = f"{_GENERATED_SUBDIR}/{generation_id}.{suffix}"
    if normalized != expected:
        return None
    return Path(settings.UPLOAD_DIR) / expected


async def cleanup_expired_drafts(
    *,
    limit: int | None = None,
    session_factory: Callable[[], Any] | None = None,
    now: datetime | None = None,
) -> DraftCleanupResult:
    """删除过期终态草稿；非法路径或文件删除失败时保留记录，等待下轮重试。"""
    result = DraftCleanupResult()
    if not draft_cleanup_enabled():
        return result
    factory = session_factory or AsyncSessionLocal
    batch = max(1, int(limit or settings.AIGC_DRAFT_CLEANUP_BATCH))
    current_time = now or datetime.utcnow()
    retention = (
        ("succeeded", int(settings.AIGC_DRAFT_SUCCESS_RETENTION_DAYS)),
        ("failed", int(settings.AIGC_DRAFT_FAILED_RETENTION_DAYS)),
    )
    filters = [
        and_(
            AIGCGeneration.status == generation_status,
            func.coalesce(
                AIGCGeneration.finished_at,
                AIGCGeneration.updated_at,
                AIGCGeneration.created_at,
            )
            < current_time - timedelta(days=days),
        )
        for generation_status, days in retention
        if days > 0
    ]
    if not filters:
        return result

    deleted_records = 0
    skipped = 0
    async with factory() as db:
        stmt = (
            select(AIGCGeneration.id, AIGCGeneration.status, AIGCGeneration.image_path)
            .where(or_(*filters))
            .order_by(AIGCGeneration.created_at.asc(), AIGCGeneration.id.asc())
            .limit(batch)
        )
        candidates = list((await db.execute(stmt)).all())
        for generation_id, generation_status, image_path in candidates:
            claimed = await db.execute(
                delete(AIGCGeneration).where(
                    AIGCGeneration.id == generation_id,
                    AIGCGeneration.status == generation_status,
                )
            )
            if int(claimed.rowcount or 0) != 1:
                await db.rollback()
                continue

            target = (
                _generated_file_for_cleanup(generation_id, image_path)
                if image_path
                else None
            )
            if image_path and target is None:
                await db.rollback()
                skipped += 1
                logger.warning(
                    "skip aigc draft cleanup with non-generated path generation=%s",
                    generation_id,
                )
                continue
            if target is not None:
                try:
                    await asyncio.to_thread(target.unlink, missing_ok=True)
                except OSError:
                    await db.rollback()
                    skipped += 1
                    logger.warning(
                        "failed to remove expired aigc draft generation=%s",
                        generation_id,
                        exc_info=True,
                    )
                    continue
            await db.commit()
            deleted_records += 1

    if deleted_records or skipped:
        logger.info(
            "aigc draft cleanup removed %s record(s), skipped %s",
            deleted_records,
            skipped,
        )
    return DraftCleanupResult(deleted_records=deleted_records, skipped=skipped)


async def worker_loop() -> None:
    """轻量恢复与定期清理循环，不依赖 Redis/Celery。"""
    logger.info(
        "aigc recovery worker started: poll=%.1fs batch=%s cleanup_interval=%ss",
        _RECOVERY_POLL_SECONDS,
        _RECOVERY_BATCH,
        settings.AIGC_DRAFT_CLEANUP_INTERVAL_SECONDS,
    )
    recover_running = True
    next_cleanup = 0.0
    while True:
        try:
            await process_pending_generations(recover_running=recover_running)
            recover_running = False
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 循环必须活下去
            logger.exception("aigc recovery worker iteration failed")

        monotonic_now = time.monotonic()
        if draft_cleanup_enabled() and monotonic_now >= next_cleanup:
            next_cleanup = monotonic_now + max(
                _RECOVERY_POLL_SECONDS,
                float(settings.AIGC_DRAFT_CLEANUP_INTERVAL_SECONDS),
            )
            try:
                await cleanup_expired_drafts()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 下轮继续，避免密集重试
                logger.exception("aigc draft cleanup iteration failed")
        await asyncio.sleep(_RECOVERY_POLL_SECONDS)


def start_embedded_worker() -> asyncio.Task | None:
    if not generation_enabled() and not draft_cleanup_enabled():
        return None
    return asyncio.create_task(worker_loop(), name="aigc-recovery-worker")


__all__ = [
    "DraftCleanupResult",
    "GenerationError",
    "cleanup_expired_drafts",
    "draft_cleanup_enabled",
    "generate_image",
    "process_pending_generations",
    "run_generation",
    "start_embedded_worker",
    "worker_loop",
]
