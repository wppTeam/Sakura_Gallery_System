#!/usr/bin/env python3
"""存量作品视觉向量回填（幂等，可反复跑）。

    backend/.venv/bin/python scripts/backfill_embeddings.py --dry-run
    backend/.venv/bin/python scripts/backfill_embeddings.py --limit 50
    backend/.venv/bin/python scripts/backfill_embeddings.py --force   # 换模型后全量重算

只处理有缩略图、非人像敏感的作品；已有当前模型向量的跳过（--force 除外）。
百炼 multimodal-embedding-v1 限流 RPM 120，这里并发 2 + 节流，远低于上限。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(globals().get("__file__") or ".").resolve().parents[1]
BACKEND_DIR = Path(os.environ.get("SAKURA_BACKEND_DIR") or REPO_ROOT / "backend")
os.chdir(BACKEND_DIR)
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import select  # noqa: E402

import app.models  # noqa: E402,F401
from app.core.database import AsyncSessionLocal  # noqa: E402
from app.models.photo import Photo  # noqa: E402
from app.models.photo_embedding import PhotoEmbedding  # noqa: E402
from app.services.embedding_client import embedding_enabled  # noqa: E402
from app.services.photo_embedding import embed_photo_by_id  # noqa: E402
from app.services.vector_search import current_model  # noqa: E402


async def run(limit: int | None, force: bool, dry_run: bool) -> None:
    if not embedding_enabled():
        sys.exit("embedding 未启用：需要 DASHSCOPE_API_KEY 且 VISUAL_EMBEDDING_ENABLED=true")
    model = current_model()
    async with AsyncSessionLocal() as db:
        stmt = select(Photo.id, Photo.title).where(
            Photo.thumb_path.isnot(None),
            Photo.thumb_path != "",
            (Photo.privacy_level.is_(None)) | (Photo.privacy_level != "sensitive"),
        )
        if not force:
            stmt = stmt.where(
                ~Photo.id.in_(
                    select(PhotoEmbedding.photo_id).where(PhotoEmbedding.model == model)
                )
            )
        rows = (await db.execute(stmt)).all()
    ids = [str(row.id) for row in rows]
    if limit:
        ids = ids[:limit]
    print(f"[backfill] 模型 {model}，待处理 {len(ids)} 张")
    if dry_run:
        for row in rows[:10]:
            print(f"  {row.id} {row.title}")
        return

    sem = asyncio.Semaphore(2)
    ok = fail = 0
    started = time.monotonic()

    async def one(photo_id: str) -> None:
        nonlocal ok, fail
        async with sem:
            success = await embed_photo_by_id(photo_id)
            if success:
                ok += 1
            else:
                fail += 1
            done = ok + fail
            if done % 20 == 0:
                print(f"[backfill] {done}/{len(ids)} ok={ok} fail={fail}")
            await asyncio.sleep(0.5)  # 节流：≤2 req/s，远低于 RPM 120

    await asyncio.gather(*(one(pid) for pid in ids))
    elapsed = time.monotonic() - started
    print(f"[backfill] 完成 ok={ok} fail={fail}，耗时 {elapsed:.0f}s")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    asyncio.run(run(args.limit, args.force, args.dry_run))


if __name__ == "__main__":
    main()