"""v1.4 B5：主题征集与社区 L1 精选评审端点。

复用 ``collections`` 表（``kind='challenge'``）+ 新增的 ``challenge_starts_at`` /
``challenge_ends_at`` / ``challenge_rules`` 列：
- ``GET  /api/v1/challenges``：公开主题征集列表（进行中优先，附投稿数、封面、阶段）
- ``GET  /api/v1/challenges/{slug}?sort=popular|newest``：征集详情与按点赞/最新排序的参赛作品
- ``POST /api/v1/challenges/{slug}/submit``：作者将本人已通过/待审非敏感作品投稿到进行中的征集
- ``POST /api/v1/admin/challenges``：管理员创建主题征集
- ``POST /api/v1/admin/challenges/{slug}/promote/{photo_id}``：管理员一键将高赞优胜作品收入 L1 精选专题并通知作者
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_admin_user, get_current_active_user, get_db
from app.models.collection import Collection, CollectionPhoto
from app.models.photo import Photo
from app.models.user import User
from app.services.audit import log_audit
from app.services.notification import notify_user
from app.services.storage import direct_media_url

logger = logging.getLogger(__name__)
router = APIRouter()
admin_router = APIRouter()


def _phase_of(col: Collection, now: datetime) -> Literal["upcoming", "active", "ended"]:
    if col.challenge_starts_at and now < col.challenge_starts_at:
        return "upcoming"
    if col.challenge_ends_at and now > col.challenge_ends_at:
        return "ended"
    return "active"


def _slugify_challenge(title: str) -> str:
    ascii_part = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    suffix = uuid.uuid4().hex[:6]
    base = f"challenge-{ascii_part[:36]}-{suffix}" if ascii_part else f"challenge-{suffix}"
    return base[:80]


def _thumb_for(photo: Photo) -> str:
    return _thumb_for_id(photo.id)


def _thumb_for_id(photo_id: str) -> str:
    return (
        direct_media_url(f"variants/{photo_id}_640.webp", content_type="image/webp")
        or direct_media_url(f"thumbnails/{photo_id}_thumb.jpg", content_type="image/jpeg")
        or f"/api/v1/photos/{photo_id}/image/thumbnail"
    )


class ChallengeEntryOut(BaseModel):
    id: str
    title: str
    author: str
    author_username: Optional[str] = None
    author_buct_verified: bool = False
    is_aigc: bool = False
    aigc_label: Optional[str] = None
    license: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    aspect_ratio: Optional[float] = None
    thumb_url: str
    likes_count: int = 0
    views: int = 0
    published_at: Optional[datetime] = None


class ChallengeSummaryOut(BaseModel):
    id: str
    slug: str
    title: str
    subtitle: Optional[str] = None
    description: Optional[str] = None
    rules: Optional[str] = None
    phase: Literal["upcoming", "active", "ended"]
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    entry_count: int = 0
    cover_thumb_url: Optional[str] = None


class ChallengeDetailOut(ChallengeSummaryOut):
    entries: list[ChallengeEntryOut] = Field(default_factory=list)


class ChallengeSubmitRequest(BaseModel):
    photo_id: str = Field(..., min_length=8, max_length=36)


class ChallengeCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=120)
    subtitle: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = Field(None, max_length=2000)
    rules: Optional[str] = Field(None, max_length=2000)
    slug: Optional[str] = Field(None, max_length=80)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None


async def _load_challenge_entries(
    db: AsyncSession,
    collection_id: str,
    *,
    sort: str = "popular",
    limit: int = 60,
    skip: int = 0,
) -> list[ChallengeEntryOut]:
    stmt = (
        select(Photo)
        .join(CollectionPhoto, CollectionPhoto.photo_id == Photo.id)
        .where(
            CollectionPhoto.collection_id == collection_id,
            Photo.status == "approved",
            func.coalesce(Photo.privacy_level, "normal") != "sensitive",
        )
    )
    if sort == "newest":
        stmt = stmt.order_by(CollectionPhoto.added_at.desc())
    else:
        stmt = stmt.order_by(
            func.coalesce(Photo.likes_count, 0).desc(),
            func.coalesce(Photo.views, 0).desc(),
            CollectionPhoto.added_at.desc(),
        )
    photos = list((await db.execute(stmt.order_by(Photo.id).offset(skip).limit(limit))).scalars().all())
    if not photos:
        return []
    uids = list({p.uploader_id for p in photos if p.uploader_id})
    user_map: dict[str, User] = {}
    if uids:
        users = (await db.execute(select(User).where(User.id.in_(uids)))).scalars().all()
        user_map = {u.id: u for u in users}

    entries: list[ChallengeEntryOut] = []
    for p in photos:
        u = user_map.get(p.uploader_id) if p.uploader_id else None
        ar = round(p.width / p.height, 4) if (p.width and p.height) else None
        entries.append(
            ChallengeEntryOut(
                id=p.id,
                title=p.title or "未命名作品",
                author=(u.display_name or u.username if u else None) or "视觉百花创作者",
                author_username=u.username if u else None,
                author_buct_verified=bool(getattr(u, "buct_verified", False)) if u else False,
                is_aigc=bool(p.is_aigc),
                aigc_label=p.aigc_label,
                license=p.license,
                width=p.width,
                height=p.height,
                aspect_ratio=ar,
                thumb_url=_thumb_for(p),
                likes_count=int(p.likes_count or 0),
                views=int(p.views or 0),
                published_at=p.published_at or p.created_at,
            )
        )
    return entries


@router.get("", summary="公开主题征集列表")
async def list_challenges(db: AsyncSession = Depends(get_db)):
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

    now = datetime.utcnow()
    items: list[ChallengeSummaryOut] = []
    visible = (Photo.status == "approved", func.coalesce(Photo.privacy_level, "normal") != "sensitive")
    cid = CollectionPhoto.collection_id
    ranked = (
        select(
            cid.label("cid"), Photo.id.label("pid"),
            func.count().over(partition_by=cid).label("total"),
            func.row_number().over(
                partition_by=cid,
                order_by=(func.coalesce(Photo.likes_count, 0).desc(),
                          func.coalesce(Photo.views, 0).desc(), CollectionPhoto.added_at.desc(), Photo.id),
            ).label("rank"),
        )
        .join(Photo, Photo.id == CollectionPhoto.photo_id)
        .where(cid.in_([c.id for c in cols]), *visible)
        .subquery()
    )
    rows = await db.execute(select(ranked).where(ranked.c.rank == 1))
    summaries = {row.cid: (row.total, row.pid) for row in rows}
    ids = {c.cover_photo_id for c in cols if c.cover_photo_id}
    ids.update(pid for _, pid in summaries.values())
    covers = set(await db.scalars(select(Photo.id).where(Photo.id.in_(ids), *visible)))
    for col in cols:
        count, fallback = summaries.get(col.id, (0, None))
        cover_id = col.cover_photo_id if col.cover_photo_id in covers else fallback
        cover_url = _thumb_for_id(cover_id) if cover_id in covers else None

        items.append(
            ChallengeSummaryOut(
                id=col.id,
                slug=col.slug,
                title=col.title,
                subtitle=col.subtitle,
                description=col.description,
                rules=col.challenge_rules,
                phase=_phase_of(col, now),
                starts_at=col.challenge_starts_at,
                ends_at=col.challenge_ends_at,
                entry_count=count,
                cover_thumb_url=cover_url,
            )
        )

    # 进行中排最前，其次即将开始，最后已结束
    order_weight = {"active": 0, "upcoming": 1, "ended": 2}
    items.sort(key=lambda x: order_weight[x.phase])
    return {"items": items, "total": len(items)}


@router.get("/{slug}", response_model=ChallengeDetailOut, summary="主题征集详情与榜单")
async def get_challenge_detail(
    slug: str,
    sort: Literal["popular", "newest"] = Query("popular"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> ChallengeDetailOut:
    col = (
        await db.execute(
            select(Collection).where(
                Collection.slug == slug,
                Collection.kind == "challenge",
                Collection.status == "published",
                Collection.visibility == "public",
            )
        )
    ).scalars().first()
    if col is None:
        raise HTTPException(status_code=404, detail="主题征集不存在")

    now = datetime.utcnow()
    entry_count = await db.scalar(
        select(func.count()).select_from(CollectionPhoto).join(Photo, Photo.id == CollectionPhoto.photo_id)
        .where(CollectionPhoto.collection_id == col.id, Photo.status == "approved",
               func.coalesce(Photo.privacy_level, "normal") != "sensitive")
    )
    entries = await _load_challenge_entries(db, col.id, sort=sort, skip=skip, limit=limit)
    cover_url: Optional[str] = None
    if col.cover_photo_id:
        cp = await db.get(Photo, col.cover_photo_id)
        if cp is not None and cp.status == "approved" and cp.privacy_level != "sensitive":
            cover_url = _thumb_for(cp)
    if not cover_url and entries:
        cover_url = entries[0].thumb_url

    return ChallengeDetailOut(
        id=col.id,
        slug=col.slug,
        title=col.title,
        subtitle=col.subtitle,
        description=col.description,
        rules=col.challenge_rules,
        phase=_phase_of(col, now),
        starts_at=col.challenge_starts_at,
        ends_at=col.challenge_ends_at,
        entry_count=entry_count,
        cover_thumb_url=cover_url,
        entries=entries,
    )


@router.post("/{slug}/submit", summary="投稿参与本期主题征集")
async def submit_to_challenge(
    slug: str,
    payload: ChallengeSubmitRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    col = (
        await db.execute(
            select(Collection).where(
                Collection.slug == slug,
                Collection.kind == "challenge",
                Collection.status == "published",
                Collection.visibility == "public",
            )
        )
    ).scalars().first()
    if col is None:
        raise HTTPException(status_code=404, detail="主题征集不存在")

    now = datetime.utcnow()
    phase = _phase_of(col, now)
    if phase == "ended":
        raise HTTPException(status_code=400, detail="本期主题征集已截止投稿")
    if phase == "upcoming":
        raise HTTPException(status_code=400, detail="本期主题征集尚未开始")

    photo = await db.get(Photo, payload.photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="作品不存在")
    if photo.uploader_id != current_user.id and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="只能投稿自己的作品参与主题征集")
    if photo.status in {"rejected", "deleted"}:
        raise HTTPException(status_code=400, detail="被驳回或已删除的作品不能参与征集")
    if (photo.privacy_level or "normal") == "sensitive":
        raise HTTPException(status_code=400, detail="人像隐私保护作品暂不参与公开征集")

    existing = (
        await db.execute(
            select(CollectionPhoto).where(
                CollectionPhoto.collection_id == col.id,
                CollectionPhoto.photo_id == photo.id,
            )
        )
    ).scalars().first()
    if existing is not None:
        return {"ok": True, "added": False, "message": "该作品已在本期征集中"}

    max_pos = (
        await db.execute(
            select(func.coalesce(func.max(CollectionPhoto.position), -1)).where(
                CollectionPhoto.collection_id == col.id
            )
        )
    ).scalar_one()
    db.add(
        CollectionPhoto(
            collection_id=col.id,
            photo_id=photo.id,
            position=int(max_pos) + 1,
        )
    )
    await db.commit()
    return {"ok": True, "added": True, "message": "投稿成功！作品已加入本期征集"}


@admin_router.post("", response_model=ChallengeSummaryOut, status_code=status.HTTP_201_CREATED, summary="创建主题征集（管理员）")
async def create_challenge(
    payload: ChallengeCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin_user),
) -> ChallengeSummaryOut:
    if payload.starts_at and payload.ends_at and payload.ends_at <= payload.starts_at:
        raise HTTPException(status_code=400, detail="截止时间必须晚于开始时间")

    slug = (payload.slug or "").strip().lower() or _slugify_challenge(payload.title)
    if not re.match(r"^[a-z0-9][a-z0-9_-]{1,79}$", slug):
        raise HTTPException(status_code=400, detail="slug 仅支持小写字母、数字、下划线和连字符")
    dup = (await db.execute(select(Collection).where(Collection.slug == slug))).scalars().first()
    if dup is not None:
        raise HTTPException(status_code=409, detail="该 slug 已被占用")

    col = Collection(
        slug=slug,
        title=payload.title.strip(),
        subtitle=(payload.subtitle or "").strip() or None,
        description=(payload.description or "").strip() or None,
        challenge_rules=(payload.rules or "").strip() or None,
        challenge_starts_at=payload.starts_at,
        challenge_ends_at=payload.ends_at,
        kind="challenge",
        owner_id=admin.id,
        visibility="public",
        status="published",
        sort_order=0,
    )
    db.add(col)
    await db.flush()
    await log_audit(
        db,
        user_id=admin.id,
        action="challenge.create",
        resource_type="collection",
        resource_id=col.id,
        detail=f"创建主题征集：{col.title} ({col.slug})",
        request=request,
    )
    await db.commit()
    await db.refresh(col)
    return ChallengeSummaryOut(
        id=col.id,
        slug=col.slug,
        title=col.title,
        subtitle=col.subtitle,
        description=col.description,
        rules=col.challenge_rules,
        phase=_phase_of(col, datetime.utcnow()),
        starts_at=col.challenge_starts_at,
        ends_at=col.challenge_ends_at,
        entry_count=0,
        cover_thumb_url=None,
    )


@admin_router.post(
    "/{slug}/promote/{photo_id}",
    summary="管理员一键将征集优胜作品晋升为 L1 编辑精选",
)
async def promote_challenge_entry(
    slug: str,
    photo_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin_user),
):
    col = (
        await db.execute(
            select(Collection).where(Collection.slug == slug, Collection.kind == "challenge")
        )
    ).scalars().first()
    if col is None:
        raise HTTPException(status_code=404, detail="主题征集不存在")

    photo = await db.get(Photo, photo_id, with_for_update=True)
    if photo is None:
        raise HTTPException(status_code=404, detail="作品不存在")

    member = await db.scalar(select(CollectionPhoto.photo_id).where(
        CollectionPhoto.collection_id == col.id, CollectionPhoto.photo_id == photo.id
    ))
    if member and photo.status == "pending":
        raise HTTPException(400, "作品尚未通过审核，请先在审核队列完成终判后再晋升精选")
    if not member or photo.status != "approved" or photo.privacy_level == "sensitive":
        raise HTTPException(400, "仅可晋升本期征集中的可公开作品")

    # 确保存在 editorial 精选集（slug="featured-picks"）
    featured = (
        await db.execute(select(Collection).where(Collection.slug == "featured-picks"))
    ).scalars().first()
    if featured is None:
        featured = Collection(
            slug="featured-picks",
            title="社区精选 · L1 推荐",
            subtitle="由主题征集优胜与编辑部联合推选的校园佳作",
            description="收录每期主题征集的高赞优胜作品与校园高光瞬间。",
            kind="editorial",
            visibility="public",
            status="published",
            sort_order=-10,
        )
        db.add(featured)
        await db.flush()

    existing = (
        await db.execute(
            select(CollectionPhoto).where(
                CollectionPhoto.collection_id == featured.id,
                CollectionPhoto.photo_id == photo.id,
            )
        )
    ).scalars().first()
    added = False
    if existing is None:
        max_pos = (
            await db.execute(
                select(func.coalesce(func.max(CollectionPhoto.position), -1)).where(
                    CollectionPhoto.collection_id == featured.id
                )
            )
        ).scalar_one()
        db.add(
            CollectionPhoto(
                collection_id=featured.id,
                photo_id=photo.id,
                position=int(max_pos) + 1,
            )
        )
        added = True

    if photo.uploader_id:
        await notify_user(
            db,
            user_id=photo.uploader_id,
            title="恭喜！你的作品入选社区精选",
            content=f"你在主题征集「{col.title}」中的作品《{photo.title or '未命名'}》已被推荐至「{featured.title}」！",
            type="system",
            related_id=photo.id,
        )

    await log_audit(
        db,
        user_id=admin.id,
        action="challenge.promote",
        resource_type="photo",
        resource_id=photo.id,
        detail=f"从主题征集 {col.slug} 晋升作品至 {featured.slug}",
        request=request,
    )
    await db.commit()
    return {
        "ok": True,
        "added_to_featured": added,
        "featured_slug": featured.slug,
        "message": "已晋升为社区精选并通知作者",
    }
