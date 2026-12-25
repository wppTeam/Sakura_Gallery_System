"""按主键分批清理 photos.exif_data 的 NUL。默认只读，--apply 才写入。"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import Text, cast, select, update

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import AsyncSessionLocal, engine
from app.models.photo import Photo


def _strip_nul(value):
    # 存量可能有合法的 JSON null，不能用上传清洗器过滤空值或业务字段。
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_strip_nul(item) for item in value]
    if isinstance(value, dict):
        cleaned = {_strip_nul(k): _strip_nul(v) for k, v in value.items()}
        if len(cleaned) != len(value):
            raise ValueError("NUL removal would merge keys")
        return cleaned
    return value


async def repair(*, apply=False, batch_size=50, session_factory=AsyncSessionLocal):
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    scanned = matched = repaired = skipped = 0
    last_id = None
    # 不在 PG 对 JSON 用 ->> 等解析操作，含 \u0000 的历史行会引发转换异常。
    raw_exif = cast(Photo.exif_data, Text)
    async with session_factory() as db:
        while True:
            stmt = select(Photo.id, raw_exif).order_by(Photo.id).limit(batch_size)
            if last_id is not None:
                stmt = stmt.where(Photo.id > last_id)
            rows = (await db.execute(stmt)).all()
            if not rows:
                break
            last_id = rows[-1][0]
            scanned += len(rows)
            for pid, raw in rows:
                if raw is None:
                    continue
                try:
                    value = json.loads(raw)
                    cleaned = _strip_nul(value)
                except (ValueError, RecursionError):
                    skipped += 1
                    continue
                if cleaned == value:
                    continue
                matched += 1
                if apply:
                    # 比较原始文本，避免覆盖扫描期间新增的标签或变体。
                    result = await db.execute(
                        update(Photo.__table__)
                        .where(Photo.id == pid, raw_exif == raw)
                        .values(exif_data=cleaned, updated_at=Photo.updated_at)
                    )
                    repaired += result.rowcount
                    skipped += int(result.rowcount == 0)
            if apply:
                await db.commit()
            else:
                await db.rollback()
    print(f"scanned={scanned} matched={matched} repaired={repaired} skipped={skipped}")
    return scanned, matched, repaired, skipped


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只扫描（默认）")
    mode.add_argument("--apply", action="store_true", help="逐批提交修复")
    parser.add_argument("--batch-size", type=int, default=50)
    args = parser.parse_args()
    if args.batch_size <= 0:
        parser.error("--batch-size must be positive")
    engine.echo = False
    engine.sync_engine.hide_parameters = True
    try:
        await repair(apply=args.apply, batch_size=args.batch_size)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
