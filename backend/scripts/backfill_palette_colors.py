"""回填存量作品的 5 色主色板（photos.palette_colors）。

用法（容器内）：
    docker exec -w /app -e PYTHONPATH=/app <backend> python scripts/backfill_palette_colors.py --dry-run
    docker exec -w /app -e PYTHONPATH=/app <backend> python scripts/backfill_palette_colors.py --limit 200
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.photo import Photo
from app.services.spectrum import extract_palette_colors
from app.services.storage import get_storage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


async def backfill(*, dry_run: bool = False, limit: int = 0, force: bool = False) -> None:
    storage = get_storage()
    async with AsyncSessionLocal() as db:
        stmt = select(Photo).order_by(Photo.created_at.desc())
        if not force:
            stmt = stmt.where(Photo.palette_colors.is_(None))
        if limit > 0:
            stmt = stmt.limit(limit)
        photos = (await db.execute(stmt)).scalars().all()
        logger.info("Found %d photos to backfill palette_colors (dry_run=%s)", len(photos), dry_run)

        updated = 0
        skipped = 0
        for photo in photos:
            key = photo.thumb_path or photo.compressed_path or photo.original_path
            if not key:
                skipped += 1
                continue
            try:
                raw = await asyncio.to_thread(storage.read_bytes, key)
            except Exception as exc:
                logger.warning("Read failed for photo %s (%s): %s", photo.id, key, exc)
                skipped += 1
                continue
            colors = extract_palette_colors(raw, count=5)
            if not colors:
                skipped += 1
                continue
            if not dry_run:
                photo.palette_colors = colors
            updated += 1
            if not dry_run and updated % 50 == 0:
                await db.commit()
                logger.info("Committed %d/%d", updated, len(photos))

        if not dry_run:
            await db.commit()
        logger.info("Done: updated=%d skipped=%d", updated, skipped)


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill photos.palette_colors")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    asyncio.run(backfill(dry_run=args.dry_run, limit=args.limit, force=args.force))


if __name__ == "__main__":
    main()
