"""统一 AI 调用原语。

所有 AI 场景（审核快筛/复核、检索意图解析/结果解释、未来的打标/生图编排）都
通过这里的 `chat_json` 发起，以保证：

- **一处解析 provider**：按 DB 默认/启用顺序尝试，最后才回退到 .env 渠道；
- **一处兜底**：超时 / 429 / 5xx 可在有界总时限内切换渠道；JSON 修复失败后也可切换，4xx 与响应信封错误不切；
- **一处记量**：每个实际尝试的渠道写 `ai_usage_events`（flush 不 commit，随调用方事务提交）；
- **一处预算**：按 operation 前缀匹配日调用上限（0 = 不限），超限抛 `AIBudgetExceeded`。

设计约束（2c4g 小机器 + 多渠道容灾）：
- 不在模块顶层 import 任何重依赖（Pillow 在函数内 import）；
- 单次 HTTP 与整次 failover 都有超时，provider 数量、重试和模型回退数量均有上限；
- 日志只记录用量元信息，不记录 prompt / 图片内容 / 响应正文 / 密钥。

模型解析规则：
- 显式 ``model`` 优先；多模型渠道使用该值或场景默认模型，再考虑 ``fallback_models``；
- DB 的具体 ``model_id`` 是固定单模型，请求其它模型时直接跳过，不盲试；
- DB 的 ``model_id="*"`` 明确表示多模型网关；旧 env 渠道保持多模型兼容。

用法::

    res = await chat_json(
        db,
        operation="moderation.prefilter",
        system="你是内容审核助手……",
        user="请判断这张图片……",
        image_base64=b64,
        max_tokens=settings.MODERATION_PREFILTER_MAX_TOKENS,
        ref_type="photo",
        ref_id=photo.id,
    )
    tier = res.data.get("suggested_tier")
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.ai_usage import AIUsageEvent
from app.services.ai_providers import (
    ResolvedAIProvider,
    resolve_db_providers,
    resolve_env_provider,
)

logger = logging.getLogger(__name__)
settings = get_settings()

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class AIError(Exception):
    """AI 调用相关错误基类。"""


class AIConfigError(AIError):
    """没有可用渠道 / 渠道配置不完整。"""


class AIBudgetExceeded(AIError):
    """当日调用预算已用完。"""


class AICallFailed(AIError):
    """调用失败（网络、HTTP 错误、响应结构异常等）。"""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class AIJSONError(AICallFailed):
    """模型有返回但无法解析出 JSON。"""


@dataclass(slots=True)
class AIJSONResult:
    """一次结构化 AI 调用的结果。"""

    data: dict[str, Any]
    text: str
    provider: str
    model_id: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    source: str = "env"
    raw: dict[str, Any] | None = field(default=None, repr=False)


@dataclass(slots=True)
class AIToolCall:
    """一次工具调用请求（OpenAI function calling 语义）。"""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AIToolTurnResult:
    """支持 tools/tool_choice 的单轮模型响应。"""

    content: str
    tool_calls: list[AIToolCall]
    assistant_message: dict[str, Any]
    provider: str
    model_id: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    source: str = "env"


@dataclass(slots=True)
class _Target:
    """解析后的调用目标。"""

    provider_type: str
    base_url: str
    model_id: str
    api_key: str | None
    headers: dict[str, str]
    timeout_seconds: float
    max_retries: int
    source: str
    model_is_fixed: bool = False


# ---------------------------------------------------------------------------
# provider 解析
# ---------------------------------------------------------------------------

def _provider_target(
    provider: ResolvedAIProvider,
    *,
    requested_model: str | None,
    default_model: str,
) -> _Target | None:
    configured_model = (provider.model_id or "").strip()
    fixed = bool(
        getattr(provider, "model_is_fixed", provider.source == "db")
        and configured_model != "*"
    )
    if fixed:
        model_id = requested_model or configured_model
        if model_id != configured_model:
            return None
    else:
        configured_default = "" if configured_model == "*" else configured_model
        model_id = requested_model or configured_default or default_model
    model_id = model_id.strip()
    if not model_id:
        return None
    return _Target(
        provider_type=provider.provider_type,
        base_url=provider.base_url,
        model_id=model_id,
        api_key=provider.api_key,
        headers=dict(provider.extra_headers or {}),
        timeout_seconds=float(provider.timeout_seconds or settings.AI_TIMEOUT),
        max_retries=int(
            provider.max_retries
            if provider.max_retries is not None
            else settings.AI_MAX_RETRIES
        ),
        source=provider.source or "db",
        model_is_fixed=fixed,
    )


async def _resolve_targets(
    db: AsyncSession | None,
    *,
    model: str | None,
    image_base64: str | None,
) -> list[_Target]:
    requested_model = (model or "").strip() or None
    default_model = (
        (settings.AI_VISION_MODEL if image_base64 else settings.AI_TEXT_MODEL) or ""
    ).strip()

    db_providers = []
    if db is not None:
        try:
            db_providers = await resolve_db_providers(db)
        except Exception:  # noqa: BLE001 - 渠道表读失败不应阻断主流程
            logger.warning("resolve_db_providers failed, fallback to env provider", exc_info=True)
            db_providers = []

    targets: list[_Target] = []
    for provider in db_providers:
        target = _provider_target(
            provider, requested_model=requested_model, default_model=default_model
        )
        if target is not None:
            targets.append(target)

    env_model = requested_model or default_model
    if env_model:
        provider = resolve_env_provider(settings.AI_PROVIDER, env_model)
        if provider is not None:
            target = _provider_target(
                provider, requested_model=requested_model, default_model=default_model
            )
            if target is not None:
                target.source = provider.source or "env"
                target.model_is_fixed = False
                targets.append(target)

    if not targets:
        if requested_model and db_providers:
            raise AIConfigError(f"no enabled provider supports requested model {requested_model}")
        if not env_model:
            raise AIConfigError("no model configured: set AI_TEXT_MODEL / AI_VISION_MODEL")
        raise AIConfigError(
            f"no usable AI provider: AI_PROVIDER={settings.AI_PROVIDER} "
            "and OPENAI_COMPATIBLE_BASE_URL / DASHSCOPE_API_KEY / OLLAMA_API_URL all unavailable"
        )

    try:
        limit = max(1, int(settings.AI_FAILOVER_MAX_PROVIDERS))
    except (TypeError, ValueError, AttributeError):
        limit = 3
    return targets[:limit]


async def _resolve_target(
    db: AsyncSession | None,
    *,
    model: str | None,
    image_base64: str | None,
) -> _Target:
    """兼容旧的单目标调用方；实际调用使用 ``_resolve_targets``。"""
    return (await _resolve_targets(db, model=model, image_base64=image_base64))[0]


# ---------------------------------------------------------------------------
# 预算
# ---------------------------------------------------------------------------

_BUDGET_ATTRS: tuple[tuple[str, str], ...] = (
    ("moderation.", "MODERATION_DAILY_CALL_BUDGET"),
    ("upload.preflight", "UPLOAD_PREFLIGHT_DAILY_CALL_BUDGET"),
    ("agent_search.", "AGENT_SEARCH_DAILY_CALL_BUDGET"),
    ("embedding.", "EMBEDDING_DAILY_CALL_BUDGET"),
)


def _budget_for(operation: str) -> int:
    for prefix, attr in _BUDGET_ATTRS:
        if operation.startswith(prefix):
            try:
                return int(getattr(settings, attr, 0) or 0)
            except (TypeError, ValueError):
                return 0
    return 0


async def _enforce_budget(db: AsyncSession | None, operation: str) -> None:
    budget = _budget_for(operation)
    if db is None or budget <= 0:  # 无会话 / 0 / 负数 = 不限
        return
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    stmt = (
        select(func.count())
        .select_from(AIUsageEvent)
        .where(
            AIUsageEvent.operation.like(f"{operation.split('.')[0]}.%"),
            AIUsageEvent.created_at >= start,
        )
    )
    used = int((await db.execute(stmt)).scalar() or 0)
    if used >= budget:
        raise AIBudgetExceeded(f"daily budget exhausted for {operation}: {used}/{budget}")


# ---------------------------------------------------------------------------
# 成本估算
# ---------------------------------------------------------------------------

def _estimate_cost(model_id: str, prompt_tokens: int, completion_tokens: int) -> float:
    table = settings.AI_MODEL_PRICES or {}
    price: dict[str, Any] | None = table.get(model_id)
    if price is None:
        for key, value in table.items():
            if model_id.startswith(key):
                price = value
                break
    if not price:
        return 0.0
    try:
        in_price = float(price.get("input", 0) or 0) / 1_000_000
        out_price = float(price.get("output", 0) or 0) / 1_000_000
    except (TypeError, ValueError, AttributeError):
        return 0.0
    return round(prompt_tokens * in_price + completion_tokens * out_price, 6)


# ---------------------------------------------------------------------------
# 图片编码（给 VLM 用）
# ---------------------------------------------------------------------------

def encode_image_base64_sync(
    path: str | Path,
    max_edge: int = 1024,
    quality: int = 85,
) -> tuple[str, str]:
    """读取本地图片并压到长边 `max_edge`，返回 (base64, mime)。

    禁止裁切，仅等比缩小；EXIF 方向会被纠正到像素上。
    """
    from PIL import Image, ImageOps  # 延迟 import，避免基础环境未装 Pillow 时影响导入

    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
        img.thumbnail((max_edge, max_edge), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii"), "image/jpeg"


async def encode_image_base64(
    path: str | Path,
    max_edge: int = 1024,
    quality: int = 85,
) -> tuple[str, str]:
    """`encode_image_base64_sync` 的异步版本（丢线程池，避免阻塞事件循环）。"""
    return await asyncio.to_thread(encode_image_base64_sync, path, max_edge, quality)


# ---------------------------------------------------------------------------
# HTTP 调用
# ---------------------------------------------------------------------------

class _RetryableError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _build_messages(
    system: str | None,
    user: str,
    image_base64: str | None,
    image_mime: str,
    provider_type: str,
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if system:
        messages.append({"role": "system", "content": system})

    if image_base64:
        if provider_type == "ollama":
            messages.append({"role": "user", "content": user, "images": [image_base64]})
        else:
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{image_mime};base64,{image_base64}"},
                        },
                    ],
                }
            )
    else:
        messages.append({"role": "user", "content": user})
    return messages


def _request_payload(
    target: _Target,
    messages: list[dict[str, Any]],
    max_tokens: int,
    temperature: float,
    extra_body: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    base = target.base_url.rstrip("/")
    if target.provider_type == "ollama":
        body: dict[str, Any] = {
            "model": target.model_id,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if extra_body:
            body.update(extra_body)
        return f"{base}/api/chat", body
    body = {
        "model": target.model_id,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if extra_body:
        body.update(extra_body)
    return f"{base}/chat/completions", body


_http_client: httpx.AsyncClient | None = None
_http_loop: asyncio.AbstractEventLoop | None = None


def _get_http_client() -> httpx.AsyncClient:
    """每个 worker 复用连接，跨事件循环时不再操作旧 loop 的 socket。"""
    global _http_client, _http_loop
    loop = asyncio.get_running_loop()
    if _http_loop is not loop or _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            limits=httpx.Limits(
                max_connections=16, max_keepalive_connections=6, keepalive_expiry=30
            )
        )
        _http_loop = loop
    return _http_client


async def close_http_client() -> None:
    """在所属 worker 的事件循环停止前释放共享连接池。"""
    global _http_client, _http_loop
    if _http_client is not None and _http_loop is asyncio.get_running_loop():
        client = _http_client
        _http_client = _http_loop = None
        await client.aclose()


async def _post_once(
    target: _Target,
    messages: list[dict[str, Any]],
    max_tokens: int,
    temperature: float,
    timeout_seconds: float,
    extra_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url, payload = _request_payload(
        target, messages, max_tokens, temperature, extra_body=extra_body
    )
    headers: dict[str, str] = {"Content-Type": "application/json", **target.headers}
    if target.api_key:
        headers.setdefault("Authorization", f"Bearer {target.api_key}")

    try:
        # HTTPX 负责真实 socket 超时；外层硬截止同时约束自定义 transport 和连接池等待。
        async with asyncio.timeout(timeout_seconds):
            response = await _get_http_client().post(
                url, json=payload, headers=headers, timeout=timeout_seconds
            )
    except (httpx.TimeoutException, httpx.TransportError, TimeoutError) as exc:
        raise _RetryableError(f"transport error: {exc.__class__.__name__}") from None

    if response.status_code == 429 or response.status_code >= 500:
        raise _RetryableError(f"HTTP {response.status_code}")
    if response.status_code >= 400:
        # 上游可能把 prompt 或密钥回显在错误正文里；只保留状态码与模型元信息。
        raise AICallFailed(f"HTTP {response.status_code} from {target.model_id}")

    try:
        payload = response.json()
    except ValueError:
        raise AICallFailed("invalid JSON envelope") from None
    if not isinstance(payload, dict):
        raise AICallFailed("invalid JSON envelope: expected an object")
    return payload


async def _request_with_retry(
    target: _Target,
    messages: list[dict[str, Any]],
    max_tokens: int,
    temperature: float,
    timeout_seconds: float,
    deadline: float,
    extra_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    attempts = max(1, min(target.max_retries, 3) + 1)
    actual_attempts = 0
    last: Exception | None = None
    for idx in range(attempts):
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            last = _RetryableError("provider time budget exhausted")
            break
        actual_attempts += 1
        request_timeout = max(0.001, min(timeout_seconds, remaining))
        try:
            return await _post_once(
                target,
                messages,
                max_tokens,
                temperature,
                request_timeout,
                extra_body=extra_body,
            )
        except _RetryableError as exc:
            last = exc
            if idx == attempts - 1:
                break
            wait = min(0.5 * (2**idx), 4.0, max(0.0, deadline - time.perf_counter()))
            if wait <= 0:
                break
            logger.info(
                "ai_call retry provider=%s model=%s source=%s attempt=%d wait=%.3fs reason=%s",
                target.provider_type, target.model_id, target.source, idx + 1, wait, exc.message,
            )
            await asyncio.sleep(wait)
    raise AICallFailed(
        f"AI call failed after {actual_attempts} attempts for {target.model_id}: {last}",
        retryable=True,
    )


def _extract_content(response: dict[str, Any], provider_type: str) -> tuple[str, dict[str, int], str | None]:
    """从响应里取 (文本内容, usage, finish_reason)。"""
    if provider_type == "ollama":
        message = response.get("message") or {}
        content = message.get("content") or ""
        usage = {
            "prompt_tokens": int(response.get("prompt_eval_count") or 0),
            "completion_tokens": int(response.get("eval_count") or 0),
        }
        return content, usage, response.get("done_reason")

    choices = response.get("choices") or []
    if not choices:
        raise AICallFailed("response has no choices")
    choice = choices[0] or {}
    message = choice.get("message") or {}
    content = message.get("content")
    if content is None:
        content = ""
    if isinstance(content, list):  # 少数兼容层返回 content 数组
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    usage_raw = response.get("usage") or {}
    usage = {
        "prompt_tokens": int(usage_raw.get("prompt_tokens") or 0),
        "completion_tokens": int(usage_raw.get("completion_tokens") or 0),
    }
    return str(content), usage, choice.get("finish_reason")


# ---------------------------------------------------------------------------
# JSON 提取
# ---------------------------------------------------------------------------

def _strip_fences(text: str) -> str:
    stripped = text.strip()
    stripped = _JSON_FENCE_RE.sub("", stripped).strip()
    return stripped


def _find_json_object(text: str) -> str | None:
    """从任意文本中找到第一个完整的 JSON 对象（忽略字符串内的花括号）。"""
    start = text.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escaped = False
        for idx in range(start, len(text)):
            ch = text[idx]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : idx + 1]
        start = text.find("{", start + 1)
    return None


def parse_json_text(text: str) -> dict[str, Any] | None:
    """把模型输出解析成 dict；失败返回 None。"""
    if not text:
        return None
    candidate = _strip_fences(text)
    for snippet in (candidate, _find_json_object(candidate)):
        if not snippet:
            continue
        try:
            parsed = json.loads(snippet)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


# ---------------------------------------------------------------------------
# 用量记录
# ---------------------------------------------------------------------------

async def _record_usage(
    db: AsyncSession | None,
    *,
    operation: str,
    target: _Target | None,
    ref_type: str | None,
    ref_id: str | None,
    prompt_tokens: int,
    completion_tokens: int,
    cost_usd: float,
    latency_ms: int,
    success: bool,
    error: str | None = None,
) -> None:
    if db is None:
        return
    event = AIUsageEvent(
        operation=operation,
        provider=target.provider_type if target else None,
        model_id=target.model_id if target else None,
        source=target.source if target else None,
        ref_type=ref_type,
        ref_id=str(ref_id) if ref_id is not None else None,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=prompt_tokens + completion_tokens,
        cost_usd=cost_usd,
        latency_ms=latency_ms,
        success=success,
        error=(error[:500] if error else None),
    )
    db.add(event)
    try:
        await db.flush()
    except Exception:  # noqa: BLE001 - 记量失败不影响主流程
        logger.warning("failed to persist ai_usage_event operation=%s", operation, exc_info=True)


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------

_MAX_MODELS_PER_PROVIDER = 3


def _expand_model_targets(
    providers: list[_Target], fallback_models: list[str] | None
) -> list[_Target]:
    targets: list[_Target] = []
    for provider in providers:
        models = [provider.model_id]
        if not provider.model_is_fixed:
            for candidate in fallback_models or []:
                candidate = (candidate or "").strip()
                if candidate and candidate not in models:
                    models.append(candidate)
                if len(models) >= _MAX_MODELS_PER_PROVIDER:
                    break
        for model_id in models[:_MAX_MODELS_PER_PROVIDER]:
            targets.append(
                _Target(
                    provider_type=provider.provider_type,
                    base_url=provider.base_url,
                    model_id=model_id,
                    api_key=provider.api_key,
                    headers=dict(provider.headers),
                    timeout_seconds=provider.timeout_seconds,
                    max_retries=provider.max_retries,
                    source=provider.source,
                    model_is_fixed=provider.model_is_fixed,
                )
            )
    return targets


def _failover_deadline(started: float, timeout: float | None) -> float:
    try:
        total = float(getattr(settings, "AI_FAILOVER_TIMEOUT", 120.0) or 120.0)
    except (TypeError, ValueError):
        total = 120.0
    if timeout is not None:
        total = min(total, float(timeout))
    return started + max(0.001, total)


async def _call_target(
    db: AsyncSession | None,
    *,
    started: float,
    deadline: float,
    target: _Target,
    operation: str,
    user: str,
    system: str | None,
    image_base64: str | None,
    image_mime: str,
    max_tokens: int,
    temperature: float,
    timeout: float | None,
    ref_type: str | None,
    ref_id: str | None,
) -> AIJSONResult:
    messages = _build_messages(
        system, user, image_base64, image_mime, target.provider_type
    )
    timeout_seconds = float(
        timeout if timeout is not None else (target.timeout_seconds or settings.AI_TIMEOUT)
    )
    current_max_tokens = max_tokens
    last_json_error: AIJSONError | None = None

    for json_attempt in range(2):
        if json_attempt and time.perf_counter() >= deadline:
            break
        payload_messages = list(messages)
        if json_attempt == 1:
            payload_messages.append(
                {
                    "role": "user",
                    "content": "你上一次的输出不是合法 JSON。现在只输出一个 JSON 对象，"
                    "不要 markdown 代码块，不要任何解释文字。",
                }
            )
        request_started = time.perf_counter()
        try:
            response = await _request_with_retry(
                target,
                payload_messages,
                current_max_tokens,
                temperature,
                timeout_seconds,
                deadline,
            )
        except AICallFailed as exc:
            await _record_usage(
                db,
                operation=operation,
                target=target,
                ref_type=ref_type,
                ref_id=ref_id,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                latency_ms=int((time.perf_counter() - request_started) * 1000),
                success=False,
                error=str(exc),
            )
            raise

        try:
            text, usage, finish_reason = _extract_content(response, target.provider_type)
        except AICallFailed:
            await _record_usage(
                db,
                operation=operation,
                target=target,
                ref_type=ref_type,
                ref_id=ref_id,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                latency_ms=int((time.perf_counter() - request_started) * 1000),
                success=False,
                error="invalid response structure",
            )
            raise
        except (AttributeError, TypeError, ValueError):
            await _record_usage(
                db,
                operation=operation,
                target=target,
                ref_type=ref_type,
                ref_id=ref_id,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                latency_ms=int((time.perf_counter() - request_started) * 1000),
                success=False,
                error="invalid response structure",
            )
            raise AICallFailed("invalid response structure") from None

        parsed = parse_json_text(text)
        prompt_tokens = usage["prompt_tokens"]
        completion_tokens = usage["completion_tokens"]
        request_latency_ms = int((time.perf_counter() - request_started) * 1000)
        cost = _estimate_cost(target.model_id, prompt_tokens, completion_tokens)

        if parsed is not None:
            await _record_usage(
                db,
                operation=operation,
                target=target,
                ref_type=ref_type,
                ref_id=ref_id,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost,
                latency_ms=request_latency_ms,
                success=True,
            )
            latency_ms = int((time.perf_counter() - started) * 1000)
            logger.info(
                "ai_call op=%s provider=%s model=%s source=%s ok=1 latency=%dms tokens=%d/%d",
                operation,
                target.provider_type,
                target.model_id,
                target.source,
                latency_ms,
                prompt_tokens,
                completion_tokens,
            )
            return AIJSONResult(
                data=parsed,
                text=text,
                provider=target.provider_type,
                model_id=target.model_id,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                source=target.source,
                raw=response,
            )

        truncated = finish_reason == "length" or not text.strip()
        reason = "empty content (likely reasoning ate the token budget)" if truncated else "unparsable JSON"
        await _record_usage(
            db,
            operation=operation,
            target=target,
            ref_type=ref_type,
            ref_id=ref_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            latency_ms=request_latency_ms,
            success=False,
            error=reason,
        )
        logger.info(
            "ai_call op=%s provider=%s model=%s source=%s ok=0 reason=%s latency=%dms",
            operation,
            target.provider_type,
            target.model_id,
            target.source,
            reason,
            request_latency_ms,
        )
        last_json_error = AIJSONError(f"{reason} from {target.model_id}")
        if json_attempt == 0:
            current_max_tokens = min(
                max(current_max_tokens * 2, current_max_tokens + 512), 8192
            )

    raise last_json_error or AIJSONError(f"unparsable JSON from {target.model_id}")


async def chat_json(
    db: AsyncSession | None = None,
    *,
    operation: str,
    user: str,
    system: str | None = None,
    model: str | None = None,
    image_base64: str | None = None,
    image_mime: str = "image/jpeg",
    max_tokens: int = 1200,
    temperature: float = 0.1,
    timeout: float | None = None,
    ref_type: str | None = None,
    ref_id: str | None = None,
    fallback_models: list[str] | None = None,
) -> AIJSONResult:
    """调用一次 AI，返回解析后的 JSON dict。

    Args:
        operation: 场景标识，如 ``moderation.prefilter`` / ``agent_search.plan``。
        user: 用户消息（提示词正文）。
        system: 系统提示词。
        model: 覆盖默认模型；固定单模型 DB 渠道不匹配时直接跳过。
        image_base64: 带图调用时的 base64（不含 data: 前缀）。
        max_tokens: 输出上限。推理型模型（deepseek-v4.1-flash）建议 ≥2048。
        timeout: 单次 HTTP 上限，同时把整次 failover 总时限收紧到不超过此值。
        fallback_models: 多模型渠道内的备用模型，最多两个；固定模型渠道不盲试。
        ref_type / ref_id: 关联业务对象，写入用量表便于排障。

    Raises:
        AIConfigError: 没有可用或兼容的渠道。
        AIBudgetExceeded: 当日预算用完。
        AICallFailed: 网络/HTTP/结构错误。
        AIJSONError: 有返回但解析不出 JSON。
    """
    started = time.perf_counter()
    await _enforce_budget(db, operation)
    providers = await _resolve_targets(db, model=model, image_base64=image_base64)
    targets = _expand_model_targets(providers, fallback_models)
    deadline = _failover_deadline(started, timeout)

    last_error: AICallFailed | None = None
    for index, target in enumerate(targets):
        now = time.perf_counter()
        remaining = deadline - now
        if remaining <= 0:
            last_error = AICallFailed("AI failover time budget exhausted", retryable=True)
            break
        # 给后续候选预留时间，避免首个慢渠道吞掉整次调用预算；快速失败会释放份额。
        target_deadline = min(deadline, now + remaining / (len(targets) - index))
        try:
            return await _call_target(
                db,
                started=started,
                deadline=target_deadline,
                target=target,
                operation=operation,
                user=user,
                system=system,
                image_base64=image_base64,
                image_mime=image_mime,
                max_tokens=max_tokens,
                temperature=temperature,
                timeout=timeout,
                ref_type=ref_type,
                ref_id=ref_id,
            )
        except AIJSONError as exc:
            # 当前渠道已完成 JSON 修复重试仍不可用；在总时限内尝试下一兼容渠道。
            # 与 4xx / 非法响应信封不同，这属于模型输出不可用，不是业务参数错误。
            last_error = exc
            if index + 1 >= len(targets):
                raise
            next_target = targets[index + 1]
            logger.info(
                "ai_call failover after invalid JSON from_model=%s to_model=%s",
                target.model_id,
                next_target.model_id,
            )
        except AICallFailed as exc:
            last_error = exc
            if not exc.retryable:
                raise
            if index + 1 < len(targets):
                next_target = targets[index + 1]
                logger.info(
                    "ai_call failover from_provider=%s from_model=%s "
                    "to_provider=%s to_model=%s to_source=%s",
                    target.provider_type,
                    target.model_id,
                    next_target.provider_type,
                    next_target.model_id,
                    next_target.source,
                )

    if last_error is not None:
        raise last_error
    raise AICallFailed("no AI call was attempted")


def _extract_tool_turn(
    response: dict[str, Any], provider_type: str
) -> tuple[str, list[AIToolCall], dict[str, Any], dict[str, int]]:
    """从响应提取文本、tool_calls、原始 assistant_message 与 usage。"""
    if provider_type == "ollama":
        msg = response.get("message") or {}
        content = str(msg.get("content") or "")
        raw_calls = msg.get("tool_calls") or []
        usage = {
            "prompt_tokens": int(response.get("prompt_eval_count") or 0),
            "completion_tokens": int(response.get("eval_count") or 0),
        }
    else:
        choices = response.get("choices") or []
        if not choices:
            raise AICallFailed("response has no choices")
        msg = (choices[0] or {}).get("message") or {}
        content_raw = msg.get("content")
        if isinstance(content_raw, list):
            content = "".join(
                str(p.get("text", "")) for p in content_raw if isinstance(p, dict)
            )
        else:
            content = str(content_raw or "")
        raw_calls = msg.get("tool_calls") or []
        usage_raw = response.get("usage") or {}
        usage = {
            "prompt_tokens": int(usage_raw.get("prompt_tokens") or 0),
            "completion_tokens": int(usage_raw.get("completion_tokens") or 0),
        }

    calls: list[AIToolCall] = []
    if isinstance(raw_calls, list):
        for idx, item in enumerate(raw_calls):
            if not isinstance(item, dict):
                continue
            fn = item.get("function") if isinstance(item.get("function"), dict) else {}
            name = str(fn.get("name") or item.get("name") or "").strip()
            if not name:
                continue
            raw_args = fn.get("arguments")
            if isinstance(raw_args, dict):
                args = raw_args
            elif isinstance(raw_args, str):
                parsed = parse_json_text(raw_args)
                args = parsed if isinstance(parsed, dict) else {}
            else:
                args = {}
            call_id = str(item.get("id") or f"call_{idx}_{name}")
            calls.append(AIToolCall(id=call_id, name=name, arguments=args))

    assistant_msg: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        assistant_msg["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {
                    "name": c.name,
                    "arguments": json.dumps(c.arguments, ensure_ascii=False),
                },
            }
            for c in calls
        ]
    return content, calls, assistant_msg, usage


async def chat_with_tools(
    db: AsyncSession | None = None,
    *,
    operation: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    tool_choice: str | dict[str, Any] = "auto",
    model: str | None = None,
    max_tokens: int = 1200,
    temperature: float = 0.1,
    timeout: float | None = None,
    ref_type: str | None = None,
    ref_id: str | None = None,
    fallback_models: list[str] | None = None,
) -> AIToolTurnResult:
    """发起支持 Function Calling / Tool Use 的一轮对话（含容灾与用量记录）。"""
    started = time.perf_counter()
    await _enforce_budget(db, operation)
    providers = await _resolve_targets(db, model=model, image_base64=None)
    targets = _expand_model_targets(providers, fallback_models)
    deadline = _failover_deadline(started, timeout)

    extra_body: dict[str, Any] = {"tools": tools}
    if tool_choice:
        extra_body["tool_choice"] = tool_choice

    last_error: AICallFailed | None = None
    for index, target in enumerate(targets):
        now = time.perf_counter()
        remaining = deadline - now
        if remaining <= 0:
            last_error = AICallFailed("AI failover time budget exhausted", retryable=True)
            break
        target_deadline = min(deadline, now + remaining / (len(targets) - index))
        timeout_seconds = float(
            timeout if timeout is not None else (target.timeout_seconds or settings.AI_TIMEOUT)
        )
        req_started = time.perf_counter()
        try:
            response = await _request_with_retry(
                target,
                messages,
                max_tokens,
                temperature,
                timeout_seconds,
                target_deadline,
                extra_body=extra_body,
            )
            content, calls, assistant_msg, usage = _extract_tool_turn(
                response, target.provider_type
            )
            prompt_tokens = usage["prompt_tokens"]
            completion_tokens = usage["completion_tokens"]
            cost = _estimate_cost(target.model_id, prompt_tokens, completion_tokens)
            latency_ms = int((time.perf_counter() - req_started) * 1000)
            await _record_usage(
                db,
                operation=operation,
                target=target,
                ref_type=ref_type,
                ref_id=ref_id,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                success=True,
            )
            return AIToolTurnResult(
                content=content,
                tool_calls=calls,
                assistant_message=assistant_msg,
                provider=target.provider_type,
                model_id=target.model_id,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                cost_usd=cost,
                latency_ms=latency_ms,
                source=target.source,
            )
        except AICallFailed as exc:
            await _record_usage(
                db,
                operation=operation,
                target=target,
                ref_type=ref_type,
                ref_id=ref_id,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                latency_ms=int((time.perf_counter() - req_started) * 1000),
                success=False,
                error=str(exc),
            )
            last_error = exc
            if not exc.retryable:
                raise
    if last_error is not None:
        raise last_error
    raise AICallFailed("no AI tool call was attempted")
