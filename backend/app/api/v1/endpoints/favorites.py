"""
照片收藏 API 端点
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.community import _get_accessible_photo
from app.core.deps import get_current_active_user, get_db
from app.crud import favorite as fav_crud
from app.crud import photo as photo_crud
from app.models.user import User

router = APIRouter()


@router.post("/{photo_id}/favorite")
async def toggle_favorite(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """
    切换照片收藏状态

    - 如果未收藏，则收藏
    - 如果已收藏，则取消收藏
    """
    await _get_accessible_photo(db, photo_id, current_user)

    is_now_favorited = await fav_crud.toggle_favorite(db, current_user.id, photo_id)
    await db.commit()
    count = await fav_crud.get_photo_favorite_count(db, photo_id)

    return {
        "favorited": is_now_favorited,
        "favorite_count": count,
    }


@router.get("/{photo_id}/favorite")
async def get_favorite_status(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """获取照片收藏状态"""
    await _get_accessible_photo(db, photo_id, current_user)
    is_fav = await fav_crud.is_favorited(db, current_user.id, photo_id)

    count = await fav_crud.get_photo_favorite_count(db, photo_id)
    return {"favorited": is_fav, "favorite_count": count}


@router.get("/favorites/my")
async def get_my_favorites(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """获取我的收藏列表。

    返回 `items`（公开安全序列化的作品，可直接渲染卡片）与 `photo_ids`
    （兼容旧前端）。只含已发布（approved）作品，与 total 口径一致。
    """
    photo_ids, total = await fav_crud.get_user_favorites(
        db, current_user.id, skip=skip, limit=limit,
    )

    # 局部导入：serialize_photos 在 photos 端点内，避免模块级循环依赖
    from app.api.v1.endpoints.photos import serialize_photos

    photos = await photo_crud.get_photos_by_ids(db, photo_ids)
    photos = [photo for photo in photos if photo.status == "approved"]
    # 批量序列化（一次批查 tags/uploader）；sensitive 对非作者/审核员自动脱敏，
    # 与公开列表口径一致。
    items = await serialize_photos(db, photos, current_user=current_user)

    return {
        "items": items,
        "photo_ids": photo_ids,
        "total": total,
        "returned": len(items),
    }
