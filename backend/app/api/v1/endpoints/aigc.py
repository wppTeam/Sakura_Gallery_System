"""站内 AI 生图（AI 创作台）接口。

- ``GET  /api/v1/aigc/config``：创作台配置（开关、尺寸档位、基础每日额度、模型名）
- ``GET  /api/v1/aigc/quota``：我的额度（每日基础 + 管理员赠送池）
- ``POST /api/v1/aigc/prompt-polish``：润色提示词（登录 + 5 次/分钟，不创建生成任务）
- ``POST /api/v1/aigc/generations``：发起生成（登录 + 3 次/分钟 + 额度）
- ``GET  /api/v1/aigc/generations``：我的生成记录
- ``GET  /api/v1/aigc/generations/{id}``：状态（前端轮询）
- ``GET  /api/v1/aigc/generations/{id}/image``：取草稿图（仅本人/管理员）
- ``DELETE /api/v1/aigc/generations/{id}``：删除草稿（连本地文件一起删）

生成图只是「草稿」：发布仍走 ``POST /api/v1/photos/upload``（AIGC 强制声明 +
审核 + 隐式标识），本模块不直接创建作品。
"""
from __future__ import annotations

import logging
import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.responses import FileResponse
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.deps import get_current_active_user, get_db, get_optional_current_user
from app.services.privacy import is_sensitive
from app.services.photo_assets import delete_photo_assets
from app.models.aigc_generation import AIGCGeneration
from app.models.collection import Collection, CollectionPhoto
from app.models.photo import Photo
from app.models.user import User
from app.schemas.aigc_generation import (
    AigcConfigResponse,
    AigcDirectPublishRequest,
    AigcDirectPublishResponse,
    AigcGenerationCreate,
    AigcGenerationListResponse,
    AigcGenerationResponse,
    AigcPromptPolishRequest,
    AigcPromptPolishResponse,
    AigcQuotaResponse,
    AigcRemixCreate,
    AigcSizeOption,
    LineageWorkBrief,
    PhotoLineageResponse,
)
from app.services import aigc_generation as aigc_service
from app.services import aigc_prompt, aigc_quota
from app.services.ai_client import AIError
from app.services.aigc_generation import (
    run_generation,
    size_dimensions,
)
from app.services.image_processing import process_uploaded_image
from app.services.licenses import allows_remix, normalize_license
from app.services.moderation_worker import enqueue_moderation
from app.services.notification import notify_user
from app.services.storage import direct_media_url, get_storage

logger = logging.getLogger(__name__)
settings = get_settings()

router = APIRouter()
lineage_router = APIRouter()
limiter = Limiter(key_func=get_remote_address)

REMIX_PRESETS: dict[str, dict[str, str]] = {
    "anime": {
        "key": "anime",
        "label": "二次元樱花动画风",
        "desc": "新海诚通透天空、柔和丁达尔光线与动漫细腻赛璐璐质感",
        "prompt_suffix": "新海诚二次元动画电影风格，清透晴空与柔和丁达尔逆光，细腻手绘建筑细节，樱花粉高光点缀",
    },
    "sakura_bloom": {
        "key": "sakura_bloom",
        "label": "樱花满开春日限定",
        "desc": "校园瞬间覆满盛放樱花与微风飘落花瓣",
        "prompt_suffix": "春日盛放的樱花树与随风飘落的淡粉色花瓣，清柔日光，日系校园胶片色调，唯美浪漫",
    },
    "first_snow": {
        "key": "first_snow",
        "label": "北化初雪冬日静谧",
        "desc": "银装素裹的北化校园、清冷蓝调与暖黄路灯",
        "prompt_suffix": "冬日初雪覆盖校园屋檐与树梢，柔和雪花飘落，冷蓝雪影与温暖路灯光晕形成治愈对比",
    },
    "watercolor": {
        "key": "watercolor",
        "label": "日系水彩手绘插画",
        "desc": "纸纹晕染、明信片质感水彩画风",
        "prompt_suffix": "精致透明水彩手绘插画，保留水彩纸纹与颜料自然晕染边缘，明信片配色，温柔治愈",
    },
    "cyber_night": {
        "key": "cyber_night",
        "label": "霓虹夜色校园",
        "desc": "雨后倒影、星夜霓虹与青春赛博光感",
        "prompt_suffix": "细雨微湿的校园夜色，温柔樱粉与靛青霓虹光斑映照路面，电影感浅景深，精致光影",
    },
    "custom": {
        "key": "custom",
        "label": "自定义风格",
        "desc": "自由输入你的二次创作氛围描述",
        "prompt_suffix": "",
    },
}

