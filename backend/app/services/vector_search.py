"""向量存取与余弦检索（PG bytea + numpy，2c4g 友好）。

规模约定：≤2 万条 × 1024 维 float32 ≈ 80MB，单次全量点积 <10ms，
不需要 ANN 索引；超过 5 万条再升级 pgvector HNSW（届时保持同一模型回填）。
向量一律 L2 归一化后存储，余弦相似度 = 点积。
"""

from __future__ import annotations

import logging
import time
from typing import Sequence

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.photo_embedding import PhotoEmbedding

logger = logging.getLogger(__name__)
settings = get_settings()

# 进程内向量缓存：避免每次检索/相似推荐都从 PG 重复拉取数 MB~80MB bytea 并重建矩阵。
# 按 (engine_id, model) 分桶，确保多 SQLite 测试库之间零串扰；写入时主动失效。
_VECTOR_CACHE_TTL_SECONDS = 30.0
_VECTOR_CACHE_MAX_ENTRIES = 20_000
_VECTOR_CACHE: dict[tuple[int, str], tuple[float, dict[str, np.ndarray]]] = {}


def _cache_key(db: AsyncSession, model: str) -> tuple[int, str]:
    bind = getattr(db, "bind", None)
    return (id(bind) if bind is not None else 0, model)


def clear_vector_cache() -> None:
    """清空进程内向量缓存（测试或全量回填后使用）。"""
    _VECTOR_CACHE.clear()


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
    _VECTOR_CACHE.pop(_cache_key(db, model), None)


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
    """按候选 id 批量取向量，返回 (有向量的 id 顺序, 矩阵)；无数据返回 (…, None)。

    使用短 TTL 进程内缓存按模型常驻解码后的 float32 向量，单次请求只查缺失的 id，
    显著降低 512m 容器上的 PG 字节读取与重复分配开销。
    """
    if not photo_ids:
        return [], None
    target_model = model or current_model()
    key = _cache_key(db, target_model)
    now = time.monotonic()
    cached = _VECTOR_CACHE.get(key)
    if cached is not None and (now - cached[0]) < _VECTOR_CACHE_TTL_SECONDS:
        by_id = cached[1]
    else:
        by_id = {}
        _VECTOR_CACHE[key] = (now, by_id)

    missing = [pid for pid in photo_ids if pid not in by_id]
    if missing:
        rows = (
            await db.execute(
                select(PhotoEmbedding.photo_id, PhotoEmbedding.vector).where(
                    PhotoEmbedding.photo_id.in_(missing),
                    PhotoEmbedding.model == target_model,
                )
            )
        ).all()
        if len(by_id) + len(rows) > _VECTOR_CACHE_MAX_ENTRIES:
            by_id.clear()
        for pid, blob in rows:
            by_id[str(pid)] = decode_vector(blob).copy()
        _VECTOR_CACHE[key] = (now, by_id)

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