"""检索执行器：词法（必选）+ facet（必选）+ 百炼多模态向量（可选）融合。

设计约束（2c4g 机器）：
- 词法检索只用 ``lexical_search`` 的一条打分+过滤+分页 SQL，facet 一条聚合 SQL；
- 向量候选先用同一套公开/筛选条件收敛，再从 ``photo_embeddings`` 批量读取，
  由 numpy 做余弦 Top-K；不依赖 Milvus / pgvector / 本地模型；
- 多路结果按 photo_id 去重后用加权 RRF 融合（lexical 0.7 + vector 0.3），
  避免直接比较词法分与余弦分；向量独有结果用一条批量查询补齐详情。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.services import embedding_client, lexical_search, vector_search
from app.services.agent_search.types import RetrievalOutcome, SearchIntent, SearchStep
from app.services.lexical_search import (
    FacetResult,
    SearchHit,
    build_match_reason,
    build_search_terms,
)

logger = logging.getLogger(__name__)
settings = get_settings()

# 加权 RRF：保留词法主导，同时避免把不同量纲的原始分直接相加。
FUSION_LEXICAL_WEIGHT = 0.7
FUSION_VECTOR_WEIGHT = 0.3
RRF_RANK_CONSTANT = 60
_RRF_NORMALIZER = (FUSION_LEXICAL_WEIGHT + FUSION_VECTOR_WEIGHT) / (RRF_RANK_CONSTANT + 1)
# 1024 维 float32 在 2 万候选时矩阵约 80MB；超过后先取最近发布的公开候选。
VECTOR_CANDIDATE_LIMIT = 20_000
# 向量余弦相似度下限：过滤噪声弱匹配，避免无关作品混入 RRF 融合。
VECTOR_MIN_SCORE = 0.22
# 远程 embedding 不应拖住整个搜索；超时后保留词法结果。
VECTOR_EMBED_TIMEOUT_SECONDS = 3.0
# 由 planner 推断出来、可以为了召回而放宽的 facet key
RELAXABLE_TAXONOMY_KEYS = frozenset(
    {
        "building",
        "landmark",
        "landscape",
        "facility",
        "plant",
        "animal",
        "natural_phenomenon",
        "photo_type",
        "technique",
        "gallery_series",
        "gallery_year",
        "award_level",
        "source_type",
    }
)
# 照片列级过滤：放宽时最后才丢（尤其是用户显式选的）
PHOTO_COLUMN_FILTER_KEYS = frozenset({"season", "category", "campus", "tag"})


def _terms_for_intent(query: str, intent: SearchIntent) -> list[str]:
    """query + planner 关键词 + 语义改写短语 → 有限个检索词。"""
    keywords = [item for item in (intent.keywords or []) if isinstance(item, str)]
    semantic = (intent.semantic_query or "").strip()
    cleaned_query = (query or "").strip()
    if semantic and semantic != cleaned_query and len(semantic) <= 80:
        keywords.append(semantic)
    return build_search_terms(cleaned_query, keywords)


def _annotate(hits: list[SearchHit], terms: list[str]) -> None:
    for hit in hits:
        if not hit.match_reason:
            hit.match_reason = build_match_reason(hit, terms)
        if hit.photo_id in (None, ""):
            continue


async def _lexical(
    db: AsyncSession,
    *,
    query: str,
    terms: list[str],
    filters: dict[str, Any],
    limit: int,
    offset: int,
) -> list[SearchHit]:
    hits = await lexical_search.search_photos(
        db,
        query,
        keywords=terms,
        filters=filters,
        limit=limit,
        offset=offset,
    )
    _annotate(hits, terms)
    return hits


async def _is_really_empty(
    db: AsyncSession,
    *,
    query: str,
    terms: list[str],
    filters: dict[str, Any],
    offset: int,
) -> bool:
    """offset > 0 时空页不代表无命中，先数一下总数再决定是否放宽筛选。"""
    if offset <= 0:
        return True
    total = await lexical_search.count_matched(db, query, keywords=terms, filters=filters)
    return total == 0


def _relaxed_filter_candidates(
    filters: dict[str, Any], explicit_filters: dict[str, Any]
) -> list[dict[str, Any]]:
    """为空结果生成由窄到宽的放宽选项（显式筛选永不放宽）。"""
    planner_keys = [key for key in filters if key not in explicit_filters]
    if not planner_keys:
        return []
    candidates: list[dict[str, Any]] = []

    taxonomy_only = [
        key for key in planner_keys if key in RELAXABLE_TAXONOMY_KEYS and key not in explicit_filters
    ]
    if taxonomy_only:
        candidates.append({key: value for key, value in filters.items() if key not in taxonomy_only})

    soft = [key for key in planner_keys if key in PHOTO_COLUMN_FILTER_KEYS]
    if soft:
        candidates.append({key: value for key, value in filters.items() if key not in soft})

    if not candidates:
        candidates.append(dict(explicit_filters))
    return candidates


async def _fuse(
    db: AsyncSession,
    lexical_hits: list[SearchHit],
    vector_results: list[Any],
    *,
    limit: int,
) -> tuple[list[SearchHit], int]:
    """按 photo_id 去重后做加权 RRF，返回 (融合结果, 向量独有的数量)。"""
    lexical_by_id: dict[str, SearchHit] = {}
    lexical_order: list[str] = []
    for hit in lexical_hits:
        photo_id = str(hit.photo_id or "")
        if not photo_id or photo_id in lexical_by_id:
            continue
        lexical_by_id[photo_id] = hit
        lexical_order.append(photo_id)

    vector_order: list[str] = []
    seen_vector: set[str] = set()
    for item in vector_results:
        if isinstance(item, (tuple, list)) and len(item) >= 2:
            raw_photo_id = item[0]
        else:
            raw_photo_id = getattr(item, "photo_id", "")
        photo_id = str(raw_photo_id or "")
        if not photo_id or photo_id in seen_vector:
            continue
        seen_vector.add(photo_id)
        vector_order.append(photo_id)

    if not vector_order:
        return lexical_hits[:limit], 0

    rrf_scores = {photo_id: 0.0 for photo_id in lexical_order}
    for rank, photo_id in enumerate(lexical_order, start=1):
        rrf_scores[photo_id] += FUSION_LEXICAL_WEIGHT / (RRF_RANK_CONSTANT + rank)
    for rank, photo_id in enumerate(vector_order, start=1):
        rrf_scores.setdefault(photo_id, 0.0)
        rrf_scores[photo_id] += FUSION_VECTOR_WEIGHT / (RRF_RANK_CONSTANT + rank)

    vector_only_ids = [pid for pid in vector_order if pid not in lexical_by_id]
    fetched: dict[str, SearchHit] = {}
    if vector_only_ids:
        try:
            fetched = await lexical_search.get_hits_by_ids(db, vector_only_ids)
        except Exception:  # noqa: BLE001 - 补详情失败不影响词法结果
            logger.warning("agent_search: failed to fetch vector-only hits", exc_info=True)
            fetched = {}

    fused: list[tuple[float, SearchHit]] = []
    vector_id_set = set(vector_order)
    for photo_id, hit in lexical_by_id.items():
        if photo_id in vector_id_set and "vector" not in hit.matched_fields:
            hit.matched_fields.append("vector")
        fused.append((rrf_scores[photo_id] / _RRF_NORMALIZER, hit))

    for photo_id in vector_only_ids:
        hit = fetched.get(photo_id)
        if hit is None:
            continue
        hit.matched_fields = ["vector"]
        hit.match_reason = "语义相似"
        fused.append((rrf_scores[photo_id] / _RRF_NORMALIZER, hit))

    fused.sort(key=lambda item: (-item[0], item[1].photo_id))
    results: list[SearchHit] = []
    for score, hit in fused[:limit]:
        hit.score = round(max(0.0, min(1.0, score)), 4)
        results.append(hit)
    return results, len(vector_only_ids)


async def retrieve(
    db: AsyncSession,
    *,
    query: str,
    intent: SearchIntent,
    explicit_filters: Optional[dict[str, Any]] = None,
    limit: int = 20,
    offset: int = 0,
    include_facets: bool = True,
    max_search_calls: Optional[int] = None,
    use_vector: bool = True,
) -> RetrievalOutcome:
    """执行一次检索（不含 planner/explainer 的 LLM 调用）。"""
    explicit_filters = dict(explicit_filters or {})
    terms = _terms_for_intent(query, intent)
    filters = dict(intent.filters or {})
    limit = max(1, min(int(limit or 20), lexical_search.LIMIT_MAX))
    offset = max(0, int(offset or 0))

    try:
        configured_steps = int(settings.AGENT_SEARCH_MAX_STEPS or 3)
    except (TypeError, ValueError):
        configured_steps = 3
    if max_search_calls is None:
        max_search_calls = max(1, configured_steps - 1)

    # 只有向量融合需要从榜首取候选；fast 直接在 SQL 中翻页。
    fetch_limit = min(offset + limit, lexical_search.LIMIT_MAX) if use_vector else limit
    fetch_offset = 0 if use_vector else offset

    steps: list[SearchStep] = []
    fallback_reason: Optional[str] = None

    started = time.perf_counter()
    hits = await _lexical(
        db, query=query, terms=terms, filters=filters, limit=fetch_limit, offset=fetch_offset
    )
    used_filters = dict(filters)
    steps.append(
        SearchStep(
            tool="lexical_search",
            args={
                "query": query,
                "keywords": terms,
                "filters": used_filters,
                "limit": fetch_limit,
                "offset": fetch_offset,
            },
            result_count=len(hits),
            latency_ms=(time.perf_counter() - started) * 1000,
            status="ok" if hits else "empty",
        )
    )

    # 空结果：由窄到宽放宽 planner 推断的过滤条件（最多 max_search_calls-1 次）
    attempts = 1
    while not hits and attempts < max_search_calls:
        if not await _is_really_empty(
            db, query=query, terms=terms, filters=used_filters, offset=offset
        ):
            break
        candidates = _relaxed_filter_candidates(used_filters, explicit_filters)
        candidate = candidates[0] if candidates else None
        if candidate is None or candidate == used_filters:
            break
        started = time.perf_counter()
        hits = await _lexical(
            db, query=query, terms=terms, filters=candidate, limit=fetch_limit, offset=fetch_offset
        )
        used_filters = candidate
        attempts += 1
        steps.append(
            SearchStep(
                tool="lexical_search",
                args={
                    "query": query,
                    "keywords": terms,
                    "filters": used_filters,
                    "limit": fetch_limit,
                    "offset": fetch_offset,
                    "relaxed": True,
                },
                result_count=len(hits),
                latency_ms=(time.perf_counter() - started) * 1000,
                status="ok" if hits else "empty",
            )
        )
        if hits:
            fallback_reason = "filters_relaxed"
            break

    # facet 聚合（一条 SQL，基于最终生效的 filters）
    facets: Optional[FacetResult] = None
    if include_facets:
        started = time.perf_counter()
        try:
            facets = await lexical_search.compute_facets(
                db, query, keywords=terms, filters=used_filters
            )
            facet_status = "ok"
        except Exception:  # noqa: BLE001 - facet 失败不影响结果
            logger.warning("agent_search: facet aggregation failed", exc_info=True)
            facets = None
            facet_status = "degraded"
        steps.append(
            SearchStep(
                tool="facets",
                args={"filters": used_filters},
                result_count=facets.total if facets else 0,
                latency_ms=(time.perf_counter() - started) * 1000,
                status=facet_status,
            )
        )

    # 可选百炼向量增强：配置缺失、超时、无向量都只影响该步骤，不拖垮词法结果。
    vector_step = SearchStep(tool="vector_search", args={"query": query}, status="skipped")
    lexical_hits = list(hits)
    vector_results: list[Any] = []
    try:
        if not use_vector:
            vector_step.status = "skipped:fast_mode"
        elif not embedding_client.embedding_enabled():
            vector_step.status = "skipped:no_vector_dep"
            vector_step.args["reason"] = "multimodal embedding disabled or credentials missing"
        elif not (query or intent.semantic_query):
            vector_step.status = "skipped:empty_query"
        else:
            started = time.perf_counter()
            semantic_query = (intent.semantic_query or query or "").strip()
            vector_step.args.update(
                {
                    "query": semantic_query,
                    "model": vector_search.current_model(),
                    "limit": fetch_limit,
                    "candidate_limit": VECTOR_CANDIDATE_LIMIT,
                }
            )
            try:
                query_vector = await asyncio.wait_for(
                    embedding_client.embed_text(
                        db, text=semantic_query, ref_type="search_query"
                    ),
                    timeout=VECTOR_EMBED_TIMEOUT_SECONDS,
                )
                if query_vector is None:
                    vector_step.status = "skipped:index_unavailable"
                    vector_step.args["reason"] = "embedding_unavailable"
                else:
                    candidate_ids = await lexical_search.list_public_photo_ids(
                        db, filters=used_filters, limit=VECTOR_CANDIDATE_LIMIT
                    )
                    vector_step.args["candidates"] = len(candidate_ids)
                    vector_ids, matrix = await vector_search.load_matrix(db, candidate_ids)
                    vector_step.args["embedded_candidates"] = len(vector_ids)
                    if matrix is None:
                        vector_step.status = "skipped:index_unavailable"
                        vector_step.args["reason"] = "no embeddings for current model"
                    else:
                        vector_results = vector_search.cosine_top_k(
                            query_vector,
                            vector_ids,
                            matrix,
                            limit=fetch_limit,
                            min_score=VECTOR_MIN_SCORE,
                        )
                        if vector_results:
                            vector_step.status = "ok"
                            vector_step.result_count = len(vector_results)
                        else:
                            vector_step.status = "skipped:index_unavailable"
                            vector_step.args["reason"] = "no vector hits"
            except asyncio.TimeoutError:
                vector_step.status = "degraded"
                vector_step.args["reason"] = "embedding_timeout"
                vector_results = []
            except Exception:  # noqa: BLE001 - 向量链路任何异常都不能拖垮检索
                logger.warning(
                    "agent_search: vector search failed, fallback to lexical only", exc_info=True
                )
                vector_step.status = "degraded"
                vector_step.args["reason"] = "vector_search_failed"
                vector_results = []
            vector_step.latency_ms = (time.perf_counter() - started) * 1000
    except Exception:  # noqa: BLE001 - 可用性探测异常同样降级
        logger.warning("agent_search: vector availability probe failed", exc_info=True)
        vector_step.status = "degraded"
        vector_results = []
    steps.append(vector_step)

    fused_hits = lexical_hits
    if vector_results:
        fused_hits, vector_only = await _fuse(
            db, lexical_hits, vector_results, limit=fetch_limit
        )
        vector_step.args["vector_only"] = vector_only
        vector_step.args["fusion"] = "weighted_rrf"
        vector_step.args["rrf_k"] = RRF_RANK_CONSTANT
    if use_vector:
        fused_hits = fused_hits[offset : offset + limit]

    # 总数
    if facets is not None:
        total = facets.total
    else:
        total = len(fused_hits)
        try:
            total = await lexical_search.count_matched(
                db, query, keywords=terms, filters=used_filters
            )
        except Exception:  # noqa: BLE001
            logger.warning("agent_search: count_matched failed", exc_info=True)

    return RetrievalOutcome(
        hits=list(fused_hits),
        total=int(total or 0),
        facets=facets,
        steps=steps,
        fallback_reason=fallback_reason,
        keyword_weights={"keywords": terms},
    )
