#!/usr/bin/env python3
"""复扫 NAS 批次中的公开人像，并根据已生成报告执行可逆分层。

在 backend 环境运行：
    backend/.venv/bin/python scripts/rescreen_portraits.py --limit 20
    backend/.venv/bin/python scripts/rescreen_portraits.py --apply

默认只分析并写 .tmp/portrait_rescreen/report.json；--apply 不再调用模型，
只处理报告中 has_identifiable_person=true 的记录。报告支持断点续跑。
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from sqlalchemy import or_, select  # noqa: E402

from app.core.database import AsyncSessionLocal  # noqa: E402
from app.models.photo import Photo  # noqa: E402
from app.services import privacy  # noqa: E402
from app.services.audit import log_audit  # noqa: E402
from app.services.curation import sync_photo_curation  # noqa: E402
from app.services.storage import get_storage  # noqa: E402
from app.services.upload_preflight import analyze_preview_data  # noqa: E402

DEFAULT_STATE = REPO_ROOT / ".tmp" / "nas_upload" / "state.json"
DEFAULT_REPORT = REPO_ROOT / ".tmp" / "portrait_rescreen" / "report.json"


def _load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _save_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


def _nas_photo_ids(state_path: Path) -> list[str]:
    state = _load_json(state_path, {})
    return list(
        dict.fromkeys(
            row["photo_id"]
            for row in state.get("uploaded", {}).values()
            if row.get("photo_id")
        )
    )


def _read_preview(photo: Photo) -> bytes:
    from PIL import Image, ImageOps

    storage = get_storage()
    path = photo.thumb_path or photo.compressed_path or photo.original_path
    if not path:
        raise ValueError("作品缺少可读媒体")
    with storage.local_copy(path) as local_path:
        with Image.open(local_path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=82, optimize=True)
            return buffer.getvalue()


async def scan(args: argparse.Namespace) -> int:
    ids = _nas_photo_ids(args.state)
    report = _load_json(args.report, {"items": {}})
    items = report.setdefault("items", {})
    async with AsyncSessionLocal() as db:
        photos = (
            await db.execute(
                select(Photo)
                .where(
                    Photo.id.in_(ids),
                    Photo.status == "approved",
                    or_(
                        Photo.privacy_level.is_(None),
                        Photo.privacy_level != "sensitive",
                    ),
                )
                .order_by(Photo.created_at.asc())
            )
        ).scalars().all()

    todo = [
        photo
        for photo in photos
        if args.force or items.get(photo.id, {}).get("status") != "completed"
    ]
    if args.limit:
        todo = todo[: args.limit]
    print(f"[scan] 目标 {len(photos)}，已有报告 {len(items)}，本次 {len(todo)}")
    semaphore = asyncio.Semaphore(args.concurrency)
    lock = asyncio.Lock()
    completed = 0

    async def one(photo: Photo) -> None:
        nonlocal completed
        async with semaphore:
            entry = {
                "title": photo.title,
                "created_at": photo.created_at.isoformat() if photo.created_at else None,
            }
            try:
                data = await asyncio.to_thread(_read_preview, photo)
                async with AsyncSessionLocal() as db:
                    analysis = await analyze_preview_data(
                        db,
                        data,
                        operation="portrait.rescreen",
                        ref_type="photo",
                        ref_id=photo.id,
                    )
                    await db.commit()
                entry.update(
                    {
                        "status": "completed",
                        "has_identifiable_person": analysis.data["has_identifiable_person"],
                        "confidence": analysis.data["confidence"],
                        "suggested_tier": analysis.data["suggested_tier"],
                        "reason": analysis.data["reason"],
                        "model_id": analysis.result.model_id,
                        "latency_ms": analysis.result.latency_ms,
                    }
                )
            except Exception as exc:  # noqa: BLE001
                entry.update(
                    {
                        "status": "failed",
                        "error": f"{exc.__class__.__name__}: {exc}"[:300],
                    }
                )
        async with lock:
            items[photo.id] = entry
            completed += 1
            if completed % 5 == 0 or completed == len(todo):
                _save_report(args.report, report)
                print(f"[scan] {completed}/{len(todo)}")

    await asyncio.gather(*(one(photo) for photo in todo))
    report["updated_at"] = datetime.utcnow().isoformat(timespec="seconds")
    _save_report(args.report, report)
    flagged = sum(
        bool(item.get("has_identifiable_person"))
        for item in items.values()
        if item.get("status") == "completed"
    )
    failed = sum(item.get("status") == "failed" for item in items.values())
    print(f"[scan] 报告 {args.report}；人像建议 {flagged}，失败 {failed}")
    return 0


async def apply(args: argparse.Namespace) -> int:
    report = _load_json(args.report, None)
    if not report or not isinstance(report.get("items"), dict):
        raise SystemExit("请先生成复扫报告")
    flagged_ids = [
        photo_id
        for photo_id, item in report["items"].items()
        if item.get("status") == "completed" and item.get("has_identifiable_person") is True
    ]
    if args.limit:
        flagged_ids = flagged_ids[: args.limit]
    marked = missing = failed = 0
    for photo_id in flagged_ids:
        async with AsyncSessionLocal() as db:
            photo = await db.get(Photo, photo_id)
            if photo is None:
                missing += 1
                continue
            try:
                redacted_ready = await privacy.mark_photo_sensitive(
                    db, photo, reason="portrait.rescreen"
                )
                await sync_photo_curation(db, photo)
                await log_audit(
                    db,
                    user_id=None,
                    action="photo.privacy",
                    resource_type="photo",
                    resource_id=photo.id,
                    detail=json.dumps(
                        {"level": "sensitive", "reason": "NAS 批次人像复扫"},
                        ensure_ascii=False,
                    ),
                )
                await db.commit()
                report["items"][photo_id]["applied"] = True
                report["items"][photo_id]["redacted_ready"] = redacted_ready
                marked += 1
                print(f"[apply] {photo_id} redacted_ready={redacted_ready}")
            except Exception as exc:  # noqa: BLE001
                await db.rollback()
                failed += 1
                print(f"[apply] {photo_id} 失败: {exc}")
            _save_report(args.report, report)
    print(f"[apply] 分层 {marked}，不存在 {missing}，失败 {failed}")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--apply", action="store_true", help="只应用已有报告，不调用模型")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--force", action="store_true", help="重新分析已有完成记录")
    args = parser.parse_args()
    if args.apply:
        return asyncio.run(apply(args))
    return asyncio.run(scan(args))


if __name__ == "__main__":
    raise SystemExit(main())
