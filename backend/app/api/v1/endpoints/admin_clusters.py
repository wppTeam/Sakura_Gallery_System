"""后台聚类浏览与 agent 驱动草稿专题（admin）。

- GET  /admin/clusters：最近一次聚类的簇列表（规模 / 典型封面 / 高频标签）
- GET  /admin/clusters/{cid}/photos：簇内作品（按到簇心距离排序，最典型在前）
- POST /admin/clusters/{cid}/proposal：agent 从簇内挑图并生成标题/引言，**只出提案不落库**
- POST /admin/clusters/{cid}/create-collection：管理员确认后创建 editorial 专题（默认草稿）

聚类数据由 scripts/cluster_photos.py 离线产出；提案复用 curation_assistant
的目录行 / 解析工具，模型不可用时 503，绝不自动发布。
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_admin_user, get_db
from app.models.collection import Collection, CollectionPhoto
from app.models.photo import Photo
from app.models.photo_cluster import PhotoCluster
from app.models.tag import PhotoTag, Tag
from app.models.user import User
from app.services.ai_client import AIError, chat_json
from app.services.curation_assistant import (
    MAX_DESCRIPTION_CHARS,
    MAX_SUBTITLE_CHARS,
    MAX_TITLE_CHARS,
    _catalog_line,
    _clip,
    _normalize_picks,
)
from app.services.audit import log_audit
from app.crud import photo as photo_crud
from app.api.v1.endpoints.photos import serialize_photos_admin

router = APIRouter()
limiter = Limiter(key_func=get_remote_address)

MAX_PROPOSAL_CANDIDATES = 60
MAX_CREATE_PHOTOS = 100

_CLUSTER_SYSTEM_PROMPT = """你是「视觉百花」（北化学生创作共享站）的策展助理。给你一组\
经视觉向量聚类得到的相似作品（画面内容 / 色调 / 构图接近），请把它们策展成一个有主题的专题。

