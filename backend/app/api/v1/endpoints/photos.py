"""
Photo API endpoints.
"""
import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.rate_limit import limiter
from app.core.deps import (
    get_current_admin_user,
    get_current_auditor_user,
    get_current_active_user,
    get_db,
    get_optional_current_user,
    get_optional_current_user_for_media,
    get_portrait_visibility,
)
from app.crud import permission as permission_crud
from app.crud import photo as photo_crud
from app.crud import tag as tag_crud
from app.models.ai_analysis import AIAnalysisTask
from app.models.appeal import PhotoAppeal
from app.models.photo import Photo
from app.models.system_config import PortraitVisibility
from app.models.upload_preflight import UploadPreflight
from app.models.user import User
from app.schemas.ai_analysis import AIAnalysisTaskCreate, AIAnalysisTaskResponse, AIApplyResponse
from app.schemas.appeal import AppealCreate, AppealReceipt, AppealResponse
from app.schemas.photo import (
    MySubmissionStats,
    PhotoListResponse,
    PhotoNeighborItem,
    PhotoNeighborsResponse,
    PhotoNavContext,
    PhotoResponse,
    PhotoUpdate,
    PhotoUploadResponse,
    SimilarPhotoItem,
    SimilarPhotosResponse,
)
from app.schemas.search import SearchInterpretRequest, SearchInterpretResponse
from app.schemas.taxonomy import PhotoClassificationUpdateSchema
from app.schemas.upload_preflight import UploadPreflightResponse
from app.services.ai_tasks import (
    apply_ai_analysis_task,
    create_ai_analysis_task,
    get_ai_task,
    get_latest_ai_task_for_photo,
)
from app.services.image_processing import VARIANT_LONG_EDGES, process_uploaded_image
from app.services.photo_assets import delete_photo_assets, variant_meta
from app.services.storage import direct_media_url
from app.services.runtime_settings import get_runtime_settings
from app.services.search_interpreter import get_search_interpreter
from app.services.storage import cleanup_staged_files, get_storage, stage_photo_upload
from app.services import privacy
from app.services import upload_preflight as preflight_service
from app.services.visual_similarity import find_similar_photos
from app.services.photo_navigation import get_neighbors
from starlette.concurrency import run_in_threadpool

from app.services.moderation_worker import enqueue_moderation
from app.services.task_dispatcher import dispatch_ai_analysis_task
from app.services.taxonomy import (
    delete_photo_classification,
    ensure_default_taxonomy,
    resolve_legacy_photo_classifications,
    serialize_classifications,
    set_photo_classifications,
)
from app.services.audit import log_audit
from app.services.curation import sync_photo_curation
from app.services.notification import notify_user as send_notification

settings = get_settings()

# 申诉与预审限流共用应用级 Limiter；申诉另有 pending 唯一约束兜底。


# 进程内上传处理信号量：每 worker 同时只处理 N 张原图（见 settings.UPLOAD_PROCESS_CONCURRENCY）。
# 懒创建是为了绑定当前事件循环（TestClient/uvicorn 都会调用）。
_upload_semaphores: Dict[int, asyncio.Semaphore] = {}
_preflight_semaphores: Dict[int, asyncio.Semaphore] = {}


def _get_upload_semaphore() -> asyncio.Semaphore:
    # 按事件循环隔离：uvicorn 只有一条循环，但测试里每个 TestClient 会建新循环，
    # 复用同一个 Semaphore 会报 "bound to a different event loop"。
    loop = asyncio.get_running_loop()
    sem = _upload_semaphores.get(id(loop))
    if sem is None:
        sem = asyncio.Semaphore(max(1, settings.UPLOAD_PROCESS_CONCURRENCY))
        _upload_semaphores[id(loop)] = sem
    return sem


def _get_preflight_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _preflight_semaphores.get(id(loop))
    if sem is None:
        sem = asyncio.Semaphore(max(1, settings.UPLOAD_PREFLIGHT_CONCURRENCY))
        _preflight_semaphores[id(loop)] = sem
    return sem


# 《人工智能生成合成内容标识办法》要求：AIGC 投稿必须显式声明并展示角标；
# 图生图/换脸类还需额外确认被摄者同意，且一律进 L2 前审。
AIGC_LABEL_TEXT = "AI 生成"

# AIGC 下载副本的扩展名按探测到的真实格式决定
_MIME_SUFFIX = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_AIGC_FACE_SWAP_KEYWORDS = (
    "换脸", "换头", "深伪", "深度伪造", "deep fake", "face-swap", "face swap", "faceswap", "deepfake", "人脸替换",
    "明星脸", "写真生成", "证件照生成", "脱衣", "nudify",
)
logger = logging.getLogger(__name__)

router = APIRouter()


class PhotoPrivacyUpdate(BaseModel):
    level: Literal["normal", "sensitive"]
    reason: str = Field(min_length=2, max_length=500)


def is_reviewer(user: Optional[User]) -> bool:
    return bool(user and user.role in ("admin", "auditor"))


async def can_access_portrait_photo(
    db: AsyncSession,
    current_user: Optional[User],
    portrait_visibility: str,
) -> bool:
    if portrait_visibility == PortraitVisibility.PUBLIC:
        return True
    if not current_user:
        return False
    if portrait_visibility == PortraitVisibility.LOGIN_REQUIRED:
        return True
    return await permission_crud.check_permission(db, current_user.id, "category", "Portrait", "view")


async def can_access_photo_publicly(
    db: AsyncSession,
    photo: Photo,
    current_user: Optional[User],
    portrait_visibility: str,
) -> bool:
    if photo.status != "approved":
        return False
    if photo.category != "Portrait" and not privacy.is_sensitive(photo):
        return True
    return await can_access_portrait_photo(db, current_user, portrait_visibility)


def _photo_free_tags(tags: list) -> list[str]:
    return [tag.name for tag in tags]


_META_PART_PATTERNS = (
    re.compile(r"^作者[:：]"),
    re.compile(r"^序号[:：]"),
    re.compile(r"^排名[:：]"),
    re.compile(r"^评分[:：]"),
    re.compile(r"^第[一二三四五六七八九十0-9]+届.*摄影大赛"),
    re.compile(r"^(风光类|纪实类|建筑楼宇|校区设施|自然生态|优秀奖|一等奖|二等奖|三等奖|网络人气奖)$"),
)


def _description_parts(description: str | None) -> list[str]:
    return [part.strip() for part in (description or "").split("|") if part.strip()]


def _clean_author(value: str | None) -> str:
    return re.sub(
        r"\s*(?:（教师）|（学生）|（宣传部）|\(教师\)|\(学生\)|\(宣传部\))\s*$",
        "",
        re.sub(r"[|].*$", "", re.sub(r"^作者[:：]\s*", "", value or "")),
    ).strip()


def _split_legacy_title_author(part: str) -> tuple[str, str] | None:
    match = re.match(r"^(.+?)\s*[-－—]\s*(.+)$", part)
    if not match:
        return None
    title = match.group(1).strip()
    author = _clean_author(match.group(2))
    if not title or not author:
        return None
    return title, author


def _parse_photo_title(description: str | None) -> str:
    for part in _description_parts(description):
        if any(pattern.search(part) for pattern in _META_PART_PATTERNS):
            continue
        legacy = _split_legacy_title_author(part)
        return (legacy[0] if legacy else re.sub(r"^作品名称[:：]\s*", "", part)).strip()
    return ""


def _parse_photo_author(description: str | None) -> str:
    parts = _description_parts(description)
    for part in parts:
        if re.match(r"^作者[:：]", part):
            return _clean_author(part)
    for part in parts:
        legacy = _split_legacy_title_author(part)
        if legacy:
            return legacy[1]
    return ""


# 公开响应 EXIF 白名单：只保留拍摄参数；GPS、作者/版权、描述类个人信息一律不出
_PUBLIC_EXIF_KEYS = frozenset({
    "Make", "Model", "LensMake", "LensModel", "FNumber", "ExposureTime",
    "ISOSpeedRatings", "PhotographicSensitivity", "FocalLength",
    "FocalLengthIn35mmFilm", "DateTimeOriginal", "CreateDate", "ColorSpace",
    "WhiteBalance", "Flash", "Orientation", "Software", "ImageWidth",
    "ImageHeight", "ExposureProgram", "ExposureBiasValue", "MeteringMode",
    "SceneCaptureType", "DigitalZoomRatio", "Contrast", "Saturation",
    "Sharpness", "ExifVersion",
})


