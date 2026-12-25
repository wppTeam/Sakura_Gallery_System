"""种入两期北化校园征集。已存在的 slug 不变，传 --apply 写入。"""
import argparse
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    root = Path.cwd() if __file__ == "<stdin>" else Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))

from sqlalchemy import select

from app.core.database import AsyncSessionLocal, engine
from app.models.collection import Collection

CHALLENGES = (
    {
        "slug": "buct-before-8am-2026",
        "title": "北化早八之前 · 晨光征集",
        "subtitle": "摄影征集 · 在第一节课前遇见校园",
        "description": "拍下早八之前的北化。第一辆单车、操场上的晨跑、图书馆窗边的第一束光，都值得记录。",
        "challenge_rules": "请投稿早晨 8 点前在北化拍摄的原创实景照片，注明时间与地点。可识别人物须获得本人同意。",
    },
    {
        "slug": "buct-liuhu-parallel-2026",
        "title": "柳湖静心亭的另一种天光 · AI 实景共创",
        "subtitle": "AI / Remix 征集 · 为静心亭换一片天空",
        "description": "从柳湖静心亭的实景出发，保留亭子与湖岸的轮廓，用 AI 重新想象云层、季节与倒影。",
        "challenge_rules": "请使用本人拍摄或获授权可二创的实景图，提交 AI 生成或 Remix 作品，声明 AI 生成并注明原作与授权。",
    },
)


async def seed(*, apply=False, session_factory=AsyncSessionLocal):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    created = 0
    async with session_factory() as db:
        for spec in CHALLENGES:
            slug = spec["slug"]
            if await db.scalar(select(Collection.id).where(Collection.slug == slug)):
                print("skip", slug)
                continue
            print("apply" if apply else "dry-run", slug, spec["title"])
            if apply:
                db.add(Collection(
                    **spec, kind="challenge", status="published", visibility="public",
                    challenge_starts_at=now, challenge_ends_at=now + timedelta(days=60),
                ))
                created += 1
        if apply:
            await db.commit()
    return created


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只查看变更（默认）")
    mode.add_argument("--apply", action="store_true", help="提交变更")
    args = parser.parse_args()
    engine.echo = False
    engine.sync_engine.hide_parameters = True
    try:
        await seed(apply=args.apply)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
