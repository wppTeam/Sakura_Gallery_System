"""v1.4 存量数据一次性激活脚本（完全幂等，可反复执行）。

用法：
    docker exec -w /app -e PYTHONPATH=/app sakura-prod-backend python scripts/activate_v14_launch.py --dry-run
    docker exec -w /app -e PYTHONPATH=/app sakura-prod-backend python scripts/activate_v14_launch.py
"""
from __future__ import annotations

import argparse
import asyncio
import logging

from app.core.database import AsyncSessionLocal
from app.services.launch_activation import (
    activate_admin_seed_licenses,
    backfill_palettes_batch,
    ensure_inaugural_challenges,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


async def run(*, dry_run: bool, palette_limit: int, force_challenges: bool) -> None:
    async with AsyncSessionLocal() as db:
        lic_count = await activate_admin_seed_licenses(db, dry_run=dry_run)
        ch_count = await ensure_inaugural_challenges(
            db, force=force_challenges, dry_run=dry_run
        )
        logger.info(
            "seed_licenses=%d inaugural_challenges=%d (dry_run=%s)",
            lic_count,
            ch_count,
            dry_run,
        )

    total_updated = 0
    total_skipped = 0
    remaining = palette_limit
    while remaining > 0:
        batch = min(40, remaining)
        async with AsyncSessionLocal() as db:
            u, s = await backfill_palettes_batch(db, limit=batch, dry_run=dry_run)
        total_updated += u
        total_skipped += s
        remaining -= batch
        if dry_run or (u == 0 and s == 0):
            break
    logger.info(
        "palette_backfill updated=%d skipped=%d (dry_run=%s)",
        total_updated,
        total_skipped,
        dry_run,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Activate v1.2-v1.4 launch catalog data")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--palette-limit", type=int, default=600)
    parser.add_argument("--force-challenges", action="store_true")
    args = parser.parse_args()
    asyncio.run(
        run(
            dry_run=args.dry_run,
            palette_limit=args.palette_limit,
            force_challenges=args.force_challenges,
        )
    )


if __name__ == "__main__":
    main()