def _sanitize_public_exif(exif_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """公开 EXIF 白名单过滤：剔除 GPS、真实姓名（Artist/Copyright）、UserComment 等。"""
    if not isinstance(exif_data, dict):
        return None
    safe: Dict[str, Any] = {}
    for key, value in exif_data.items():
        if key not in _PUBLIC_EXIF_KEYS or value in (None, "", [], {}):
            continue
        if isinstance(value, (str, int, float, bool)):
            safe[str(key)] = value
        elif isinstance(value, list) and len(value) <= 16 and all(
            isinstance(item, (str, int, float, bool)) for item in value
        ):
            safe[str(key)] = value
    return safe or None


def _internal_exif(photo: Photo, key: str) -> Optional[str]:
    """读取入库时写在 exif_data 里的内部展示字段（下划线前缀，不进公开 EXIF）。"""
    exif = photo.exif_data if isinstance(photo.exif_data, dict) else None
    if not exif:
        return None
    value = exif.get(key)
    return value if isinstance(value, str) and value else None


def _public_aigc_meta(photo: Photo) -> Optional[Dict[str, Any]]:
    """AIGC 生成信息对外子集：prompt 仅在作者勾选「公开提示词」时返回。"""
    meta = photo.aigc_meta if isinstance(photo.aigc_meta, dict) else None
    if not meta:
        return None
    safe: Dict[str, Any] = {}
    for key in ("model", "provider", "source_work_id", "face_swap", "declared_at"):
        value = meta.get(key)
        if value not in (None, "", [], {}):
            safe[key] = value
    if meta.get("prompt_public") and meta.get("prompt"):
        safe["prompt"] = meta["prompt"]
    return safe or None


_VARIANT_SIZES = (320, 640, 1080, 1600, 2400)


def _variant_meta(photo: Photo) -> Dict[str, Any]:
    """读取入库时写入 exif_data["_variants"] 的档位元信息（内部键，不进公开 EXIF）。"""
    return variant_meta(photo)


def _public_variants(photo: Photo, *, expires_in: Optional[int] = None) -> Optional[Dict[str, Dict[str, Any]]]:
    """响应式图各档 URL（同源相对路径，前端 <picture>/srcset 直接可用）。

    只出真实存在的档位（上传时记录在 exif_data["_variants"]），老照片没有该
    元信息则返回 None，前端退回 thumbnail/compressed 单图，行为不变。
    expires_in 由调用方按 privacy 分级传入（公开安全→长 TTL 稳定直链）。
    """
    meta = _variant_meta(photo)
    if not meta:
        return None
    out: Dict[str, Dict[str, Any]] = {}
    for size in sorted(meta, key=lambda key: int(key) if str(key).isdigit() else 0):
        info = meta[size] if isinstance(meta[size], dict) else {}
        url_base = f"/api/v1/photos/{photo.id}/image/variant/{size}"
        # 对象存储模式下直接内联预签名直链：浏览器可绕过「API 307 → 对象存储」
        # 的一次隧道往返（公网单张图 1–3 秒的感知延迟主要来自这一次往返）。
        webp_url = direct_media_url(
            f"variants/{photo.id}_{size}.webp", content_type="image/webp", expires_in=expires_in
        ) or f"{url_base}?format=webp"
        jpeg_url = direct_media_url(
            f"variants/{photo.id}_{size}.jpg", content_type="image/jpeg", expires_in=expires_in
        ) or f"{url_base}?format=jpeg"
        out[str(size)] = {
            "webp": webp_url,
            "jpeg": jpeg_url,
            "width": info.get("width"),
            "height": info.get("height"),
        }
    return out or None


def _photo_common_dict(photo: Photo, *, redact: bool = False) -> dict:
    """显式字段白名单（禁止 {**photo.__dict__}，避免泄漏内部/个人信息）。

    ``redact=True``（人像 sensitive 且访问者不是作者/审核员）时，所有媒体
    路径换成强模糊脱敏图，并去掉响应式变体（脱敏图只有一档 1600）。
    """
    use_redacted = bool(redact) and privacy.is_sensitive(photo)
    redacted_path = photo.redacted_path if use_redacted else None
    redacted_thumb = photo.redacted_thumb_path if use_redacted else None
    # 公开安全的展示图（normal 作品，或 sensitive 的脱敏图）用长 TTL 稳定直链，让浏览器
    # 跨跳转命中磁盘缓存；sensitive 非脱敏（作者/审核员视角 redact=False）保持短 TTL，
    # 绝不给非脱敏敏感图发长寿命直链。
    public_safe = (not privacy.is_sensitive(photo)) or use_redacted
    inline_ttl = None if public_safe else settings.S3_PRESIGN_EXPIRE_SECONDS
    return {
        "id": photo.id,
        "filename": photo.filename,
        "title": photo.title or _parse_photo_title(photo.description),
        "author": photo.author or _parse_photo_author(photo.description),
        "description": photo.description,
        "uploader_id": photo.uploader_id,
        "original_path": (redacted_path or "") if use_redacted else photo.original_path,
        "processed_path": redacted_path if use_redacted else photo.processed_path,
        "thumb_path": redacted_thumb if use_redacted else photo.thumb_path,
        "compressed_path": redacted_path if use_redacted else photo.compressed_path,
        "width": photo.width,
        "height": photo.height,
        "file_size": photo.file_size,
        "mime_type": photo.mime_type,
        "season": photo.season,
        "category": photo.category,
        "campus": photo.campus,
        "captured_at": photo.captured_at,
        "status": photo.status,
        "processing_status": photo.processing_status,
        "created_at": photo.created_at,
        "updated_at": photo.updated_at,
        # 开源协议、互动计数与 5 色灵感板
        "license": getattr(photo, "license", None),
        "license_info": _license_info(getattr(photo, "license", None)),
        "views": int(getattr(photo, "views", 0) or 0),
        "downloads": int(getattr(photo, "downloads", 0) or 0),
        "likes_count": int(getattr(photo, "likes_count", 0) or 0),
        "palette_colors": (
            list(getattr(photo, "palette_colors", None))
            if isinstance(getattr(photo, "palette_colors", None), list)
            else []
        ),
        # 首屏占位（内部存于 exif_data["_lqip"]，不随公开 EXIF 白名单泄漏）
        "lqip": _internal_exif(photo, "_lqip"),
        "lqip_color": _internal_exif(photo, "_lqip_color"),
        "blurhash": _internal_exif(photo, "_blurhash"),
        # 响应式图变体（上传时同步生成 5 档；老图为 None；脱敏展示时不出变体）
        "variants": None if use_redacted else _public_variants(photo, expires_in=inline_ttl),
        # AIGC 法定标识：显式角标所需字段（隐式 XMP 标识在 /download 写入）
        "is_aigc": bool(photo.is_aigc),
        "kind": "aigc" if photo.is_aigc else "photo",
        "aigc_label": photo.aigc_label,
        "aigc_meta": photo.aigc_meta if isinstance(photo.aigc_meta, dict) else None,
        "label_written": bool(photo.label_written),
        # 人像隐私分级：sensitive 作品对外只给脱敏图
        "privacy_level": photo.privacy_level or privacy.PRIVACY_NORMAL,
        "is_redacted": bool(use_redacted),
        "redacted_ready": privacy.has_redacted_media(photo) if privacy.is_sensitive(photo) else None,
        # 绝对媒体直链（仅对象存储模式）：非 None 时前端直接用它，省掉
        # 「同源 API → 307 → 对象存储」的隧道往返；None 表示回退同源路径。
        "thumb_url": direct_media_url(
            redacted_thumb if use_redacted else photo.thumb_path,
            content_type="image/jpeg",
            expires_in=inline_ttl,
        ),
        "compressed_url": direct_media_url(
            redacted_path if use_redacted else photo.compressed_path,
            content_type="image/jpeg",
            expires_in=inline_ttl,
        ),
        # 刻意不给原图直链：原图只保留在鉴权媒体端点（下载/查看原图时按需请求），
        # 既避免公开 JSON 里出现可离线保存的高清原图直链，也省掉每张约 350B 的签名串。
    }


def _license_info(code: Optional[str]) -> Optional[dict[str, Any]]:
    from app.services.licenses import license_detail
    return license_detail(code)


async def _uploader_public_info(
    db: AsyncSession, uploader_ids: Iterable[str | None]
) -> dict[str, tuple[Optional[str], bool, Optional[str]]]:
    """批量取公开用户名与北化认证状态：列表/相似接口一次查询，避免每张图 lookups。"""
    ids = {uid for uid in uploader_ids if uid}
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(User.id, User.username, User.buct_verified, User.display_name).where(
                User.id.in_(ids), User.is_active.is_(True)
            )
        )
    ).all()
    return {user_id: (username, bool(verified), name) for user_id, username, verified, name in rows}


async def _uploader_usernames(
    db: AsyncSession, uploader_ids: Iterable[str | None]
) -> dict[str, str]:
    info = await _uploader_public_info(db, uploader_ids)
    return {uid: uname for uid, (uname, _, _) in info.items() if uname}


async def serialize_photo(
    db: AsyncSession,
    photo: Photo,
    *,
    redact: bool = False,
    uploader_username: str | None = None,
    uploader_display_name: str | None = None,
    uploader_buct_verified: bool | None = None,
    free_tags: list[str] | None = None,
) -> PhotoResponse:
    """公开安全序列化：白名单字段 + EXIF 子集；不返回学号/真实姓名/GPS。

    free_tags 由列表调用方批量预取传入（避免 N+1）；缺省时单查（详情等单图场景）。
    """
    if free_tags is None:
        free_tags = _photo_free_tags(await photo_crud.get_photo_tags(db, photo.id))
    photo_dict = _photo_common_dict(photo, redact=redact)
    # 上传文件名与原图存储路径可能含私人信息。公开端只需稳定的作品编号。
    photo_dict["filename"] = f"{photo.id}{_MIME_SUFFIX.get(photo.mime_type, '')}"
    photo_dict["original_path"] = ""
    photo_dict["exif_data"] = _sanitize_public_exif(photo.exif_data)
    photo_dict["tags"] = free_tags
    photo_dict["free_tags"] = free_tags
    photo_dict["classifications"] = serialize_classifications(photo)
    photo_dict["aigc_meta"] = _public_aigc_meta(photo)
    photo_dict["label_written"] = None
    photo_dict["uploader_name"] = None
    photo_dict["uploader_student_id"] = None
    photo_dict["uploader_username"] = uploader_username
    if uploader_buct_verified is None and photo.uploader_id:
        info = await _uploader_public_info(db, [photo.uploader_id])
        uploader_username, verified, uploader_display_name = info.get(photo.uploader_id, (None, False, None))
        photo_dict["uploader_username"] = uploader_username
        photo_dict["uploader_buct_verified"] = verified
    else:
        photo_dict["uploader_buct_verified"] = bool(uploader_buct_verified)
    photo_dict["author"] = (uploader_display_name or "").strip() or uploader_username or "视觉百花创作者"
    # AI 画面描述：脱敏视角（匿名看 sensitive 作品）不返回，避免描述泄漏人物特征
    caption = None if redact else _internal_exif(photo, "_ai_caption")
    photo_dict["ai_caption"] = caption[:300] if isinstance(caption, str) else None
    return PhotoResponse(**photo_dict)


