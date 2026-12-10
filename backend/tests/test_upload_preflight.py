"""投稿小图预审、正式上传复用与失败降级测试。"""
from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import deps
from app.core.config import get_settings
from app.core.database import Base
from app.core.security import create_access_token, get_password_hash
from app.main import app
from app.models.ai_analysis import AIAnalysisTask
from app.models.moderation import ModerationReview
from app.models.photo import Photo
from app.models.upload_preflight import UploadPreflight
from app.models.user import User
from app.services import moderation, moderation_worker, upload_preflight
from app.services.ai_client import AICallFailed, AIJSONResult


def _jpeg_bytes(*, striped: bool = False) -> bytes:
    image = Image.new("RGB", (320, 240), "#d9a0b5")
    if striped:
        draw = ImageDraw.Draw(image)
        for x in range(0, 320, 40):
            draw.rectangle((x, 0, x + 18, 240), fill="#355c7d")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    return buffer.getvalue()


def _suggestions() -> dict:
    return {
        "has_identifiable_person": False,
        "likely_aigc": False,
        "sensitive_content": False,
        "copyright_risk": "low",
        "watermark": False,
        "text_in_image": False,
        "suggested_tier": "L0",
        "confidence": 0.98,
        "reason": "普通校园风景",
        "title": "花影小径",
        "description": "花枝沿小径展开，光线柔和。",
        "caption": "花枝与校园小径",
        "tags": ["花影", "小径"],
        "facets": {},
    }


def _ai_result() -> AIJSONResult:
    data = _suggestions()
    return AIJSONResult(
        data=data,
        text=json.dumps(data, ensure_ascii=False),
        provider="test",
        model_id="deepseek-v4.1-flash-1017",
        prompt_tokens=100,
        completion_tokens=50,
        total_tokens=150,
        latency_ms=20,
    )


def _auth(student_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token({'sub': student_id})}"}


def test_preflight_result_is_reused_by_formal_upload(tmp_path: Path, monkeypatch):
    calls = []

    async def fake_chat(_db, *, operation, **_kwargs):
        calls.append(operation)
        return _ai_result()

    monkeypatch.setattr(upload_preflight, "chat_json", fake_chat)
    monkeypatch.setattr(moderation, "chat_json", fake_chat)
    client, session_factory = _client(tmp_path, monkeypatch)
    with client:
        preflight = client.post(
            "/api/v1/photos/preflight",
            headers=_auth("20261001"),
            files={"file": ("preview.jpg", _jpeg_bytes(), "image/jpeg")},
        )
        assert preflight.status_code == 200
        payload = preflight.json()
        assert payload["status"] == "completed"
        assert payload["suggestions"]["title"] == "花影小径"

        uploaded = client.post(
            "/api/v1/photos/upload",
            headers=_auth("20261001"),
            files={"file": ("original.jpg", _jpeg_bytes(), "image/jpeg")},
            data={
                "title": "作者确认标题",
                "description": "作者修改后的描述",
                "aigc_declared": "false",
                "preflight_id": payload["id"],
            },
        )
        assert uploaded.status_code == 201
        photo_id = uploaded.json()["id"]

        async def persisted():
            async with session_factory() as session:
                photo = await session.get(Photo, photo_id)
                review = (
                    await session.execute(
                        select(ModerationReview).where(ModerationReview.photo_id == photo_id)
                    )
                ).scalars().first()
                preflight_row = await session.get(UploadPreflight, payload["id"])
                old_tasks = await session.scalar(select(func.count(AIAnalysisTask.id)))
                return photo, review, preflight_row, old_tasks

        photo, review, preflight_row, old_tasks = asyncio.run(persisted())
        assert calls == ["upload.preflight"]
        assert photo.title == "作者确认标题"
        assert photo.description == "作者修改后的描述"
        assert photo.status == "approved"
        assert photo.processing_status == "completed"
        assert review.rules["preflight"]["reused"] is True
        assert review.prefilter["title"] == "作者确认标题"
        assert preflight_row.photo_id == photo_id
        assert preflight_row.consumed_at is not None
        assert old_tasks == 0


