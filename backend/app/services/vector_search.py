"""向量存取与余弦检索（PG bytea + numpy，2c4g 友好）。

规模约定：≤2 万条 × 1024 维 float32 ≈ 80MB，单次全量点积 <10ms，
不需要 ANN 索引；超过 5 万条再升级 pgvector HNSW（届时保持同一模型回填）。
向量一律 L2 归一化后存储，余弦相似度 = 点积。
"""

from __future__ import annotations

import logging
from typing import Sequence

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.photo_embedding import PhotoEmbedding

logger = logging.getLogger(__name__)
settings = get_settings()


def current_model() -> str:
    return settings.MULTIMODAL_EMBEDDING_MODEL


def encode_vector(vector: Sequence[float]) -> bytes:
    return np.asarray(vector, dtype="<f4").tobytes()


def decode_vector(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f4")


async def upsert_photo_embedding(
    db: AsyncSession,
    photo_id: str,
    vector: Sequence[float],
    *,
    model: str | None = None,
) -> None:
    """写入 / 覆盖作品向量（flush 不 commit，由调用方决定事务边界）。"""
    model = model or current_model()
    row = await db.get(PhotoEmbedding, photo_id)
    blob = encode_vector(vector)
    if row is None:
        db.add(PhotoEmbedding(photo_id=photo_id, model=model, dim=len(vector), vector=blob))
    else:
        row.model = model
        row.dim = len(vector)
        row.vector = blob
    await db.flush()


async def get_photo_embedding(
    db: AsyncSession,
    photo_id: str,
    *,
    model: str | None = None,
) -> np.ndarray | None:
    row = await db.get(PhotoEmbedding, photo_id)
    if row is None or row.model != (model or current_model()):
        return None
    return decode_vector(row.vector)


async def load_matrix(
    db: AsyncSession,
    photo_ids: Sequence[str],
    *,
    model: str | None = None,
) -> tuple[list[str], np.ndarray | None]:
    """按候选 id 批量取向量，返回 (有向量的 id 顺序, 矩阵)；无数据返回 (…, None)。"""
    if not photo_ids:
        return [], None
    rows = (
        await db.execute(
            select(PhotoEmbedding).where(
                PhotoEmbedding.photo_id.in_(list(photo_ids)),
                PhotoEmbedding.model == (model or current_model()),
            )
        )
    ).scalars().all()
    if not rows:
        return [], None
    by_id = {row.photo_id: decode_vector(row.vector) for row in rows}
    ids = [pid for pid in photo_ids if pid in by_id]
    matrix = np.stack([by_id[pid] for pid in ids]) if ids else None
    return ids, matrix


def cosine_top_k(
    query: Sequence[float],
    ids: Sequence[str],
    matrix: np.ndarray,
    *,
    limit: int = 12,
    min_score: float = 0.0,
    exclude_id: str | None = None,
) -> list[tuple[str, float]]:
    """归一化 query 与矩阵点积，返回 [(photo_id, score)] 降序前 limit 条。"""
    if matrix is None or not len(ids):
        return []
    q = np.asarray(query, dtype=np.float32)
    norm = float(np.linalg.norm(q))
    if norm <= 0:
        return []
    scores = matrix @ (q / norm)
    order = np.argsort(-scores)
    hits: list[tuple[str, float]] = []
    for index in order:
        photo_id = ids[int(index)]
        if exclude_id is not None and photo_id == exclude_id:
            continue
        score = float(scores[int(index)])
        if score < min_score:
            break
        hits.append((photo_id, score))
        if len(hits) >= limit:
            break
    return hits