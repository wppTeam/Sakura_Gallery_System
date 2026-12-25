"""按拍摄月份校正已过审作品的季节。默认预览，传 --apply 分批提交。"""
import argparse
import asyncio
import sys
from pathlib import Path

if __package__ in (None, ""):
    root = Path.cwd() if __file__ == "<stdin>" else Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))

from sqlalchemy import delete, select
from sqlalchemy.orm import load_only

from app.core.database import AsyncSessionLocal, engine
from app.crud.photo import get_tags_for_photos
from app.models import Photo, PhotoClassification, TaxonomyFacet, TaxonomyNode
from app.services.search_index import build_search_document, photo_caption
from app.services.taxonomy import LEGACY_SEASON_MAP


def season_for_month(month: int) -> str:
    return ("Winter", "Spring", "Summer", "Autumn")[month % 12 // 3]


async def repair(*, apply=False, session_factory=AsyncSessionLocal):
    scanned = mismatched = repaired = 0
    last_id = None
    async with session_factory() as db:
        facet_id = await db.scalar(select(TaxonomyFacet.id).where(TaxonomyFacet.key == "season"))
        nodes = (await db.execute(
            select(TaxonomyNode.id, TaxonomyNode.name, TaxonomyNode.is_active, TaxonomyNode.is_selectable)
            .where(TaxonomyNode.facet_id == facet_id)
        )).all()
        names = {n.id: LEGACY_SEASON_MAP.get(n.name, n.name) for n in nodes}
        targets = {names[n.id]: n.id for n in nodes if n.is_active and n.is_selectable}
        while True:
            stmt = (
                select(Photo)
                .options(load_only(Photo.id, Photo.title, Photo.captured_at, Photo.season, Photo.exif_data))
                .where(Photo.status == "approved", Photo.captured_at.is_not(None))
                .order_by(Photo.id).limit(100)
            )
            if last_id is not None:
                stmt = stmt.where(Photo.id > last_id)
            if apply:
                stmt = stmt.with_for_update()
            batch = (await db.scalars(stmt)).all()
            if not batch:
                break
            last_id = batch[-1].id
            scanned += len(batch)
            current = {}
            rows = await db.execute(
                select(PhotoClassification.photo_id, PhotoClassification.node_id).where(
                    PhotoClassification.facet_id == facet_id,
                    PhotoClassification.photo_id.in_([p.id for p in batch]),
                )
            )
            for pid, nid in rows:
                current.setdefault(pid, []).append(nid)

            changed = []
            for photo in batch:
                month = photo.captured_at.month
                season = season_for_month(month)
                old = current.get(photo.id, [])
                target = targets.get(season)
                if photo.season == season and (facet_id is None or old == [target]):
                    continue
                mismatched += 1
                if mismatched <= 15:
                    labels = [photo.season or "未标注", *(names.get(n, "未知") for n in old)]
                    print(f"{photo.title or '未命名'} · {month}月 · {' / '.join(dict.fromkeys(labels))} → {season}")
                if facet_id is not None and target is None:
                    print(f"跳过 {photo.id}，缺少可用的 {season} 分类节点")
                    continue
                if apply:
                    photo.season = season
                    if target is not None and old != [target]:
                        # 只替换 season 维度，兼容历史误挂多个季节的作品。
                        await db.execute(delete(PhotoClassification).where(
                            PhotoClassification.photo_id == photo.id,
                            PhotoClassification.facet_id == facet_id,
                        ))
                        db.add(PhotoClassification(photo_id=photo.id, facet_id=facet_id, node_id=target))
                    changed.append(photo)

            if changed:
                tags = await get_tags_for_photos(db, [p.id for p in changed])
                for photo in changed:
                    photo.search_document = build_search_document(
                        caption=photo_caption(photo), tags=tags.get(photo.id),
                    ) or None
            if apply:
                await db.commit()
                repaired += len(changed)
    print(f"scanned={scanned} mismatched={mismatched} repaired={repaired}")
    return scanned, mismatched, repaired


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只查看变更（默认）")
    mode.add_argument("--apply", action="store_true", help="提交变更")
    args = parser.parse_args()
    engine.echo = False
    engine.sync_engine.hide_parameters = True
    try:
        await repair(apply=args.apply)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
