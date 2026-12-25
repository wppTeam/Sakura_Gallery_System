"""东八区日聚合。枚举限制来源、入口、事件，不接受标识符或原始 URL。"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.share_stats import ShareDaily


class ShareEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal[
        "direct", "wechat", "weixin", "moments", "wechat_moments", "qq", "qzone",
        "weibo", "xiaohongshu", "xhs", "douyin", "bilibili", "telegram", "twitter",
        "github", "blog", "notion", "qr", "poster", "copy", "link", "web",
        "sakura", "internal", "other", "unknown",
    ]
    medium: Literal[
        "direct", "social", "share", "link", "copy", "qr", "qrcode", "poster",
        "card", "image", "embed", "referral", "native", "web", "other", "unknown",
    ]
    # 活动和版位同样使用低基数白名单，禁止任意字符串携带作品编号、用户标识。
    campaign: Literal[
        "", "sakura", "sakura_gallery", "share", "gallery", "launch", "challenge", "campus",
        "v16", "spring", "summer", "autumn", "winter", "campus-picks", "campus-real",
    ] = ""
    content: Literal[
        "", "hero", "card", "poster", "link", "qr", "share_intent", "copy_ok", "native_handoff",
        "poster_ready", "pack_ready", "share_clicks", "photo", "collection", "creator", "challenge",
        "home", "spectrum", "open-api", "challenges",
    ] = ""
    target_kind: Literal[
        "photo", "collection", "creator", "challenge", "home", "spectrum", "open-api", "challenges",
    ]
    event: Literal[
        "landing", "land", "share_landing", "copy", "copy_link", "link_copy",
        "export", "poster_export", "image_export", "export_image", "challenge_submit",
        "submit", "share_open", "native_share", "qr_scan",
    ]


def day_cn():
    return datetime.now(timezone(timedelta(hours=8))).date()


async def record_events(db: AsyncSession, events: list[ShareEvent]):
    # 同一批中合并重复键。PG 不允许同一 INSERT 两次更新同一行。
    today = day_cn()
    counts = Counter(events)
    values = [
        dict(day_cn=today, **event.model_dump(), n=n)
        for event, n in sorted(counts.items(), key=lambda item: tuple(item[0].model_dump().values()))
    ]
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    stmt = insert(ShareDaily).values(values)
    await db.execute(stmt.on_conflict_do_update(
        index_elements=list(ShareDaily.__table__.primary_key),
        set_={"n": ShareDaily.n + stmt.excluded.n},
    ))
    await db.commit()


async def summary(db: AsyncSession, days: int):
    today = day_cn()
    dims = (ShareDaily.source, ShareDaily.medium, ShareDaily.campaign, ShareDaily.event)
    rows = await db.execute(
        select(*dims, func.sum(ShareDaily.n))
        .where(ShareDaily.day_cn.between(today - timedelta(days=days - 1), today))
        .group_by(*dims).order_by(*dims)
    )
    funnel = {"landing": 0, "copy": 0, "export": 0, "challenge_submit": 0}
    aliases = {
        "land": "landing", "share_landing": "landing", "copy_link": "copy", "link_copy": "copy",
        "poster_export": "export", "image_export": "export", "export_image": "export",
        "submit": "challenge_submit",
    }
    groups = {}
    totals = funnel.copy()
    for source, medium, campaign, event, n in rows:
        group = groups.setdefault((source, medium, campaign), {
            "source": source, "medium": medium, "campaign": campaign, **funnel,
        })
        stage = aliases.get(event, event)
        totals[stage] = totals.get(stage, 0) + n
        group[stage] = group.get(stage, 0) + n
    return {"days": days, "totals": totals, "items": list(groups.values())}
