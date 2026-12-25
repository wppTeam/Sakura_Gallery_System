"""v1.3 C9a：真正的 Tool-Use 多轮视觉检索 Agent（SSE 流式进度 + 有状态上下文 + 图+文混合搜）。

核心升级：
1. **有界 Function Calling 循环（最多 3 轮）**：通过 ``ai_client.chat_with_tools`` 把
   ``lexical_search`` / ``vector_search`` / ``visual_similar`` / ``inspect_facets``
   四个真实工具暴露给模型，由模型自主规划调用、观察结果、空结果自查 facet 后放宽重试；
2. **有状态多轮检索**：接收前端上一轮的 ``previous_results``（紧凑列表 ``#1..#12``：
   id / title / season / campus / palette / orientation），用户追问「像第 2 张那样但要春天」
   时能直接解析 ``#2`` 调用 ``visual_similar`` + 过滤；
3. **图 + 文混合检索**：支持同时上传一张参考图 ``probe_bytes`` 与自然语言约束 ``q``，
   先做视觉相似召回，再按文本与筛选条件融合重排；
4. **SSE 流式事件**：实时 yield ``step`` / ``preview`` / ``results`` / ``done``，用户不再面对 4 秒干等；
5. **稳健降级**：若模型渠道不支持 function calling、超预算或超时，无缝退回既有
   ``run_agent_search``，绝不返回 500。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, AsyncContextManager, AsyncIterator, Callable, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.services import embedding_client, lexical_search, vector_search
from app.services.agent_search import run_agent_search
from app.services.agent_search.retriever import VECTOR_CANDIDATE_LIMIT, VECTOR_MIN_SCORE
from app.services.agent_search.types import SearchIntent, SearchStep
from app.services.ai_client import chat_with_tools
from app.services.lexical_search import SearchHit, build_match_reason, build_search_terms
from app.services.visual_probe import ProbeError, build_visual_probe, probe_thumbnail_base64
from app.services.visual_similarity import search_visual

logger = logging.getLogger(__name__)
settings = get_settings()

MAX_TOOL_ITERATIONS = 3
TOOL_AGENT_OPERATION = "agent_search.tool_loop"
TOOL_AGENT_TOTAL_BUDGET_SECONDS = 18.0
TOOL_AGENT_TIMEOUT_SECONDS = 10.0

_REF_PATTERN = re.compile(r"#(\d{1,2})")
_RAW_TOOL_MARKUP_PATTERNS = (
    re.compile(r"<[｜|]DSML[｜|].*</[｜|]DSML[｜|][^>]*>", re.DOTALL | re.IGNORECASE),
    re.compile(r"</?[｜|]DSML[｜|][^>]*>", re.IGNORECASE),
    re.compile(r"<tool_call>.*?</tool_call>", re.DOTALL | re.IGNORECASE),
    re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE),
)


def _sanitize_model_explanation(text: str | None) -> str:
    """剥离模型偶发泄露的原始工具调用/思维链标签，避免展示给终端用户。"""
    if not text:
        return ""
    cleaned = text
    for pattern in _RAW_TOOL_MARKUP_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()

SEARCH_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "lexical_search",
            "description": "按关键词与结构化条件检索公开校园摄影与 AIGC 作品。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "主查询词"},
                    "keywords": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "同义扩展关键词（最多 6 个）",
                    },
                    "filters": {
                        "type": "object",
                        "description": "可选过滤：season(春/夏/秋/冬), campus(昌平校区/朝阳校区/海淀校区), period(dawn/noon/dusk/night), category, tag",
                    },
                    "limit": {"type": "integer", "default": 20},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "vector_search",
            "description": "用多模态语义向量检索氛围、构图、意境类自然语言描述。",
            "parameters": {
                "type": "object",
                "properties": {
                    "semantic_query": {"type": "string", "description": "画面语义描述"},
                    "filters": {"type": "object", "description": "可选结构化过滤"},
                    "limit": {"type": "integer", "default": 20},
                },
                "required": ["semantic_query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "visual_similar",
            "description": "基于上一轮结果中的编号（如 #2）或具体 photo_id 寻找构图、色板、氛围相近的作品。",
            "parameters": {
                "type": "object",
                "properties": {
                    "ref": {
                        "type": "string",
                        "description": "上一轮结果编号如 #1 / #2，或完整 photo_id",
                    },
                    "filters": {
                        "type": "object",
                        "description": "附加过滤条件（如只要春季、夜景或竖构图）",
                    },
                    "limit": {"type": "integer", "default": 16},
                },
                "required": ["ref"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_facets",
            "description": "当检索为空或结果太少时，探测当前库里可用的季节/校区/分类/标签分布以便放宽条件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "可选关键词"},
                    "filters": {"type": "object", "description": "可选过滤"},
                },
            },
        },
    },
]

_TOOL_SYSTEM_PROMPT = """你是「视觉百花 Sakura Gallery」（北化学生创作资源共享站）的视觉检索 Agent。
你可以调用工具（lexical_search / vector_search / visual_similar / inspect_facets）为用户找到最契合的作品。

