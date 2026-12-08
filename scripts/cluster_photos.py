#!/usr/bin/env python3
"""作品视觉聚类（离线 KMeans，numpy 实现，无 sklearn 依赖）。

    backend/.venv/bin/python scripts/cluster_photos.py --dry-run
    backend/.venv/bin/python scripts/cluster_photos.py            # k 自动
    backend/.venv/bin/python scripts/cluster_photos.py --k 12

只对已发布、非人像敏感且有当前模型向量的作品聚类；结果整表替换
（photo_clusters 只保留最近一次运行）。聚类本身不产生 AI 调用费用，
向量来自 backfill_embeddings.py / 上传后台任务。
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(globals().get("__file__") or ".").resolve().parents[1]
BACKEND_DIR = Path(os.environ.get("SAKURA_BACKEND_DIR") or REPO_ROOT / "backend")
os.chdir(BACKEND_DIR)
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import numpy as np  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import app.models  # noqa: E402,F401
from app.core.database import AsyncSessionLocal  # noqa: E402
from app.models.photo import Photo  # noqa: E402
from app.models.photo_cluster import PhotoCluster  # noqa: E402
from app.models.photo_embedding import PhotoEmbedding  # noqa: E402
from app.services.vector_search import current_model, decode_vector  # noqa: E402


def kmeans(matrix: np.ndarray, k: int, *, seed: int = 42, max_iter: int = 60) -> tuple[np.ndarray, np.ndarray]:
    """kmeans++ 初始化 + Lloyd 迭代。向量已 L2 归一化，用欧氏距离等价余弦。"""
    rng = np.random.default_rng(seed)
    n = matrix.shape[0]
    k = min(k, n)
    centers = [matrix[int(rng.integers(n))]]
    closest = np.full(n, np.inf)
    for _ in range(1, k):
        dist = np.linalg.norm(matrix - centers[-1], axis=1) ** 2
        closest = np.minimum(closest, dist)
        total = float(closest.sum())
        if total <= 0:
            centers.append(matrix[int(rng.integers(n))])
            continue
        probs = closest / total
        centers.append(matrix[int(rng.choice(n, p=probs))])
    centroids = np.stack(centers)
    labels = np.zeros(n, dtype=int)
    for _ in range(max_iter):
        dists = np.linalg.norm(matrix[:, None, :] - centroids[None, :, :], axis=2)
        new_labels = np.argmin(dists, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c in range(k):
            members = matrix[labels == c]
            if len(members):
                centroids[c] = members.mean(axis=0)
    dists = np.linalg.norm(matrix - centroids[labels], axis=1)
    return labels, dists


async def run(k: int | None, dry_run: bool) -> None:
    model = current_model()
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(PhotoEmbedding.photo_id, PhotoEmbedding.vector, Photo.title)
                .join(Photo, Photo.id == PhotoEmbedding.photo_id)
                .where(
                    PhotoEmbedding.model == model,
                    Photo.status == "approved",
                    (Photo.privacy_level.is_(None)) | (Photo.privacy_level != "sensitive"),
                )
            )
        ).all()
    if len(rows) < 4:
        sys.exit(f"只有 {len(rows)} 张作品有向量，先跑 backfill_embeddings.py")

    ids = [row.photo_id for row in rows]
    matrix = np.stack([decode_vector(row.vector) for row in rows])
    auto_k = max(4, min(24, len(rows) // 20))
    k = k or auto_k
    labels, distances = kmeans(matrix, k)
    sizes = Counter(int(label) for label in labels)
    print(f"[cluster] {len(rows)} 张作品 → {len(sizes)} 簇（k={k}）")
    for c in sorted(sizes, key=lambda x: -sizes[x]):
        members = [i for i in range(len(rows)) if labels[i] == c]
        members.sort(key=lambda i: distances[i])
        sample = "、".join(str(rows[i].title or "未命名")[:12] for i in members[:3])
        print(f"  簇 {c:2d}: {sizes[c]:3d} 张  典型：{sample}")
    if dry_run:
        return

    async with AsyncSessionLocal() as db:
        await db.execute(delete(PhotoCluster))
        for i, photo_id in enumerate(ids):
            db.add(PhotoCluster(
                photo_id=photo_id,
                cluster_id=int(labels[i]),
                distance=float(distances[i]),
                model=model,
            ))
        await db.commit()
    print(f"[cluster] 已写入 photo_clusters（{len(ids)} 行，整表替换）")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--k", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    asyncio.run(run(args.k, args.dry_run))


if __name__ == "__main__":
    main()