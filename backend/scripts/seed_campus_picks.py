"""从 backend 运行 python -m scripts.seed_campus_picks [--apply] [--include-campus-tagged]。"""
import argparse
import asyncio
import re
import sys
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import AsyncSessionLocal
from app.models.collection import Collection, CollectionPhoto
from app.models.photo import Photo

VERIFIED_IDS = (
    "c4512fac-4d5a-4d6e-8b96-3b00eb69a880",
    "6bc1d784-2869-5c61-9ad6-9c18a014e7a3",
    "458e2468-ce07-4844-9739-36d8e460881f",
    "36b9e76b-82ef-579e-9694-d2ba40d25106",
    "959ed62e-9905-48de-82ae-de37f6fac0e3",
    "801615e3-609d-48f9-9b84-5c7912a846f7",
    "2d504bce-0928-4c6a-aa11-79729b1d5ced",
    "54c46129-e07a-4c7d-9799-569fda8865dc",
    "f4b6c9e6-c054-47e4-89b8-bf94171db94c",
    "de0143c7-e269-4a1f-9d09-0107547147d8",
    "227a04b0-b65d-4f88-8f1c-3ebdb5cb8444",
    "fef69ddd-879f-50ec-8651-2807cd592b0a",
    "c67780d8-b3ee-43e9-a404-8c9bd4136c00",
    "699e562f-38d3-420c-ba23-df55242c22ba",
    "6b998c56-fa34-5813-bdf6-ec39cf985fe8",
    "425d15af-fdc1-5b5f-9850-36397ebf7563",
)
CAMPUS = re.compile(
    "北化|北京化工大学|校园|校区|校门|校名|教学楼|图书馆|钟楼|一教|二教|三教|实验楼|"
    "宿舍|操场|体育场|体育馆|食堂|学院楼|礼堂|校道|篮球场|红砖楼|学生活动中心"
)
EXCLUDE = re.compile("天坛|天津|蓬莱|高铁|硬座|火车|海港|猫|狗|咖啡机|故宫|长城|颐和园|外滩")


async def seed(db: AsyncSession, *, apply=False, include_campus_tagged=False):
    public = (Photo.status == "approved", Photo.privacy_level == "normal", Photo.is_aigc.is_(False))
    found = set(await db.scalars(select(Photo.id).where(*public, Photo.id.in_(VERIFIED_IDS))))
    real = [pid for pid in VERIFIED_IDS if pid in found]
    picks = [pid for pid in VERIFIED_IDS[:12] if pid in found]
    if len(found) != len(VERIFIED_IDS):
        print("缺失或不可公开，跳过", [pid for pid in VERIFIED_IDS if pid not in found])
    if include_campus_tagged:
        rows = await db.stream(select(
            Photo.id, Photo.title, Photo.description, Photo.filename, Photo.search_document,
        ).where(*public, Photo.campus == "昌平校区", Photo.id.not_in(VERIFIED_IDS))
        .order_by(Photo.published_at.desc(), Photo.id))
        async for pid, *fields in rows:
            text = " ".join(filter(None, fields))
            if CAMPUS.search(text) and not EXCLUDE.search(text):
                real.append(pid)

    for slug, title, ids, landmark in (
        ("campus-real", "北化校园实景精选池", real, VERIFIED_IDS[2]),
        ("campus-picks", "首页北化精选", picks, VERIFIED_IDS[3]),
    ):
        print("apply" if apply else "dry-run", slug, len(ids))
        col = await db.scalar(select(Collection).options(noload(Collection.cover_photo))
                              .where(Collection.slug == slug).with_for_update())
        if col and col.kind != "editorial":
            raise ValueError(f"{slug} 已由非编辑专题占用")
        if not apply:
            continue
        if not picks:
            raise ValueError("没有可用的已核验首页作品，取消更新")
        if col is None:
            col = Collection(slug=slug, kind="editorial", title=title)
            db.add(col)
        col.title = title
        col.status, col.visibility = "published", "public"
        col.cover_photo_id = landmark if landmark in ids else ids[0]
        await db.flush()
        current = {item.photo_id: item for item in await db.scalars(
            select(CollectionPhoto).options(noload(CollectionPhoto.photo))
            .where(CollectionPhoto.collection_id == col.id)
        )}
        stale = current.keys() - set(ids)
        if stale:
            await db.execute(delete(CollectionPhoto).where(
                CollectionPhoto.collection_id == col.id, CollectionPhoto.photo_id.in_(stale),
            ))
        for position, pid in enumerate(ids):
            if pid in current:
                current[pid].position = position
            else:
                db.add(CollectionPhoto(collection_id=col.id, photo_id=pid, position=position))
    return len(real), len(picks)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只列出计划（默认）")
    mode.add_argument("--apply", action="store_true", help="提交两个专题的变更")
    parser.add_argument("--include-campus-tagged", action="store_true")
    args = parser.parse_args()
    async with AsyncSessionLocal() as db:
        await seed(db, apply=args.apply, include_campus_tagged=args.include_campus_tagged)
        if args.apply:
            await db.commit()


if __name__ == "__main__":
    asyncio.run(main())
