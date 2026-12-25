"""社区轻量互动接口：作品点赞、评论与回复、创作者关注。

隐私约定（AGENTS.md §5）：
- 评论作者与关注列表只暴露 ``username / display_name / avatar_url / buct_verified``，
  绝不暴露 ``student_id``、``full_name`` 或邮箱；
- 点赞计数采用原子 UPDATE，评论支持站内通知（跳过自赞/自评）。
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.endpoints.photos import can_access_portrait_photo
from app.core.deps import (
    get_current_active_user,
    get_db,
    get_optional_current_user,
    get_portrait_visibility,
    get_system_config,
)
from app.core.rate_limit import limiter
from app.models.community import PhotoComment, PhotoLike, UserFollow
from app.models.photo import Photo
from app.models.user import User
from app.services import privacy
from app.services.notification import notify_user

photo_community_router = APIRouter()
creator_community_router = APIRouter()

_comment_limiter = limiter
_action_limiter = limiter


# ── Schemas ───────────────────────────────────────────────────────────────

class LikeStateResponse(BaseModel):
    liked: bool = False
    likes_count: int = 0


class CommentAuthorBrief(BaseModel):
    username: Optional[str] = None
    display_name: str
    avatar_url: Optional[str] = None
    buct_verified: bool = False


class CommentItem(BaseModel):
    id: str
    photo_id: str
    parent_id: Optional[str] = None
    content: str
    created_at: datetime
    author: CommentAuthorBrief
    can_delete: bool = False


class CommentListResponse(BaseModel):
    items: List[CommentItem] = Field(default_factory=list)
    total: int = 0


class CommentCreateRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=500)
    parent_id: Optional[str] = Field(None, max_length=36)


class FollowStateResponse(BaseModel):
    following: bool = False
    followers_count: int = 0
    following_count: int = 0


# ── Helpers ───────────────────────────────────────────────────────────────

async def _get_accessible_photo(
    db: AsyncSession, photo_id: str, current_user: Optional[User]
) -> Photo:
    photo = (
        await db.execute(select(Photo).where(Photo.id == photo_id))
    ).scalar_one_or_none()
    if photo is None:
        raise HTTPException(status_code=404, detail="作品不存在")
    if photo.status != "approved":
        if current_user is None or (
            photo.uploader_id != current_user.id
            and current_user.role not in ("admin", "auditor")
        ):
            raise HTTPException(status_code=404, detail="作品不存在或尚未公开")
    if privacy.is_sensitive(photo):
        if current_user is None:
            raise HTTPException(status_code=404, detail="作品不存在")
        if not privacy.is_owner_or_reviewer(photo, current_user):
            portrait_visibility = await get_portrait_visibility(await get_system_config(db))
            if not await can_access_portrait_photo(db, current_user, portrait_visibility):
                raise HTTPException(status_code=404, detail="作品不存在")
    return photo


def _public_author(user: Optional[User]) -> CommentAuthorBrief:
    if user is None:
        return CommentAuthorBrief(display_name="已注销用户")
    return CommentAuthorBrief(
        username=user.username,
        display_name=user.display_name or user.username or "北化同学",
        avatar_url=f"/api/v1/user/avatar/{user.id}" if user.avatar_path else None,
        buct_verified=bool(user.buct_verified),
    )


# ── 作品点赞 ──────────────────────────────────────────────────────────────

@photo_community_router.get(
    "/{photo_id}/like",
    response_model=LikeStateResponse,
    summary="查询作品点赞数与当前用户点赞态",
)
async def get_photo_like_state(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    photo = await _get_accessible_photo(db, photo_id, current_user)
    liked = False
    if current_user is not None:
        row = (
            await db.execute(
                select(PhotoLike.id).where(
                    PhotoLike.user_id == current_user.id,
                    PhotoLike.photo_id == photo.id,
                )
            )
        ).scalar_one_or_none()
        liked = row is not None
    return LikeStateResponse(liked=liked, likes_count=int(photo.likes_count or 0))


@photo_community_router.post(
    "/{photo_id}/like",
    response_model=LikeStateResponse,
    summary="点赞作品（幂等 + 原子计数）",
)
@_action_limiter.limit("60/minute")
async def like_photo(
    photo_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await _get_accessible_photo(db, photo_id, current_user)
    user_id = current_user.id
    existing = (
        await db.execute(
            select(PhotoLike.id).where(
                PhotoLike.user_id == user_id,
                PhotoLike.photo_id == photo.id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        try:
            db.add(PhotoLike(user_id=user_id, photo_id=photo.id))
            await db.execute(
                update(Photo)
                .where(Photo.id == photo.id)
                .values(likes_count=func.coalesce(Photo.likes_count, 0) + 1)
            )
            if photo.uploader_id and photo.uploader_id != user_id:
                actor = current_user.display_name or current_user.username or "一位同学"
                await notify_user(
                    db,
                    user_id=photo.uploader_id,
                    title="收到新的点赞",
                    content=f"{actor} 赞了你的作品《{photo.title or '未命名作品'}》",
                    type="photo_liked",
                    related_id=photo.id,
                )
            await db.commit()
        except IntegrityError:
            await db.rollback()
            conflict = (
                await db.execute(
                    select(PhotoLike.id).where(
                        PhotoLike.user_id == user_id,
                        PhotoLike.photo_id == photo_id,
                    )
                )
            ).scalar_one_or_none()
            if conflict is None:
                raise
    count = (
        await db.execute(select(Photo.likes_count).where(Photo.id == photo_id))
    ).scalar_one_or_none()
    return LikeStateResponse(liked=True, likes_count=int(count or 0))


@photo_community_router.delete(
    "/{photo_id}/like",
    response_model=LikeStateResponse,
    summary="取消点赞（幂等 + 原子计数）",
)
@_action_limiter.limit("60/minute")
async def unlike_photo(
    photo_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await _get_accessible_photo(db, photo_id, current_user)
    deleted = await db.execute(
        delete(PhotoLike).where(
            PhotoLike.user_id == current_user.id,
            PhotoLike.photo_id == photo.id,
        )
    )
    if (deleted.rowcount or 0) > 0:
        await db.execute(
            update(Photo)
            .where(Photo.id == photo.id)
            .values(
                likes_count=case(
                    (func.coalesce(Photo.likes_count, 0) > 0, func.coalesce(Photo.likes_count, 0) - 1),
                    else_=0,
                )
            )
        )
        await db.commit()
    count = (
        await db.execute(select(Photo.likes_count).where(Photo.id == photo.id))
    ).scalar_one_or_none()
    return LikeStateResponse(liked=False, likes_count=int(count or 0))


# ── 作品评论 ──────────────────────────────────────────────────────────────

@photo_community_router.get(
    "/{photo_id}/comments",
    response_model=CommentListResponse,
    summary="获取作品评论列表",
)
async def list_photo_comments(
    photo_id: str,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0, le=2000),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    photo = await _get_accessible_photo(db, photo_id, current_user)
    where_clause = and_(PhotoComment.photo_id == photo.id, PhotoComment.status == "visible")
    total = (
        await db.execute(select(func.count(PhotoComment.id)).where(where_clause))
    ).scalar() or 0
    rows = (
        await db.execute(
            select(PhotoComment)
            .where(where_clause)
            .order_by(PhotoComment.created_at.asc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()

    user_ids = {row.user_id for row in rows if row.user_id}
    users_by_id: dict[str, User] = {}
    if user_ids:
        user_rows = (
            await db.execute(select(User).where(User.id.in_(user_ids)))
        ).scalars().all()
        users_by_id = {u.id: u for u in user_rows}

    is_mod = bool(current_user and current_user.role in ("admin", "auditor"))
    items = [
        CommentItem(
            id=row.id,
            photo_id=row.photo_id,
            parent_id=row.parent_id,
            content=row.content,
            created_at=row.created_at,
            author=_public_author(users_by_id.get(row.user_id)),
            can_delete=bool(
                current_user
                and (
                    is_mod
                    or row.user_id == current_user.id
                    or photo.uploader_id == current_user.id
                )
            ),
        )
        for row in rows
    ]
    return CommentListResponse(items=items, total=int(total))


@photo_community_router.post(
    "/{photo_id}/comments",
    response_model=CommentItem,
    status_code=status.HTTP_201_CREATED,
    summary="发表作品评论或回复",
)
@_comment_limiter.limit("20/minute")
async def create_photo_comment(
    photo_id: str,
    payload: CommentCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    photo = await _get_accessible_photo(db, photo_id, current_user)
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="评论内容不能为空")

    parent: Optional[PhotoComment] = None
    if payload.parent_id:
        parent = (
            await db.execute(
                select(PhotoComment).where(
                    PhotoComment.id == payload.parent_id,
                    PhotoComment.photo_id == photo.id,
                    PhotoComment.status == "visible",
                )
            )
        ).scalar_one_or_none()
        if parent is None:
            raise HTTPException(status_code=404, detail="回复的评论不存在")

    comment = PhotoComment(
        photo_id=photo.id,
        user_id=current_user.id,
        parent_id=parent.id if parent else None,
        content=content,
        status="visible",
    )
    db.add(comment)
    await db.flush()

    actor = current_user.display_name or current_user.username or "一位同学"
    notified: set[str] = {current_user.id}
    if parent and parent.user_id not in notified:
        await notify_user(
            db,
            user_id=parent.user_id,
            title="收到评论回复",
            content=f"{actor} 回复了你在《{photo.title or '未命名作品'}》下的评论：{content[:60]}",
            type="comment_replied",
            related_id=photo.id,
        )
        notified.add(parent.user_id)
    if photo.uploader_id and photo.uploader_id not in notified:
        await notify_user(
            db,
            user_id=photo.uploader_id,
            title="作品收到新评论",
            content=f"{actor} 评论了《{photo.title or '未命名作品'}》：{content[:60]}",
            type="photo_commented",
            related_id=photo.id,
        )

    await db.commit()
    await db.refresh(comment)
    return CommentItem(
        id=comment.id,
        photo_id=comment.photo_id,
        parent_id=comment.parent_id,
        content=comment.content,
        created_at=comment.created_at,
        author=_public_author(current_user),
        can_delete=True,
    )


@photo_community_router.delete(
    "/{photo_id}/comments/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除评论（评论作者 / 作品作者 / 管理员可用）",
)
async def delete_photo_comment(
    photo_id: str,
    comment_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    comment = (
        await db.execute(
            select(PhotoComment).where(
                PhotoComment.id == comment_id,
                PhotoComment.photo_id == photo_id,
                PhotoComment.status == "visible",
            )
        )
    ).scalar_one_or_none()
    if comment is None:
        raise HTTPException(status_code=404, detail="评论不存在")

    photo = (await db.execute(select(Photo).where(Photo.id == photo_id))).scalar_one_or_none()
    is_mod = current_user.role in ("admin", "auditor")
    is_photo_owner = bool(photo and photo.uploader_id == current_user.id)
    if comment.user_id != current_user.id and not is_photo_owner and not is_mod:
        raise HTTPException(status_code=403, detail="无权删除该评论")

    comment.status = "deleted"
    await db.commit()


# ── 创作者关注 ────────────────────────────────────────────────────────────

async def _resolve_creator_by_username(db: AsyncSession, username: str) -> User:
    user = (
        await db.execute(
            select(User).where(User.username == username, User.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="创作者不存在")
    return user


async def _follow_counts(db: AsyncSession, user_id: str) -> tuple[int, int]:
    followers = (
        await db.execute(
            select(func.count(UserFollow.id)).where(UserFollow.following_id == user_id)
        )
    ).scalar() or 0
    following = (
        await db.execute(
            select(func.count(UserFollow.id)).where(UserFollow.follower_id == user_id)
        )
    ).scalar() or 0
    return int(followers), int(following)


@creator_community_router.get(
    "/{username}/follow",
    response_model=FollowStateResponse,
    summary="查询创作者关注状态与粉丝数",
)
async def get_creator_follow_state(
    username: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_current_user),
):
    creator = await _resolve_creator_by_username(db, username)
    is_following = False
    if current_user is not None and current_user.id != creator.id:
        row = (
            await db.execute(
                select(UserFollow.id).where(
                    UserFollow.follower_id == current_user.id,
                    UserFollow.following_id == creator.id,
                )
            )
        ).scalar_one_or_none()
        is_following = row is not None
    followers, following = await _follow_counts(db, creator.id)
    return FollowStateResponse(
        following=is_following,
        followers_count=followers,
        following_count=following,
    )


@creator_community_router.post(
    "/{username}/follow",
    response_model=FollowStateResponse,
    summary="关注创作者",
)
@_action_limiter.limit("60/minute")
async def follow_creator(
    username: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    creator = await _resolve_creator_by_username(db, username)
    creator_id = creator.id
    user_id = current_user.id
    if creator_id == user_id:
        raise HTTPException(status_code=400, detail="不能关注自己")
    existing = (
        await db.execute(
            select(UserFollow.id).where(
                UserFollow.follower_id == user_id,
                UserFollow.following_id == creator_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        try:
            db.add(UserFollow(follower_id=user_id, following_id=creator_id))
            actor = current_user.display_name or current_user.username or "一位同学"
            await notify_user(
                db,
                user_id=creator_id,
                title="新增一位关注者",
                content=f"{actor} 关注了你的主页",
                type="user_followed",
                related_id=current_user.username or None,
            )
            await db.commit()
        except IntegrityError:
            await db.rollback()
            conflict = (
                await db.execute(
                    select(UserFollow.id).where(
                        UserFollow.follower_id == user_id,
                        UserFollow.following_id == creator_id,
                    )
                )
            ).scalar_one_or_none()
            if conflict is None:
                raise
    followers, following = await _follow_counts(db, creator_id)

    return FollowStateResponse(
        following=True,
        followers_count=followers,
        following_count=following,
    )


@creator_community_router.delete(
    "/{username}/follow",
    response_model=FollowStateResponse,
    summary="取消关注创作者",
)
@_action_limiter.limit("60/minute")
async def unfollow_creator(
    username: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    creator = await _resolve_creator_by_username(db, username)
    await db.execute(
        delete(UserFollow).where(
            UserFollow.follower_id == current_user.id,
            UserFollow.following_id == creator.id,
        )
    )
    await db.commit()
    followers, following = await _follow_counts(db, creator.id)
    return FollowStateResponse(
        following=False,
        followers_count=followers,
        following_count=following,
    )