工作准则：
1. 最多 3 轮工具调用；拿到足够好的结果后立即停止调用，用 1–2 句自然的中文总结找到的画面（不要输出 JSON 或字段名）。
2. 当用户提到「第 2 张」「#3」「像上一张那样」时，优先从「上一轮结果」中找出对应编号，调用 visual_similar。
3. 当用户既要求画面氛围又指定季节/校区/时段时，组合 lexical_search 与 vector_search 或在 filters 里加上条件。
4. 若某次检索为 0 条，先调 inspect_facets 看看库里实际有哪些分布，再放宽过滤重试一次。
5. 尊重用户显式勾选的 filters，不要随意去掉用户显式指定的条件。"""


def _format_previous_results(previous_results: list[dict[str, Any]]) -> str:
    if not previous_results:
        return ""
    lines = ["上一轮展示给用户的作品（可用 #编号 指代）："]
    for idx, item in enumerate(previous_results[:12], start=1):
        pid = str(item.get("id") or item.get("photo_id") or "").strip()
        if not pid:
            continue
        title = str(item.get("title") or "未命名")[:32]
        meta = []
        if item.get("season"):
            meta.append(str(item["season"]))
        if item.get("campus"):
            meta.append(str(item["campus"]))
        ar = item.get("aspect_ratio")
        if isinstance(ar, (int, float)) and ar > 0:
            meta.append("横图" if ar > 1.1 else "竖图" if ar < 0.9 else "方图")
        palette = item.get("palette_colors")
        if isinstance(palette, list) and palette:
            meta.append("色板:" + ",".join(str(c) for c in palette[:3]))
        suffix = f" ({' · '.join(meta)})" if meta else ""
        lines.append(f"#{idx} [{pid}] {title}{suffix}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _resolve_ref_to_photo_id(
    ref: str, previous_results: list[dict[str, Any]]
) -> Optional[str]:
    text = (ref or "").strip()
    if not text:
        return None
    m = _REF_PATTERN.search(text)
    if m:
        idx = int(m.group(1))
        if 1 <= idx <= len(previous_results):
            item = previous_results[idx - 1]
            pid = str(item.get("id") or item.get("photo_id") or "").strip()
            if pid:
                return pid
    if len(text) >= 8 and not text.startswith("#"):
        return text
    return None


def _merge_hits(
    bucket: dict[str, tuple[float, SearchHit]],
    hits: list[SearchHit],
    *,
    weight: float = 1.0,
) -> None:
    for rank, hit in enumerate(hits, start=1):
        pid = str(hit.photo_id or "")
        if not pid:
            continue
        rrf = weight / (60.0 + rank)
        if pid in bucket:
            prev_score, prev_hit = bucket[pid]
            for f in hit.matched_fields or []:
                if f not in prev_hit.matched_fields:
                    prev_hit.matched_fields.append(f)
            if not prev_hit.match_reason and hit.match_reason:
                prev_hit.match_reason = hit.match_reason
            bucket[pid] = (prev_score + rrf, prev_hit)
        else:
            bucket[pid] = (rrf, hit)


def _rank_bucket(bucket: dict[str, tuple[float, SearchHit]], limit: int) -> list[SearchHit]:
    if not bucket:
        return []
    ranked = sorted(bucket.values(), key=lambda x: (-x[0], x[1].photo_id))
    top_score = ranked[0][0] or 1.0
    out: list[SearchHit] = []
    for raw_score, hit in ranked[:limit]:
        hit.score = round(max(0.05, min(1.0, raw_score / top_score)), 4)
        out.append(hit)
    return out


async def _exec_visual_similar_by_photo_id(
    db: AsyncSession,
    photo_id: str,
    *,
    filters: dict[str, Any],
    limit: int,
    usage_store=None,
) -> list[SearchHit]:
    from app.models.photo import Photo
    from app.services.storage import get_storage

    photo = await db.get(Photo, photo_id)
    if photo is None or photo.status != "approved" or photo.privacy_level == "sensitive":
        return []
    key = photo.thumb_path or photo.compressed_path or photo.original_path
    if not key:
        return []
    if usage_store is not None:
        await db.commit()  # release the dedicated lookup before storage I/O
    storage = get_storage()
    try:
        raw = await run_in_threadpool(storage.read_bytes, key)
        probe = await run_in_threadpool(build_visual_probe, raw)
    except Exception:
        return []
    query_vec = None
    if embedding_client.embedding_enabled():
        try:
            query_vec = await asyncio.wait_for(
                embedding_client.embed_image(
                    usage_store or db, image_base64=await run_in_threadpool(probe_thumbnail_base64, raw),
                    ref_type="visual_followup",
                ),
                timeout=3.5,
            )
        except Exception:
            query_vec = None
    sim_hits = await search_visual(
        db, probe, limit=max(limit + 2, 16), query_vector=query_vec
    )
    ids = [
        str(getattr(h, "photo_id", None) or h.photo.id)
        for h in sim_hits
        if str(getattr(h, "photo_id", None) or h.photo.id) != photo_id
    ]
    if not ids:
        return []
    hits_map = await lexical_search.get_hits_by_ids(db, ids)
    allowed_ids = None
    if filters:
        allowed_ids = set(
            await lexical_search.list_public_photo_ids(db, filters=filters, limit=5000)
        )
    out: list[SearchHit] = []
    for sh in sim_hits:
        sh_pid = str(getattr(sh, "photo_id", None) or sh.photo.id)
        if sh_pid == photo_id:
            continue
        if allowed_ids is not None and sh_pid not in allowed_ids:
            continue
        hit = hits_map.get(sh_pid)
        if hit is None:
            continue
        hit.score = round(max(0.0, min(1.0, float(getattr(sh, "similarity", 0.0) or 0.0))), 4)
        hit.matched_fields = ["visual"]
        hit.match_reason = " · ".join(sh.reasons[:2]) if sh.reasons else "视觉构图与色调相近"
        out.append(hit)
        if len(out) >= limit:
            break
    return out


async def _exec_hybrid_probe_search(
    db: AsyncSession,
    *,
    probe_bytes: bytes,
    query: str,
    filters: dict[str, Any],
    limit: int,
    usage_store=None,
) -> tuple[list[SearchHit], dict[str, Any], SearchStep]:
    """图 + 文混合检索：以参考图做视觉召回，叠加文本与结构化筛选融合重排。"""
    t0 = time.perf_counter()
    probe = await run_in_threadpool(build_visual_probe, probe_bytes)
    query_vec = None
    if embedding_client.embedding_enabled():
        try:
            query_vec = await asyncio.wait_for(
                embedding_client.embed_image(
                    usage_store or db, image_base64=await run_in_threadpool(probe_thumbnail_base64, probe_bytes),
                    ref_type="hybrid_probe",
                ),
                timeout=4.0,
            )
        except Exception:
            query_vec = None
    visual_hits = await search_visual(db, probe, limit=max(limit * 2, 30), query_vector=query_vec)
    v_ids = [str(getattr(h, "photo_id", None) or h.photo.id) for h in visual_hits]
    hits_map = await lexical_search.get_hits_by_ids(db, v_ids) if v_ids else {}

    allowed_ids = None
    if filters:
        allowed_ids = set(
            await lexical_search.list_public_photo_ids(db, filters=filters, limit=5000)
        )

    bucket: dict[str, tuple[float, SearchHit]] = {}
    v_list: list[SearchHit] = []
    for vh in visual_hits:
        vh_pid = str(getattr(vh, "photo_id", None) or vh.photo.id)
        if allowed_ids is not None and vh_pid not in allowed_ids:
            continue
        hit = hits_map.get(vh_pid)
        if hit is None:
            continue
        hit.matched_fields = ["visual"]
        hit.match_reason = " · ".join(vh.reasons[:2]) if vh.reasons else "与参考图视觉相近"
        v_list.append(hit)
    _merge_hits(bucket, v_list, weight=1.0)

    if query.strip():
        terms = build_search_terms(query, [])
        lex_hits = await lexical_search.search_photos(
            db, query, keywords=terms, filters=filters, limit=max(limit, 24), offset=0
        )
        for lh in lex_hits:
            if not lh.match_reason:
                lh.match_reason = build_match_reason(lh, terms)
        _merge_hits(bucket, lex_hits, weight=0.85)

    # 保留完整候选页供调用方切片；total 必须是切片前的候选数。
    ranked = _rank_bucket(bucket, len(bucket))
    probe_palette = getattr(probe, "palette_key", None) or getattr(probe, "palette", None)
    step = SearchStep(
        tool="visual_hybrid",
        args={"query": query, "filters": filters, "palette": probe_palette},
        result_count=len(ranked),
        latency_ms=(time.perf_counter() - t0) * 1000,
        status="ok" if ranked else "empty",
    )
    probe_meta = {
        "width": probe.width,
        "height": probe.height,
        "aspect_ratio": round(probe.width / probe.height, 3) if probe.height else None,
        "palette": probe_palette,
    }
    return ranked, probe_meta, step


class _ModelUsageStore:
    """AI client budget/provider reads and usage writes, isolated from model latency."""

    def __init__(self, session_factory: Callable[[], AsyncContextManager[AsyncSession]]):
        self.session_factory = session_factory
        self.pending = []

    async def execute(self, statement):
        async with self.session_factory() as session:
            # AsyncSession.execute buffers rows before returning.
            return await session.execute(statement)

    def add(self, event):
        self.pending.append(event)

    async def flush(self):
        events, self.pending = self.pending, []
        async with self.session_factory() as session:
            session.add_all(events)
            await session.commit()


async def stream_tool_agent_search(
    session_factory: Callable[[], AsyncContextManager[AsyncSession]],
    *,
    query: str,
    filters: Optional[dict[str, Any]] = None,
    history: Optional[list[str]] = None,
    previous_results: Optional[list[dict[str, Any]]] = None,
    probe_bytes: Optional[bytes] = None,
    limit: int = 20,
    offset: int = 0,
) -> AsyncIterator[dict[str, Any]]:
    """流式执行 Tool-Use 检索（step / preview / results / done）。"""
    started = time.perf_counter()
    deadline = started + TOOL_AGENT_TOTAL_BUDGET_SECONDS

    def remaining(reserve: float = 0.0) -> float:
        seconds = deadline - time.perf_counter() - reserve
        if seconds <= 0:
            raise TimeoutError("tool agent budget exhausted")
        return seconds

    async def invoke(operation_fn, *args, **kwargs):
        # 各次工具不跨 yield 持有事务，也不挤占最后一秒的词法兜底。
        reserve = 0.0 if operation_fn is run_agent_search else 1.0
        async with asyncio.timeout(remaining(reserve)):
            async with session_factory() as session:
                result = await operation_fn(session, *args, **kwargs)
                await session.commit()
                return result

    clean_query = (query or "").strip()
    explicit_filters = dict(filters or {})
    prev_results = list(previous_results or [])
    limit = max(1, min(int(limit or 20), 60))
    offset = max(0, int(offset or 0))

    steps_log: list[dict[str, Any]] = []
    bucket: dict[str, tuple[float, SearchHit]] = {}

    preview_hits: list[SearchHit] = []

    async def fast_results(reason: str | None = None):
        try:
            result = await invoke(
                run_agent_search, clean_query, filters=explicit_filters or None,
                limit=limit, offset=offset, mode="fast", history=history,
            )
        except TimeoutError:
            # 数据库也慢时不再重试，至少保留已送出的卡片。
            return {
                "hits": preview_hits, "total": len(preview_hits),
                "steps": steps_log, "search_mode": "fast", "fallback_reason": "timeout",
                "query_time_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        return {
            "hits": result.results,
            "total": result.total,
            "explanation": result.explanation,
            "steps": steps_log + [s.to_dict() for s in result.steps],
            "search_mode": result.search_mode,
            "fallback_reason": reason or result.fallback_reason,
            "facets": result.facets,
            "intent": result.intent,
            "query_time_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    # 1) 图 + 文混合检索：带参考图时先跑视觉+文本融合召回
    if probe_bytes:
        yield {
            "event": "step",
            "data": {"tool": "visual_hybrid", "status": "running", "label": "正在解析参考图并结合文字检索…"},
        }
        try:
            hybrid_hits, probe_meta, step = await invoke(
                _exec_hybrid_probe_search,
                probe_bytes=probe_bytes,
                usage_store=_ModelUsageStore(session_factory),
                query=clean_query,
                filters=explicit_filters,
                limit=offset + limit,
            )
            step_dict = step.to_dict()
            steps_log.append(step_dict)
            yield {
                "event": "step",
                "data": {
                    **step_dict,
                    "label": f"参考图融合检索完成，命中 {len(hybrid_hits)} 件作品",
                    "probe": probe_meta,
                },
            }
            total = len(hybrid_hits)
            ranked = hybrid_hits[offset : offset + limit]
            explanation = (
                f"已根据你上传的参考图"
                + (f"并结合「{clean_query}」" if clean_query else "")
                + f"，为你找到 {total} 件构图与氛围相近的作品。"
            )
            yield {
                "event": "results",
                "data": {
                    "hits": ranked,
                    "total": total,
                    "explanation": explanation,
                    "steps": steps_log,
                    "search_mode": "agent_hybrid",
                    "query_time_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            }
            yield {"event": "done", "data": {"ok": True}}
            return
        except TimeoutError:
            yield {"event": "results", "data": await fast_results("timeout")}
            yield {"event": "done", "data": {"ok": True}}
            return
        except ProbeError as exc:
            yield {
                "event": "step",
                "data": {"tool": "visual_hybrid", "status": "degraded", "label": f"参考图解析失败：{exc}"},
            }

    # 2) Agent 未启用或空查询 → 直接走确定性检索
    if not settings.AGENT_SEARCH_ENABLED or not clean_query:
        yield {"event": "results", "data": await fast_results()}
        yield {"event": "done", "data": {"ok": True}}
        return

    # 预览不参与精排，避免把推断过滤前的结果混入最终列表。
    if not probe_bytes and not history and not _REF_PATTERN.search(clean_query) and re.search(
        r"[a-zA-Z\u3400-\u9fff]", clean_query
    ):
        try:
            async with asyncio.timeout(0.75):
                preview_hits = await invoke(
                    lexical_search.search_photos, clean_query, filters=explicit_filters,
                    limit=min(limit, 12), offset=offset,
                )
        except Exception as exc:
            logger.info("tool_agent preview skipped: %s", type(exc).__name__)
        if preview_hits:
            yield {
                "event": "preview",
                "data": {
                    "hits": preview_hits,
                    "total": len(preview_hits),
                    "search_mode": "preview_lexical",
                    "label": "已先为你找到一批相关作品，AI 正在深入精排…",
                    "query_time_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            }

    # 3) 真正的 Function Calling Tool-Use 循环（最多 MAX_TOOL_ITERATIONS 轮）
    yield {
        "event": "step",
        "data": {"tool": "planner", "status": "running", "label": "AI 正在理解你的描述并规划检索工具…"},
    }

    context_parts = []
    if history:
        context_parts.append("历史对话：" + " -> ".join(h.strip() for h in history[-4:] if h.strip()))
    prev_text = _format_previous_results(prev_results)
    if prev_text:
        context_parts.append(prev_text)
    if explicit_filters:
        context_parts.append(
            "用户显式筛选（必须保留）：" + json.dumps(explicit_filters, ensure_ascii=False)
        )
    user_content = (
        ("\n\n".join(context_parts) + f"\n\n用户当前检索：{clean_query}")
        if context_parts
        else clean_query
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _TOOL_SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]

    final_explanation = ""
    fallback_reason: Optional[str] = None
    last_facets = None

    try:
        for iteration in range(MAX_TOOL_ITERATIONS):
            timeout = min(remaining(1.0), TOOL_AGENT_TIMEOUT_SECONDS)
            async with asyncio.timeout(timeout):
                turn = await chat_with_tools(
                    _ModelUsageStore(session_factory),
                    operation=TOOL_AGENT_OPERATION,
                    messages=messages,
                    tools=SEARCH_TOOLS,
                    tool_choice="auto" if iteration < MAX_TOOL_ITERATIONS - 1 else "none",
                    model=settings.AGENT_SEARCH_MODEL or settings.AI_TEXT_MODEL or None,
                    max_tokens=900,
                    temperature=0.1,
                    timeout=timeout,
                )
            messages.append(turn.assistant_message)
            if not turn.tool_calls:
                final_explanation = _sanitize_model_explanation(turn.content)
                break

            for call in turn.tool_calls[:3]:
                args = call.arguments if isinstance(call.arguments, dict) else {}
                raw_filters = args.get("filters")
                merged_filters = dict(raw_filters) if isinstance(raw_filters, dict) else {}
                try:
                    tool_limit = max(1, int(args.get("limit") or limit))
                except (TypeError, ValueError, OverflowError):
                    tool_limit = limit
                merged_filters.update(explicit_filters)

                t0 = time.perf_counter()
                tool_summary: dict[str, Any] = {}

                if call.name == "lexical_search":
                    q_arg = str(args.get("query") or clean_query)
                    kws = args.get("keywords")
                    kw_list = [str(k) for k in kws[:6]] if isinstance(kws, list) else []
                    terms = build_search_terms(q_arg, kw_list)
                    yield {
                        "event": "step",
                        "data": {
                            "tool": "lexical_search",
                            "status": "running",
                            "label": f"正在关键词检索「{q_arg}」…",
                        },
                    }
                    hits = await invoke(
                        lexical_search.search_photos,
                        q_arg,
                        keywords=terms,
                        filters=merged_filters,
                        limit=min(tool_limit, 40),
                        offset=0,
                    )
                    for h in hits:
                        if not h.match_reason:
                            h.match_reason = build_match_reason(h, terms)
                    _merge_hits(bucket, hits, weight=1.0)
                    step = SearchStep(
                        tool="lexical_search",
                        args={"query": q_arg, "keywords": terms, "filters": merged_filters},
                        result_count=len(hits),
                        latency_ms=(time.perf_counter() - t0) * 1000,
                        status="ok" if hits else "empty",
                    )
                    steps_log.append(step.to_dict())
                    yield {
                        "event": "step",
                        "data": {**step.to_dict(), "label": f"关键词检索完成，找到 {len(hits)} 件"},
                    }
                    tool_summary = {
                        "count": len(hits),
                        "top_titles": [h.title or h.filename for h in hits[:5]],
                    }

                elif call.name == "vector_search":
                    sq = str(args.get("semantic_query") or clean_query)
                    yield {
                        "event": "step",
                        "data": {
                            "tool": "vector_search",
                            "status": "running",
                            "label": f"正在语义向量检索「{sq[:24]}」…",
                        },
                    }
                    v_hits: list[SearchHit] = []
                    status = "skipped"
                    if embedding_client.embedding_enabled():
                        try:
                            vector_timeout = min(remaining(1.0), 3.5)
                            qvec = await asyncio.wait_for(
                                embedding_client.embed_text(
                                    _ModelUsageStore(session_factory), text=sq, ref_type="tool_agent"
                                ),
                                timeout=vector_timeout,
                            )
                            if qvec is not None:
                                cands = await invoke(
                                    lexical_search.list_public_photo_ids, filters=merged_filters, limit=VECTOR_CANDIDATE_LIMIT
                                )
                                vids, mat = await invoke(vector_search.load_matrix, cands)
                                if mat is not None:
                                    v_res = vector_search.cosine_top_k(
                                        qvec, vids, mat, limit=24, min_score=VECTOR_MIN_SCORE
                                    )
                                    fetched = await invoke(
                                        lexical_search.get_hits_by_ids, [r[0] for r in v_res]
                                    )
                                    for pid, sc in v_res:
                                        h = fetched.get(pid)
                                        if h is not None:
                                            h.matched_fields = ["vector"]
                                            h.match_reason = f"语义契合（{int(sc * 100)}%）"
                                            v_hits.append(h)
                                    _merge_hits(bucket, v_hits, weight=0.75)
                                    status = "ok" if v_hits else "empty"
                        except Exception:
                            status = "degraded"
                    step = SearchStep(
                        tool="vector_search",
                        args={"semantic_query": sq, "filters": merged_filters},
                        result_count=len(v_hits),
                        latency_ms=(time.perf_counter() - t0) * 1000,
                        status=status,
                    )
                    steps_log.append(step.to_dict())
                    yield {
                        "event": "step",
                        "data": {**step.to_dict(), "label": f"语义检索完成，找到 {len(v_hits)} 件"},
                    }
                    tool_summary = {"count": len(v_hits), "status": status}

                elif call.name == "visual_similar":
                    ref = str(args.get("ref") or "")
                    target_pid = _resolve_ref_to_photo_id(ref, prev_results)
                    yield {
                        "event": "step",
                        "data": {
                            "tool": "visual_similar",
                            "status": "running",
                            "label": f"正在按视觉风格查找与 {ref} 相似的作品…",
                        },
                    }
                    sim_hits = (
                        await invoke(
                            _exec_visual_similar_by_photo_id,
                            target_pid,
                            usage_store=_ModelUsageStore(session_factory),
                            filters=merged_filters,
                            limit=min(tool_limit, 30),
                        )
                        if target_pid
                        else []
                    )
                    _merge_hits(bucket, sim_hits, weight=1.15)
                    step = SearchStep(
                        tool="visual_similar",
                        args={"ref": ref, "photo_id": target_pid, "filters": merged_filters},
                        result_count=len(sim_hits),
                        latency_ms=(time.perf_counter() - t0) * 1000,
                        status="ok" if sim_hits else "empty",
                    )
                    steps_log.append(step.to_dict())
                    yield {
                        "event": "step",
                        "data": {**step.to_dict(), "label": f"视觉相似检索完成，找到 {len(sim_hits)} 件"},
                    }
                    tool_summary = {
                        "resolved_photo_id": target_pid,
                        "count": len(sim_hits),
                    }

                elif call.name == "inspect_facets":
                    q_arg = str(args.get("query") or "")
                    facets = await invoke(
                        lexical_search.compute_facets, q_arg or None, keywords=None, filters=merged_filters or None
                    )
                    last_facets = facets
                    step = SearchStep(
                        tool="inspect_facets",
                        args={"query": q_arg, "filters": merged_filters},
                        result_count=facets.total if facets else 0,
                        latency_ms=(time.perf_counter() - t0) * 1000,
                        status="ok",
                    )
                    steps_log.append(step.to_dict())
                    yield {
                        "event": "step",
                        "data": {**step.to_dict(), "label": "已探测图库分类分布"},
                    }
                    tool_summary = {
                        "total": facets.total if facets else 0,
                        "seasons": [f.value for f in (facets.seasons[:4] if facets else [])],
                        "campuses": [f.value for f in (facets.campuses[:4] if facets else [])],
                        "tags": [f.value for f in (facets.tags[:6] if facets else [])],
                    }

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(tool_summary, ensure_ascii=False),
                    }
                )
    except Exception as exc:
        logger.warning("tool_agent degraded: %s", type(exc).__name__)
        if bucket:
            # 总结超时不影响已完成的召回，不重跑检索或丢弃任何命中。
            fallback_reason = "explainer_failed"
            final_explanation = f"已找到 {len(bucket)} 件相关作品，按相关度排序。"
        else:
            fallback_reason = "tool_agent_timeout" if isinstance(exc, TimeoutError) else "tool_agent_fallback"

    # 超时或后续工具失败时保留已有命中。
    if bucket:
        ranked = _rank_bucket(bucket, offset + limit)[offset : offset + limit]
        total = len(bucket)
        if last_facets is None and not fallback_reason:
            try:
                last_facets = await invoke(
                    lexical_search.compute_facets, clean_query, keywords=None, filters=explicit_filters or None
                )
            except Exception:
                last_facets = None
        yield {
            "event": "results",
            "data": {
                "hits": ranked,
                "total": max(total, len(ranked)),
                "explanation": final_explanation
                or f"已通过多工具协同检索，为你找到 {len(ranked)} 件相关作品。",
                "steps": steps_log,
                "search_mode": "agent_tools",
                "fallback_reason": fallback_reason,
                "facets": last_facets,
                "intent": SearchIntent(
                    query=clean_query,
                    filters=explicit_filters,
                    source="tool_agent",
                    confidence=0.9,
                ),
                "query_time_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        }
        yield {"event": "done", "data": {"ok": True}}
        return

    # 无命中时回退确定性检索，避免再次调用模型。
    yield {"event": "results", "data": await fast_results(fallback_reason)}
    yield {"event": "done", "data": {"ok": True}}
