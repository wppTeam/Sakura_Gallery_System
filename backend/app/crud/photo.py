"""
CRUD operations for photos.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.ai_analysis import AIAnalysisTask
from app.models.collection import Collection, CollectionPhoto
from app.models.photo import Photo
from app.models.tag import PhotoTag, Tag
from app.models.tagging_task import TaggingTaskItem
from app.models.task import TaskPhoto
from app.models.taxonomy import PhotoClassification, TaxonomyAlias, TaxonomyFacet, TaxonomyNode
from app.schemas.photo import PhotoUpdate
from app.services.light_of_day import PERIOD_HOUR_RANGES, normalize_period

if TYPE_CHECKING:
    from app.services.search_interpreter import SearchInterpretation

# 旧数据/旧链接里 season 可能是英文枚举，taxonomy 节点名是中文；两种都接受
_SEASON_ALIASES = {
    "spring": "春季",
    "summer": "夏季",
    "autumn": "秋季",
    "fall": "秋季",
    "winter": "冬季",
}


def _classification_relations():
    return (
        selectinload(Photo.classifications).selectinload(PhotoClassification.facet),
        selectinload(Photo.classifications)
        .selectinload(PhotoClassification.node)
        .selectinload(TaxonomyNode.parent),
    )


def _photo_with_relations():
    return (
        *_classification_relations(),
        selectinload(Photo.uploader),
        selectinload(Photo.tags),
    )


async def create_photo(
    db: AsyncSession,
    photo_data: dict,
    uploader_id: str,
) -> Photo:
    photo = Photo(uploader_id=uploader_id, **photo_data)
    db.add(photo)
    await db.commit()
    await db.refresh(photo)
    return photo


async def get_photo(db: AsyncSession, photo_id: str) -> Optional[Photo]:
    result = await db.execute(select(Photo).where(Photo.id == photo_id))
    return result.scalar_one_or_none()


async def get_photo_with_tags(db: AsyncSession, photo_id: str) -> Optional[Photo]:
    result = await db.execute(
        select(Photo)
        .options(*_photo_with_relations())
        .where(Photo.id == photo_id)
    )
    return result.scalar_one_or_none()


CAMPUS_SLUGS = ("campus-picks", "campus-real")


async def _campus_collections(db: AsyncSession, scope: str, excluded: list[str]) -> list[str]:
    """先判断专题是否有可见作品，避免把分页末尾或用户筛选无结果误判为专题为空。"""
    visible = (
        select(CollectionPhoto.photo_id)
        .join(Photo, Photo.id == CollectionPhoto.photo_id)
        .where(
            CollectionPhoto.collection_id == Collection.id,
            Photo.status == "approved",
            Photo.privacy_level.is_distinct_from("sensitive"),
        )
    )
    if scope == "picks":
        visible = visible.where(Photo.is_aigc.is_not(True))
    for category in excluded:
        visible = visible.where(Photo.category.is_distinct_from(category))
    rows = await db.execute(
        select(Collection.slug, Collection.id).where(
            Collection.slug.in_(CAMPUS_SLUGS),
            Collection.status == "published",
            Collection.visibility == "public",
            visible.exists(),
        )
    )
    by_slug = dict(rows.all())
    ids = [by_slug[slug] for slug in CAMPUS_SLUGS if slug in by_slug]
    return ids[:1] if scope == "picks" else ids


async def get_photos(
    db: AsyncSession,
    skip: int = 0,
    limit: int = 20,
    uploader_id: Optional[str] = None,
    status: Optional[str] = None,
    season: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
    tag: Optional[str] = None,
    exclude_categories: Optional[List[str]] = None,
    exclude_sensitive: bool = False,
    require_redacted_sensitive: bool = False,
    sort_by: str = "created_at",
    sort_order: str = "desc",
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
    period: Optional[str] = None,
    license: Optional[str] = None,
    open_only: bool = False,
    interpretation: Optional["SearchInterpretation"] = None,
    kind: Optional[str] = None,
    scope: str = "all",
) -> tuple[List[Photo], int]:
    query = select(Photo)
    count_query = select(func.count(Photo.id))

    if scope in ("campus", "picks"):
        exclude_sensitive = True
        status = "approved"
        collection_ids = await _campus_collections(db, scope, exclude_categories or [])
        if scope == "picks":
            kind = "photo"
        if collection_ids:
            membership = select(CollectionPhoto.position).where(
                CollectionPhoto.collection_id.in_(collection_ids),
                CollectionPhoto.photo_id == Photo.id,
            )
            condition = membership.exists()
            query = query.where(condition)
            count_query = count_query.where(condition)
            if scope == "picks":
                # picks 只选一个专题，(collection_id, photo_id) 唯一。
                query = query.order_by(membership.scalar_subquery())

    if uploader_id:
        query = query.where(Photo.uploader_id == uploader_id)
        count_query = count_query.where(Photo.uploader_id == uploader_id)

    if status:
        query = query.where(Photo.status == status)
        count_query = count_query.where(Photo.status == status)

    if kind == "aigc":
        query = query.where(Photo.is_aigc.is_(True))
        count_query = count_query.where(Photo.is_aigc.is_(True))
    elif kind == "photo":
        condition = or_(Photo.is_aigc.is_(None), Photo.is_aigc.is_(False))
        query = query.where(condition)
        count_query = count_query.where(condition)

    if open_only:
        from app.services.licenses import OPEN_LICENSE_CODES
        query = query.where(Photo.license.in_(list(OPEN_LICENSE_CODES)))
        count_query = count_query.where(Photo.license.in_(list(OPEN_LICENSE_CODES)))
    elif license:
        query = query.where(Photo.license == license)
        count_query = count_query.where(Photo.license == license)

    if period:
        # 拍摄时段（晨/昼/暮/夜）：与「光的一日」策展同一份小时区间。
        # SQLAlchemy 的 extract 在 PG / SQLite 都会编译成对应方言的实现。
        period_key = normalize_period(period)
        if period_key:
            start, end = PERIOD_HOUR_RANGES[period_key]
            hour_expr = func.extract("hour", Photo.captured_at)
            if start <= end:
                hour_filter = and_(hour_expr >= start, hour_expr < end)
            else:
                # 夜跨零点：19:00–05:00
                hour_filter = or_(hour_expr >= start, hour_expr < end)
            period_condition = and_(Photo.captured_at.is_not(None), hour_filter)
            query = query.where(period_condition)
            count_query = count_query.where(period_condition)

    if season:
        season_names = {season}
        alias = _SEASON_ALIASES.get(season.strip().lower())
        if alias:
            season_names.add(alias)
        elif season in _SEASON_ALIASES.values():
            season_names.update(k for k, v in _SEASON_ALIASES.items() if v == season)
        season_subquery = (
            select(PhotoClassification.photo_id)
            .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
            .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
            .where(
                TaxonomyFacet.key == "season",
                TaxonomyFacet.is_active.is_(True),
                TaxonomyNode.is_active.is_(True),
                TaxonomyNode.is_selectable.is_(True),
                TaxonomyNode.name.in_(season_names),
            )
        )
        query = query.where(Photo.id.in_(season_subquery))
        count_query = count_query.where(Photo.id.in_(season_subquery))

    if category:
        query = query.where(Photo.category == category)
        count_query = count_query.where(Photo.category == category)

    if campus:
        campus_subquery = (
            select(PhotoClassification.photo_id)
            .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
            .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
            .where(
                TaxonomyFacet.key == "campus",
                TaxonomyFacet.is_active.is_(True),
                TaxonomyNode.is_active.is_(True),
                TaxonomyNode.is_selectable.is_(True),
                TaxonomyNode.name == campus,
            )
        )
        query = query.where(Photo.id.in_(campus_subquery))
        count_query = count_query.where(Photo.id.in_(campus_subquery))

    if exclude_sensitive:
        # 人像隐私：sensitive 作品默认不进公共列表（NULL 视为 normal 保留）
        condition = or_(
            Photo.privacy_level.is_(None),
            Photo.privacy_level != "sensitive",
        )
        query = query.where(condition)
        count_query = count_query.where(condition)

    if require_redacted_sensitive:
        # 普通登录用户只能看到已有完整脱敏图的 sensitive 作品；
        # normal 作品不受此条件影响，缺脱敏图也绝不回退到原始媒体。
        condition = or_(
            Photo.privacy_level.is_(None),
            Photo.privacy_level != "sensitive",
            and_(
                Photo.redacted_path.isnot(None),
                Photo.redacted_path != "",
                Photo.redacted_thumb_path.isnot(None),
                Photo.redacted_thumb_path != "",
            ),
        )
        query = query.where(condition)
        count_query = count_query.where(condition)

    if exclude_categories:
        # 用 IS NULL OR != 显式保留 category 为空的照片：SQL 里 NULL != 'Portrait' 是 NULL，
        # 会把未分类作品从公开列表整批过滤掉（AIGC 演示图曾因此不显示）。
        for exc_cat in exclude_categories:
            condition = or_(Photo.category.is_(None), Photo.category != exc_cat)
            query = query.where(condition)
            count_query = count_query.where(condition)

    if tag:
        tag_subquery = (
            select(PhotoTag.photo_id)
            .join(Tag)
            .where(Tag.name.ilike(f"%{tag.lower()}%"))
        )
        query = query.where(Photo.id.in_(tag_subquery))
        count_query = count_query.where(Photo.id.in_(tag_subquery))

    has_interpretation = interpretation and (interpretation.facet_filters or interpretation.keywords)

    facet_classification_filter = None
    if has_interpretation and interpretation.facet_filters:
        facet_classification_filter = _build_facet_classification_filter(interpretation)

    keyword_text_filter = None
    if has_interpretation and interpretation.keywords and not search:
        keyword_text_filter = _build_keyword_filter(interpretation.keywords)

    interp_filter = None
    if facet_classification_filter is not None and keyword_text_filter is not None:
        interp_filter = or_(facet_classification_filter, keyword_text_filter)
    elif facet_classification_filter is not None:
        interp_filter = facet_classification_filter
    elif keyword_text_filter is not None:
        interp_filter = keyword_text_filter

    text_filter = _build_text_search_filter(search) if search else None

    if interp_filter is not None and text_filter is not None:
        combined = or_(interp_filter, text_filter)
        query = query.where(combined)
        count_query = count_query.where(combined)
    elif interp_filter is not None:
        query = query.where(interp_filter)
        count_query = count_query.where(interp_filter)
    elif text_filter is not None:
        query = query.where(text_filter)
        count_query = count_query.where(text_filter)

    interpreted_facet_keys = set()
    if has_interpretation and interpretation.facet_filters:
        interpreted_facet_keys = set(interpretation.facet_filters.keys())

    facet_filters = {
        "building": building,
        "source_type": source_type,
        "facility": facility,
        "landscape": landscape,
        "natural_phenomenon": natural_phenomenon,
        "technique": technique,
        "animal": animal,
        "plant": plant,
        "gallery_series": gallery_series,
        "gallery_year": gallery_year,
        "award_level": award_level,
        "photo_type": photo_type,
        "documentary_topic": documentary_topic,
    }
    for facet_key, facet_value in facet_filters.items():
        if not facet_value:
            continue
        if facet_key in interpreted_facet_keys:
            continue
        normalized_key = facet_value.lower().replace(" ", "-")
        classification_subquery = (
            select(PhotoClassification.photo_id)
            .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
            .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
            .where(
                TaxonomyFacet.key == facet_key,
                TaxonomyFacet.is_active.is_(True),
                TaxonomyNode.is_active.is_(True),
                TaxonomyNode.is_selectable.is_(True),
                or_(
                    TaxonomyNode.name == facet_value,
                    TaxonomyNode.key == normalized_key,
                ),
            )
        )
        query = query.where(Photo.id.in_(classification_subquery))
        count_query = count_query.where(Photo.id.in_(classification_subquery))

    if landmark:
        normalized_key = landmark.lower().replace(" ", "-")
        legacy_landmark_subquery = (
            select(PhotoClassification.photo_id)
            .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
            .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
            .where(
                TaxonomyFacet.key.in_(("building", "landscape")),
                TaxonomyFacet.is_active.is_(True),
                TaxonomyNode.is_active.is_(True),
                TaxonomyNode.is_selectable.is_(True),
                or_(
                    TaxonomyNode.name == landmark,
                    TaxonomyNode.key == normalized_key,
                ),
            )
        )
        query = query.where(Photo.id.in_(legacy_landmark_subquery))
        count_query = count_query.where(Photo.id.in_(legacy_landmark_subquery))

    total_result = await db.execute(count_query)
    total = total_result.scalar_one()

    sort_column = getattr(Photo, sort_by, Photo.created_at)
    query = query.order_by(sort_column.asc() if sort_order == "asc" else sort_column.desc())
    if scope in ("campus", "picks"):
        query = query.order_by(Photo.id)
    query = query.offset(skip).limit(limit)

    result = await db.execute(query.options(*_photo_with_relations()))
    photos = result.scalars().all()
    return list(photos), total


async def update_photo(
    db: AsyncSession,
    photo: Photo,
    photo_update: PhotoUpdate,
) -> Photo:
    update_data = photo_update.model_dump(exclude_unset=True)
    if "license" in update_data:
        from app.services.licenses import normalize_license

        proposed = normalize_license(update_data["license"])
        meta = photo.aigc_meta or {}
        if source_id := meta.get("source_work_id"):
            source = await db.get(Photo, source_id)
            for code in (photo.license, meta.get("source_license"), source.license if source else None):
                if code in {"CC-BY-SA-4.0", "BUCT-NC"} and proposed != code:
                    raise ValueError("二创作品必须继承源作品协议")
        update_data["license"] = proposed
    for field, value in update_data.items():
        setattr(photo, field, value)
    await db.commit()
    await db.refresh(photo)
    return photo


async def update_photo_processing_status(
    db: AsyncSession,
    photo: Photo,
    processing_status: str,
    processed_path: Optional[str] = None,
) -> Photo:
    photo.processing_status = processing_status
    if processed_path:
        photo.processed_path = processed_path
    await db.commit()
    await db.refresh(photo)
    return photo


async def delete_photo(db: AsyncSession, photo: Photo) -> None:
    """删除作品行。

    旧表建表时这些外键是 `NO ACTION`（不是 CASCADE），必须先显式解耦，
    否则生产上给带标签 / 分类 / AI 分析任务 / 打标任务的作品调删除会 500。
    派生文件由调用方通过 `app.services.photo_assets.delete_photo_assets` 清理。
    """
    photo_id = photo.id
    await db.execute(delete(PhotoTag).where(PhotoTag.photo_id == photo_id))
    await db.execute(
        delete(PhotoClassification).where(PhotoClassification.photo_id == photo_id)
    )
    await db.execute(delete(AIAnalysisTask).where(AIAnalysisTask.photo_id == photo_id))
    await db.execute(delete(TaggingTaskItem).where(TaggingTaskItem.photo_id == photo_id))
    await db.execute(delete(TaskPhoto).where(TaskPhoto.photo_id == photo_id))
    await db.delete(photo)
    await db.commit()


async def add_tags_to_photo(
    db: AsyncSession,
    photo_id: str,
    tag_ids: List[int],
) -> None:
    current_tags = await get_photo_tags(db, photo_id)
    for tag in current_tags:
        if tag.usage_count > 0:
            tag.usage_count -= 1

    await db.execute(PhotoTag.__table__.delete().where(PhotoTag.photo_id == photo_id))

    for tag_id in tag_ids:
        photo_tag = PhotoTag(photo_id=photo_id, tag_id=tag_id)
        db.add(photo_tag)
        tag = await db.get(Tag, tag_id)
        if tag:
            tag.usage_count += 1

    await db.commit()


async def get_photo_tags(db: AsyncSession, photo_id: str) -> List[Tag]:
    result = await db.execute(
        select(Tag)
        .join(PhotoTag)
        .where(PhotoTag.photo_id == photo_id)
    )
    return list(result.scalars().all())


async def get_tags_for_photos(
    db: AsyncSession, photo_ids: List[str]
) -> dict[str, list[str]]:
    """批量取自由标签名（列表序列化用，一条 IN 查询替代每张图一次 SELECT）。"""
    if not photo_ids:
        return {}
    rows = (
        await db.execute(
            select(PhotoTag.photo_id, Tag.name)
            .join(Tag, Tag.id == PhotoTag.tag_id)
            .where(PhotoTag.photo_id.in_(photo_ids))
        )
    ).all()
    tags_by_photo: dict[str, list[str]] = {}
    for photo_id, name in rows:
        if name:
            tags_by_photo.setdefault(str(photo_id), []).append(name)
    return tags_by_photo


async def get_photos_by_ids(db: AsyncSession, photo_ids: List[str]) -> List[Photo]:
    """按 id 批量加载作品（含 uploader/tags/classifications 关系），保持入参顺序。"""
    if not photo_ids:
        return []
    result = await db.execute(
        select(Photo).options(*_photo_with_relations()).where(Photo.id.in_(photo_ids))
    )
    by_id = {photo.id: photo for photo in result.scalars().all()}
    return [by_id[pid] for pid in photo_ids if pid in by_id]


def _build_facet_classification_filter(interpretation: "SearchInterpretation"):
    facet_subqueries = []
    for facet_key, node_name in interpretation.facet_filters.items():
        normalized_key = node_name.lower().replace(" ", "-")
        classification_subquery = (
            select(PhotoClassification.photo_id)
            .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
            .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
            .where(
                TaxonomyFacet.key == facet_key,
                TaxonomyFacet.is_active.is_(True),
                TaxonomyNode.is_active.is_(True),
                TaxonomyNode.is_selectable.is_(True),
                or_(
                    TaxonomyNode.name == node_name,
                    TaxonomyNode.key == normalized_key,
                    TaxonomyNode.name.ilike(f"%{node_name}%"),
                ),
            )
        )
        facet_subqueries.append(Photo.id.in_(classification_subquery))
    if not facet_subqueries:
        return None
    return and_(*facet_subqueries) if len(facet_subqueries) > 1 else facet_subqueries[0]


def _build_keyword_filter(keywords: list[str]):
    keyword_filters = []
    for kw in keywords:
        pattern = f"%{kw}%"
        tag_sub = (
            select(PhotoTag.photo_id)
            .join(Tag)
            .where(Tag.name.ilike(pattern))
        )
        node_sub = (
            select(PhotoClassification.photo_id)
            .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
            .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
            .where(
                TaxonomyFacet.is_active.is_(True),
                TaxonomyNode.is_active.is_(True),
                TaxonomyNode.is_selectable.is_(True),
                TaxonomyNode.name.ilike(pattern),
            )
        )
        alias_sub = (
            select(PhotoClassification.photo_id)
            .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
            .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
            .join(TaxonomyAlias, TaxonomyAlias.node_id == TaxonomyNode.id)
            .where(
                TaxonomyFacet.is_active.is_(True),
                TaxonomyNode.is_active.is_(True),
                TaxonomyNode.is_selectable.is_(True),
                TaxonomyAlias.alias.ilike(pattern),
            )
        )
        keyword_filters.append(
            or_(
                Photo.filename.ilike(pattern),
                Photo.description.ilike(pattern),
                Photo.id.in_(tag_sub),
                Photo.id.in_(node_sub),
                Photo.id.in_(alias_sub),
            )
        )
    if not keyword_filters:
        return None
    return or_(*keyword_filters) if len(keyword_filters) > 1 else keyword_filters[0]


def _build_text_search_filter(search: str):
    search_pattern = f"%{search}%"
    tag_photo_subquery = (
        select(PhotoTag.photo_id)
        .join(Tag)
        .where(Tag.name.ilike(search_pattern))
    )
    taxonomy_node_subquery = (
        select(PhotoClassification.photo_id)
        .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
        .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
        .where(
            TaxonomyFacet.is_active.is_(True),
            TaxonomyNode.is_active.is_(True),
            TaxonomyNode.is_selectable.is_(True),
            TaxonomyNode.name.ilike(search_pattern),
        )
    )
    taxonomy_alias_subquery = (
        select(PhotoClassification.photo_id)
        .join(TaxonomyNode, TaxonomyNode.id == PhotoClassification.node_id)
        .join(TaxonomyFacet, TaxonomyFacet.id == PhotoClassification.facet_id)
        .join(TaxonomyAlias, TaxonomyAlias.node_id == TaxonomyNode.id)
        .where(
            TaxonomyFacet.is_active.is_(True),
            TaxonomyNode.is_active.is_(True),
            TaxonomyNode.is_selectable.is_(True),
            TaxonomyAlias.alias.ilike(search_pattern),
        )
    )
    return or_(
        Photo.filename.ilike(search_pattern),
        Photo.description.ilike(search_pattern),
        Photo.id.in_(tag_photo_subquery),
        Photo.id.in_(taxonomy_node_subquery),
        Photo.id.in_(taxonomy_alias_subquery),
    )