async def serialize_photos(
    db: AsyncSession,
    photos: List[Photo],
    *,
    current_user: Optional[User] = None,
) -> List[PhotoResponse]:
    """公开列表序列化：sensitive 作品对非作者/非审核员自动脱敏。"""
    info_map = await _uploader_public_info(db, (photo.uploader_id for photo in photos))
    tags_map = await photo_crud.get_tags_for_photos(db, [photo.id for photo in photos])
    out: List[PhotoResponse] = []
    for photo in photos:
        redact = privacy.should_redact_for_viewer(photo, current_user)
        uname, verified, name = info_map.get(photo.uploader_id, (None, False, None))
        out.append(
            await serialize_photo(
                db,
                photo,
                redact=redact,
                uploader_username=uname,
                uploader_display_name=name,
                uploader_buct_verified=verified,
                free_tags=tags_map.get(str(photo.id), []),
            )
        )
    return out


async def serialize_photo_admin(
    db: AsyncSession,
    photo: Photo,
    *,
    free_tags: Optional[List[str]] = None,
) -> PhotoResponse:
    """管理端 / 本人鉴权端序列化：完整 EXIF 与上传者身份，仅用于非公开端点。"""
    if free_tags is None:
        tags = await photo_crud.get_photo_tags(db, photo.id)
        free_tags = _photo_free_tags(tags)
    photo_dict = _photo_common_dict(photo)
    photo_dict["exif_data"] = photo.exif_data
    photo_dict["tags"] = free_tags
    photo_dict["free_tags"] = free_tags
    photo_dict["classifications"] = serialize_classifications(photo)
    uploader = getattr(photo, "uploader", None)
    photo_dict["uploader_name"] = getattr(uploader, "full_name", None)
    photo_dict["uploader_student_id"] = getattr(uploader, "student_id", None)
    return PhotoResponse(**photo_dict)


async def serialize_photos_admin(
    db: AsyncSession, photos: List[Photo], *, tags_map: dict[str, list[str]] | None = None
) -> List[PhotoResponse]:
    if tags_map is None:
        tags_map = await photo_crud.get_tags_for_photos(db, [photo.id for photo in photos])
    return [
        await serialize_photo_admin(db, photo, free_tags=tags_map.get(str(photo.id), []))
        for photo in photos
    ]


def _assert_sensitive_viewer(photo: Photo, current_user: Optional[User]) -> None:
    """sensitive 作品不向匿名访问者暴露任何媒体（含脱敏图）。"""
    if privacy.is_sensitive(photo) and current_user is None:
        raise HTTPException(status_code=404, detail="Photo not found")


async def _assert_photo_access(
    db: AsyncSession,
    photo: Photo,
    current_user: Optional[User],
    portrait_visibility: str,
) -> None:
    can_access = (
        is_reviewer(current_user)
        or (current_user and photo.uploader_id == current_user.id)
        or await can_access_photo_publicly(db, photo, current_user, portrait_visibility)
    )
    if not can_access:
        raise HTTPException(status_code=404, detail="Photo not found")


@router.get("/licenses", summary="获取平台支持的开源与作品授权协议清单")
async def get_supported_licenses():
    from app.services.licenses import list_licenses
    return {"items": list_licenses()}


class BatchLicenseRequest(BaseModel):
    license: str = Field(..., max_length=32, description="目标开源/授权协议代码，如 CC-BY-4.0")
    photo_ids: Optional[List[str]] = Field(None, max_length=200, description="指定作品 ID；留空则匹配本人全部未设协议的作品")
    only_unset: bool = Field(True, description="仅更新当前尚未设置协议的作品（防止误覆盖已手动设置的协议）")


