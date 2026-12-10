"""站内 AI 生图（AI 创作台）接口与服务测试。

覆盖：配置读取、鉴权、参数校验、每日额度、提示词润色与限流、状态/图片仅本人可取、
后台生成成功/失败落库与用量事件、重启恢复、并发领取、超时、草稿保留期与定期清理。
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.endpoints import aigc as aigc_api
from app.core import deps
from app.core.config import get_settings
from app.core.database import Base
from app.core.security import create_access_token
from app.main import app
from app.models.ai_usage import AIUsageEvent
from app.models.aigc_generation import AIGCGeneration
from app.models.aigc_quota import AigcQuotaGrant
from app.models.photo import Photo
from app.models.user import User
from app.services import aigc_generation as aigc_service
from app.services import aigc_prompt
from app.services.ai_client import AIError, AIJSONResult
from app.services.aigc_generation import GenerationError

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture
def aigc_env(tmp_path: Path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "AI_ENABLED", False)
    monkeypatch.setattr(settings, "MODERATION_ENABLED", False)
    monkeypatch.setattr(settings, "DASHSCOPE_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AIGC_GENERATION_ENABLED", True)
    monkeypatch.setattr(settings, "AIGC_IMAGE_DAILY_LIMIT", 3)
    aigc_api.limiter.reset()

    db_path = tmp_path / "aigc.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    state: dict = {}

    async def seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as db:
            owner = User(
                student_id="20269901",
                email="aigc-owner@example.com",
                full_name="创作作者",
                username="aigc_owner",
                role="user",
                is_active=True,
                hashed_password="x",
                token_version=1,
            )
            other = User(
                student_id="20269902",
                email="aigc-other@example.com",
                full_name="路人",
                username="aigc_other",
                role="user",
                is_active=True,
                hashed_password="x",
                token_version=1,
            )
            admin = User(
                student_id="20269903",
                email="aigc-admin@example.com",
                full_name="管理员",
                username="aigc_admin",
                role="admin",
                is_active=True,
                hashed_password="x",
                token_version=1,
            )
            db.add_all([owner, other, admin])
            await db.commit()
            state["owner"] = owner
            state["other"] = other
            state["admin"] = admin

    asyncio.run(seed())
    state["engine"] = engine
    state["session_factory"] = session_factory

    async def _get_db_override():
        async with session_factory() as db:
            yield db

    app.dependency_overrides[deps.get_db] = _get_db_override
    monkeypatch.setattr(
        "app.api.v1.endpoints.aigc.run_generation",
        lambda generation_id, **kwargs: state.setdefault("enqueued", []).append(generation_id),
    )
    state["tokens"] = {
        "owner": create_access_token({"sub": state["owner"].student_id, "ver": 1}),
        "other": create_access_token({"sub": state["other"].student_id, "ver": 1}),
        "admin": create_access_token({"sub": state["admin"].student_id, "ver": 1}),
    }

    yield state

    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _polish_ai_result(data: dict) -> AIJSONResult:
    return AIJSONResult(data=data, text="", provider="test", model_id="mock-text-model")


def _post(client, headers: dict, prompt: str):
    """绕开 3 次/分钟的 IP 限流，专测额度逻辑。"""
    aigc_api.limiter.reset()
    return client.post("/api/v1/aigc/generations", json={"prompt": prompt}, headers=headers)


def _add_generation(session_factory, user_id: str, **overrides) -> AIGCGeneration:
    async def _run() -> AIGCGeneration:
        async with session_factory() as db:
            generation = AIGCGeneration(
                user_id=user_id,
                prompt=overrides.get("prompt", "黄昏的校园"),
                size_key=overrides.get("size_key", "square"),
                status=overrides.get("status", "queued"),
                model_id="qwen-image-3.0-pro",
                width=1328,
                height=1328,
                image_path=overrides.get("image_path"),
                image_format=overrides.get("image_format"),
                provider_task_id=overrides.get("provider_task_id"),
                quota_source=overrides.get("quota_source", "daily"),
                created_at=overrides.get("created_at", datetime.utcnow()),
                updated_at=overrides.get("updated_at", datetime.utcnow()),
                finished_at=overrides.get("finished_at"),
            )
            db.add(generation)
            await db.commit()
            await db.refresh(generation)
            return generation

    return asyncio.run(_run())


def _add_grant(session_factory, user_id: str, amount: int, reason: str | None = None):
    async def _run() -> AigcQuotaGrant:
        async with session_factory() as db:
            grant = AigcQuotaGrant(user_id=user_id, amount=amount, reason=reason)
            db.add(grant)
            await db.commit()
            await db.refresh(grant)
            return grant

    return asyncio.run(_run())


def _write_generated_file(settings, generation_id: str) -> str:
    rel = f"generated/{generation_id}.png"
    path = Path(settings.UPLOAD_DIR) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(PNG_BYTES)
    return rel


def _set_generation_image(session_factory, generation_id: str, rel_path: str) -> None:
    async def _run() -> None:
        async with session_factory() as db:
            row = await db.get(AIGCGeneration, generation_id)
            row.image_path = rel_path
            row.image_format = "png"
            await db.commit()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 配置与创建
# ---------------------------------------------------------------------------
def test_config_lists_sizes_and_model(aigc_env):
    settings = get_settings()
    with TestClient(app) as client:
        resp = client.get("/api/v1/aigc/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["enabled"] is True
    assert data["model"] == settings.AIGC_IMAGE_MODEL
    keys = {item["key"] for item in data["sizes"]}
    assert keys == set(settings.AIGC_IMAGE_SIZES.keys())
    square = next(item for item in data["sizes"] if item["key"] == "square")
    assert (square["width"], square["height"], square["ratio"]) == (1328, 1328, "1:1")
    assert data["daily_limit"] == 3
    assert data["success_retention_days"] == 7
    assert data["failed_retention_days"] == 3


def test_config_reports_disabled_when_switch_off(aigc_env, monkeypatch):
    monkeypatch.setattr(get_settings(), "AIGC_GENERATION_ENABLED", False)
    with TestClient(app) as client:
        assert client.get("/api/v1/aigc/config").json()["enabled"] is False


def test_create_requires_login(aigc_env):
    with TestClient(app) as client:
        resp = client.post("/api/v1/aigc/generations", json={"prompt": "黄昏的校园"})
    assert resp.status_code == 401


def test_create_returns_202_and_queues_task(aigc_env):
    state = aigc_env
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/aigc/generations",
            json={"prompt": "  黄昏的校园  ", "size": "landscape"},
            headers=_headers(state["tokens"]["owner"]),
        )
    assert resp.status_code == 202, resp.text
    data = resp.json()
    assert data["status"] == "queued"
    assert data["prompt"] == "黄昏的校园"
    assert data["size"] == "landscape"
    assert (data["width"], data["height"]) == (1664, 928)
    assert data["image_url"] is None
    assert data["model"] == get_settings().AIGC_IMAGE_MODEL
    assert data["id"] in state["enqueued"]


def test_create_validates_prompt_and_size(aigc_env):
    state = aigc_env
    headers = _headers(state["tokens"]["owner"])
    with TestClient(app) as client:
        too_short = client.post("/api/v1/aigc/generations", json={"prompt": "   "}, headers=headers)
        bad_size = client.post(
            "/api/v1/aigc/generations", json={"prompt": "黄昏的校园", "size": "huge"}, headers=headers
        )
    assert too_short.status_code == 400
    assert "提示词" in too_short.json()["detail"]
    assert bad_size.status_code == 400


def test_prompt_polish_requires_login(aigc_env):
    with TestClient(app) as client:
        resp = client.post("/api/v1/aigc/prompt-polish", json={"prompt": "黄昏的校园"})
    assert resp.status_code == 401


def test_prompt_polish_returns_editable_structured_proposal(aigc_env, monkeypatch):
    captured = {}

    async def fake_chat_json(db=None, **kwargs):
        captured.update(kwargs)
        return _polish_ai_result(
            {
                "polished_prompt": "  黄昏时分的校园，樱花与红砖教学楼沐浴在柔和暖光中，胶片质感  ",
                "preserved_elements": ["时间：黄昏", "主体：樱花与红砖教学楼", "风格：胶片质感"],
            }
        )

    monkeypatch.setattr(aigc_prompt, "chat_json", fake_chat_json)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/aigc/prompt-polish",
            json={"prompt": "  黄昏校园里的樱花与红砖教学楼，胶片质感  "},
            headers=_headers(aigc_env["tokens"]["owner"]),
        )
        quota = client.get(
            "/api/v1/aigc/quota", headers=_headers(aigc_env["tokens"]["owner"])
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["original_prompt"] == "黄昏校园里的樱花与红砖教学楼，胶片质感"
    assert data["polished_prompt"].startswith("黄昏时分的校园")
    assert data["preserved_elements"] == [
        "时间：黄昏",
        "主体：樱花与红砖教学楼",
        "风格：胶片质感",
    ]
    assert captured["operation"] == "aigc.prompt_polish"
    assert captured["ref_id"] == aigc_env["owner"].id
    assert "黄昏校园里的樱花与红砖教学楼" in captured["user"]
    assert quota.json()["daily_used"] == 0
    assert aigc_env.get("enqueued", []) == []


def test_prompt_polish_failure_does_not_block_generation(aigc_env, monkeypatch):
    async def boom(db=None, **kwargs):
        raise AIError("mock upstream unavailable")

    monkeypatch.setattr(aigc_prompt, "chat_json", boom)
    headers = _headers(aigc_env["tokens"]["owner"])
    with TestClient(app) as client:
        polished = client.post(
            "/api/v1/aigc/prompt-polish", json={"prompt": "雨后的教学楼"}, headers=headers
        )
        generated = client.post(
            "/api/v1/aigc/generations", json={"prompt": "雨后的教学楼"}, headers=headers
        )

    assert polished.status_code == 503
    assert "仍可正常生成" in polished.json()["detail"]
    assert generated.status_code == 202
    assert generated.json()["prompt"] == "雨后的教学楼"
    assert len(aigc_env["enqueued"]) == 1


def test_prompt_polish_rejects_invalid_model_output(aigc_env, monkeypatch):
    async def invalid_output(db=None, **kwargs):
        return _polish_ai_result({"polished_prompt": " ", "preserved_elements": "invalid"})

    monkeypatch.setattr(aigc_prompt, "chat_json", invalid_output)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/aigc/prompt-polish",
            json={"prompt": "春日玉兰花"},
            headers=_headers(aigc_env["tokens"]["owner"]),
        )
    assert resp.status_code == 503
    assert aigc_env.get("enqueued", []) == []


def test_prompt_polish_is_rate_limited(aigc_env, monkeypatch):
    async def fake_chat_json(db=None, **kwargs):
        return _polish_ai_result(
            {"polished_prompt": "春日校园里的玉兰花，柔和自然光", "preserved_elements": []}
        )

    monkeypatch.setattr(aigc_prompt, "chat_json", fake_chat_json)
    headers = _headers(aigc_env["tokens"]["owner"])
    with TestClient(app) as client:
        responses = [
            client.post(
                "/api/v1/aigc/prompt-polish", json={"prompt": "春日玉兰花"}, headers=headers
            )
            for _ in range(6)
        ]
    assert [resp.status_code for resp in responses[:5]] == [200] * 5
    assert responses[-1].status_code == 429


def test_daily_limit_blocks_new_generation(aigc_env, monkeypatch):
    state = aigc_env
    monkeypatch.setattr(get_settings(), "AIGC_IMAGE_DAILY_LIMIT", 1)
    headers = _headers(state["tokens"]["owner"])
    with TestClient(app) as client:
        first = client.post("/api/v1/aigc/generations", json={"prompt": "黄昏的校园"}, headers=headers)
        second = client.post("/api/v1/aigc/generations", json={"prompt": "清晨的校园"}, headers=headers)
        listing = client.get("/api/v1/aigc/generations", headers=headers)
    assert first.status_code == 202
    assert second.status_code == 429
    assert "额度" in second.json()["detail"]
    body = listing.json()
    assert body["quota"]["daily_used"] == 1
    assert body["quota"]["daily_limit"] == 1
    assert body["quota"]["bonus_remaining"] == 0
    assert body["total"] == 1


def test_bonus_pool_covers_after_daily_limit(aigc_env, monkeypatch):
    """每日额度用尽后自动扣赠送池，且 quota_source 如实落库。"""
    state = aigc_env
    monkeypatch.setattr(get_settings(), "AIGC_IMAGE_DAILY_LIMIT", 1)
    _add_grant(state["session_factory"], state["owner"].id, 2, reason="内测奖励")
    headers = _headers(state["tokens"]["owner"])
    with TestClient(app) as client:
        first = _post(client, headers, "黄昏的校园")
        second = _post(client, headers, "清晨的校园")
        third = _post(client, headers, "正午的校园")
        fourth = _post(client, headers, "夜晚的校园")
        quota = client.get("/api/v1/aigc/quota", headers=headers)
    assert [first.status_code, second.status_code, third.status_code] == [202, 202, 202]
    assert first.json()["quota_source"] == "daily"
    assert second.json()["quota_source"] == "bonus"
    assert third.json()["quota_source"] == "bonus"
    assert fourth.status_code == 429
    body = quota.json()
    assert body["unlimited"] is False
    assert (body["daily_used"], body["daily_remaining"]) == (1, 0)
    assert (body["bonus_total"], body["bonus_used"], body["bonus_remaining"]) == (2, 2, 0)
    assert body["total_remaining"] == 0


def test_failed_bonus_generation_does_not_consume_pool(aigc_env, monkeypatch):
    state = aigc_env
    monkeypatch.setattr(get_settings(), "AIGC_IMAGE_DAILY_LIMIT", 1)
    _add_grant(state["session_factory"], state["owner"].id, 1)
    _add_generation(state["session_factory"], state["owner"].id, status="failed")
    _add_generation(
        state["session_factory"], state["owner"].id, status="failed", quota_source="bonus"
    )
    headers = _headers(state["tokens"]["owner"])
    with TestClient(app) as client:
        daily = client.post("/api/v1/aigc/generations", json={"prompt": "黄昏的校园"}, headers=headers)
        bonus = client.post("/api/v1/aigc/generations", json={"prompt": "清晨的校园"}, headers=headers)
        quota = client.get("/api/v1/aigc/quota", headers=headers)
    assert (daily.status_code, bonus.status_code) == (202, 202)
    assert bonus.json()["quota_source"] == "bonus"
    assert quota.json()["bonus_remaining"] == 0


def test_admin_has_unlimited_quota(aigc_env, monkeypatch):
    state = aigc_env
    monkeypatch.setattr(get_settings(), "AIGC_IMAGE_DAILY_LIMIT", 1)
    headers = _headers(state["tokens"]["admin"])
    with TestClient(app) as client:
        for _ in range(4):
            resp = _post(client, headers, "黄昏的校园")
            assert resp.status_code == 202
            assert resp.json()["quota_source"] == "unlimited"
        quota = client.get("/api/v1/aigc/quota", headers=headers).json()
    assert quota["unlimited"] is True
    assert quota["daily_used"] == 0  # 管理员不消耗任何额度


def test_quota_endpoint_requires_login(aigc_env):
    with TestClient(app) as client:
        assert client.get("/api/v1/aigc/quota").status_code == 401


def test_failed_generation_does_not_consume_quota(aigc_env, monkeypatch):
    state = aigc_env
    monkeypatch.setattr(get_settings(), "AIGC_IMAGE_DAILY_LIMIT", 1)
    _add_generation(state["session_factory"], state["owner"].id, status="failed")
    headers = _headers(state["tokens"]["owner"])
    with TestClient(app) as client:
        resp = client.post("/api/v1/aigc/generations", json={"prompt": "黄昏的校园"}, headers=headers)
    assert resp.status_code == 202


# ---------------------------------------------------------------------------
# 状态 / 图片 / 删除
# ---------------------------------------------------------------------------
def test_status_and_image_owner_and_admin_only(aigc_env):
    state = aigc_env
    settings = get_settings()
    generation = _add_generation(state["session_factory"], state["owner"].id, status="succeeded")
    generation.image_path = _write_generated_file(settings, generation.id)
    generation.image_format = "png"
    generation.image_bytes = len(PNG_BYTES)

    async def persist() -> None:
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation.id)
            row.image_path = generation.image_path
            row.image_format = "png"
            row.image_bytes = len(PNG_BYTES)
            await db.commit()

    asyncio.run(persist())

    with TestClient(app) as client:
        owner_view = client.get(
            f"/api/v1/aigc/generations/{generation.id}", headers=_headers(state["tokens"]["owner"])
        )
        image = client.get(
            f"/api/v1/aigc/generations/{generation.id}/image",
            headers=_headers(state["tokens"]["owner"]),
        )
        other_view = client.get(
            f"/api/v1/aigc/generations/{generation.id}", headers=_headers(state["tokens"]["other"])
        )
        other_image = client.get(
            f"/api/v1/aigc/generations/{generation.id}/image",
            headers=_headers(state["tokens"]["other"]),
        )
        admin_image = client.get(
            f"/api/v1/aigc/generations/{generation.id}/image",
            headers=_headers(state["tokens"]["admin"]),
        )
        anonymous = client.get(f"/api/v1/aigc/generations/{generation.id}")
    assert owner_view.status_code == 200
    assert owner_view.json()["image_url"].endswith(f"/{generation.id}/image")
    assert image.status_code == 200
    assert image.content == PNG_BYTES
    assert image.headers["content-type"].startswith("image/png")
    assert other_view.status_code == 403
    assert other_image.status_code == 403
    assert admin_image.status_code == 200
    assert anonymous.status_code == 401


def test_image_404_before_finished(aigc_env):
    state = aigc_env
    generation = _add_generation(state["session_factory"], state["owner"].id, status="running")
    with TestClient(app) as client:
        resp = client.get(
            f"/api/v1/aigc/generations/{generation.id}/image",
            headers=_headers(state["tokens"]["owner"]),
        )
    assert resp.status_code == 404


def test_stale_running_with_provider_task_waits_for_recovery(aigc_env):
    state = aigc_env
    generation = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="running",
        provider_task_id="provider-task-before-restart",
        updated_at=datetime.utcnow() - timedelta(hours=1),
    )
    with TestClient(app) as client:
        resp = client.get(
            f"/api/v1/aigc/generations/{generation.id}", headers=_headers(state["tokens"]["owner"])
        )
    assert resp.status_code == 200
    assert resp.json()["status"] == "running"
    assert resp.json()["error"] is None


def test_delete_generation_removes_file(aigc_env):
    state = aigc_env
    settings = get_settings()
    generation = _add_generation(state["session_factory"], state["owner"].id, status="succeeded")
    rel = _write_generated_file(settings, generation.id)
    path = Path(settings.UPLOAD_DIR) / rel

    async def persist() -> None:
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation.id)
            row.image_path = rel
            row.image_format = "png"
            await db.commit()

    asyncio.run(persist())
    assert path.is_file()
    with TestClient(app) as client:
        resp = client.delete(
            f"/api/v1/aigc/generations/{generation.id}", headers=_headers(state["tokens"]["owner"])
        )
        after = client.get(
            f"/api/v1/aigc/generations/{generation.id}", headers=_headers(state["tokens"]["owner"])
        )
    assert resp.status_code == 204
    assert after.status_code == 404
    assert not path.exists()


# ---------------------------------------------------------------------------
# 草稿保留期与定期清理
# ---------------------------------------------------------------------------
def test_cleanup_expired_drafts_uses_terminal_retention_and_is_idempotent(
    aigc_env, monkeypatch
):
    state = aigc_env
    settings = get_settings()
    monkeypatch.setattr(settings, "AIGC_DRAFT_SUCCESS_RETENTION_DAYS", 7)
    monkeypatch.setattr(settings, "AIGC_DRAFT_FAILED_RETENTION_DAYS", 3)
    now = datetime.utcnow()
    old_success = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="succeeded",
        finished_at=now - timedelta(days=8),
    )
    old_success_rel = _write_generated_file(settings, old_success.id)
    _set_generation_image(state["session_factory"], old_success.id, old_success_rel)
    kept_success = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="succeeded",
        finished_at=now - timedelta(days=5),
    )
    old_failed = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="failed",
        finished_at=now - timedelta(days=4),
    )
    kept_failed = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="failed",
        finished_at=now - timedelta(days=1),
    )
    running = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="running",
        created_at=now - timedelta(days=30),
    )

    first = asyncio.run(
        aigc_service.cleanup_expired_drafts(
            session_factory=state["session_factory"], now=now
        )
    )
    second = asyncio.run(
        aigc_service.cleanup_expired_drafts(
            session_factory=state["session_factory"], now=now
        )
    )

    assert first.deleted_records == 2
    assert first.skipped == 0
    assert second.deleted_records == 0
    assert not (Path(settings.UPLOAD_DIR) / old_success_rel).exists()

    async def remaining_ids():
        async with state["session_factory"]() as db:
            return set((await db.execute(select(AIGCGeneration.id))).scalars().all())

    assert asyncio.run(remaining_ids()) == {kept_success.id, kept_failed.id, running.id}
    assert old_success.id not in asyncio.run(remaining_ids())
    assert old_failed.id not in asyncio.run(remaining_ids())


def test_cleanup_respects_zero_retention(aigc_env, monkeypatch):
    state = aigc_env
    settings = get_settings()
    monkeypatch.setattr(settings, "AIGC_DRAFT_SUCCESS_RETENTION_DAYS", 0)
    monkeypatch.setattr(settings, "AIGC_DRAFT_FAILED_RETENTION_DAYS", 0)
    expired = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="succeeded",
        finished_at=datetime.utcnow() - timedelta(days=365),
    )
    rel = _write_generated_file(settings, expired.id)
    _set_generation_image(state["session_factory"], expired.id, rel)

    result = asyncio.run(
        aigc_service.cleanup_expired_drafts(session_factory=state["session_factory"])
    )

    assert result.deleted_records == 0
    assert (Path(settings.UPLOAD_DIR) / rel).is_file()

    async def exists():
        async with state["session_factory"]() as db:
            return await db.get(AIGCGeneration, expired.id)

    assert asyncio.run(exists()) is not None


def test_cleanup_never_follows_non_generated_paths_to_published_works(
    aigc_env, monkeypatch
):
    state = aigc_env
    settings = get_settings()
    monkeypatch.setattr(settings, "AIGC_DRAFT_SUCCESS_RETENTION_DAYS", 7)
    monkeypatch.setattr(settings, "AIGC_DRAFT_FAILED_RETENTION_DAYS", 3)
    published_rel = "originals/published-work.png"
    published_path = Path(settings.UPLOAD_DIR) / published_rel
    published_path.parent.mkdir(parents=True, exist_ok=True)
    published_path.write_bytes(PNG_BYTES)
    expired = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="succeeded",
        image_path=published_rel,
        image_format="png",
        finished_at=datetime.utcnow() - timedelta(days=8),
    )

    async def add_published_work():
        async with state["session_factory"]() as db:
            db.add(
                Photo(
                    id="published-work",
                    uploader_id=state["owner"].id,
                    filename="published-work.png",
                    title="已发布作品",
                    original_path=published_rel,
                    thumb_path="thumbnails/published-work.png",
                    width=1,
                    height=1,
                    file_size=len(PNG_BYTES),
                    mime_type="image/png",
                    status="approved",
                    processing_status="completed",
                    views=0,
                )
            )
            await db.commit()

    asyncio.run(add_published_work())
    result = asyncio.run(
        aigc_service.cleanup_expired_drafts(session_factory=state["session_factory"])
    )

    assert result.deleted_records == 0
    assert result.skipped == 1
    assert published_path.read_bytes() == PNG_BYTES

    async def check_records():
        async with state["session_factory"]() as db:
            return (
                await db.get(AIGCGeneration, expired.id),
                await db.get(Photo, "published-work"),
            )

    generation, photo = asyncio.run(check_records())
    assert generation is not None
    assert photo is not None
    assert photo.original_path == published_rel


def test_worker_throttles_periodic_cleanup(aigc_env, monkeypatch):
    monkeypatch.setattr(get_settings(), "AIGC_DRAFT_CLEANUP_INTERVAL_SECONDS", 3600)
    calls = {"recovery": 0, "cleanup": 0, "sleep": 0}

    async def exercise():
        async def fake_recovery(**kwargs):
            calls["recovery"] += 1

        async def fake_cleanup():
            calls["cleanup"] += 1

        monotonic_values = iter([0.0, 1.0, 2.0])

        async def fake_sleep(seconds):
            calls["sleep"] += 1
            if calls["sleep"] >= 3:
                raise asyncio.CancelledError

        class FakeTime:
            @staticmethod
            def monotonic():
                return next(monotonic_values)

        class FakeAsyncio:
            CancelledError = asyncio.CancelledError
            sleep = staticmethod(fake_sleep)

        monkeypatch.setattr(aigc_service, "process_pending_generations", fake_recovery)
        monkeypatch.setattr(aigc_service, "cleanup_expired_drafts", fake_cleanup)
        monkeypatch.setattr(aigc_service, "time", FakeTime())
        monkeypatch.setattr(aigc_service, "asyncio", FakeAsyncio())
        with pytest.raises(asyncio.CancelledError):
            await aigc_service.worker_loop()

    asyncio.run(exercise())
    assert calls == {"recovery": 3, "cleanup": 1, "sleep": 3}


# ---------------------------------------------------------------------------
# 后台生成服务
# ---------------------------------------------------------------------------
def _patch_provider_http(
    monkeypatch,
    *,
    result=PNG_BYTES,
    error=None,
    on_submit=None,
    on_poll=None,
):
    """Mock 所有外部 HTTP 边界，保留真实提交/恢复编排。"""
    calls = {"submit": 0, "poll": 0, "download": 0}

    async def fake_submit(client, prompt, size):
        calls["submit"] += 1
        calls["prompt"] = prompt
        calls["size"] = size
        if on_submit is not None:
            await on_submit()
        if error:
            raise GenerationError(error)
        return "provider-task-1"

    async def fake_poll(client, task_id):
        calls["poll"] += 1
        calls.setdefault("task_ids", []).append(task_id)
        if on_poll is not None:
            await on_poll()
        return {
            "task_id": task_id,
            "task_status": "SUCCEEDED",
            "choices": [
                {"message": {"content": [{"image": "https://mock.local/generated.png"}]}}
            ],
        }

    async def fake_download(client, url):
        calls["download"] += 1
        if result is None:
            raise GenerationError("下载失败")
        return result

    monkeypatch.setattr(aigc_service, "_submit_task", fake_submit)
    monkeypatch.setattr(aigc_service, "_poll_task", fake_poll)
    monkeypatch.setattr(aigc_service, "_download_image", fake_download)
    return calls


def _run_service_generation(aigc_env, generation_id: str, monkeypatch, result=None, error=None):
    if result is None and error is None:
        result = PNG_BYTES
    calls = _patch_provider_http(monkeypatch, result=result, error=error)
    asyncio.run(
        aigc_service.run_generation(
            generation_id, session_factory=aigc_env["session_factory"]
        )
    )
    return calls


def test_run_generation_success_persists_file_and_usage(aigc_env, monkeypatch):
    state = aigc_env
    settings = get_settings()
    monkeypatch.setattr(settings, "AIGC_IMAGE_PRICE_USD", 0.12)
    generation = _add_generation(state["session_factory"], state["owner"].id, status="queued")

    _run_service_generation(aigc_env, generation.id, monkeypatch)

    async def check():
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation.id)
            usage = (
                await db.execute(
                    select(AIUsageEvent).where(AIUsageEvent.ref_id == generation.id)
                )
            ).scalars().all()
            return row, usage

    row, usage = asyncio.run(check())
    assert row.status == "succeeded"
    assert row.image_path == f"generated/{generation.id}.png"
    assert row.image_format == "png"
    assert row.width == 1328 and row.height == 1328
    assert row.cost_usd == pytest.approx(0.12)
    assert (Path(settings.UPLOAD_DIR) / row.image_path).read_bytes() == PNG_BYTES
    assert len(usage) == 1
    assert usage[0].operation == "aigc.generate"
    assert usage[0].success is True
    assert usage[0].cost_usd == pytest.approx(0.12)


def test_run_generation_failure_marks_failed(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(state["session_factory"], state["owner"].id, status="queued")

    async def boom(prompt, size_key, **kwargs):
        raise GenerationError("生图渠道不可用")

    monkeypatch.setattr(aigc_service, "generate_image", boom)
    asyncio.run(
        aigc_service.run_generation(generation.id, session_factory=state["session_factory"])
    )

    async def check():
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation.id)
            usage = (
                await db.execute(
                    select(AIUsageEvent).where(AIUsageEvent.ref_id == generation.id)
                )
            ).scalars().all()
            return row, usage

    row, usage = asyncio.run(check())
    assert row.status == "failed"
    assert "不可用" in row.error
    assert row.finished_at is not None
    assert len(usage) == 1
    assert usage[0].success is False
    assert usage[0].cost_usd == 0


def test_provider_task_id_is_persistent_before_first_poll(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(state["session_factory"], state["owner"].id)
    observed = {}

    async def inspect_before_poll():
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation.id)
            observed["status"] = row.status
            observed["provider_task_id"] = row.provider_task_id

    calls = _patch_provider_http(monkeypatch, on_poll=inspect_before_poll)
    claimed = asyncio.run(
        aigc_service.run_generation(generation.id, session_factory=state["session_factory"])
    )

    assert claimed is True
    assert observed == {"status": "running", "provider_task_id": "provider-task-1"}
    assert calls["submit"] == 1
    assert calls["poll"] == 1


def test_existing_provider_task_id_never_submits_again(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(
        state["session_factory"],
        state["owner"].id,
        provider_task_id="provider-task-existing",
    )
    calls = _patch_provider_http(monkeypatch)

    asyncio.run(
        aigc_service.run_generation(generation.id, session_factory=state["session_factory"])
    )

    assert calls["submit"] == 0
    assert calls["task_ids"] == ["provider-task-existing"]

    async def check():
        async with state["session_factory"]() as db:
            return await db.get(AIGCGeneration, generation.id)

    row = asyncio.run(check())
    assert row.status == "succeeded"
    assert row.provider_task_id == "provider-task-existing"


def test_stale_running_generation_recovers_by_polling_original_task(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="running",
        provider_task_id="provider-task-before-restart",
        updated_at=datetime.utcnow() - timedelta(hours=1),
    )
    calls = _patch_provider_http(monkeypatch)

    claimed = asyncio.run(
        aigc_service.process_pending_generations(session_factory=state["session_factory"])
    )

    assert claimed == 1
    assert calls["submit"] == 0
    assert calls["task_ids"] == ["provider-task-before-restart"]

    async def check():
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation.id)
            usage = (
                await db.execute(
                    select(AIUsageEvent).where(AIUsageEvent.ref_id == generation.id)
                )
            ).scalars().all()
            return row, usage

    row, usage = asyncio.run(check())
    assert row.status == "succeeded"
    assert row.provider_task_id == "provider-task-before-restart"
    assert len(usage) == 1
    assert usage[0].success is True


def test_concurrent_startup_recovery_never_bills_the_same_task_twice(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="running",
        provider_task_id="provider-task-shared",
    )
    async def overlap_polls():
        await asyncio.sleep(0.05)

    calls = _patch_provider_http(monkeypatch, on_poll=overlap_polls)

    async def recover_twice():
        return await asyncio.gather(
            aigc_service.process_pending_generations(
                session_factory=state["session_factory"], recover_running=True
            ),
            aigc_service.process_pending_generations(
                session_factory=state["session_factory"], recover_running=True
            ),
        )

    asyncio.run(recover_twice())

    assert calls["submit"] == 0
    assert 1 <= calls["poll"] <= 2
    assert set(calls["task_ids"]) == {"provider-task-shared"}

    async def check():
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation.id)
            usage = (
                await db.execute(
                    select(AIUsageEvent).where(AIUsageEvent.ref_id == generation.id)
                )
            ).scalars().all()
            return row, usage

    row, usage = asyncio.run(check())
    assert row.status == "succeeded"
    assert len(usage) == 1
    assert usage[0].success is True
    assert (Path(get_settings().UPLOAD_DIR) / row.image_path).read_bytes() == PNG_BYTES


def test_concurrent_recovery_claims_and_submits_only_once(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(state["session_factory"], state["owner"].id)
    calls = _patch_provider_http(monkeypatch)

    async def recover_twice():
        return await asyncio.gather(
            aigc_service.process_pending_generations(
                session_factory=state["session_factory"]
            ),
            aigc_service.process_pending_generations(
                session_factory=state["session_factory"]
            ),
        )

    claimed = asyncio.run(recover_twice())

    assert sum(claimed) == 1
    assert calls["submit"] == 1
    assert calls["poll"] == 1

    async def check():
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation.id)
            usage_count = (
                await db.execute(
                    select(AIUsageEvent).where(AIUsageEvent.ref_id == generation.id)
                )
            ).scalars().all()
            return row, len(usage_count)

    row, usage_count = asyncio.run(check())
    assert row.status == "succeeded"
    assert row.provider_task_id == "provider-task-1"
    assert usage_count == 1


def test_stale_running_without_provider_task_fails_closed(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(
        state["session_factory"],
        state["owner"].id,
        status="running",
        updated_at=datetime.utcnow() - timedelta(hours=1),
    )
    calls = _patch_provider_http(monkeypatch)

    claimed = asyncio.run(
        aigc_service.process_pending_generations(session_factory=state["session_factory"])
    )

    assert claimed == 0
    assert calls == {"submit": 0, "poll": 0, "download": 0}

    async def check():
        async with state["session_factory"]() as db:
            return await db.get(AIGCGeneration, generation.id)

    row = asyncio.run(check())
    assert row.status == "failed"
    assert "避免重复计费" in row.error
    assert row.finished_at is not None


def test_deleted_record_during_recovery_leaves_no_file_or_usage(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(state["session_factory"], state["owner"].id)
    generation_id = generation.id

    async def delete_record():
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation_id)
            await db.delete(row)
            await db.commit()

    calls = _patch_provider_http(monkeypatch, on_poll=delete_record)
    asyncio.run(
        aigc_service.run_generation(generation_id, session_factory=state["session_factory"])
    )

    target = Path(get_settings().UPLOAD_DIR) / f"generated/{generation_id}.png"
    assert calls["submit"] == 1
    assert not target.exists()

    async def check():
        async with state["session_factory"]() as db:
            row = await db.get(AIGCGeneration, generation_id)
            usage = (
                await db.execute(
                    select(AIUsageEvent).where(AIUsageEvent.ref_id == generation_id)
                )
            ).scalars().all()
            return row, usage

    row, usage = asyncio.run(check())
    assert row is None
    assert usage == []


def test_terminal_provider_failure_does_not_auto_submit_again(aigc_env, monkeypatch):
    state = aigc_env
    generation = _add_generation(state["session_factory"], state["owner"].id)
    calls = _patch_provider_http(monkeypatch)

    async def failed_poll(client, task_id):
        calls["poll"] += 1
        raise GenerationError("生图任务失败：FAILED")

    monkeypatch.setattr(aigc_service, "_poll_task", failed_poll)
    first_claimed = asyncio.run(
        aigc_service.run_generation(generation.id, session_factory=state["session_factory"])
    )
    second_claimed = asyncio.run(
        aigc_service.run_generation(generation.id, session_factory=state["session_factory"])
    )

    assert first_claimed is True
    assert second_claimed is False
    assert calls["submit"] == 1
    assert calls["poll"] == 1

    async def check():
        async with state["session_factory"]() as db:
            return await db.get(AIGCGeneration, generation.id)

    row = asyncio.run(check())
    assert row.status == "failed"
    assert row.provider_task_id == "provider-task-1"
    assert "FAILED" in row.error


def test_poll_timeout_is_a_generation_error(aigc_env, monkeypatch):
    class PendingResponse:
        status_code = 200

        def json(self):
            return {"output": {"task_status": "PENDING"}}

    class PendingClient:
        async def get(self, url, headers):
            return PendingResponse()

    async def exercise():
        with monkeypatch.context() as patch:
            monotonic_values = iter([0.0, 0.0, 11.0])
            patch.setattr(aigc_service.time, "monotonic", lambda: next(monotonic_values))

            async def no_sleep(seconds):
                return None

            patch.setattr(aigc_service.asyncio, "sleep", no_sleep)
            patch.setattr(get_settings(), "AIGC_IMAGE_TIMEOUT", 10)
            with pytest.raises(GenerationError, match="超时"):
                await aigc_service._poll_task(PendingClient(), "provider-task-timeout")

    asyncio.run(exercise())