_SIZE_LABELS = {
    "square": ("方图", "1:1"),
    "landscape": ("横图", "16:9"),
    "portrait": ("竖图", "9:16"),
}
_PROMPT_MAX = 300


def _size_options() -> list[AigcSizeOption]:
    options: list[AigcSizeOption] = []
    for key, raw in settings.AIGC_IMAGE_SIZES.items():
        try:
            width, height = size_dimensions(key)
        except ValueError:
            continue
        label, ratio = _SIZE_LABELS.get(key, (key, f"{width}:{height}"))
        options.append(
            AigcSizeOption(key=key, label=label, width=width, height=height, ratio=ratio)
        )
    return options


def _image_url(generation: AIGCGeneration) -> Optional[str]:
    if generation.status != "succeeded" or not generation.image_path:
        return None
    return f"/api/v1/aigc/generations/{generation.id}/image"


def _to_response(generation: AIGCGeneration) -> AigcGenerationResponse:
    return AigcGenerationResponse(
        id=generation.id,
        prompt=generation.prompt,
        size=generation.size_key,
        width=generation.width,
        height=generation.height,
        status=generation.status,  # type: ignore[arg-type]
        model=generation.model_id,
        quota_source=generation.quota_source or "daily",  # type: ignore[arg-type]
        source_photo_id=getattr(generation, "source_photo_id", None),
        style_preset=getattr(generation, "style_preset", None),
        image_url=_image_url(generation),
        error=generation.error,
        latency_ms=generation.latency_ms,
        cost_usd=float(generation.cost_usd or 0.0),
        created_at=generation.created_at,
        finished_at=generation.finished_at,
    )


def _quota_response(state: aigc_quota.QuotaState) -> AigcQuotaResponse:
    return AigcQuotaResponse(
        unlimited=state.unlimited,
        daily_limit=state.daily_limit,
        daily_used=state.daily_used,
        daily_remaining=state.daily_remaining,
        bonus_total=state.bonus_total,
        bonus_used=state.bonus_used,
        bonus_remaining=state.bonus_remaining,
        total_remaining=state.total_remaining,
    )


def _assert_owner_or_admin(generation: AIGCGeneration, user: User) -> None:
    if generation.user_id != user.id and getattr(user, "role", "") != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只能查看自己的生成记录")


@router.get("/config", response_model=AigcConfigResponse, summary="AI 创作台配置")
async def get_aigc_config() -> AigcConfigResponse:
    return AigcConfigResponse(
        enabled=aigc_service.generation_enabled(),
        model=settings.AIGC_IMAGE_MODEL,
        sizes=_size_options(),
        prompt_max=_PROMPT_MAX,
        daily_limit=int(settings.AIGC_IMAGE_DAILY_LIMIT),
        est_seconds=60,
        success_retention_days=max(0, int(settings.AIGC_DRAFT_SUCCESS_RETENTION_DAYS)),
        failed_retention_days=max(0, int(settings.AIGC_DRAFT_FAILED_RETENTION_DAYS)),
    )


