"""A3 · 开源随机一图 API 与博客/Notion/README 嵌入卡片（/api/v1/open）。

- 公开只读、无需登录、按 IP 限流；
- 仅返回 ``status=approved`` 且非人像敏感（``privacy_level != 'sensitive'``）的作品；
- 默认仅返回开源 CC 协议作品（``CC0 / CC-BY-4.0 / CC-BY-SA-4.0``），如库内尚无标注 CC 的
  作品且调用方传 ``allow_fallback=true``，可回退公开非敏感作品便于初期预览；
- 绝不暴露学号、真实姓名、完整 EXIF 或 GPS。
"""
from __future__ import annotations

import hashlib
import html
import random
import re
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_db
from app.core.rate_limit import limiter
from app.models.photo import Photo
from app.models.user import User
from app.services.licenses import OPEN_LICENSE_CODES, license_detail
from app.services.light_of_day import PERIOD_HOUR_RANGES, normalize_period
from app.services.spectrum import PALETTE_BY_KEY

router = APIRouter()
settings = get_settings()
_open_limiter = limiter
_DEFAULT_PALETTE_COLORS = ["#e8628c", "#ffd7e4", "#5b8fc0", "#4f8f6a", "#4a2b35"]
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _site_base() -> str:
    return (settings.SITE_BASE_URL or "https://buct-sakura.cn").rstrip("/")


def _build_svg_card(
    *,
    title: str,
    author: str,
    license_label: str,
    palette_colors: list[str],
    site_url: str,
) -> str:
    safe_title = html.escape((title or "视觉百花校园作品")[:28])
    safe_author = html.escape((author or "北化创作者")[:20])
    safe_lic = html.escape(license_label or "Sakura Gallery")
    swatches = [
        color for color in (palette_colors or [])
        if isinstance(color, str) and _HEX_COLOR.fullmatch(color)
    ][:5]
    if not swatches:
        swatches = list(_DEFAULT_PALETTE_COLORS)
    dots = "".join(
        f'<circle cx="{32 + idx * 20}" cy="96" r="6.5" fill="{html.escape(color)}" stroke="#ffffff" stroke-width="1.5"/>'
        for idx, color in enumerate(swatches)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="460" height="124" viewBox="0 0 460 124" role="img">'
        "<defs>"
        '<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#fff6f9"/><stop offset="100%" stop-color="#ffe9f0"/>'
        "</linearGradient>"
        "</defs>"
        '<rect x="1" y="1" width="458" height="122" rx="18" fill="url(#bg)" stroke="#f3cbd8" stroke-width="1.5"/>'
        '<text x="26" y="34" font-family="system-ui, -apple-system, sans-serif" font-size="11" font-weight="700" fill="#c93a63" letter-spacing="1.2">SAKURA GALLERY · BUCT</text>'
        f'<text x="26" y="62" font-family="system-ui, -apple-system, sans-serif" font-size="19" font-weight="700" fill="#4a2b35">{safe_title}</text>'
        f'<text x="26" y="82" font-family="system-ui, -apple-system, sans-serif" font-size="12" fill="#63474f">by {safe_author} · {safe_lic}</text>'
        f"{dots}"
        f'<text x="434" y="100" text-anchor="end" font-family="system-ui, -apple-system, sans-serif" font-size="11" fill="#8a6d76">{html.escape(site_url.replace("https://", ""))}</text>'
        "</svg>"
    )


