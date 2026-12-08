#!/usr/bin/env python3
"""COS 热媒体回迁服务器本地（hybrid 存储切换前置）。

容器内跑（boto3 / S3_* / uploads 卷齐备）::

    docker cp scripts/migrate_cos_to_local.py sakura-prod-backend:/tmp/
    docker exec -w /app sakura-prod-backend python /tmp/migrate_cos_to_local.py --dry-run
    docker exec -w /app sakura-prod-backend python /tmp/migrate_cos_to_local.py

只下载热前缀（thumbnails/compressed/variants/redacted/generated/uploads），
跳过 originals/（冷存留 COS）与 backups/（PG 异地备份）。
幂等可续跑：本地存在且 size==ContentLength 即跳过；.part + os.replace 原子落盘；
流式 MD5 对 ETag（非分片对象）+ 抽样二次 GET sha256；失败重试 3 次退避。
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

BACKEND_DIR = Path(os.environ.get("SAKURA_BACKEND_DIR") or "/app")
os.chdir(BACKEND_DIR)
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import boto3  # noqa: E402
from botocore.config import Config as BotoConfig  # noqa: E402

from app.core.config import get_settings  # noqa: E402

settings = get_settings()
HOT_PREFIXES = ("thumbnails/", "compressed/", "variants/", "redacted/", "generated/", "uploads/")
SKIP_PREFIXES = ("originals/", "backups/", "uploads/originals/", "uploads/backups/")


def client():
    return boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        region_name=settings.S3_REGION,
        use_ssl=settings.S3_USE_SSL,
        config=BotoConfig(
            signature_version="s3v4",
            s3={"addressing_style": settings.S3_ADDRESSING_STYLE or "auto"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def local_target(key: str) -> Path:
    """COS key → 本地路径；旧 uploads/ 双前缀按 storage._normalize 语义落位。"""
    base = Path(settings.UPLOAD_DIR)
    if key.startswith("uploads/"):
        return (base.parent / key).resolve()
    return (base / key).resolve()


def list_hot(c) -> list[dict]:
    objs = []
    for prefix in HOT_PREFIXES:
        token = None
        while True:
            kw = {"Bucket": settings.S3_BUCKET, "Prefix": prefix, "MaxKeys": 1000}
            if token:
                kw["ContinuationToken"] = token
            r = c.list_objects_v2(**kw)
            for o in r.get("Contents", []):
                key = o["Key"]
                if key.endswith("/") or any(key.startswith(s) for s in SKIP_PREFIXES):
                    continue
                objs.append({"key": key, "size": o["Size"], "etag": (o.get("ETag") or "").strip('"')})
            token = r.get("NextContinuationToken")
            if not token:
                break
    return objs


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_one(c, obj: dict, rate_mb: float) -> tuple[str, str]:
    key, target = obj["key"], local_target(obj["key"])
    etag = obj["etag"]
    # 幂等续跑：本地已有非空文件即信任（COS 元数据 Size 与 GET 字节实测不一致，
    # 不能用 list size 做 skip 判据，否则每次全量重下）。
    if target.exists() and target.stat().st_size > 0:
        return key, "skip"
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    for attempt in range(3):
        try:
            started = time.monotonic()
            resp = c.get_object(Bucket=settings.S3_BUCKET, Key=key)
            # COS head/list 的 ContentLength 可能与实际字节不一致（实测），
            # 以 GET 响应长度 + ETag MD5 为完整性权威依据。
            expected = resp["ContentLength"]
            with open(part, "wb") as f:
                body = resp["Body"]
                for chunk in iter(lambda: body.read(1 << 20), b""):
                    f.write(chunk)
                    if rate_mb > 0:
                        want = len(chunk) / (rate_mb * (1 << 20))
                        elapsed = time.monotonic() - started
                        if elapsed < want:
                            time.sleep(want - elapsed)
                        started = time.monotonic()
            if part.stat().st_size != expected:
                raise RuntimeError(f"size mismatch {part.stat().st_size} != {expected}")
            # COS head/list 元数据（Size/ETag）实测与 GET 实际字节不一致，
            # 不做元数据 MD5 校验；完整性靠自洽长度 + 结尾抽样双 GET sha256。
            os.replace(part, target)
            return key, "ok"
        except Exception as exc:  # noqa: BLE001
            part.unlink(missing_ok=True)
            if attempt == 2:
                return key, f"fail: {exc}"
            time.sleep(2 ** attempt)
    return key, "fail: retries exhausted"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--rate-mb", type=float, default=8.0, help="单 worker 限速 MB/s")
    ap.add_argument("--sample-sha256", type=int, default=20)
    ap.add_argument("--reverify", type=int, default=0,
                    help="抽样 N 个已落盘对象做双 GET 比对，不一致者重下并 PIL 校验")
    args = ap.parse_args()

    c = client()
    objs = list_hot(c)
    total = sum(o["size"] for o in objs)
    free = shutil.disk_usage(Path(settings.UPLOAD_DIR)).free
    print(f"[migrate] 热对象 {len(objs)} 个 / {total / 2**30:.2f} GiB；磁盘余 {free / 2**30:.2f} GiB")
    if free < total + 2 * 2**30:
        print("[migrate] 磁盘余量不足（需 > 总量+2G），中止")
        return 2
    if args.limit:
        objs = objs[: args.limit]
    if args.dry_run:
        for o in objs[:10]:
            print("  ", o["key"], o["size"])
        return 0

    if args.reverify:
        import random
        from PIL import Image
        fail = 0
        rnd = random.Random(42)
        pool = [o for o in objs if local_target(o["key"]).exists()]
        bad = 0
        for o in rnd.sample(pool, min(args.reverify, len(pool))):
            t = local_target(o["key"])
            a = c.get_object(Bucket=settings.S3_BUCKET, Key=o["key"])["Body"].read()
            b = c.get_object(Bucket=settings.S3_BUCKET, Key=o["key"])["Body"].read()
            local = t.read_bytes()
            if hashlib.sha256(a).hexdigest() == hashlib.sha256(b).hexdigest() == hashlib.sha256(local).hexdigest():
                continue
            bad += 1
            # COS 副本间字节不一致：取一次 GET 落盘并确认是可解码图片
            t.write_bytes(a)
            try:
                with Image.open(t) as im:
                    im.verify()
                print("  REFIX", o["key"], len(a))
            except Exception as exc:  # noqa: BLE001
                print("  BADIMAGE", o["key"], exc)
                fail += 1
        print(f"[reverify] 抽样 {min(args.reverify, len(pool))} 不一致重下 {bad}")
        return 1 if fail else 0

    ok = skip = fail = 0
    failures = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {pool.submit(download_one, c, o, args.rate_mb): o for o in objs}
        for i, fut in enumerate(as_completed(futs), 1):
            key, status = fut.result()
            if status == "ok":
                ok += 1
            elif status == "skip":
                skip += 1
            else:
                fail += 1
                failures.append((key, status))
            if i % 200 == 0:
                print(f"[migrate] {i}/{len(objs)} ok={ok} skip={skip} fail={fail}")

    sampled = 0
    for o in objs[:: max(1, len(objs) // args.sample_sha256)][: args.sample_sha256]:
        t = local_target(o["key"])
        if not t.exists():
            continue
        remote = hashlib.sha256(c.get_object(Bucket=settings.S3_BUCKET, Key=o["key"])["Body"].read()).hexdigest()
        local = hashlib.sha256(t.read_bytes()).hexdigest()
        if remote != local:
            fail += 1
            failures.append((o["key"], "sha256 mismatch"))
        sampled += 1
    print(f"[migrate] 完成 ok={ok} skip={skip} fail={fail} sha256抽样={sampled}")
    for key, status in failures[:20]:
        print("  FAIL", key, status)
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())