"""AI 跨 provider failover 的真实异步 HTTP 边界测试。"""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import Base
from app.models.ai_provider import AIProviderConfig
from app.models.ai_usage import AIUsageEvent
from app.services import ai_client, ai_providers
from app.services.ai_client import AICallFailed, AIJSONError
from app.services.ai_providers import ResolvedAIProvider

_PRIVATE_PROMPT = "私有提示词：学生姓名与联系方式"
_PRIVATE_KEY = "sk-private-provider-key"
_PRIVATE_OUTPUT = "模型不应落库的隐私输出"


@pytest.fixture(autouse=True)
def _failover_settings(monkeypatch):
    settings = ai_client.settings
    monkeypatch.setattr(settings, "AI_FAILOVER_MAX_PROVIDERS", 3)
    monkeypatch.setattr(settings, "AI_FAILOVER_TIMEOUT", 1.0)
    monkeypatch.setattr(settings, "AI_MAX_RETRIES", 0)
    monkeypatch.setattr(ai_client, "resolve_env_provider", lambda *_args: None)


@pytest.fixture()
def session_factory(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'ai-failover.db').as_posix()}"
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(init())
    yield factory
    asyncio.run(engine.dispose())


def _provider(
    name: str,
    model_id: str,
    *,
    provider_type: str = "openai_compatible",
    source: str = "db",
    fixed: bool = True,
    api_key: str | None = None,
    max_retries: int = 0,
) -> ResolvedAIProvider:
    return ResolvedAIProvider(
        provider_type=provider_type,
        display_name=name,
        base_url=f"https://{name}.test/v1",
        model_id=model_id,
        api_key=api_key,
        extra_headers={},
        timeout_seconds=5,
        max_retries=max_retries,
        daily_budget=0,
        source=source,
        provider_id=f"{name}-id" if source == "db" else None,
        model_is_fixed=fixed,
    )


def _use_providers(monkeypatch, providers: list[ResolvedAIProvider]) -> None:
    async def resolve(_db):
        return providers

    monkeypatch.setattr(ai_client, "resolve_db_providers", resolve)


def _use_transport(monkeypatch, handler) -> None:
    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(ai_client.httpx, "AsyncClient", client_factory)


def _openai_response(
    content: str = '{"ok": true}', *, prompt_tokens: int = 11, completion_tokens: int = 7
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"content": content}, "finish_reason": "stop"}
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        },
    )


async def _events(session) -> list[AIUsageEvent]:
    result = await session.execute(select(AIUsageEvent).order_by(text("rowid")))
    return list(result.scalars().all())


def test_db_resolution_keeps_default_enabled_order_and_fixed_model_rule(session_factory):
    async def scenario():
        async with session_factory() as session:
            session.add_all(
                [
                    AIProviderConfig(
                        id="disabled",
                        provider_type="openai_compatible",
                        display_name="0-disabled",
                        enabled=False,
                        base_url="https://disabled.test/v1",
                        model_id="disabled-model",
                    ),
                    AIProviderConfig(
                        id="secondary",
                        provider_type="openai_compatible",
                        display_name="A-secondary",
                        enabled=True,
                        base_url="https://secondary.test/v1",
                        model_id="secondary-model",
                    ),
                    AIProviderConfig(
                        id="default",
                        provider_type="openai_compatible",
                        display_name="Z-default",
                        enabled=True,
                        is_default=True,
                        base_url="https://default.test/v1",
                        model_id="default-model",
                    ),
                    AIProviderConfig(
                        id="gateway",
                        provider_type="openai_compatible",
                        display_name="B-gateway",
                        enabled=True,
                        base_url="https://gateway.test/v1",
                        model_id="*",
                    ),
                ]
            )
            await session.flush()
            return await ai_providers.resolve_db_providers(session)

    resolved = asyncio.run(scenario())
    assert [provider.provider_id for provider in resolved] == ["default", "secondary", "gateway"]
    assert [provider.model_is_fixed for provider in resolved] == [True, True, False]