@router.get("/random", summary="开源随机一图 API（JSON / 302 图片直跳 / SVG 嵌入徽章）")
@_open_limiter.limit("60/minute")
async def get_random_open_work(
    request: Request,
    season: Optional[str] = Query(None, description="季节筛选：spring/summer/autumn/winter 或中文"),
    period: Optional[str] = Query(None, description="拍摄时段：dawn/noon/dusk/night"),
    aspect: Optional[Literal["landscape", "portrait", "square"]] = Query(None, description="构图比例"),
    palette: Optional[str] = Query(None, description="主色调：pink/gold/green/blue/ink"),
    format: Literal["json", "redirect", "svg"] = Query("json", description="返回格式"),
    cadence: Literal["random", "daily"] = "random",
    only_open: bool = Query(True, description="仅选取开源 CC 协议作品（CC0 / CC-BY / CC-BY-SA）"),
    allow_fallback: bool = Query(False, description="无开源标注作品时是否允许回退普通公开非敏感作品"),
    db: AsyncSession = Depends(get_db),
):
    if palette and palette not in PALETTE_BY_KEY:
        raise HTTPException(status_code=400, detail="palette 必须为 pink / gold / green / blue / ink")

    base_filters = [
        Photo.status == "approved",
        or_(Photo.privacy_level.is_(None), Photo.privacy_level != "sensitive"),
    ]
    if season:
        s_map = {"spring": "Spring", "summer": "Summer", "autumn": "Autumn", "winter": "Winter"}
        norm_season = s_map.get(season.strip().lower(), season.strip())
        base_filters.append(or_(Photo.season == norm_season, Photo.season == season.strip()))
    if period:
        period_key = normalize_period(period)
        if period_key:
            start, end = PERIOD_HOUR_RANGES[period_key]
            hour_expr = func.extract("hour", Photo.captured_at)
            if start < end:
                base_filters.append(Photo.captured_at.is_not(None))
                base_filters.append(hour_expr >= start)
                base_filters.append(hour_expr < end)
            else:
                base_filters.append(Photo.captured_at.is_not(None))
                base_filters.append(or_(hour_expr >= start, hour_expr < end))

    if palette:
        base_filters.append(Photo.exif_data["_spectrum"]["palette"].as_string() == palette)
    if aspect:
        ratio = Photo.width / func.nullif(Photo.height, 0)
        base_filters.append({
            "landscape": ratio >= 1.15,
            "portrait": ratio <= 0.88,
            "square": (ratio > 0.88) & (ratio < 1.15),
        }[aspect])

    # 先在 SQL 中筛选，仅传回候选 ID。选定后再次检查公开性与协议。
    filters = list(base_filters)
    if only_open:
        filters.append(Photo.license.in_(OPEN_LICENSE_CODES))
    candidates = select(Photo.id).order_by(Photo.created_at.desc(), Photo.id).limit(300)
    ids = list(await db.scalars(candidates.where(*filters)))
    if not ids and only_open and allow_fallback:
        filters = base_filters
        ids = list(await db.scalars(candidates.where(*filters)))
    if not ids:
        raise HTTPException(
            status_code=404,
            detail="暂无符合条件的开源作品，可尝试放宽筛选或使用 allow_fallback=true",
        )

    if cadence == "daily":
        today = datetime.now(timezone(timedelta(hours=8))).date()
        # 按日期和 ID 排名，新作加入不会让整个候选序列移位。
        chosen = max(ids, key=lambda pid: hashlib.sha256(f"{today}:{pid}".encode()).digest())
    else:
        chosen = random.choice(ids)
    photo = await db.scalar(select(Photo).where(Photo.id == chosen, *filters))
    if photo is None:
        raise HTTPException(404, "作品已不可用")
    user_row = (
        await db.execute(
            select(User.username, User.display_name, User.buct_verified).where(
                User.id == photo.uploader_id
            )
        )
    ).first()
    username = user_row[0] if user_row else None
    display_name = (user_row[1] if user_row else None) or username or "北化创作者"
    buct_verified = bool(user_row[2]) if user_row else False

    site = _site_base()
    page_url = f"{site}/photo/{photo.id}"
    image_url = f"{site}/api/v1/photos/{photo.id}/image/variant/1080?format=webp"
    thumb_url = f"{site}/api/v1/photos/{photo.id}/image/variant/640?format=webp"
    lic = license_detail(photo.license)
    lic_short = lic["short_name"] if lic else "保留所有权利"
    lic_url = lic["url"] if lic else ""
    colors = photo.palette_colors if isinstance(photo.palette_colors, list) else []
    palette_colors = [c for c in colors if isinstance(c, str) and _HEX_COLOR.fullmatch(c)][:5]

    if format == "redirect":
        return RedirectResponse(
            url=image_url,
            status_code=302,
            headers={"Cache-Control": "no-store"},
        )

    if format == "svg":
        svg = _build_svg_card(
            title=photo.title or "校园光影",
            author=display_name,
            license_label=lic_short + (" · AI 生成" if photo.is_aigc else ""),
            palette_colors=palette_colors,
            site_url=site,
        )
        return Response(
            content=svg,
            media_type="image/svg+xml; charset=utf-8",
            headers={
                "Cache-Control": "no-cache, max-age=0",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
                "X-Content-Type-Options": "nosniff",
            },

        )

    aspect_ratio = (
        round(photo.width / photo.height, 4)
        if photo.width and photo.height
        else None
    )
    attribution = (
        f"《{photo.title or '未命名作品'}》 · 作者：{display_name} · {lic_short}"
        + (f" ({lic_url})" if lic_url else "")
        + (" · AI 生成" if photo.is_aigc else "")
        + f" · 视觉百花 {page_url}"
    )
    return {
        "id": photo.id,
        "title": photo.title or "未命名作品",
        "author": display_name,
        "is_aigc": bool(photo.is_aigc),
        "aigc_label": (photo.aigc_label or "AI 生成") if photo.is_aigc else None,
        "author_username": username,
        "author_buct_verified": buct_verified,
        "license": photo.license,
        "license_name": lic_short,
        "license_url": lic_url,
        "width": photo.width,
        "height": photo.height,
        "aspect_ratio": aspect_ratio,
        "palette_colors": palette_colors,
        "image_url": image_url,
        "thumb_url": thumb_url,
        "page_url": page_url,
        "attribution_text": attribution,
    }


