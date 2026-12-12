"""v1.3 C7：AI 摄影小助教端点（GET / POST /api/v1/photos/{photo_id}/critique）。"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_active_user, get_db, get_optional_current_user
from app.models.photo import Photo
from app.models.photo_critique import PhotoCritique
from app.models.user import User
from app.services.ai_client import AIError
from app.services.photo_coach import generate_photo_critique, get_cached_critique

logger = logging.getLogger(__name__)
router = APIRouter()
limiter = Limiter(key_func=get_remote_address)


class PhotoCritiqueResponse(BaseModel):
    photo_id: str
    cached: bool = True
    metrics: dict[str, Any] = Field(default_factory=dict)
    critique: dict[str, Any] = Field(default_factory=dict)
    model_id: Optional[str] = None
    updated_at: Optional[datetime] = None


def _can_view_photo_for_critique(photo: Photo, user: Optional[User]) -> bool:
    is_owner_or_admin = bool(
        user is not None
        and (
            user.id == photo.uploader_id
            or getattr(user, "role", None) in ("admin", "auditor")
        )
    )
    if photo.status != "approved" and not is_owner_or_admin:
        return False
    if (photo.privacy_level or "normal") == "sensitive" and not is_owner_or_admin:
        return False
    return True


def _serialize(row: PhotoCritique, *, cached: bool) -> PhotoCritiqueResponse:
    return PhotoCritiqueResponse(
        photo_id=row.photo_id,
        cached=cached,
        metrics=dict(row.metrics or {}),
        critique=dict(row.critique or {}),
        model_id=row.model_id,
        updated_at=row.updated_at,
    )


@router.get(
    "/photos/{photo_id}/critique",
    response_model=Optional[PhotoCritiqueResponse],
    summary="获取作品已缓存的 AI 摄影小助教点评",
)
async def get_photo_critique(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    photo = await db.get(Photo, photo_id)
    if photo is None or not _can_view_photo_for_critique(photo, current_user):
        raise HTTPException(status_code=404, detail="作品不存在或无权查看")
    row = await get_cached_critique(db, photo.id)
    if row is None:
        return None
    return _serialize(row, cached=True)


@router.post(
    "/photos/{photo_id}/critique",
    response_model=PhotoCritiqueResponse,
    summary="按需召唤 AI 摄影小助教点评作品（缓存优先，不重复扣费）",
)
@limiter.limit("6/minute")
async def create_photo_critique(
    photo_id: str,
    request: Request,
    force: bool = Query(False, description="仅作者或管理员可强制重新生成"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await db.get(Photo, photo_id)
    if photo is None or not _can_view_photo_for_critique(photo, current_user):
        raise HTTPException(status_code=404, detail="作品不存在或无权点评")

    if force and not (
        current_user.id == photo.uploader_id or current_user.role == "admin"
    ):
        force = False

    try:
        row, from_cache = await generate_photo_critique(
            db, photo, current_user, force=force
        )
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)
        ) from exc
    except AIError as exc:
        logger.warning("photo_coach AI error for photo=%s: %s", photo_id, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI 摄影小助教暂时忙碌，请稍后再试",
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return _serialize(row, cached=from_cache)