硬性要求：
1. 只能从给定候选里挑，用候选项开头的编号（如 P03）引用，禁止编造编号。
2. 3–24 张；簇内作品虽相似但质量参差，挑画面完整、有表达力的，剔除明显敷衍的。
3. 顺序按观展节奏排：起势 → 展开 → 收束。
4. 标题要有画面感、点出这组作品的共同主题（避免「校园风景」「相似作品」这类空泛词）；\
副标题一句氛围；简介 2–3 句。
5. 只输出 JSON，不要 markdown、不要解释。字段：
{
  "title": "≤20 字",
  "subtitle": "≤30 字",
  "description": "≤120 字，2–3 句",
  "picks": [{"ref": "P01", "reason": "≤30 字，说明这张为什么适合"}],
  "note": "≤40 字；没有合适作品时说明原因，否则可空"
}"""


def _public_members_query(cluster_id: int):
    return (
        select(Photo, PhotoCluster.distance)
        .join(PhotoCluster, PhotoCluster.photo_id == Photo.id)
        .where(
            PhotoCluster.cluster_id == cluster_id,
            Photo.status == "approved",
            func.coalesce(Photo.privacy_level, "normal") != "sensitive",
        )
        .options(*photo_crud._photo_with_relations())
        .order_by(PhotoCluster.distance.asc())
    )


@router.get("/clusters", summary="聚类浏览")
async def list_clusters(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(get_current_admin_user),
):
    rows = (
        await db.execute(
            select(PhotoCluster, Photo)
            .join(Photo, Photo.id == PhotoCluster.photo_id)
            .where(
                Photo.status == "approved",
                func.coalesce(Photo.privacy_level, "normal") != "sensitive",
            )
            .options(*photo_crud._photo_with_relations())
            .order_by(PhotoCluster.cluster_id, PhotoCluster.distance)
        )
    ).all()
    if not rows:
        return {"clusters": [], "total_photos": 0, "model": None}

    groups: dict[int, list[tuple[PhotoCluster, Photo]]] = {}
    for assignment, photo in rows:
        groups.setdefault(assignment.cluster_id, []).append((assignment, photo))

    all_ids = [str(photo.id) for _, photo in rows]
    tag_rows = (
        await db.execute(
            select(PhotoTag.photo_id, Tag.name)
            .join(Tag, Tag.id == PhotoTag.tag_id)
            .where(PhotoTag.photo_id.in_(all_ids))
        )
    ).all()
    tags_by_photo: dict[str, list[str]] = {}
    for photo_id, name in tag_rows:
        if name:
            tags_by_photo.setdefault(str(photo_id), []).append(name)

    clusters = []
    for cluster_id in sorted(groups):
        members = groups[cluster_id]
        covers = [photo for _, photo in members[:4]]
        tag_counter: Counter = Counter()
        for _, photo in members:
            tag_counter.update(tags_by_photo.get(str(photo.id), []))
        clusters.append({
            "cluster_id": cluster_id,
            "size": len(members),
            "covers": await serialize_photos_admin(db, covers),
            "top_tags": [name for name, _ in tag_counter.most_common(4)],
        })
    return {
        "clusters": clusters,
        "total_photos": len(rows),
        "model": rows[0][0].model,
    }


@router.get("/clusters/{cluster_id}/photos", summary="簇内作品")
async def cluster_photos(
    cluster_id: int,
    limit: int = Query(48, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(get_current_admin_user),
):
    base = _public_members_query(cluster_id)
    total = (
        await db.execute(select(func.count()).select_from(base.subquery()))
    ).scalar_one()
    rows = (await db.execute(base.offset(offset).limit(limit))).all()
    return {
        "items": await serialize_photos_admin(db, [photo for photo, _ in rows]),
        "total": int(total or 0),
        "cluster_id": cluster_id,
    }


class ClusterProposalResponse(BaseModel):
    title: str
    subtitle: Optional[str] = None
    description: Optional[str] = None
    note: Optional[str] = None
    picks: list[dict] = Field(default_factory=list)
    candidates: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


@router.post("/clusters/{cluster_id}/proposal", response_model=ClusterProposalResponse, summary="agent 策展提案")
@limiter.limit("5/minute")
async def cluster_proposal(
    request: Request,
    cluster_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin_user),
):
    rows = (
        await db.execute(_public_members_query(cluster_id).limit(MAX_PROPOSAL_CANDIDATES))
    ).all()
    if not rows:
        raise HTTPException(status_code=400, detail="该簇没有可策展的公开作品")
    photos = [photo for photo, _ in rows]
    tags_by_photo = await photo_crud.get_tags_for_photos(db, [str(p.id) for p in photos])
    catalog = "\n".join(
        _catalog_line(f"P{i + 1:02d}", photo, tags_by_photo.get(str(photo.id), []))
        for i, photo in enumerate(photos)
    )
    user_prompt = (
        f"候选作品（共 {len(photos)} 张，来自同一视觉聚类簇，格式：编号 | 标题 | 季节·时段·校区 | 标签 | 画面描述）：\n"
        f"{catalog}\n\n请为这组相似作品策展一个专题，直接输出 JSON。"
    )
    try:
        result = await chat_json(
            db,
            operation="collection.cluster_assist",
            system=_CLUSTER_SYSTEM_PROMPT,
            user=user_prompt,
            max_tokens=8192,
            temperature=0.4,
            ref_type="cluster",
            ref_id=str(cluster_id),
        )
    except AIError as exc:
        raise HTTPException(status_code=503, detail=f"AI 策展暂不可用：{exc}") from exc
    await db.commit()  # 用量记录随事务落库

    data = result.data if isinstance(result.data, dict) else {}
    by_ref = {f"P{i + 1:02d}": photo for i, photo in enumerate(photos)}
    picks = _normalize_picks(data, by_ref)
    return ClusterProposalResponse(
        title=_clip(data.get("title"), MAX_TITLE_CHARS) or "未命名策展",
        subtitle=_clip(data.get("subtitle"), MAX_SUBTITLE_CHARS),
        description=_clip(data.get("description"), MAX_DESCRIPTION_CHARS),
        note=_clip(data.get("note"), 60),
        picks=[
            {
                "photo_id": str(pick.photo.id),
                "title": pick.photo.title,
                "reason": pick.reason,
                "thumb_url": pick.photo.thumb_path,
            }
            for pick in picks
        ],
        candidates=len(photos),
        cost_usd=float(result.cost_usd or 0.0),
        latency_ms=int(result.latency_ms or 0),
    )


class ClusterCollectionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    subtitle: Optional[str] = Field(None, max_length=200)
    description: Optional[str] = None
    photo_ids: list[str] = Field(min_length=3, max_length=MAX_CREATE_PHOTOS)
    publish: bool = False


@router.post("/clusters/{cluster_id}/create-collection", summary="从聚类创建专题（默认草稿）")
async def create_cluster_collection(
    cluster_id: int,
    payload: ClusterCollectionCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin_user),
):
    unique_ids = list(dict.fromkeys(payload.photo_ids))
    photos = (
        await db.execute(
            select(Photo).where(
                Photo.id.in_(unique_ids),
                Photo.status == "approved",
                func.coalesce(Photo.privacy_level, "normal") != "sensitive",
            )
        )
    ).scalars().all()
    by_id = {str(photo.id): photo for photo in photos}
    ordered = [by_id[pid] for pid in unique_ids if pid in by_id]
    if len(ordered) < 3:
        raise HTTPException(status_code=400, detail="至少需要 3 张已公开且非敏感的作品")

    for _ in range(8):
        slug = f"c-{uuid.uuid4().hex[:10]}"
        exists = (
            await db.execute(select(Collection.id).where(Collection.slug == slug))
        ).first()
        if exists is None:
            break
    else:
        raise HTTPException(status_code=500, detail="专题地址生成失败，请重试")

    collection = Collection(
        slug=slug,
        title=payload.title.strip(),
        subtitle=(payload.subtitle or "").strip() or None,
        description=(payload.description or "").strip() or None,
        kind="editorial",
        owner_id=admin.id,
        visibility="public",
        status="published" if payload.publish else "draft",
        cover_photo_id=str(ordered[0].id),
        sort_order=0,
    )
    db.add(collection)
    await db.flush()
    for position, photo in enumerate(ordered):
        db.add(CollectionPhoto(
            collection_id=collection.id, photo_id=str(photo.id), position=position
        ))
    await log_audit(
        db,
        user_id=admin.id,
        action="collection.cluster_create",
        resource_type="collection",
        resource_id=collection.id,
        detail=f"从聚类 {cluster_id} 创建专题「{collection.title}」"
               f"（{len(ordered)} 张，{'发布' if payload.publish else '草稿'}）",
        request=request,
    )
    await db.commit()
    return {
        "id": collection.id,
        "slug": collection.slug,
        "title": collection.title,
        "status": collection.status,
        "photo_count": len(ordered),
    }