def test_503_fails_over_in_order_and_records_actual_ollama_target(
    session_factory, monkeypatch
):
    providers = [
        _provider("default", "model-a", api_key="key-a"),
        _provider("backup", "model-b", provider_type="ollama"),
    ]
    _use_providers(monkeypatch, providers)
    monkeypatch.setattr(
        ai_client.settings,
        "AI_MODEL_PRICES",
        {"model-b": {"input": 1.0, "output": 2.0}},
    )
    calls: list[tuple[str, str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(
            (
                request.url.host,
                request.url.path,
                payload["model"],
                request.headers.get("Authorization"),
            )
        )
        if request.url.host == "default.test":
            return httpx.Response(503, json={"error": "temporarily unavailable"})
        assert payload["options"]["num_predict"] == 128
        assert "max_tokens" not in payload
        return httpx.Response(
            200,
            json={
                "message": {"content": '{"ok": true}'},
                "prompt_eval_count": 11,
                "eval_count": 7,
                "done_reason": "stop",
            },
        )

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            result = await ai_client.chat_json(
                session,
                operation="moderation.prefilter",
                user=_PRIVATE_PROMPT,
                max_tokens=128,
                ref_type="photo",
                ref_id="photo-1",
            )
            return result, await _events(session)

    result, events = asyncio.run(scenario())
    assert result.data == {"ok": True}
    assert (result.provider, result.model_id, result.source) == ("ollama", "model-b", "db")
    assert result.total_tokens == 18
    assert result.cost_usd == pytest.approx(0.000025)
    assert calls == [
        ("default.test", "/v1/chat/completions", "model-a", "Bearer key-a"),
        ("backup.test", "/v1/api/chat", "model-b", None),
    ]
    assert [(event.model_id, event.success, event.source) for event in events] == [
        ("model-a", False, "db"),
        ("model-b", True, "db"),
    ]
    assert events[0].provider == "openai_compatible"
    assert events[1].provider == "ollama"
    assert events[1].total_tokens == 18
    assert events[1].cost_usd == pytest.approx(0.000025)
    assert events[1].ref_type == "photo" and events[1].ref_id == "photo-1"
    assert result.latency_ms >= events[1].latency_ms


def test_transport_retry_then_429_failover_aggregates_usage_without_leaks(
    session_factory, monkeypatch, caplog
):
    providers = [
        _provider("network", "model-a", api_key=_PRIVATE_KEY, max_retries=1),
        _provider("limited", "model-b", api_key="key-b"),
        _provider("healthy", "model-c", api_key="key-c"),
    ]
    _use_providers(monkeypatch, providers)
    calls: list[str] = []

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(ai_client.asyncio, "sleep", no_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "network.test":
            raise httpx.ConnectError(f"transport leaked {_PRIVATE_KEY}", request=request)
        if request.url.host == "limited.test":
            return httpx.Response(429, text=f"{_PRIVATE_PROMPT} {_PRIVATE_KEY}")
        return _openai_response()

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            result = await ai_client.chat_json(
                session, operation="agent_search.plan", user=_PRIVATE_PROMPT
            )
            return result, await _events(session)

    result, events = asyncio.run(scenario())
    assert result.model_id == "model-c"
    assert calls == ["network.test", "network.test", "limited.test", "healthy.test"]
    assert [(event.model_id, event.success) for event in events] == [
        ("model-a", False),
        ("model-b", False),
        ("model-c", True),
    ]
    assert "after 2 attempts" in events[0].error
    assert events[1].error.endswith("HTTP 429")
    persisted = " ".join((event.error or "") for event in events)
    assert _PRIVATE_KEY not in persisted
    assert _PRIVATE_PROMPT not in persisted
    assert _PRIVATE_KEY not in caplog.text
    assert _PRIVATE_PROMPT not in caplog.text


def test_4xx_is_final_and_does_not_try_next_provider_or_persist_body(
    session_factory, monkeypatch, caplog
):
    _use_providers(
        monkeypatch,
        [_provider("bad-request", "model-a", api_key=_PRIVATE_KEY), _provider("unused", "model-b")],
    )
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(400, text=f"{_PRIVATE_PROMPT} {_PRIVATE_KEY}")

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            with pytest.raises(AICallFailed) as caught:
                await ai_client.chat_json(
                    session, operation="agent_search.plan", user=_PRIVATE_PROMPT
                )
            return caught.value, await _events(session)

    error, events = asyncio.run(scenario())
    assert not error.retryable
    assert calls == ["bad-request.test"]
    assert len(events) == 1 and not events[0].success
    assert events[0].error == "HTTP 400 from model-a"
    for sensitive in (_PRIVATE_PROMPT, _PRIVATE_KEY):
        assert sensitive not in str(error)
        assert sensitive not in events[0].error
        assert sensitive not in caplog.text


def test_invalid_model_json_repairs_once_then_fails_over_without_output_leak(
    session_factory, monkeypatch, caplog
):
    _use_providers(
        monkeypatch,
        [_provider("invalid-json", "model-a"), _provider("unused", "model-b")],
    )
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        if request.url.host == "invalid-json.test":
            return _openai_response(f"not-json {_PRIVATE_OUTPUT}", prompt_tokens=3, completion_tokens=2)
        return _openai_response('{"ok": true}', prompt_tokens=4, completion_tokens=3)

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            result = await ai_client.chat_json(
                session,
                operation="moderation.escalation",
                user=_PRIVATE_PROMPT,
                max_tokens=256,
            )
            return result, await _events(session)

    result, events = asyncio.run(scenario())
    assert result.model_id == "model-b"
    assert result.data == {"ok": True}
    assert len(calls) == 3
    assert calls[0]["max_tokens"] == 256
    assert calls[1]["max_tokens"] == 768
    assert "上一次的输出不是合法 JSON" in calls[1]["messages"][-1]["content"]
    assert [(event.model_id, event.success) for event in events] == [
        ("model-a", False),
        ("model-a", False),
        ("model-b", True),
    ]
    assert all(event.error == "unparsable JSON" for event in events[:2])
    assert _PRIVATE_OUTPUT not in caplog.text
    assert all(_PRIVATE_OUTPUT not in (event.error or "") for event in events)


def test_invalid_json_envelope_is_not_a_retryable_provider_error(
    session_factory, monkeypatch
):
    _use_providers(
        monkeypatch,
        [_provider("invalid-envelope", "model-a"), _provider("unused", "model-b")],
    )
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(200, text=f"not-json {_PRIVATE_OUTPUT}")

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            with pytest.raises(AICallFailed) as caught:
                await ai_client.chat_json(
                    session, operation="agent_search.plan", user="hello"
                )
            return caught.value, await _events(session)

    error, events = asyncio.run(scenario())
    assert not error.retryable
    assert calls == ["invalid-envelope.test"]
    assert len(events) == 1
    assert events[0].error == "invalid JSON envelope"
    assert _PRIVATE_OUTPUT not in str(error)


def test_fixed_model_provider_is_skipped_when_explicit_model_is_incompatible(
    session_factory, monkeypatch
):
    _use_providers(
        monkeypatch,
        [
            _provider("fixed-other", "other-model"),
            _provider("fixed-wanted", "wanted-model"),
        ],
    )
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.host, json.loads(request.content)["model"]))
        return _openai_response()

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            result = await ai_client.chat_json(
                session,
                operation="agent_search.plan",
                user="hello",
                model="wanted-model",
                fallback_models=["must-not-be-tried"],
            )
            return result, await _events(session)

    result, events = asyncio.run(scenario())
    assert result.model_id == "wanted-model"
    assert calls == [("fixed-wanted.test", "wanted-model")]
    assert len(events) == 1 and events[0].model_id == "wanted-model"


def test_wildcard_gateway_maps_models_and_caps_model_fallbacks(
    session_factory, monkeypatch
):
    monkeypatch.setattr(ai_client.settings, "AI_FAILOVER_MAX_PROVIDERS", 2)
    monkeypatch.setattr(ai_client.settings, "AI_TEXT_MODEL", "scenario-default")
    _use_providers(
        monkeypatch,
        [
            _provider("gateway", "*", fixed=False),
            _provider("backup", "backup-model"),
        ],
    )
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        model_id = json.loads(request.content)["model"]
        calls.append((request.url.host, model_id))
        if request.url.host == "gateway.test":
            return httpx.Response(502)
        return _openai_response()

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            result = await ai_client.chat_json(
                session,
                operation="agent_search.plan",
                user="hello",
                fallback_models=["fallback-a", "fallback-b", "fallback-c"],
            )
            return result, await _events(session)

    result, events = asyncio.run(scenario())
    assert result.model_id == "backup-model"
    assert calls == [
        ("gateway.test", "scenario-default"),
        ("gateway.test", "fallback-a"),
        ("gateway.test", "fallback-b"),
        ("backup.test", "backup-model"),
    ]
    assert "fallback-c" not in [model for _host, model in calls]
    assert [event.model_id for event in events] == [
        "scenario-default",
        "fallback-a",
        "fallback-b",
        "backup-model",
    ]


def test_env_provider_is_last_and_result_and_usage_keep_env_source(
    session_factory, monkeypatch
):
    monkeypatch.setattr(ai_client.settings, "AI_TEXT_MODEL", "env-model")
    _use_providers(monkeypatch, [_provider("database", "db-model")])

    def resolve_env(_provider_type, model_id):
        return _provider("environment", model_id, source="env", fixed=False)

    monkeypatch.setattr(ai_client, "resolve_env_provider", resolve_env)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "database.test":
            return httpx.Response(500)
        assert json.loads(request.content)["model"] == "env-model"
        return _openai_response()

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            result = await ai_client.chat_json(
                session, operation="agent_search.explain", user="hello"
            )
            return result, await _events(session)

    result, events = asyncio.run(scenario())
    assert calls == ["database.test", "environment.test"]
    assert (result.model_id, result.source) == ("env-model", "env")
    assert [(event.model_id, event.source, event.success) for event in events] == [
        ("db-model", "db", False),
        ("env-model", "env", True),
    ]


def test_provider_cap_bounds_all_failures_and_usage(session_factory, monkeypatch):
    monkeypatch.setattr(ai_client.settings, "AI_FAILOVER_MAX_PROVIDERS", 2)
    _use_providers(
        monkeypatch,
        [_provider(f"provider-{index}", f"model-{index}") for index in range(4)],
    )
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(503)

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            with pytest.raises(AICallFailed) as caught:
                await ai_client.chat_json(
                    session, operation="moderation.prefilter", user="hello"
                )
            return caught.value, await _events(session)

    error, events = asyncio.run(scenario())
    assert error.retryable
    assert calls == ["provider-0.test", "provider-1.test"]
    assert len(events) == 2
    assert [event.model_id for event in events] == ["model-0", "model-1"]
    assert all(not event.success for event in events)


def test_slow_primary_cannot_consume_backup_time_slice(session_factory, monkeypatch):
    monkeypatch.setattr(ai_client.settings, "AI_FAILOVER_TIMEOUT", 0.12)
    _use_providers(
        monkeypatch,
        [_provider("slow", "model-a"), _provider("fast", "model-b")],
    )
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        if request.url.host == "slow.test":
            await asyncio.sleep(1)
        return _openai_response()

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            started = time.perf_counter()
            result = await ai_client.chat_json(
                session,
                operation="agent_search.plan",
                user="hello",
                timeout=0.12,
            )
            elapsed = time.perf_counter() - started
            return result, elapsed, await _events(session)

    result, elapsed, events = asyncio.run(scenario())
    assert result.model_id == "model-b"
    assert calls == ["slow.test", "fast.test"]
    assert elapsed < 0.5
    assert [(event.model_id, event.success) for event in events] == [
        ("model-a", False),
        ("model-b", True),
    ]


def test_hanging_providers_share_one_bounded_deadline(session_factory, monkeypatch):
    monkeypatch.setattr(ai_client.settings, "AI_FAILOVER_TIMEOUT", 0.09)
    _use_providers(
        monkeypatch,
        [_provider(f"slow-{index}", f"model-{index}") for index in range(3)],
    )
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        await asyncio.sleep(1)
        return _openai_response()

    _use_transport(monkeypatch, handler)

    async def scenario():
        async with session_factory() as session:
            started = time.perf_counter()
            with pytest.raises(AICallFailed) as caught:
                await ai_client.chat_json(
                    session,
                    operation="agent_search.plan",
                    user="hello",
                    timeout=0.09,
                )
            return caught.value, time.perf_counter() - started, await _events(session)

    error, elapsed, events = asyncio.run(scenario())
    assert error.retryable
    assert elapsed < 0.5
    assert calls == ["slow-0.test", "slow-1.test", "slow-2.test"]
    assert len(events) == 3
    assert all(not event.success for event in events)