@router.get("/campus-config", summary="获取高校/站点公开配置（支持外校自部署自定义）")
async def get_public_campus_config():
    from app.services.campus_config import get_campus_config

    cfg = get_campus_config()
    return {
        "site_name": cfg.get("site_name", "视觉百花"),
        "site_name_en": cfg.get("site_name_en", "Sakura Gallery"),
        "university_name": cfg.get("university_name", "北京化工大学"),
        "university_short": cfg.get("university_short", "北化"),
        "tagline": cfg.get("tagline", ""),
        "campus_email_domains": cfg.get("campus_email_domains", ["@buct.edu.cn", "@mail.buct.edu.cn"]),
        "campuses": cfg.get("campuses", []),
        "blooms": cfg.get("blooms", []),
        "landmarks": [
            {
                "key": item.get("key"),
                "name": item.get("name"),
                "campus": item.get("campus"),
                "tag": item.get("tag"),
                "accent": item.get("accent"),
                "tint": item.get("tint"),
                "desc": item.get("desc"),
            }
            for item in (cfg.get("landmarks") or [])
        ],
    }


@router.get("/stats", summary="开源创作资源公开统计概览")
async def get_open_stats(db: AsyncSession = Depends(get_db)):
    public_where = (
        Photo.status == "approved",
        or_(Photo.privacy_level.is_(None), Photo.privacy_level != "sensitive"),
    )
    total_works = (
        await db.execute(select(func.count(Photo.id)).where(*public_where))
    ).scalar() or 0
    open_cc_works = (
        await db.execute(
            select(func.count(Photo.id)).where(
                *public_where, Photo.license.in_(list(OPEN_LICENSE_CODES))
            )
        )
    ).scalar() or 0
    total_downloads = (
        await db.execute(
            select(func.coalesce(func.sum(Photo.downloads), 0)).where(*public_where)
        )
    ).scalar() or 0
    creators = (
        await db.execute(
            select(func.count(func.distinct(Photo.uploader_id))).where(*public_where)
        )
    ).scalar() or 0
    return {
        "total_works": int(total_works),
        "open_cc_works": int(open_cc_works),
        "total_downloads": int(total_downloads),
        "creators": int(creators),
    }