@router.post(
    "/prompt-polish",
    response_model=AigcPromptPolishResponse,
    summary="润色文生图提示词（不创建生成任务）",
)
@limiter.limit("5/minute")
async def polish_generation_prompt(
    request: Request,
    payload: AigcPromptPolishRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> AigcPromptPolishResponse:
    prompt = payload.prompt.strip()
    if len(prompt) < 2:
        raise HTTPException(status_code=400, detail="提示词太短，至少写 2 个字")
    try:
        result = await aigc_prompt.polish_prompt(db, current_user, prompt)
    except AIError as exc:
        await db.commit()
        logger.warning("aigc prompt polish failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="提示词润色暂时不可用，原描述未修改，仍可正常生成",
        ) from exc
    await db.commit()
    return AigcPromptPolishResponse(
        original_prompt=result.original_prompt,
        polished_prompt=result.polished_prompt,
        preserved_elements=result.preserved_elements,
    )


@router.post(
    "/generations",
    response_model=AigcGenerationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="发起一次 AI 生图",
)
@limiter.limit("3/minute")
async def create_generation(
    request: Request,
    payload: AigcGenerationCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> AigcGenerationResponse:
    if not aigc_service.generation_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI 创作台暂未开启（未配置生图渠道）",
        )

    prompt = aigc_prompt.compose_studio_prompt(
        payload.prompt or "",
        landmark_key=payload.landmark_key,
        style_key=payload.style_key,
        season_key=payload.season_key,
        light_key=payload.light_key,
    )
    if len(prompt) < 2:
        raise HTTPException(status_code=400, detail="请填写提示词或画面描述，或从左侧点选校园地标/画风配方")
    if len(prompt) > _PROMPT_MAX:
        prompt = prompt[:_PROMPT_MAX]
    if payload.size not in settings.AIGC_IMAGE_SIZES:
        raise HTTPException(status_code=400, detail="不支持的尺寸档位")

    try:
        quota_source = await aigc_quota.resolve_quota_source(db, current_user)
    except aigc_quota.QuotaExhausted as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
        ) from exc

    width, height = size_dimensions(payload.size)
    generation = AIGCGeneration(
        user_id=current_user.id,
        prompt=prompt,
        size_key=payload.size,
        status="queued",
        provider="dashscope",
        model_id=settings.AIGC_IMAGE_MODEL,
        quota_source=quota_source,
        width=width,
        height=height,
    )
    db.add(generation)
    await db.commit()
    await db.refresh(generation)

    background_tasks.add_task(run_generation, generation.id)
    return _to_response(generation)


