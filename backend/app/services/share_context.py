"""分享入口、素材清单与图片共用的匿名可见性和公开字段。"""
from dataclasses import dataclass
import hashlib
import json
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, raiseload

from app.core.config import get_settings
from app.models.collection import Collection, CollectionPhoto
from app.models.photo import Photo
from app.models.user import User
from app.services.licenses import LICENSE_BY_CODE
from app.services.photo_assets import variant_meta

NO_STORE = {"Cache-Control": "no-store"}
STATIC = {
    "home": ("/", "视觉百花 Sakura Gallery", "北化学生创作资源共享平台"),
    "spectrum": ("/spectrum", "樱色光谱", "沿着颜色探索北化校园影像"),
    "open-api": ("/open-api", "开源一图 API", "为博客与新标签页挑选校园影像"),
    "challenges": ("/challenges", "主题征集", "参与视觉百花主题征集，分享你的校园故事"),
}
KEY = re.compile(r"[a-zA-Z0-9_-]{1,80}")
DEFAULT_COLORS = ["#e8628c", "#ffd7e4", "#5b8fc0", "#4f8f6a", "#4a2b35"]


def unavailable():
    return HTTPException(404, "分享内容不可用", headers=NO_STORE)


def palette(photo: Photo) -> list[str]:
    colors = photo.palette_colors if isinstance(photo.palette_colors, list) else []
    valid = [c for c in colors if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c)]
    return (valid + DEFAULT_COLORS)[:5]


@dataclass
class Work:
    photo: Photo
    username: str | None
    display_name: str | None

    @property
    def author(self):
        return self.display_name or self.username or "视觉百花创作者"

    @property
    def license(self):
        return LICENSE_BY_CODE.get(self.photo.license, LICENSE_BY_CODE["ARR"])

    def asset(self):
        from app.api.v1.endpoints.photos import _sanitize_public_exif

        p = self.photo
        base = f"/api/v1/photos/{p.id}/image"
        variants = {}
        for size, info in variant_meta(p).items():
            if str(size) in {"320", "640", "1080", "1600", "2400"} and isinstance(info, dict):
                variants[str(size)] = {
                    "webp": f"{base}/variant/{size}?format=webp",
                    "jpeg": f"{base}/variant/{size}?format=jpeg",
                    "width": info.get("width"), "height": info.get("height"),
                }
        return {
            "id": p.id, "title": p.title or "未命名作品",
            "author": self.author, "author_username": self.username,
            "license": self.license.code, "license_url": self.license.url,
            "license_name": self.license.short_name,
            "width": p.width, "height": p.height, "variants": variants,
            "thumb_url": f"{base}/thumbnail", "image_url": f"{base}/compressed",
            "palette_colors": palette(p), "exif_data": _sanitize_public_exif(p.exif_data),
            "is_aigc": p.is_aigc, "aigc_label": "AI 生成" if p.is_aigc else None,
            "can_export": self.license.allows_derivative,
            "allows_derivative": self.license.allows_derivative,
            "allows_commercial": self.license.allows_commercial,
            "requires_attribution": self.license.requires_attribution,
        }


@dataclass
class ShareContext:
    kind: str
    key: str
    path: str
    title: str
    description: str
    works: list[Work]

    @property
    def base(self):
        return (get_settings().SITE_BASE_URL or "https://buct-sakura.cn").rstrip("/")

    @property
    def cover(self):
        return self.works[0] if self.works else None

    @property
    def rev(self):
        # 不使用 updated_at，避免浏览量、点赞等原子计数更新导致无限生成缓存。
        if not self.cover:
            return None
        p = self.cover.photo
        fields = [
            "v1", self.base, self.path, self.title, self.cover.author, self.cover.license.code,
            p.id, p.is_aigc, palette(p), p.original_path, p.compressed_path, p.thumb_path,
            p.width, p.height, p.file_size, str(p.created_at),
        ]
        return hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:20]

    @property
    def image(self):
        if not self.cover:
            return self.base + "/brand/og-share.jpg"
        return f"{self.base}/share-images/{self.kind}/{self.key}/{self.rev}.jpg"


def public_works():
    return (
        select(Photo, User.username, User.display_name)
        .options(load_only(
            Photo.id, Photo.title, Photo.description, Photo.license, Photo.palette_colors,
            Photo.width, Photo.height, Photo.exif_data, Photo.is_aigc, Photo.original_path,
            Photo.compressed_path, Photo.thumb_path, Photo.file_size, Photo.created_at,
        ))
        .outerjoin(User, User.id == Photo.uploader_id)
        .where(Photo.status == "approved", Photo.privacy_level == "normal")
    )


async def load_context(db: AsyncSession, kind: str, key: str = "", *, assets=False) -> ShareContext:
    if kind in STATIC and key in ("", "index"):
        return ShareContext(kind, "index", *STATIC[kind], [])
    stmt = public_works()
    cover = None
    if kind == "photo":
        ids = key.split(",") if assets else [key]
        if len(ids) > 100 or not all(KEY.fullmatch(value) for value in ids):
            raise unavailable()
        rows = await db.execute(stmt.where(Photo.id.in_(ids)))
        found = {row[0].id: Work(*row) for row in rows}
        if len(found) != len(set(ids)):
            raise unavailable()
        works = [found[value] for value in dict.fromkeys(ids)]
        p = works[0].photo
        return ShareContext(kind, p.id, f"/photo/{p.id}", p.title or "校园影像作品",
                            p.description or f"{works[0].author} · 视觉百花", works)
    if not KEY.fullmatch(key):
        raise unavailable()
    if kind in ("collection", "challenge"):
        col = await db.scalar(select(Collection).options(raiseload(Collection.cover_photo)).where(
            Collection.slug == key, Collection.visibility == "public", Collection.status == "published",
        ))
        if not col or (kind == "challenge" and col.kind != "challenge"):
            raise unavailable()
        if col.kind == "challenge":
            kind = "challenge"
        path = ("/challenges/" if kind == "challenge" else "/collections/") + key
        title = col.title
        description = col.subtitle or col.description or "视觉百花策展专题"
        if col.cover_photo_id:
            row = (await db.execute(stmt.where(Photo.id == col.cover_photo_id))).first()
            if row:
                cover = Work(*row)
        stmt = (stmt.join(CollectionPhoto, CollectionPhoto.photo_id == Photo.id)
                .where(CollectionPhoto.collection_id == col.id)
                .order_by(CollectionPhoto.position, CollectionPhoto.added_at, Photo.id))
    elif kind == "creator":
        creator = (await db.execute(select(User.id, User.display_name, User.bio).where(
            User.username == key, User.is_active.is_(True)
        ))).first()
        if not creator:
            raise unavailable()
        path, title, description = f"/u/{key}", creator.display_name or key, creator.bio or "视觉百花创作者"
        stmt = stmt.where(Photo.uploader_id == creator.id).order_by(Photo.created_at.desc(), Photo.id)
    else:
        raise unavailable()

    works = [cover] if cover else []
    if not cover or assets:
        if cover:
            stmt = stmt.where(Photo.id != cover.photo.id)
        rows = await db.execute(stmt.limit(100 - len(works) if assets else 1))
        works.extend(Work(*row) for row in rows)
    return ShareContext(kind, key, path, title, description, works)