def test_preflight_hash_mismatch_runs_normal_moderation(tmp_path: Path, monkeypatch):
    calls = []

    async def fake_chat(_db, *, operation, **_kwargs):
        calls.append(operation)
        return _ai_result()

    monkeypatch.setattr(upload_preflight, "chat_json", fake_chat)
    monkeypatch.setattr(moderation, "chat_json", fake_chat)
    client, session_factory = _client(tmp_path, monkeypatch)
    with client:
        preflight = client.post(
            "/api/v1/photos/preflight",
            headers=_auth("20261001"),
            files={"file": ("preview.jpg", _jpeg_bytes(), "image/jpeg")},
        ).json()
        uploaded = client.post(
            "/api/v1/photos/upload",
            headers=_auth("20261001"),
            files={"file": ("different.jpg", _jpeg_bytes(striped=True), "image/jpeg")},
            data={"aigc_declared": "false", "preflight_id": preflight["id"]},
        )
        assert uploaded.status_code == 201

        async def persisted():
            async with session_factory() as session:
                review = (
                    await session.execute(
                        select(ModerationReview).where(
                            ModerationReview.photo_id == uploaded.json()["id"]
                        )
                    )
                ).scalars().first()
                preflight_row = await session.get(UploadPreflight, preflight["id"])
                return review, preflight_row

        review, preflight_row = asyncio.run(persisted())
        assert calls == ["upload.preflight", "moderation.prefilter"]
        assert "preflight" not in review.rules
        assert preflight_row.consumed_at is None


def test_preflight_failure_allows_manual_upload(tmp_path: Path, monkeypatch):
    async def failing_chat(_db, **_kwargs):
        raise AICallFailed("upstream unavailable")

    monkeypatch.setattr(upload_preflight, "chat_json", failing_chat)
    client, _session_factory = _client(tmp_path, monkeypatch)
    with client:
        failed = client.post(
            "/api/v1/photos/preflight",
            headers=_auth("20261001"),
            files={"file": ("preview.jpg", _jpeg_bytes(), "image/jpeg")},
        )
        assert failed.status_code == 200
        assert failed.json()["status"] == "failed"
        assert "手工填写" in failed.json()["error"]

        async def no_ai(*_args, **_kwargs):
            raise AssertionError("禁用 AI 后不应启动审核")

        monkeypatch.setattr(moderation, "chat_json", no_ai)
        uploaded = client.post(
            "/api/v1/photos/upload",
            headers=_auth("20261001"),
            files={"file": ("original.jpg", _jpeg_bytes(), "image/jpeg")},
            data={"aigc_declared": "false", "enable_ai": "false"},
        )
        assert uploaded.status_code == 201
        assert uploaded.json()["status"] == "pending"


def _client(tmp_path: Path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "UPLOAD_GENERATE_VARIANTS", False)
    monkeypatch.setattr(settings, "VISUAL_EMBEDDING_ENABLED", False)
    monkeypatch.setattr(settings, "MODERATION_ENABLED", True)
    monkeypatch.setattr(settings, "MODERATION_RETRY", 0)
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "TASK_QUEUE_BACKEND", "background")

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'preflight.db').as_posix()}", future=True
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def init_database():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            session.add(
                User(
                    id="preflight-user",
                    student_id="20261001",
                    email="preflight@example.com",
                    username="preflight_user",
                    hashed_password=get_password_hash("password123"),
                    role="user",
                    is_active=True,
                )
            )
            await session.commit()

    asyncio.run(init_database())

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[deps.get_db] = override_get_db
    monkeypatch.setattr(moderation_worker, "AsyncSessionLocal", session_factory)
    client = TestClient(app)
    client.app.state.test_session_factory = session_factory
    original_close = client.close

    def close():
        app.dependency_overrides.clear()
        original_close()
        asyncio.run(engine.dispose())

    client.close = close
    return client, session_factory