@router.get(
    "/generations",
    response_model=AigcGenerationListResponse,
    summary="我的 AI 生成记录",
)
async def list_my_generations(
    limit: int = Query(20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> AigcGenerationListResponse:
    stmt = (
        select(AIGCGeneration)
        .where(AIGCGeneration.user_id == current_user.id)
        .order_by(AIGCGeneration.created_at.desc())
        .limit(limit)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    total = int(
        (
            await db.execute(
                select(func.count())
                .select_from(AIGCGeneration)
                .where(AIGCGeneration.user_id == current_user.id)
            )
        ).scalar_one()
        or 0
    )
    return AigcGenerationListResponse(
        items=[_to_response(row) for row in rows],
        total=total,
        quota=_quota_response(await aigc_quota.get_quota(db, current_user)),
    )


@router.get("/quota", response_model=AigcQuotaResponse, summary="我的生图额度")
async def get_my_quota(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> AigcQuotaResponse:
    """每日基础额度 + 管理员赠送池的实时余量（创作台轮询用）。"""
    return _quota_response(await aigc_quota.get_quota(db, current_user))


@router.get(
    "/generations/{generation_id}",
    response_model=AigcGenerationResponse,
    summary="查询生成状态",
)
async def get_generation(
    generation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> AigcGenerationResponse:
    generation = await db.get(AIGCGeneration, generation_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_owner_or_admin(generation, current_user)
    return _to_response(generation)


@router.get(
    "/generations/{generation_id}/image",
    summary="取 AI 生成草稿图",
    responses={200: {"content": {"image/png": {}, "image/jpeg": {}, "image/webp": {}}}},
)
async def get_generation_image(
    generation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> FileResponse:
    generation = await db.get(AIGCGeneration, generation_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_owner_or_admin(generation, current_user)
    if generation.status != "succeeded" or not generation.image_path:
        raise HTTPException(status_code=404, detail="图片还没生成好")
    path = Path(settings.UPLOAD_DIR) / generation.image_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="生成图已被清理，请重新生成")
    filename = f"sakura-ai-{generation.id[:8]}.{generation.image_format or 'png'}"
    return FileResponse(
        path,
        media_type=aigc_service.image_media_type(generation.image_format),
        filename=filename,
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.delete(
    "/generations/{generation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除生成草稿",
)
async def delete_generation(
    generation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> None:
    generation = await db.get(AIGCGeneration, generation_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_owner_or_admin(generation, current_user)
    if generation.image_path:
        path = Path(settings.UPLOAD_DIR) / generation.image_path
        try:
            path.unlink(missing_ok=True)
        except OSError:  # pragma: no cover - 文件系统异常不阻塞删除记录
            logger.warning("failed to remove generated file %s", path)
    await db.delete(generation)
    await db.commit()


# ---------------------------------------------------------------------------
# v1.4 C6：校园实景 AI Remix（二创衍生）+ 服务端直发 + 血缘谱系
# ---------------------------------------------------------------------------


@router.get("/studio-presets", summary="获取 AI 创作工坊 2.0 完整校园配方（地标/画风/季节/光线/许可/进行中征集）")
async def get_studio_presets(db: AsyncSession = Depends(get_db)):
    from app.services.campus_config import get_campus_config
    from app.services.licenses import list_licenses

    cfg = get_campus_config()
    now = datetime.utcnow()
    cols = (
        await db.execute(
            select(Collection)
            .where(
                Collection.kind == "challenge",
                Collection.status == "published",
                Collection.visibility == "public",
            )
            .order_by(Collection.sort_order.asc(), Collection.created_at.desc())
        )
    ).scalars().all()
    active_challenges = [
        {
            "slug": c.slug,
            "title": c.title,
            "subtitle": c.subtitle,
            "ends_at": c.challenge_ends_at.isoformat() if c.challenge_ends_at else None,
        }
        for c in cols
        if (c.challenge_starts_at is None or c.challenge_starts_at <= now)
        and (c.challenge_ends_at is None or c.challenge_ends_at >= now)
    ]
    return {
        "site_name": cfg.get("site_name", "视觉百花"),
        "university_name": cfg.get("university_name", "北京化工大学"),
        "campuses": cfg.get("campuses", []),
        "landmarks": [
            {
                "key": i.get("key"),
                "name": i.get("name"),
                "campus": i.get("campus", ""),
                "tag": i.get("tag", ""),
                "accent": i.get("accent", "#c93a63"),
                "tint": i.get("tint", "#ffe9f0"),
                "desc": i.get("desc", ""),
            }
            for i in (cfg.get("landmarks") or [])
        ],
        "art_styles": [
            {
                "key": i.get("key"),
                "label": i.get("label"),
                "short": i.get("short", i.get("label")),
                "accent": i.get("accent", "#e8628c"),
                "tint": i.get("tint", "#ffe9f0"),
                "desc": i.get("desc", ""),
            }
            for i in (cfg.get("art_styles") or [])
        ],
        "light_moods": [
            {
                "key": i.get("key"),
                "label": i.get("label"),
                "range": i.get("range", ""),
                "accent": i.get("accent", "#c93a63"),
            }
            for i in (cfg.get("light_moods") or [])
        ],
        "seasons": [
            {
                "key": i.get("key"),
                "label": i.get("label"),
                "accent": i.get("accent", "#e36089"),
                "tint": i.get("tint", "#ffd7e4"),
            }
            for i in (cfg.get("seasons") or [])
        ],
        "remix_presets": [
            {"key": v["key"], "label": v["label"], "desc": v["desc"]}
            for v in REMIX_PRESETS.values()
        ],
        "licenses": list_licenses(),
        "active_challenges": active_challenges,
    }


@router.get("/remix-presets", summary="获取校园二创风格预设列表")
async def list_remix_presets():
    return {
        "items": [
            {"key": v["key"], "label": v["label"], "desc": v["desc"]}
            for v in REMIX_PRESETS.values()
        ]
    }


def _pick_remix_size(photo: Photo, requested: Optional[str]) -> str:
    if requested and requested in settings.AIGC_IMAGE_SIZES:
        return requested
    w = photo.width or 0
    h = photo.height or 0
    if w > 0 and h > 0:
        ratio = w / h
        if ratio > 1.15 and "landscape" in settings.AIGC_IMAGE_SIZES:
            return "landscape"
        if ratio < 0.85 and "portrait" in settings.AIGC_IMAGE_SIZES:
            return "portrait"
    return "square" if "square" in settings.AIGC_IMAGE_SIZES else next(iter(settings.AIGC_IMAGE_SIZES))


@router.post(
    "/remix",
    response_model=AigcGenerationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="C6：对允许二次创作的校园作品发起 AI Remix",
)
@limiter.limit("3/minute")
async def create_remix_generation(
    request: Request,
    payload: AigcRemixCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> AigcGenerationResponse:
    if not aigc_service.generation_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI 创作台暂未开启（未配置生图渠道）",
        )

    source = await db.get(Photo, payload.source_photo_id)
    if source is None or source.status != "approved":
        raise HTTPException(status_code=404, detail="源作品不存在或尚未公开发布")
    if (source.privacy_level or "normal") == "sensitive":
        raise HTTPException(status_code=403, detail="含可识别人像的隐私保护作品不支持 AI 二创")
    if not allows_remix(source.license):
        raise HTTPException(
            status_code=403,
            detail="该作品授权协议为「保留所有权利」，不允许二次创作",
        )

    preset_key = (payload.style_preset or "anime").strip().lower()
    if preset_key not in REMIX_PRESETS:
        raise HTTPException(status_code=400, detail="不支持的二创风格预设")
    preset = REMIX_PRESETS[preset_key]
    custom = (payload.custom_prompt or "").strip()
    if preset_key == "custom" and len(custom) < 2:
        raise HTTPException(status_code=400, detail="自定义风格请至少填写 2 个字的描述")

    try:
        quota_source = await aigc_quota.resolve_quota_source(db, current_user)
    except aigc_quota.QuotaExhausted as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
        ) from exc

    # VLM 空间构图锚定：拆解源图机位、建筑几何轮廓与层次，保留真实北化地标形态
    blueprint = await aigc_prompt.extract_remix_blueprint(db, source)
    scene_hint = blueprint.get("summary") or (
        str(source.description or "").strip()
        or str(source.title or "北京化工大学校园风景").strip()
    )
    campus_hint = f"{source.campus}，" if source.campus else "北京化工大学校园，"
    style_bits = [bit for bit in (preset["prompt_suffix"], custom) if bit]
    combined_prompt = (
        f"保留原图空间构图与建筑轮廓（{campus_hint}{scene_hint[:135]}），"
        f"重绘风格：{'，'.join(style_bits)}"
    )
    combined_prompt = combined_prompt[:_PROMPT_MAX]

    size_key = _pick_remix_size(source, payload.size)
    width, height = size_dimensions(size_key)

    generation = AIGCGeneration(
        user_id=current_user.id,
        prompt=combined_prompt,
        size_key=size_key,
        source_photo_id=source.id,
        style_preset=preset_key,
        status="queued",
        provider="dashscope",
        model_id=settings.AIGC_IMAGE_MODEL,
        quota_source=quota_source,
        width=width,
        height=height,
    )
    db.add(generation)
    await db.commit()
    await db.refresh(generation)

    background_tasks.add_task(run_generation, generation.id)
    return _to_response(generation)


@router.post(
    "/generations/{generation_id}/publish",
    response_model=AigcDirectPublishResponse,
    status_code=status.HTTP_201_CREATED,
    summary="服务端直发 AI 生成草稿为 AIGC 作品（零二次上传流量）",
)
async def publish_generation_direct(
    generation_id: str,
    payload: AigcDirectPublishRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> AigcDirectPublishResponse:
    generation = await db.get(AIGCGeneration, generation_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_owner_or_admin(generation, current_user)
    if generation.status != "succeeded" or not generation.image_path:
        raise HTTPException(status_code=400, detail="草稿尚未生成完成，无法发布")

    from app.api.v1.endpoints.photos import _AIGC_FACE_SWAP_KEYWORDS, _get_upload_semaphore

    # Serialize competing publishes on the draft, including SQLite without FOR UPDATE.
    lock = await db.execute(
        update(AIGCGeneration)
        .where(AIGCGeneration.id == generation.id, AIGCGeneration.status == "succeeded")
        .values(updated_at=AIGCGeneration.updated_at)
    )
    if lock.rowcount != 1:
        raise HTTPException(409, "草稿状态已变更")
    existing = await db.scalar(select(Photo.id).where(
        Photo.status != "deleted",
        Photo.aigc_meta["generation_id"].as_string() == str(generation.id),
    ).limit(1))
    if existing:
        raise HTTPException(409, "该草稿已发布，请勿重复提交")

    if generation.style_preset and not generation.source_photo_id:
        raise HTTPException(400, "二创源作品已不存在")
    face_swap = any(word in generation.prompt.lower() for word in _AIGC_FACE_SWAP_KEYWORDS)
    if (face_swap or generation.source_photo_id) and (
        "consent_confirmed" not in payload.model_fields_set or not payload.consent_confirmed
    ):
        raise HTTPException(400, "请确认已取得肖像和二创所需授权")

    draft_path = Path(settings.UPLOAD_DIR) / generation.image_path
    if not draft_path.is_file():
        raise HTTPException(status_code=404, detail="草稿文件已过期清理，请重新生成")

    source_photo: Optional[Photo] = None
    if generation.source_photo_id:
        source_photo = await db.get(Photo, generation.source_photo_id, with_for_update=True)
        if (source_photo is None or source_photo.status != "approved"
                or is_sensitive(source_photo) or not allows_remix(source_photo.license)):
            raise HTTPException(status_code=400, detail="源作品已不可用，无法发布二创")

    try:
        chosen_license = normalize_license(payload.license or "CC-BY-4.0") or "CC-BY-4.0"
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if source_photo is not None and source_photo.license in {"CC-BY-SA-4.0", "BUCT-NC"}:
        chosen_license = source_photo.license

    col = None
    if payload.challenge_slug:
        col = await db.scalar(select(Collection).where(
            Collection.slug == payload.challenge_slug.strip(),
            Collection.kind == "challenge",
            Collection.status == "published",
            Collection.visibility == "public",
        ).with_for_update())
        now = datetime.utcnow()
        if (col is None or (col.challenge_starts_at and now < col.challenge_starts_at)
                or (col.challenge_ends_at and now > col.challenge_ends_at)):
            raise HTTPException(400, "该征集当前不可投稿")

    ext = f".{(generation.image_format or 'png').lower().lstrip('.')}"
    photo_uuid = str(uuid.uuid4())
    storage = get_storage()
    cleanup = Photo(
        id=photo_uuid, original_path=f"originals/{photo_uuid}{ext}",
        thumb_path=f"thumbnails/{photo_uuid}_thumb.jpg",
        compressed_path=f"compressed/{photo_uuid}_compressed.jpg",
    )
    try:
        async with _get_upload_semaphore():
            temp_dir = tempfile.mkdtemp(prefix="buct-aigc-publish-")
            try:
                staged_original = str(Path(temp_dir) / f"{photo_uuid}{ext}")
                await run_in_threadpool(shutil.copy2, str(draft_path), staged_original)
                processing = await run_in_threadpool(
                    process_uploaded_image, staged_original, photo_uuid, temp_dir
                )
                stored_media = await run_in_threadpool(
                    storage.persist_photo_files,
                    photo_uuid,
                    staged_original,
                    processing.get("thumb_path"),
                    processing.get("compressed_path"),
                    processing.get("variants") or {},
                )
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)

        stored_exif: dict[str, Any] = dict(processing.get("exif_data") or {})
        variant_meta = {
            str(size): {"width": info.get("width"), "height": info.get("height")}
            for size, info in (stored_media.variants or {}).items()
        }
        if variant_meta:
            stored_exif["_variants"] = variant_meta
        if processing.get("spectrum"):
            stored_exif["_spectrum"] = processing["spectrum"]

        aigc_meta: dict[str, Any] = {
            "model": generation.model_id,
            "provider": generation.provider or "dashscope",
            "prompt": generation.prompt,
            "prompt_public": bool(payload.prompt_public),
            "declared_at": datetime.utcnow().isoformat() + "Z",
            "generation_id": str(generation.id),
            "face_swap": face_swap,
            "consent_confirmed": bool(face_swap or source_photo),
        }
        if source_photo is not None:
            aigc_meta["source_work_id"] = source_photo.id
            aigc_meta["style_preset"] = generation.style_preset or "anime"
            aigc_meta["source_license"] = source_photo.license

        default_title = (
            f"{source_photo.title or '校园作品'} · AI 二创"
            if source_photo is not None
            else f"AI 创作 · {generation.prompt[:18]}"
        )
        author_name = current_user.display_name or current_user.username or "视觉百花创作者"

        photo = Photo(
            uploader_id=str(current_user.id),
            **{
                "id": photo_uuid,
                "filename": f"sakura-ai-{photo_uuid[:8]}{ext}",
                "title": (payload.title or "").strip() or default_title,
                "author": author_name,
                "original_path": stored_media.original_path,
                "thumb_path": stored_media.thumb_path,
                "compressed_path": stored_media.compressed_path,
                "width": processing.get("width") or generation.width,
                "height": processing.get("height") or generation.height,
                "file_size": stored_media.file_size,
                "mime_type": aigc_service.image_media_type(generation.image_format),
                "exif_data": stored_exif,
                "description": (payload.description or "").strip() or None,
                "season": (payload.season or "").strip() or (source_photo.season if source_photo else None),
                "campus": (payload.campus or "").strip() or (source_photo.campus if source_photo else None),
                "status": "pending",
                "processing_status": "pending" if settings.MODERATION_ENABLED else "manual",
                "is_aigc": True,
                "aigc_label": "AI 生成",
                "aigc_meta": aigc_meta,
                "label_written": False,
                "license": chosen_license,
                "palette_colors": processing.get("palette_colors") or None,
            },
        )
        cleanup.original_path = photo.original_path
        cleanup.thumb_path = photo.thumb_path
        cleanup.compressed_path = photo.compressed_path
        cleanup.exif_data = stored_exif
        db.add(photo)
        await db.flush()

        if col is not None:
            max_pos = await db.scalar(
                select(func.coalesce(func.max(CollectionPhoto.position), -1))
                .where(CollectionPhoto.collection_id == col.id)
            )
            db.add(CollectionPhoto(collection_id=col.id, photo_id=photo.id, position=max_pos + 1))

        if source_photo is not None and source_photo.uploader_id and source_photo.uploader_id != current_user.id:
            await notify_user(
                db,
                user_id=source_photo.uploader_id,
                title="你的作品收到了新的 AI 二创",
                content=f"{author_name} 基于你的《{source_photo.title or '作品'}》创作了衍生作品，审核通过后将在作品详情页展示血缘联动。",
                type="system",
                related_id=source_photo.id,
            )

        await db.commit()

    except BaseException:
        await db.rollback()
        try:
            await run_in_threadpool(delete_photo_assets, storage, cleanup)
        except Exception:
            logger.exception("Failed to clean up draft publish %s", photo_uuid)
        raise

    if settings.MODERATION_ENABLED:
        await enqueue_moderation(db, background_tasks, photo.id)

    return AigcDirectPublishResponse(
        photo_id=photo.id,
        status=photo.status,
        license=photo.license,
        source_work_id=source_photo.id if source_photo else None,
        message="已提交发布并进入合规审核队列",
    )


def _lineage_brief(photo: Photo, user_map: dict[str, User]) -> LineageWorkBrief:
    u = user_map.get(photo.uploader_id) if photo.uploader_id else None
    meta = photo.aigc_meta if isinstance(photo.aigc_meta, dict) else {}
    thumb = (
        direct_media_url(f"variants/{photo.id}_640.webp", content_type="image/webp")
        or direct_media_url(f"thumbnails/{photo.id}_thumb.jpg", content_type="image/jpeg")
        or f"/api/v1/photos/{photo.id}/image/thumbnail"
    )
    return LineageWorkBrief(
        id=photo.id,
        title=photo.title or photo.filename or "未命名作品",
        author=(u.display_name or u.username) if u else (photo.author or "视觉百花创作者"),
        author_username=u.username if u else None,
        license=photo.license,
        is_aigc=bool(photo.is_aigc),
        style_preset=str(meta.get("style_preset")) if meta.get("style_preset") else None,
        thumb_url=thumb,
        likes_count=int(photo.likes_count or 0),
        published_at=photo.published_at or photo.created_at,
    )


@lineage_router.get(
    "/{photo_id}/lineage",
    response_model=PhotoLineageResponse,
    summary="获取作品的原作 ↔ AI 二创衍生谱系",
)
async def get_photo_lineage(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
) -> PhotoLineageResponse:
    photo = await db.get(Photo, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="作品不存在")
    is_owner_or_admin = bool(
        current_user is not None
        and (
            current_user.id == photo.uploader_id
            or getattr(current_user, "role", None) in ("admin", "auditor")
        )
    )
    if (photo.status != "approved" or is_sensitive(photo)) and not is_owner_or_admin:
        raise HTTPException(status_code=404, detail="作品不存在")

    source_work_obj: Optional[Photo] = None
    meta = photo.aigc_meta if isinstance(photo.aigc_meta, dict) else {}
    src_id = meta.get("source_work_id")
    if isinstance(src_id, str) and src_id.strip():
        cand = await db.get(Photo, src_id.strip())
        if (
            cand is not None
            and cand.status == "approved"
            and (cand.privacy_level or "normal") != "sensitive"
        ):
            source_work_obj = cand

    # 查找所有公开的 AIGC 衍生作品（跨 SQLite & PG 兼容：只拉 approved AIGC 作品，量级轻）
    aigc_rows = (
        await db.execute(
            select(Photo)
            .where(
                Photo.is_aigc.is_(True),
                Photo.status == "approved",
                func.coalesce(Photo.privacy_level, "normal") != "sensitive",
                Photo.id != photo.id,
            )
            .order_by(func.coalesce(Photo.published_at, Photo.created_at).desc())
            .limit(200)
        )
    ).scalars().all()
    remixes_objs = [
        p
        for p in aigc_rows
        if isinstance(p.aigc_meta, dict) and p.aigc_meta.get("source_work_id") == photo.id
    ][:12]

    uid_set = {
        p.uploader_id
        for p in ([source_work_obj] if source_work_obj else []) + remixes_objs
        if p.uploader_id
    }
    user_map: dict[str, User] = {}
    if uid_set:
        users = (
            await db.execute(select(User).where(User.id.in_(list(uid_set))))
        ).scalars().all()
        user_map = {u.id: u for u in users}

    can_remix = bool(
        photo.status == "approved"
        and (photo.privacy_level or "normal") != "sensitive"
        and allows_remix(photo.license)
    )

    return PhotoLineageResponse(
        photo_id=photo.id,
        allows_remix=can_remix,
        source_work=_lineage_brief(source_work_obj, user_map) if source_work_obj else None,
        remixes=[_lineage_brief(p, user_map) for p in remixes_objs],
    )
