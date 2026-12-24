"""v1.4 存量数据激活服务（完全幂等、轻量分批、不阻塞事件循环）。

解决旧数据升级到 v1.2–v1.4 后的冷启动落差：
1. 为缺省 5 色主色板（``palette_colors IS NULL``）的存量作品分批提取 5 色色板；
2. 为管理员/官方种子账号名下尚未声明协议的已过审非敏感作品设置默认 ``CC-BY-4.0``，
   立刻激活开源随机图 API 池与全站 AI 二创 Remix（普通学生作者的作品保持不动，由作者在「我的投稿」一键自选）；
3. 若线上已有成熟图库（≥10 张公开作品）且尚无任何主题征集，幂等创建 2 期首发校园主题征集，
   避免「征集」频道空窗。
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import String, cast, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal, engine
from app.models.collection import Collection
from app.models.photo import Photo
from app.models.user import User
from app.services.spectrum import extract_palette_colors
from app.services.storage import get_storage

logger = logging.getLogger(__name__)

_ACTIVATION_LOCK_KEY = 1400202613


async def activate_admin_seed_licenses(
    db: AsyncSession, *, default_license: str = "CC-BY-4.0", dry_run: bool = False
) -> int:
    """为管理员/官方账号名下尚未设置 license 的公开非敏感作品补齐默认 CC 许可。"""
    admin_ids = list(
        (await db.execute(select(User.id).where(User.role == "admin"))).scalars().all()
    )
    if not admin_ids:
        return 0
    where_clause = [
        Photo.uploader_id.in_(admin_ids),
        Photo.status == "approved",
        func.coalesce(Photo.privacy_level, "normal") != "sensitive",
        Photo.license.is_(None),
    ]
    count = int(
        (await db.execute(select(func.count()).select_from(Photo).where(*where_clause))).scalar_one()
        or 0
    )
    if count and not dry_run:
        await db.execute(update(Photo).where(*where_clause).values(license=default_license))
        await db.commit()
    return count


async def ensure_inaugural_challenges(
    db: AsyncSession, *, force: bool = False, dry_run: bool = False
) -> int:
    """若当前没有任何主题征集且图库已具备内容（或 force=True），幂等创建 2 期首发活动。"""
    existing = int(
        (
            await db.execute(
                select(func.count())
                .select_from(Collection)
                .where(Collection.kind == "challenge")
            )
        ).scalar_one()
        or 0
    )
    if existing > 0:
        return 0

    if not force:
        approved_count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Photo)
                    .where(Photo.status == "approved")
                )
            ).scalar_one()
            or 0
        )
        if approved_count < 10:
            return 0

    now = datetime.utcnow()
    admin_id = (
        await db.execute(select(User.id).where(User.role == "admin").limit(1))
    ).scalars().first()

    seeds = [
        {
            "slug": "buct-anime-remix-2026",
            "title": "北化实景 AI 二次元重绘季",
            "subtitle": "挑一张你喜欢的北化校景，用 AI 创作工坊把它变成新海诚晴空或樱花水彩",
            "description": (
                "面向全校创作者的首期校园实景 AI 二创主题征集！你可以从站内任意 CC 开源校景出发，"
                "在 AI 创作工坊发起 Remix 二创，或直接用北化地标配方绘制你心中的二次元北化。"
                "点赞最高的优胜作品将由编辑部收入「社区精选 · L1 推荐」。"
            ),
            "rules": (
                "1. 作品须在站内创作或如实声明 AI 生成，自动保留显/隐式标识；"
                "2. 二创作品须遵循源作品 CC 署名与相同方式共享协议；"
                "3. 禁止使用可识别人脸照片进行换脸或肖像重绘。"
            ),
            "starts_at": now - timedelta(hours=1),
            "ends_at": now + timedelta(days=45),
            "sort_order": 0,
        },
        {
            "slug": "buct-winter-light-2026",
            "title": "北化岁末与冬日光影",
            "subtitle": "记录晴空霜雪、图书馆暖灯与银杏落尽后的校园静谧时刻",
            "description": (
                "无论是清晨薄雾里的曲面图书馆、午后操场的斜阳剪影，还是深夜自习室的暖黄台灯，"
                "都欢迎带着你的构图与色板投稿参与。所有原图均保留原始画幅，不裁切。"
            ),
            "rules": (
                "1. 原创校园摄影（手机或相机不限），推荐使用 CC-BY 4.0 协议共享；"
                "2. 涉及可识别人物肖像须获被摄者同意；"
                "3. 社区点赞自然形成热度榜，每期优胜作品直通社区精选。"
            ),
            "starts_at": now - timedelta(hours=1),
            "ends_at": now + timedelta(days=60),
            "sort_order": 1,
        },
    ]

    created = 0
    if dry_run:
        return len(seeds)

    for item in seeds:
        dup = (
            await db.execute(select(Collection).where(Collection.slug == item["slug"]))
        ).scalars().first()
        if dup is not None:
            continue
        db.add(
            Collection(
                slug=item["slug"],
                title=item["title"],
                subtitle=item["subtitle"],
                description=item["description"],
                challenge_rules=item["rules"],
                challenge_starts_at=item["starts_at"],
                challenge_ends_at=item["ends_at"],
                kind="challenge",
                owner_id=admin_id,
                visibility="public",
                status="published",
                sort_order=item["sort_order"],
            )
        )
        created += 1

    if created:
        await db.commit()
    return created


async def backfill_palettes_batch(
    db: AsyncSession, *, limit: int = 40, dry_run: bool = False
) -> tuple[int, int]:
    """轻量分批回填缺少 palette_colors 的作品，返回 (updated, skipped)。"""
    storage = get_storage()
    stmt = (
        select(Photo)
        .where(
            Photo.status == "approved",
            or_(
                Photo.palette_colors.is_(None),
                cast(Photo.palette_colors, String) == "null",
            ),
        )
        .order_by(Photo.created_at.desc())
        .limit(limit)
    )
    photos = list((await db.execute(stmt)).scalars().all())
    if not photos:
        return 0, 0

    updated = 0
    skipped = 0
    for photo in photos:
        key = photo.thumb_path or photo.compressed_path or photo.original_path
        if not key:
            if not dry_run:
                photo.palette_colors = []
            skipped += 1
            continue
        try:
            raw = await asyncio.to_thread(storage.read_bytes, key)
            colors = await asyncio.to_thread(extract_palette_colors, raw, count=5)
        except Exception as exc:  # noqa: BLE001
            logger.debug("palette backfill skip photo=%s: %s", photo.id, exc)
            # 临时读取/解码失败保持 NULL，让下一批启动任务可以重试。
            skipped += 1
            continue
        if colors:
            if not dry_run:
                photo.palette_colors = colors
            updated += 1
        else:
            if not dry_run:
                photo.palette_colors = []
            skipped += 1

    if not dry_run:
        await db.commit()
    return updated, skipped


async def _run_startup_activation() -> None:
    async with AsyncSessionLocal() as db:
        lic_count = await activate_admin_seed_licenses(db)
        ch_count = await ensure_inaugural_challenges(db)
    if lic_count or ch_count:
        logger.info(
            "launch_activation: activated %d seed licenses, seeded %d inaugural challenges",
            lic_count,
            ch_count,
        )

    total_updated = 0
    for _ in range(30):
        async with AsyncSessionLocal() as db:
            updated, skipped = await backfill_palettes_batch(db, limit=30)
        total_updated += updated
        if updated == 0 and skipped == 0:
            break
        await asyncio.sleep(1.5)
    if total_updated:
        logger.info("launch_activation: backfilled palette_colors for %d photos", total_updated)


async def run_startup_activation_background() -> None:
    """应用启动后的低优先级一次性激活任务（绝不阻塞请求，2c4g 内存安全）。"""
    await asyncio.sleep(5.0)
    try:
        if engine.dialect.name == "postgresql":
            # session 级锁必须由独立物理连接持有；业务会话 commit 不会把它提前归池。
            async with engine.connect() as lock_conn:
                acquired = await lock_conn.scalar(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": _ACTIVATION_LOCK_KEY}
                )
                if not acquired:
                    logger.info("launch_activation: another worker holds the startup lock")
                    return
                try:
                    await _run_startup_activation()
                finally:
                    await lock_conn.execute(
                        text("SELECT pg_advisory_unlock(:key)"), {"key": _ACTIVATION_LOCK_KEY}
                    )
                    await lock_conn.commit()
        else:
            # SQLite 单进程测试无需分布式锁。
            await _run_startup_activation()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("launch_activation skipped due to error: %s", exc)


def start_launch_activation_task() -> asyncio.Task[Any] | None:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    return asyncio.create_task(run_startup_activation_background(), name="launch-activation")