@router.post("/batch-license", summary="作者一键批量为存量作品设置开源协议")
async def batch_set_my_photos_license(
    payload: BatchLicenseRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    from sqlalchemy import update as sa_update
    from app.services.licenses import normalize_license

    try:
        target_license = normalize_license(payload.license)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not target_license:
        raise HTTPException(status_code=400, detail="请指定有效的授权协议代码")

    conditions = [
        Photo.uploader_id == current_user.id,
        Photo.status != "deleted",
        Photo.aigc_meta["source_work_id"].as_string().is_(None),
    ]
    if payload.photo_ids:
        conditions.append(Photo.id.in_(payload.photo_ids))
    if payload.only_unset:
        conditions.append(Photo.license.is_(None))

    res = await db.execute(
        sa_update(Photo).where(*conditions).values(license=target_license)
    )
    await db.commit()
    updated = int(res.rowcount or 0)
    return {
        "ok": True,
        "updated": updated,
        "license": target_license,
        "message": f"已为 {updated} 件作品设置 {target_license} 协议",
    }


@router.get("/public", response_model=PhotoListResponse)
async def list_public_photos(
    scope: Literal["all", "campus", "picks"] = Query(default="all"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1),
    season: Optional[str] = None,
    category: Optional[str] = None,
    campus: Optional[str] = None,
    period: Optional[str] = None,
    license: Optional[str] = Query(None, description="授权协议筛选，如 CC0 / CC-BY-4.0 / CC-BY-SA-4.0"),
    open_only: bool = Query(False, description="仅展示开源 CC 协议作品"),
    kind: Optional[Literal["photo", "aigc"]] = Query(
        None, description="作品类型筛选；aigc 频道仅返回非敏感的 AI 生成作品"
    ),
    building: Optional[str] = None,
    landmark: Optional[str] = None,
    source_type: Optional[str] = None,
    facility: Optional[str] = None,
    landscape: Optional[str] = None,
    natural_phenomenon: Optional[str] = None,
    technique: Optional[str] = None,
    animal: Optional[str] = None,
    plant: Optional[str] = None,
    gallery_series: Optional[str] = None,
    gallery_year: Optional[str] = None,
    award_level: Optional[str] = None,
    photo_type: Optional[str] = None,
    documentary_topic: Optional[str] = None,
    search: Optional[str] = None,
    tag: Optional[str] = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    smart: bool = False,
    include_sensitive: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    limit = min(limit, 100)
    if sort_by not in ["created_at", "views", "published_at"]:
        sort_by = "created_at"
    if sort_order not in ["asc", "desc"]:
        sort_order = "desc"

    should_filter_portrait = False
    if portrait_visibility == PortraitVisibility.LOGIN_REQUIRED and not current_user:
        should_filter_portrait = True
    elif portrait_visibility == PortraitVisibility.AUTHORIZED_ONLY:
        if not current_user or not await can_access_portrait_photo(db, current_user, portrait_visibility):
            should_filter_portrait = True

    # 人像隐私：sensitive 作品默认不展示，只有显式 include_sensitive=true 且
    # 当前访问者达到 portrait_visibility 要求时才纳入（并且仍然只给脱敏图）。
    # 白名单用户（sensitive_access，管理员授予）默认纳入且看原图。
    # AIGC 频道是例外：kind=aigc 始终只列非敏感作品；详情与普通列表规则不变。
    show_sensitive = privacy.has_sensitive_access(current_user) and not should_filter_portrait
    if include_sensitive and current_user and not show_sensitive:
        if portrait_visibility == PortraitVisibility.PUBLIC:
            show_sensitive = True
        elif portrait_visibility == PortraitVisibility.LOGIN_REQUIRED:
            show_sensitive = current_user is not None
        else:  # AUTHORIZED_ONLY
            show_sensitive = bool(
                current_user
                and await can_access_portrait_photo(db, current_user, portrait_visibility)
            )

    interpretation = None
    search_interpretation_data = None

    if smart and search:
        runtime_settings = await get_runtime_settings(db)
        if runtime_settings.ai_search_enabled:
            interpreter = get_search_interpreter()
            interpretation = await interpreter.interpret(search, db)
            search_interpretation_data = {
                "facet_filters": interpretation.facet_filters,
                "keywords": interpretation.keywords,
                "original_query": interpretation.original_query,
                "method": interpretation.method,
                "confidence": interpretation.confidence,
                "explanation": interpretation.explanation,
            }
        else:
            smart = False

    photos, total = await photo_crud.get_photos(
        db,
        skip=skip,
        limit=limit,
        status="approved",
        season=season,
        category=category,
        campus=campus,
        period=period,
        license=license,
        open_only=open_only,
        building=building,
        landmark=landmark,
        source_type=source_type,
        facility=facility,
        landscape=landscape,
        natural_phenomenon=natural_phenomenon,
        technique=technique,
        animal=animal,
        plant=plant,
        gallery_series=gallery_series,
        gallery_year=gallery_year,
        award_level=award_level,
        photo_type=photo_type,
        documentary_topic=documentary_topic,
        search=search,
        tag=tag,
        kind=kind,
        scope=scope,
        exclude_categories=["Portrait"] if should_filter_portrait else None,
        exclude_sensitive=kind == "aigc" or not show_sensitive,
        require_redacted_sensitive=(
            show_sensitive
            and not privacy.has_sensitive_access(current_user)
            and not is_reviewer(current_user)
        ),
        sort_by=sort_by,
        sort_order=sort_order,
        interpretation=interpretation,
    )
    return PhotoListResponse(
        total=total,
        page=skip // limit + 1 if limit > 0 else 1,
        page_size=limit,
        items=await serialize_photos(db, photos, current_user=current_user),
        search_interpretation=search_interpretation_data,
    )


@router.post("/interpret-search", response_model=SearchInterpretResponse)
@limiter.limit("30/minute")
async def interpret_search(
    request: Request,
    payload: SearchInterpretRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    interpreter = get_search_interpreter()
    result = await interpreter.interpret(payload.query, db)
    return SearchInterpretResponse(
        facet_filters=result.facet_filters,
        keywords=result.keywords,
        original_query=result.original_query,
        method=result.method,
        confidence=result.confidence,
        explanation=result.explanation,
    )


@router.get("/public/{photo_id}", response_model=PhotoResponse)
async def get_public_photo(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    photo = await photo_crud.get_photo_with_tags(db, photo_id)
    if not photo or not await can_access_photo_publicly(db, photo, current_user, portrait_visibility):
        raise HTTPException(status_code=404, detail="Photo not found")
    # 人像隐私：匿名不展示 sensitive 作品；登录用户看脱敏图；作者/审核员看原图。
    if privacy.is_sensitive(photo):
        if current_user is None:
            raise HTTPException(status_code=404, detail="Photo not found")
        redact = privacy.should_redact_for_viewer(photo, current_user)
        if redact and not privacy.has_redacted_media(photo):
            raise HTTPException(status_code=404, detail="该作品的脱敏图暂不可用")
        return await serialize_photo(
            db, photo, redact=redact
        )
    return await serialize_photo(db, photo)


_PRIVATE_MEDIA = "private, no-store"


def _media_response(request: Request, photo: Photo, path: str) -> Response:
    # 默认私有；只有实际返回本地公开衍生图时才允许长缓存。
    # hybrid 下同一端点可能回退到冷存储，不能仅凭 URL 猜测是否签名跳转。
    response = get_storage().build_media_response(path, cache_control=_PRIVATE_MEDIA)
    if (
        response.status_code == 200
        and path != photo.original_path
        and photo.status == "approved"
        and photo.privacy_level == "normal"
        and "authorization" not in request.headers
        and "access_token" not in request.query_params
    ):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


@router.get("/{photo_id}/image/original")
async def get_photo_image(
    request: Request,
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user_for_media),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    await _assert_photo_access(db, photo, current_user, portrait_visibility)
    _assert_sensitive_viewer(photo, current_user)
    if privacy.should_redact_for_viewer(photo, current_user):
        raise HTTPException(
            status_code=403,
            detail="该作品含可识别人像，原图仅作者本人与管理员可查看",
        )
    return _media_response(request, photo, photo.original_path)


@router.get("/{photo_id}/image/thumbnail")
async def get_photo_thumbnail(
    request: Request,
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user_for_media),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    await _assert_photo_access(db, photo, current_user, portrait_visibility)
    _assert_sensitive_viewer(photo, current_user)
    # 人像隐私：非作者/非审核员只给脱敏缩略图（缺脱敏图则拒绝，不泄露原图）
    if privacy.should_redact_for_viewer(photo, current_user):
        redacted = photo.redacted_thumb_path or photo.redacted_path
        if not redacted:
            raise HTTPException(status_code=404, detail="该作品的脱敏图暂不可用")
        return _media_response(request, photo, redacted)
    # Fall back to original if no thumbnail exists
    path = photo.thumb_path or photo.original_path
    return _media_response(request, photo, path)


@router.get("/{photo_id}/image/compressed")
async def get_photo_compressed(
    request: Request,
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user_for_media),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    await _assert_photo_access(db, photo, current_user, portrait_visibility)
    _assert_sensitive_viewer(photo, current_user)
    if privacy.should_redact_for_viewer(photo, current_user):
        redacted = photo.redacted_path
        if not redacted:
            raise HTTPException(status_code=404, detail="该作品的脱敏图暂不可用")
        return _media_response(request, photo, redacted)
    # Fall back to original if no compressed version exists
    path = photo.compressed_path or photo.original_path
    return _media_response(request, photo, path)


@router.get("/{photo_id}/image/variant/{size}")
async def get_photo_variant(
    request: Request,
    photo_id: str,
    size: str,
    fmt: str = Query("webp", alias="format", pattern="^(webp|jpeg|jpg)$"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user_for_media),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    """响应式图：按档位返回 WebP（主用）或 JPEG（兜底）。

    档位不存在时（老图未生成变体）退回 thumbnail → compressed → 原图，
    保证前端 <picture> 永远拿得到一张图，且仍走 storage 的长缓存/预签名策略。
    """
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    await _assert_photo_access(db, photo, current_user, portrait_visibility)
    _assert_sensitive_viewer(photo, current_user)

    if privacy.should_redact_for_viewer(photo, current_user):
        redacted = photo.redacted_path
        if not redacted:
            raise HTTPException(status_code=404, detail="该作品的脱敏图暂不可用")
        return _media_response(request, photo, redacted)
    meta = _variant_meta(photo)
    if size.isdigit() and size in meta:
        ext = "webp" if fmt == "webp" else "jpg"
        return _media_response(request, photo, f"variants/{photo.id}_{size}.{ext}")

    # 老图兜底链：保证 200，不 404 打断页面渲染
    for fallback in (photo.thumb_path, photo.compressed_path, photo.original_path):
        if fallback:
            return _media_response(request, photo, fallback)
    raise HTTPException(status_code=404, detail="Media file not found")


async def _aigc_download_response(db: AsyncSession, photo: Photo) -> Response:
    """AIGC 作品下载：把隐式标识（XMP）写进返回的文件字节。

    不改库内原图（原图只读），下载的每个副本都带标识；JPEG / PNG / WebP 支持
    写入，未实现的格式（GIF 等）降级为原字节 + ``X-AIGC-Implicit-Label: unsupported-format``，
    由文档标注为已知限制。
    """
    import os
    import tempfile
    from urllib.parse import quote

    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask

    from app.services.aigc_labeling import build_xmp_packet, embed_aigc_label_to_file

    # 显式查一次公开身份，避免在 async 上下文里访问 photo.uploader lazy relationship。
    creator_row = (
        await db.execute(
            select(User.display_name, User.username).where(User.id == photo.uploader_id)
        )
    ).first()
    creator = None
    if creator_row is not None:
        creator = creator_row.display_name or creator_row.username
    packet = build_xmp_packet(photo, creator=creator or "视觉百花创作者").encode("utf-8")
    stem = photo.id
    headers: Dict[str, str] = {
        "Cache-Control": _PRIVATE_MEDIA,
        "X-AIGC-Label": "AIGC",
        "X-AIGC-Work-Id": str(photo.id),
    }

    def _stream_and_label() -> tuple[str, Optional[str], bool]:
        # S3 下载 + 流式 XMP 写入放线程池；峰值内存 <256KB，防止 512m 容器下载大图 OOM。
        fd, out_path = tempfile.mkstemp(prefix="sakura-aigc-", suffix=".bin")
        os.close(fd)
        try:
            with get_storage().local_copy(photo.original_path) as local_path:
                mime, written = embed_aigc_label_to_file(
                    local_path, out_path, photo.mime_type, packet
                )
                return out_path, mime, written
        except Exception:
            try:
                os.unlink(out_path)
            except OSError:
                pass
            raise

    out_path, actual_mime, label_written = await run_in_threadpool(_stream_and_label)
    if label_written:
        headers["X-AIGC-Implicit-Label"] = "xmp"
        if not photo.label_written:
            photo.label_written = True
            try:
                await db.commit()
            except Exception:  # 记账失败不影响下载本身
                await db.rollback()
                logger.warning("AIGC label_written 落库失败 photo=%s", photo.id)
    else:
        headers["X-AIGC-Implicit-Label"] = "unsupported-format"
    # 扩展名与 media_type 都按真实字节判断（上传时声明的 mime 可能是错的，
    # 例如浏览器把 PNG 报成 image/jpeg）
    suffix = _MIME_SUFFIX.get(actual_mime or "") or ".jpg"
    download_name = f"{stem}{suffix}"
    ascii_name = f"{photo.id}{suffix}"
    headers["Content-Disposition"] = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(download_name)}"
    )

    def _cleanup_temp(path: str) -> None:
        try:
            os.unlink(path)
        except OSError:
            pass

    return FileResponse(
        out_path,
        media_type=actual_mime or "application/octet-stream",
        headers=headers,
        background=BackgroundTask(_cleanup_temp, out_path),
    )


@router.get("/{photo_id}/download")
async def download_photo(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user_for_media),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    await _assert_photo_access(db, photo, current_user, portrait_visibility)
    _assert_sensitive_viewer(photo, current_user)
    if privacy.should_redact_for_viewer(photo, current_user):
        raise HTTPException(
            status_code=403,
            detail="该作品含可识别人像，原图下载仅作者本人与管理员可用",
        )
    # 原子自增下载计数（AGENTS.md §3），记账异常不阻塞下载
    try:
        from sqlalchemy import update as sa_update
        await db.execute(
            sa_update(Photo)
            .where(Photo.id == photo.id)
            .values(downloads=func.coalesce(Photo.downloads, 0) + 1)
        )
        await db.commit()
    except Exception:  # noqa: BLE001
        await db.rollback()
        logger.warning("downloads increment failed for photo=%s", photo.id)
    if photo.is_aigc:
        return await _aigc_download_response(db, photo)
    return get_storage().build_media_response(
        photo.original_path, download_name=f"{photo.id}{_MIME_SUFFIX.get(photo.mime_type, '')}",
        cache_control=_PRIVATE_MEDIA,
    )


@router.post("/preflight", response_model=UploadPreflightResponse)
@limiter.limit("60/10minute")
async def preflight_photo(
    request: Request,
    file: UploadFile = File(..., description="浏览器生成的小尺寸预览图"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """选图后生成可编辑建议；失败不阻断后续正式上传。"""
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="预审文件必须是图片")
    if not await preflight_service.enforce_user_limit(db, current_user.id):
        raise HTTPException(status_code=429, detail="预审请求较多，请稍后再试；也可以直接手工填写")

    now = datetime.utcnow()
    preflight = UploadPreflight(
        user_id=current_user.id,
        expires_at=now + timedelta(seconds=settings.UPLOAD_PREFLIGHT_TTL_SECONDS),
    )
    db.add(preflight)
    await preflight_service.cleanup_expired_preflights(db)
    data = await file.read(settings.UPLOAD_PREFLIGHT_MAX_BYTES + 1)
    await file.close()
    try:
        async with _get_preflight_semaphore():
            await preflight_service.run_preflight(db, preflight, data)
    except preflight_service.PreflightInputError as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.commit()
    return preflight_service.preflight_payload(preflight)


@router.post("/upload", response_model=PhotoUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_photo(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(..., description="Photo file to upload"),
    title: Optional[str] = Form(None, max_length=200),
    author: Optional[str] = Form(None, max_length=100),
    description: Optional[str] = Form(None, max_length=500),
    season: Optional[str] = Form(None),
    category: Optional[str] = Form(None),
    campus: Optional[str] = Form(None),
    classifications: Optional[str] = Form(None),
    enable_ai: bool = Form(True),
    preflight_id: Optional[str] = Form(None),
    tags: Optional[str] = Form(None),
    license: Optional[str] = Form(None, max_length=32, description="开源/授权协议代码"),
    # —— AIGC 法定标识：必须显式声明（不传即拒绝）——
    aigc_declared: Optional[bool] = Form(
        None, description="是否包含 AI 生成合成内容（必填：true/false）"
    ),
    aigc_model: Optional[str] = Form(None, max_length=100),
    aigc_provider: Optional[str] = Form(None, max_length=100),
    aigc_prompt: Optional[str] = Form(None, max_length=2000),
    aigc_prompt_public: bool = Form(False),
    aigc_source_work_id: Optional[str] = Form(None, max_length=36),
    aigc_face_swap: bool = Form(False),
    consent_confirmed: bool = Form(False, description="图生图/换脸类：已获得被摄者同意"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="File must be an image")
    if season and season not in ["Spring", "Summer", "Autumn", "Winter", "春季", "夏季", "秋季", "冬季"]:
        raise HTTPException(status_code=400, detail="Season must be a known legacy or taxonomy season")
    if category and category not in [
        "Landscape", "Portrait", "Activity", "Documentary",
        "风光", "风光类", "校园风光", "建筑楼宇", "校区设施",
        "纪实", "纪实类", "活动", "人文纪实", "自然生态", "人像",
    ]:
        raise HTTPException(status_code=400, detail="Category must be a known legacy category")

    # 授权协议规范化（可选；非法值 400）
    from app.services.licenses import normalize_license
    try:
        normalized_license = normalize_license(license)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # AIGC 声明强制校验（法规四件套之一：上传时强制声明）
    if aigc_declared is None:
        raise HTTPException(
            status_code=400,
            detail="投稿必须声明是否包含 AI 生成合成内容：请传 aigc_declared=true 或 false",
        )
    aigc_meta: Optional[dict] = None
    if aigc_declared:
        prompt_text = (aigc_prompt or "").lower()
        face_swap = bool(aigc_face_swap) or any(
            keyword in prompt_text for keyword in _AIGC_FACE_SWAP_KEYWORDS
        )
        img2img = bool(aigc_source_work_id)
        # 图生图 / 换脸类额外限制：必须确认已获得被摄者同意，且强制进 L2 前审
        if (face_swap or img2img) and not consent_confirmed:
            raise HTTPException(
                status_code=400,
                detail=(
                    "图生图 / 换脸类 AIGC 内容必须确认已获得被摄者书面同意"
                    "（consent_confirmed=true），并会在人工前审后发布"
                ),
            )
        aigc_meta = {
            "model": (aigc_model or "").strip() or None,
            "provider": (aigc_provider or "").strip() or None,
            "prompt": (aigc_prompt or "").strip() or None,
            "prompt_public": bool(aigc_prompt_public),
            "source_work_id": aigc_source_work_id or None,
            "face_swap": face_swap,
            "consent_confirmed": bool(consent_confirmed),
            "declared_at": datetime.utcnow().isoformat(timespec="seconds"),
        }
    else:
        if any([aigc_model, aigc_provider, aigc_prompt, aigc_source_work_id, aigc_face_swap, consent_confirmed]):
            raise HTTPException(
                status_code=400,
                detail="声明为非 AIGC 时不能提交 AI 生成信息（model/provider/prompt 等）",
            )

    parsed_classifications: dict[str, int | list[int]] = {}
    if classifications:
        try:
            parsed = json.loads(classifications)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="classifications must be valid JSON") from exc
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=400, detail="classifications must be a JSON object")
        parsed_classifications = parsed

    parsed_tags: list[str] | None = None
    if tags is not None:
        try:
            raw_tags = json.loads(tags)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="tags must be a JSON array") from exc
        if not isinstance(raw_tags, list):
            raise HTTPException(status_code=400, detail="tags must be a JSON array")
        parsed_tags = list(
            dict.fromkeys(
                item.strip()
                for item in raw_tags
                if isinstance(item, str) and item.strip()
            )
        )
        if len(parsed_tags) > 10 or any(len(item) > 20 for item in parsed_tags):
            raise HTTPException(status_code=400, detail="最多 10 个标签，每个标签不超过 20 字")

    staged_original_path = None
    staged_thumb_path = None
    upload_started = time.perf_counter()
    processing_ms = persist_ms = 0
    try:
        runtime_settings = await get_runtime_settings(db)
        photo_uuid, staged_original_path, original_filename, _ = await stage_photo_upload(file)
        # Pillow 解码 + 5 档 WebP/JPEG 变体 + LQIP 是纯 CPU 密集的同步调用，
        # 直接在 async 端点里跑会堵住整个事件循环（2c4g 上 workers=2，两个并发
        # 上传就能让全站 API 卡住数秒）。丢到线程池，事件循环继续服务其它请求。
        staged_variants_dir = None
        if settings.UPLOAD_GENERATE_VARIANTS:
            staged_variants_dir = str(Path(staged_original_path).parent / "variants")
        async with _get_upload_semaphore():
            processing_result = await run_in_threadpool(
                process_uploaded_image,
                staged_original_path,
                photo_uuid,
                output_dir=str(Path(staged_original_path).parent),
                variants_dir=staged_variants_dir,
            )
        staged_thumb_path = processing_result.get("thumb_path")
        staged_compressed_path = processing_result.get("compressed_path")
        processing_ms = int((time.perf_counter() - upload_started) * 1000)
        # S3 写入是网络阻塞调用（boto3），同样不能占住事件循环。
        stored_media = await run_in_threadpool(
            get_storage().persist_photo_files,
            photo_uuid,
            staged_original_path,
            staged_thumb_path,
            staged_compressed_path,
            processing_result.get("variants") or {},
        )
        persist_ms = int((time.perf_counter() - upload_started) * 1000) - processing_ms

        # 档位元信息（宽高/是否存在）记在 exif_data["_variants"]，公开响应只出 URL。
        stored_exif = dict(processing_result.get("exif_data") or {})
        variant_meta: Dict[str, Dict[str, Any]] = {
            str(size): {"width": info.get("width"), "height": info.get("height")}
            for size, info in (stored_media.variants or {}).items()
        }
        if variant_meta:
            stored_exif["_variants"] = variant_meta

        # 樱色光谱：按主色自动归入色卡（内部键，公开接口另出色卡元数据）
        spectrum_meta = processing_result.get("spectrum")
        if spectrum_meta:
            stored_exif["_spectrum"] = spectrum_meta

        processing_status = (
            "pending"
            if enable_ai and runtime_settings.ai_enabled and settings.MODERATION_ENABLED
            else "manual"
        )
        photo = await photo_crud.create_photo(
            db,
            {
                "id": photo_uuid,
                "filename": original_filename,
                "title": title,
                "author": author,
                "original_path": stored_media.original_path,
                "thumb_path": stored_media.thumb_path,
                "compressed_path": stored_media.compressed_path,
                "width": processing_result.get("width"),
                "height": processing_result.get("height"),
                "file_size": stored_media.file_size,
                "mime_type": processing_result.get("mime_type") or file.content_type,
                "exif_data": stored_exif,
                "captured_at": processing_result.get("captured_at"),
                "description": description,
                "season": season,
                "category": category,
                "campus": campus,
                "status": "pending",
                "processing_status": processing_status,
                "is_aigc": bool(aigc_declared),
                "aigc_label": AIGC_LABEL_TEXT if aigc_declared else None,
                "aigc_meta": aigc_meta,
                "label_written": False,
                "license": normalized_license,
                "palette_colors": processing_result.get("palette_colors") or None,
            },
            str(current_user.id),
        )
        await ensure_default_taxonomy(db)
        legacy_classifications = await resolve_legacy_photo_classifications(
            db,
            season=season,
            category=category,
            campus=campus,
        )
        taxonomy_updates: dict[str, int | list[int]] = {**legacy_classifications, **parsed_classifications}
        if taxonomy_updates:
            try:
                await set_photo_classifications(db, photo, taxonomy_updates)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            await db.commit()

        if parsed_tags is not None:
            tag_ids = []
            for tag_name in parsed_tags:
                tag = await tag_crud.get_or_create_tag(db, tag_name)
                tag_ids.append(tag.id)
            await photo_crud.add_tags_to_photo(db, photo.id, tag_ids)

        reusable_preflight = None
        if enable_ai and runtime_settings.ai_enabled and settings.MODERATION_ENABLED:
            reusable_preflight = await preflight_service.reusable_preflight(
                db,
                preflight_id,
                user_id=current_user.id,
                formal_dhash=processing_result.get("dhash"),
            )
            if reusable_preflight is not None:
                confirmed = dict(reusable_preflight.result or {})
                confirmed["title"] = photo.title
                confirmed["description"] = photo.description
                if parsed_tags is not None:
                    confirmed["tags"] = parsed_tags
                reusable_preflight.result = confirmed
                await preflight_service.consume_preflight(db, reusable_preflight, photo.id)

            # 审核是唯一的上传后 AI 分析入口；旧 AIAnalysisTask 保留给历史记录与管理端。
            try:
                await enqueue_moderation(
                    db,
                    background_tasks,
                    photo.id,
                    preflight_id=reusable_preflight.id if reusable_preflight else None,
                )
            except Exception:  # noqa: BLE001 - 审核属增强链路，不能回滚上传
                logger.warning("moderation enqueue failed: photo=%s", photo.id, exc_info=True)

        # 视觉向量：异步补 embedding（以图搜图 / 聚类用），失败不影响上传
        from app.services.embedding_client import embedding_enabled
        from app.services.photo_embedding import embed_photo_by_id

        if embedding_enabled():
            background_tasks.add_task(embed_photo_by_id, photo.id)

        logger.info(
            "upload completed photo=%s processing_ms=%d persist_ms=%d total_ms=%d preflight_reused=%s",
            photo.id,
            processing_ms,
            persist_ms,
            int((time.perf_counter() - upload_started) * 1000),
            reusable_preflight is not None,
        )
        return PhotoUploadResponse(
            id=photo.id,
            filename=photo.filename,
            title=photo.title,
            author=photo.author,
            original_path=photo.original_path,
            thumb_path=photo.thumb_path,
            width=photo.width,
            height=photo.height,
            status=photo.status,
            is_aigc=bool(photo.is_aigc),
            aigc_label=photo.aigc_label,
            message="Photo uploaded successfully",
        )
    except HTTPException:
        cleanup_staged_files(staged_original_path, staged_thumb_path)
        raise
    except Exception as exc:  # noqa: BLE001
        cleanup_staged_files(staged_original_path, staged_thumb_path)
        raise HTTPException(status_code=500, detail=f"Failed to upload photo: {exc}") from exc
    finally:
        # Clean up temp files on success too (S3 backend copies, doesn't move)
        if staged_original_path:
            cleanup_staged_files(staged_original_path, staged_thumb_path)


@router.get("", response_model=PhotoListResponse)
async def list_photos(
    skip: int = 0,
    limit: int = 20,
    status: Optional[str] = None,
    season: Optional[str] = None,
    category: Optional[str] = None,
    campus: Optional[str] = None,
    building: Optional[str] = None,
    landmark: Optional[str] = None,
    source_type: Optional[str] = None,
    facility: Optional[str] = None,
    landscape: Optional[str] = None,
    natural_phenomenon: Optional[str] = None,
    technique: Optional[str] = None,
    animal: Optional[str] = None,
    plant: Optional[str] = None,
    gallery_series: Optional[str] = None,
    gallery_year: Optional[str] = None,
    award_level: Optional[str] = None,
    photo_type: Optional[str] = None,
    documentary_topic: Optional[str] = None,
    search: Optional[str] = None,
    tag: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    limit = min(limit, 100)
    photos, total = await photo_crud.get_photos(
        db,
        skip=skip,
        limit=limit,
        status=status,
        season=season,
        category=category,
        campus=campus,
        building=building,
        landmark=landmark,
        source_type=source_type,
        facility=facility,
        landscape=landscape,
        natural_phenomenon=natural_phenomenon,
        technique=technique,
        animal=animal,
        plant=plant,
        gallery_series=gallery_series,
        gallery_year=gallery_year,
        award_level=award_level,
        photo_type=photo_type,
        documentary_topic=documentary_topic,
        search=search,
        tag=tag,
    )
    return PhotoListResponse(
        total=total,
        page=skip // limit + 1 if limit > 0 else 1,
        page_size=limit,
        items=await serialize_photos_admin(db, photos),
    )


@router.get("/my-submissions/stats", response_model=MySubmissionStats)
async def my_submissions_stats(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """作者工作台概览：按状态统计自己的投稿数，以及待受理的复核申请数。

    一次 GROUP BY + 一次 COUNT，避免前端为了统计卡再拉 4 次列表。
    """
    rows = await db.execute(
        select(Photo.status, func.count(Photo.id))
        .where(Photo.uploader_id == current_user.id)
        .group_by(Photo.status)
    )
    counts = {str(status or "unknown"): int(total) for status, total in rows.all()}
    pending_appeals = await db.scalar(
        select(func.count(PhotoAppeal.id))
        .join(Photo, Photo.id == PhotoAppeal.photo_id)
        .where(
            Photo.uploader_id == current_user.id,
            PhotoAppeal.status == "pending",
        )
    )
    return MySubmissionStats(
        total=sum(counts.values()),
        pending=counts.get("pending", 0),
        approved=counts.get("approved", 0),
        rejected=counts.get("rejected", 0),
        pending_appeal=int(pending_appeals or 0),
    )


@router.get("/my-submissions", response_model=PhotoListResponse)
async def list_my_submissions(
    skip: int = 0,
    limit: int = 20,
    status: Optional[str] = None,
    season: Optional[str] = None,
    category: Optional[str] = None,
    campus: Optional[str] = None,
    search: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    limit = min(limit, 100)
    photos, total = await photo_crud.get_photos(
        db,
        skip=skip,
        limit=limit,
        status=status,
        season=season,
        category=category,
        campus=campus,
        search=search,
        uploader_id=current_user.id,
    )
    return PhotoListResponse(
        total=total,
        page=skip // limit + 1 if limit > 0 else 1,
        page_size=limit,
        items=await serialize_photos_admin(db, photos),
    )


def _neighbor_item(photo: Photo) -> PhotoNeighborItem:
    """导航窗口里的紧凑项：只带胶片条需要的字段（不带 EXIF / 变体 / 标签）。"""
    ratio = None
    if photo.width and photo.height:
        ratio = round(float(photo.width) / float(photo.height), 4)
    exif = photo.exif_data if isinstance(photo.exif_data, dict) else {}
    return PhotoNeighborItem(
        id=photo.id,
        title=photo.title or _parse_photo_title(photo.description),
        width=photo.width,
        height=photo.height,
        aspect_ratio=ratio,
        is_aigc=bool(photo.is_aigc),
        aigc_label=photo.aigc_label,
        lqip_color=exif.get("_lqip_color"),
        thumb_url=direct_media_url(photo.thumb_path, content_type="image/jpeg")
        or f"/api/v1/photos/{photo.id}/image/thumbnail",
    )


@router.post(
    "/{photo_id}/appeal",
    response_model=AppealReceipt,
    status_code=status.HTTP_201_CREATED,
    summary="对被驳回的作品申请复核",
)
@limiter.limit("5/hour")
async def create_photo_appeal(
    photo_id: str,
    payload: AppealCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """作者本人对 status=rejected 的作品提交一次复核申请。

    - 只有作品作者可以申请（403）
    - 只有被驳回的作品可以申请（400）
    - 同一作品同时只允许一条 pending 申请（409）
    """
    photo = await db.get(Photo, photo_id)
    if not photo:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id:
        raise HTTPException(status_code=403, detail="只能对自己的作品申请复核")
    if photo.status != "rejected":
        raise HTTPException(status_code=400, detail="只有被驳回的作品可以申请复核")

    existing = (
        await db.execute(
            select(PhotoAppeal.id).where(
                PhotoAppeal.photo_id == photo_id,
                PhotoAppeal.status == "pending",
            )
        )
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="已有待处理的复核申请，请等待受理")

    appeal = PhotoAppeal(
        photo_id=photo_id,
        user_id=current_user.id,
        reason=payload.reason.strip(),
        status="pending",
    )
    db.add(appeal)
    await db.flush()
    await log_audit(
        db,
        user_id=current_user.id,
        action="appeal.create",
        resource_type="photo_appeal",
        resource_id=appeal.id,
        detail=json.dumps({"photo_id": photo_id}, ensure_ascii=False),
        request=request,
    )
    await db.commit()

    return AppealReceipt(
        ok=True,
        id=appeal.id,
        status=appeal.status,
        message="已提交复核申请，我们会在 3 个工作日内处理",
    )


@router.get(
    "/{photo_id}/appeal",
    response_model=Optional[AppealResponse],
    summary="查看自己对某张作品的复核申请",
)
async def get_photo_appeal(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """作者本人（或管理员）查看最近一条复核申请；没有则返回 null。"""
    photo = await db.get(Photo, photo_id)
    if not photo:
        raise HTTPException(status_code=404, detail="Photo not found")
    is_admin = current_user.role in ("admin", "auditor")
    if photo.uploader_id != current_user.id and not is_admin:
        raise HTTPException(status_code=403, detail="只能查看自己的复核申请")

    appeal = (
        await db.execute(
            select(PhotoAppeal)
            .where(PhotoAppeal.photo_id == photo_id)
            .order_by(PhotoAppeal.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if appeal is None:
        return None
    return AppealResponse(
        id=appeal.id,
        photo_id=appeal.photo_id,
        status=appeal.status,
        reason=appeal.reason,
        note=appeal.note,
        created_at=appeal.created_at,
        handled_at=appeal.handled_at,
    )


@router.get("/{photo_id}/neighbors", response_model=PhotoNeighborsResponse)
async def get_photo_neighbors(
    photo_id: str,
    context: Optional[str] = Query(
        None, description="浏览上下文：latest（默认）或 collection:<slug>"
    ),
    before: int = Query(5, ge=0, le=8, description="向前取几张（更早的相邻作品）"),
    after: int = Query(5, ge=0, le=8, description="向后取几张（更新的相邻作品）"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    """详情页「上一张 / 下一张」与灯箱胶片条。

    上下文两种：``latest``（全站最新流）与 ``collection:<slug>``（专题策展顺序，
    从专题页进入详情时使用）。作品本身不可访问时 404；候选只含已发布、非人像
    敏感作品，导航不会把待审 / 脱敏作品带出去。
    """
    photo = await photo_crud.get_photo_with_tags(db, photo_id)
    if not photo:
        raise HTTPException(status_code=404, detail="Photo not found")
    await _assert_photo_access(db, photo, current_user, portrait_visibility)
    _assert_sensitive_viewer(photo, current_user)

    nav = await get_neighbors(db, photo, context=context, before=before, after=after)
    return PhotoNeighborsResponse(
        context=PhotoNavContext(
            kind=nav.context.kind,
            slug=nav.context.slug,
            title=nav.context.title,
            position=nav.context.position,
            total=nav.context.total,
        ),
        items=[_neighbor_item(item) for item in nav.items],
        index=nav.index,
        prev=nav.prev_id,
        next=nav.next_id,
    )


@router.get("/{photo_id}/similar", response_model=SimilarPhotosResponse)
async def get_similar_photos(
    photo_id: str,
    limit: int = Query(8, ge=1, le=20, description="返回数量"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
    portrait_visibility: str = Depends(get_portrait_visibility),
):
    """视觉相似作品（dhash 感知哈希 + 光谱色卡 + 标签/季节/校区）。

    无向量库依赖：候选集为已发布且非人像敏感的公开作品，Python 内打分排序。
    目标作品本身不可公开访问时按「友好 404」处理（与 /public/{id} 一致）。
    """
    photo = await photo_crud.get_photo_with_tags(db, photo_id)
    if not photo or not await can_access_photo_publicly(
        db, photo, current_user, portrait_visibility
    ):
        raise HTTPException(status_code=404, detail="Photo not found")
    if privacy.is_sensitive(photo) and current_user is None:
        raise HTTPException(status_code=404, detail="Photo not found")

    hits = await find_similar_photos(db, photo, limit=limit)
    username_map = await _uploader_usernames(db, (hit.photo.uploader_id for hit in hits))
    tags_map = await photo_crud.get_tags_for_photos(db, [hit.photo.id for hit in hits])
    items: List[SimilarPhotoItem] = []
    for hit in hits:
        base = await serialize_photo(
            db,
            hit.photo,
            uploader_username=username_map.get(hit.photo.uploader_id),
            free_tags=tags_map.get(str(hit.photo.id), []),
        )
        items.append(
            SimilarPhotoItem.model_validate(
                {
                    **base.model_dump(),
                    "similarity": hit.score,
                    "reasons": list(hit.reasons),
                }
            )
        )
    return SimilarPhotosResponse(items=items, total=len(items))


@router.get("/{photo_id}", response_model=PhotoResponse)
async def get_photo(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await photo_crud.get_photo_with_tags(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if not is_reviewer(current_user) and photo.uploader_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized to access this photo")
    return await serialize_photo_admin(db, photo)


@router.post("/{photo_id}/privacy", response_model=PhotoResponse)
async def update_photo_privacy(
    photo_id: str,
    payload: PhotoPrivacyUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    """可逆的人像分层：标敏感不脱敏成功也不向匿名公开，恢复普通保留脱敏文件。"""
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    reason = payload.reason.strip()
    if len(reason) < 2:
        raise HTTPException(status_code=400, detail="请填写分级或恢复理由")

    if payload.level == "sensitive":
        await privacy.mark_photo_sensitive(db, photo, reason=f"admin.manual: {reason}")
    else:
        privacy.mark_photo_normal(photo, reason=f"admin.manual: {reason}")
    await sync_photo_curation(db, photo)
    await log_audit(
        db,
        user_id=current_user.id,
        action="photo.privacy",
        resource_type="photo",
        resource_id=photo.id,
        detail=json.dumps(
            {"level": payload.level, "reason": reason},
            ensure_ascii=False,
        ),
        request=request,
    )
    await db.commit()
    return await serialize_photo_admin(db, await photo_crud.get_photo_with_tags(db, photo_id))


@router.patch("/{photo_id}", response_model=PhotoResponse)
async def update_photo(
    photo_id: str,
    photo_update: PhotoUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await photo_crud.get_photo_with_tags(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id and not is_reviewer(current_user):
        raise HTTPException(status_code=403, detail="Not authorized to update this photo")
    if "status" in photo_update.model_fields_set:
        if not is_reviewer(current_user):
            raise HTTPException(403, "只有审核员可以修改审核状态")
        if photo_update.status not in {"pending", "approved", "rejected"}:
            raise HTTPException(400, "无效的审核状态")
    try:
        updated_photo = await photo_crud.update_photo(db, photo, photo_update)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    legacy_fields = {"season", "category", "campus"} & photo_update.model_fields_set
    if legacy_fields:
        await ensure_default_taxonomy(db)
        taxonomy_updates = await resolve_legacy_photo_classifications(
            db,
            season=updated_photo.season if "season" in legacy_fields else None,
            category=updated_photo.category if "category" in legacy_fields else None,
            campus=updated_photo.campus if "campus" in legacy_fields else None,
        )
        if "category" in legacy_fields and updated_photo.category in {"Portrait", "人像"}:
            await delete_photo_classification(db, updated_photo, "photo_type")
        if taxonomy_updates:
            await set_photo_classifications(db, updated_photo, taxonomy_updates)
        await db.commit()
    return await serialize_photo_admin(db, updated_photo)


@router.delete("/{photo_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_photo(
    photo_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Not authorized to delete this photo")
    storage = get_storage()
    removed_files = await run_in_threadpool(delete_photo_assets, storage, photo)
    # Log BEFORE delete — photo_crud.delete_photo internally calls db.commit()
    # which also commits the flushed audit log
    await log_audit(db, user_id=current_user.id, action="photo.delete",
                    resource_type="photo", resource_id=photo_id,
                    detail=f"删除照片: {photo.filename}（清理文件 {removed_files} 个）",
                    request=request)
    await photo_crud.delete_photo(db, photo)
    return None


@router.post("/{photo_id}/approve", response_model=PhotoResponse)
async def approve_photo(
    photo_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    photo.status = "approved"
    photo.published_at = datetime.utcnow()
    await log_audit(db, user_id=current_user.id, action="photo.approve",
                    resource_type="photo", resource_id=photo_id, request=request)
    # 通知上传者
    if photo.uploader_id and photo.uploader_id != current_user.id:
        await send_notification(db, user_id=photo.uploader_id, type="photo_approved",
                                title="您的照片已通过审核",
                                content=f"照片 {photo.filename} 已被审核通过并发布",
                                related_id=photo_id)
    await db.commit()
    await db.refresh(photo)
    return await serialize_photo_admin(db, await photo_crud.get_photo_with_tags(db, photo_id))


@router.post("/{photo_id}/reject", response_model=PhotoResponse)
async def reject_photo(
    photo_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    photo.status = "rejected"
    photo.published_at = None
    await log_audit(db, user_id=current_user.id, action="photo.reject",
                    resource_type="photo", resource_id=photo_id, request=request)
    # 通知上传者
    if photo.uploader_id and photo.uploader_id != current_user.id:
        await send_notification(db, user_id=photo.uploader_id, type="photo_rejected",
                                title="您的照片未通过审核",
                                content=f"照片 {photo.filename} 未通过审核",
                                related_id=photo_id)
    await db.commit()
    await db.refresh(photo)
    return await serialize_photo_admin(db, await photo_crud.get_photo_with_tags(db, photo_id))


@router.post("/batch-approve")
async def batch_approve_photos(
    photo_ids: List[str],
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    updated_count = 0
    for photo_id in photo_ids:
        photo = await photo_crud.get_photo(db, photo_id)
        if photo:
            photo.status = "approved"
            photo.published_at = datetime.utcnow()
            updated_count += 1
    await log_audit(db, user_id=current_user.id, action="photo.batch_approve",
                    resource_type="photo", detail=f"批量通过 {updated_count} 张照片", request=request)
    await db.commit()
    return {"message": f"Successfully approved {updated_count} photos", "updated_count": updated_count, "total_requested": len(photo_ids)}


@router.post("/batch-reject")
async def batch_reject_photos(
    photo_ids: List[str],
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    updated_count = 0
    for photo_id in photo_ids:
        photo = await photo_crud.get_photo(db, photo_id)
        if photo:
            photo.status = "rejected"
            photo.published_at = None
            updated_count += 1
    await log_audit(db, user_id=current_user.id, action="photo.batch_reject",
                    resource_type="photo", detail=f"批量拒绝 {updated_count} 张照片", request=request)
    await db.commit()
    return {"message": f"Successfully rejected {updated_count} photos", "updated_count": updated_count, "total_requested": len(photo_ids)}


@router.post("/batch-delete")
async def batch_delete_photos(
    photo_ids: List[str],
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Only administrators can delete photos in batch")
    storage = get_storage()
    deleted_count = 0
    for photo_id in photo_ids:
        photo = await photo_crud.get_photo(db, photo_id)
        if photo:
            # 与单张删除一致：原图/缩略图/压缩图/脱敏图/响应式变体全部清理
            await run_in_threadpool(delete_photo_assets, storage, photo)
            await photo_crud.delete_photo(db, photo)
            deleted_count += 1
    await log_audit(db, user_id=current_user.id, action="photo.batch_delete",
                    resource_type="photo",
                    detail=f"批量删除 {deleted_count} 张照片",
                    request=request)
    await db.commit()
    return {"message": f"Successfully deleted {deleted_count} photos", "deleted_count": deleted_count, "total_requested": len(photo_ids)}


@router.post("/{photo_id}/tags", response_model=PhotoResponse)
async def add_photo_tags(
    photo_id: str,
    tag_names: List[str],
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id and not is_reviewer(current_user):
        raise HTTPException(status_code=403, detail="Not authorized to update tags for this photo")
    tag_ids = []
    for tag_name in tag_names:
        tag = await tag_crud.get_or_create_tag(db, tag_name)
        tag_ids.append(tag.id)
    await photo_crud.add_tags_to_photo(db, photo_id, tag_ids)
    from app.services.search_index import refresh_search_document

    await refresh_search_document(db, photo)
    await db.commit()
    return await serialize_photo_admin(db, await photo_crud.get_photo_with_tags(db, photo_id))


@router.delete("/{photo_id}/tags/{tag_id}", response_model=PhotoResponse)
async def remove_photo_tag(
    photo_id: str,
    tag_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id and not is_reviewer(current_user):
        raise HTTPException(status_code=403, detail="Not authorized to update tags for this photo")

    from app.models.tag import PhotoTag

    await db.execute(
        PhotoTag.__table__.delete().where(
            PhotoTag.photo_id == photo_id,
            PhotoTag.tag_id == tag_id,
        )
    )
    await db.commit()
    tag = await tag_crud.get_tag(db, tag_id)
    if tag and tag.usage_count > 0:
        tag.usage_count -= 1
        await db.commit()
    from app.services.search_index import refresh_search_document

    await refresh_search_document(db, photo)
    await db.commit()
    return await serialize_photo_admin(db, await photo_crud.get_photo_with_tags(db, photo_id))


@router.put("/{photo_id}/classifications", response_model=PhotoResponse)
async def update_photo_classifications(
    photo_id: str,
    body: "PhotoClassificationUpdateSchema",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Batch update photo classifications. Accepts { facet_key: node_id } mapping."""
    photo = await photo_crud.get_photo_with_tags(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id and not is_reviewer(current_user):
        raise HTTPException(status_code=403, detail="Not authorized to update this photo")

    from app.services.taxonomy import set_photo_classifications

    try:
        await set_photo_classifications(db, photo, body.classifications)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    await db.commit()
    return await serialize_photo_admin(db, await photo_crud.get_photo_with_tags(db, photo_id))


@router.delete("/{photo_id}/classifications/{facet_key}", response_model=PhotoResponse)
async def remove_photo_classification(
    photo_id: str,
    facet_key: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Remove a single classification from a photo by facet key."""
    photo = await photo_crud.get_photo_with_tags(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id and not is_reviewer(current_user):
        raise HTTPException(status_code=403, detail="Not authorized to update this photo")

    from app.services.taxonomy import delete_photo_classification

    await delete_photo_classification(db, photo, facet_key)
    await db.commit()
    return await serialize_photo_admin(db, await photo_crud.get_photo_with_tags(db, photo_id))


@router.post("/{photo_id}/classifications", response_model=PhotoResponse)
async def update_photo_classifications_post(
    photo_id: str,
    body: "PhotoClassificationUpdateSchema",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """POST alternative for updating photo classifications (workaround for proxy filtering)."""
    return await update_photo_classifications(photo_id, body, db, current_user)


@router.post("/{photo_id}/classifications/{facet_key}/remove", response_model=PhotoResponse)
async def remove_photo_classification_post(
    photo_id: str,
    facet_key: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """POST alternative for removing a photo classification (workaround for proxy filtering)."""
    return await remove_photo_classification(photo_id, facet_key, db, current_user)


@router.post("/{photo_id}/ai-analysis", response_model=AIAnalysisTaskResponse, status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("10/minute")
async def create_photo_ai_analysis(
    request: Request,
    photo_id: str,
    payload: AIAnalysisTaskCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id and not is_reviewer(current_user):
        raise HTTPException(status_code=403, detail="Not authorized to analyze this photo")

    existing = await get_latest_ai_task_for_photo(db, photo_id)
    if existing and existing.status in {"pending", "processing"} and not payload.force:
        return AIAnalysisTaskResponse.model_validate(existing)
    if existing and existing.status in {"completed", "applied"} and not payload.force:
        return AIAnalysisTaskResponse.model_validate(existing)

    runtime_settings = await get_runtime_settings(db)
    task = await create_ai_analysis_task(
        db,
        photo=photo,
        requested_by_id=current_user.id,
        provider=runtime_settings.ai_provider,
        model_id=runtime_settings.ai_model_id,
    )
    dispatch_ai_analysis_task(background_tasks, task.id)
    return AIAnalysisTaskResponse.model_validate(task)


class BatchAIAnalysisRequest(BaseModel):
    processing_status: str = Field(default="pending", description="Filter by processing_status")
    category: Optional[str] = Field(default=None, description="Filter by category")
    created_after: Optional[datetime] = Field(default=None, description="Filter photos created after this timestamp")
    max_count: int = Field(default=50, ge=1, le=100, description="Max number of AI tasks to create")
    prompt_version: str = Field(default="v4", description="Prompt version to use (v3, v4)")
    force: bool = Field(default=False, description="Force re-analysis even if task exists (for prompt upgrade)")
    apply_auto: bool = Field(default=False, description="Auto-apply results with confidence >= 0.7")


class BatchAIAnalysisResponse(BaseModel):
    tasks_created: int
    photos_scanned: int
    photos_matched: int
    photos_skipped_no_path: int
    photos_skipped_has_task: int
    filters_applied: dict


@router.post("/batch-ai-analysis", response_model=BatchAIAnalysisResponse)
async def batch_ai_analysis(
    payload: BatchAIAnalysisRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_admin_user),
):
    """Admin-only: trigger AI analysis for multiple photos in batch."""
    conditions = [Photo.original_path.isnot(None), Photo.original_path != ""]
    if payload.processing_status:
        conditions.append(Photo.processing_status == payload.processing_status)
    if payload.category:
        conditions.append(Photo.category == payload.category)
    if payload.created_after:
        conditions.append(Photo.created_at >= payload.created_after)

    result = await db.execute(
        select(Photo).where(and_(*conditions)).limit(payload.max_count * 3)
    )
    photos = result.scalars().all()

    photos_scanned = len(photos)
    photos_skipped_no_path = 0
    photos_skipped_has_task = 0
    tasks_created = 0

    runtime_settings = await get_runtime_settings(db)

    for photo in photos:
        if not photo.original_path:
            photos_skipped_no_path += 1
            continue

        existing = await get_latest_ai_task_for_photo(db, photo.id)
        if not payload.force and existing and existing.status in {"pending", "processing", "completed", "applied"}:
            photos_skipped_has_task += 1
            continue

        task = await create_ai_analysis_task(
            db,
            photo=photo,
            requested_by_id=current_user.id,
            provider=runtime_settings.ai_provider,
            model_id=runtime_settings.ai_model_id,
        )
        dispatch_ai_analysis_task(background_tasks, task.id)
        tasks_created += 1

        if tasks_created >= payload.max_count:
            break

    return BatchAIAnalysisResponse(
        tasks_created=tasks_created,
        photos_scanned=photos_scanned,
        photos_matched=tasks_created,
        photos_skipped_no_path=photos_skipped_no_path,
        photos_skipped_has_task=photos_skipped_has_task,
        filters_applied={
            "processing_status": payload.processing_status,
            "category": payload.category,
            "created_after": payload.created_after.isoformat() if payload.created_after else None,
        },
    )


@router.get("/{photo_id}/ai-analysis", response_model=Optional[AIAnalysisTaskResponse])
async def get_photo_ai_analysis(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await photo_crud.get_photo(db, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    if photo.uploader_id != current_user.id and not is_reviewer(current_user):
        raise HTTPException(status_code=403, detail="Not authorized to access this photo")
    task = await get_latest_ai_task_for_photo(db, photo_id)
    return AIAnalysisTaskResponse.model_validate(task) if task else None


@router.post("/{photo_id}/ai-analysis/{task_id}/apply", response_model=AIApplyResponse)
async def apply_photo_ai_analysis(
    photo_id: str,
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    task = await get_ai_task(db, task_id)
    if task is None or task.photo_id != photo_id:
        raise HTTPException(status_code=404, detail="AI task not found")
    unresolved = await apply_ai_analysis_task(db, task, current_user.id)
    return AIApplyResponse(applied=True, task=AIAnalysisTaskResponse.model_validate(task), unresolved_classifications=unresolved)


@router.post("/{photo_id}/ai-analysis/{task_id}/ignore", response_model=AIAnalysisTaskResponse)
async def ignore_photo_ai_analysis(
    photo_id: str,
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    task = await get_ai_task(db, task_id)
    if task is None or task.photo_id != photo_id:
        raise HTTPException(status_code=404, detail="AI task not found")
    task.status = "ignored"
    task.reviewed_by_id = current_user.id
    task.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(task)
    return AIAnalysisTaskResponse.model_validate(task)
