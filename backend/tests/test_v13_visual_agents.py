"""v1.3 视觉原生 AI Agent 端到端测试：
- C9a: Tool-Use Function Calling 搜索 Agent + SSE 流式端点 + #1 多轮视觉指代 + 图文混合搜
- C9b: Contact Sheet 看图策展 + 多轮微调 + 二阶段带图复核 + 审核一致性指标
- C7:  AI 摄影小助教（Pillow 直方图 + VLM 点评 + DB 缓存零重复扣费）
"""
from __future__ import annotations

import asyncio
import io
import json
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base, get_db as db_get_db
from app.core.deps import get_db as deps_get_db
from app.core.security import create_access_token, get_password_hash
from app.main import app
from app.models.moderation import ModerationReview
from app.models.photo import Photo
from app.models.user import User
from app.services.ai_client import AIJSONResult, AIToolCall, AIToolTurnResult
from app.services.agent_search import tool_agent
from app.services.agent_search.types import SearchStep
from app.services.lexical_search import SearchHit
from app.services.storage import LocalStorageBackend


def _make_jpeg(color=(245, 165, 195), size=(320, 240)) -> bytes:
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_file = tmp_path / "v13.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("app.services.storage.settings.UPLOAD_DIR", str(upload_dir))
    storage = LocalStorageBackend()
    monkeypatch.setattr("app.services.storage.get_storage", lambda: storage)
    monkeypatch.setattr("app.services.curation_assistant.get_storage", lambda: storage)
    monkeypatch.setattr("app.services.photo_coach.get_storage", lambda: storage)
    monkeypatch.setattr("app.services.moderation.get_storage", lambda: storage)

    async def _override_db():
        async with SessionLocal() as session:
            yield session

    app.dependency_overrides[deps_get_db] = _override_db
    app.dependency_overrides[db_get_db] = _override_db

    # Seed users & approved photos with actual files on local storage
    async def _seed():
        async with SessionLocal() as db:
            admin = User(
                id=str(uuid.uuid4()),
                student_id="2024990001",
                email="admin@buct.edu.cn",
                username="admin_v13",
                display_name="管理员",
                hashed_password=get_password_hash("AdminPass123!"),
                role="admin",
                is_active=True,
            )
            author = User(
                id=str(uuid.uuid4()),
                student_id="2024990002",
                email="author@buct.edu.cn",
                username="author_v13",
                display_name="摄影同学",
                hashed_password=get_password_hash("AuthorPass123!"),
                role="user",
                is_active=True,
            )
            db.add_all([admin, author])
            await db.flush()

            photos = []
            for idx, (title, season, color) in enumerate(
                [
                    ("昌平樱花大道晨光", "Spring", (245, 175, 200)),
                    ("图书馆晚霞剪影", "Autumn", (240, 145, 70)),
                    ("雪后银杏林", "Winter", (220, 232, 248)),
                ],
                start=1,
            ):
                pid = str(uuid.uuid4())
                rel = f"thumbnails/{pid}_thumb.jpg"
                target = upload_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_make_jpeg(color=color))
                p = Photo(
                    id=pid,
                    title=title,
                    filename=f"photo_{idx}.jpg",
                    original_path=rel,
                    thumb_path=rel,
                    compressed_path=rel,
                    width=320,
                    height=240,
                    season=season,
                    campus="昌平校区",
                    status="approved",
                    privacy_level="normal",
                    uploader_id=author.id,
                    published_at=datetime.utcnow(),
                    palette_colors=["#f5afc8", "#fff0f5"],
                    exif_data={"Model": "Sony A7M4", "FNumber": "2.8", "ISO": 100},
                )
                db.add(p)
                photos.append(p)
            await db.commit()
            return {
                "admin": admin,
                "author": author,
                "photos": photos,
                "admin_token": create_access_token({"sub": admin.student_id}),
                "author_token": create_access_token({"sub": author.student_id}),
            }

    seeded = asyncio.run(_seed())
    client = TestClient(app)
    yield {"client": client, "SessionLocal": SessionLocal, "storage": storage, **seeded}
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur_event = "message"
    for block in text.strip().split("\n\n"):
        ev = cur_event
        data_lines = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((ev, json.loads("\n".join(data_lines))))
    return events


def test_c9a_tool_use_sse_search_and_hybrid_probe(env):
    client = env["client"]
    photos = env["photos"]

    # Turn 1: model decides to call lexical_search, then gives final Chinese summary
    turn1 = AIToolTurnResult(
        content="",
        tool_calls=[
            AIToolCall(
                id="call_1",
                name="lexical_search",
                arguments={"query": "樱花", "keywords": ["樱花"], "limit": 10},
            )
        ],
        assistant_message={"role": "assistant", "content": ""},
        provider="openai_compatible",
        model_id="deepseek-v4.1-flash",
    )
    turn2 = AIToolTurnResult(
        content="为你找到了昌平校区春季的樱花大道晨光作品。",
        tool_calls=[],
        assistant_message={"role": "assistant", "content": "为你找到了昌平校区春季的樱花大道晨光作品。"},
        provider="openai_compatible",
        model_id="deepseek-v4.1-flash",
    )

    with patch(
        "app.services.agent_search.tool_agent.chat_with_tools",
        new=AsyncMock(side_effect=[turn1, turn2]),
    ):
        resp = client.post(
            "/api/v1/search/agent/stream",
            json={
                "q": "找一下樱花相关的作品",
                "previous_results": [
                    {"id": photos[0].id, "title": photos[0].title, "aspect_ratio": 1.33}
                ],
            },
        )
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]
    events = _parse_sse(resp.text)
    event_names = [e[0] for e in events]
    assert "step" in event_names
    assert "results" in event_names
    assert event_names[-1] == "done"

    result_payload = next(d for name, d in events if name == "results")
    assert result_payload["search_mode"] == "agent_tools"
    assert len(result_payload["results"]) >= 1
    assert any(r["id"] == photos[0].id for r in result_payload["results"])
    assert "樱花" in (result_payload["explanation"] or "")

    # Image + Text hybrid search via multipart/form-data
    resp_hybrid = client.post(
        "/api/v1/search/agent/stream",
        data={"q": "樱花"},
        files={"image": ("probe.jpg", _make_jpeg((245, 175, 200)), "image/jpeg")},
    )
    assert resp_hybrid.status_code == 200
    hybrid_events = _parse_sse(resp_hybrid.text)
    hybrid_res = next(d for name, d in hybrid_events if name == "results")
    assert hybrid_res["search_mode"] == "agent_hybrid"
    assert len(hybrid_res["results"]) >= 1


def test_hybrid_probe_stream_applies_offset_and_preserves_total(monkeypatch):
    hits = [SearchHit(photo_id=f"photo-{index}", score=1.0 - index * 0.1) for index in range(5)]
    captured = {}

    async def fake_hybrid(_db, *, limit, **_kwargs):
        captured["limit"] = limit
        return hits, {}, SearchStep(tool="visual_hybrid", result_count=len(hits))

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def commit(self):
            return None

    monkeypatch.setattr(tool_agent, "_exec_hybrid_probe_search", fake_hybrid)

    async def collect_events():
        return [
            event
            async for event in tool_agent.stream_tool_agent_search(
                Session,
                query="樱花",
                probe_bytes=b"probe",
                limit=2,
                offset=2,
            )
        ]

    events = asyncio.run(collect_events())
    result = next(event["data"] for event in events if event["event"] == "results")
    assert captured["limit"] == 4
    assert result["total"] == 5
    assert [hit.photo_id for hit in result["hits"]] == ["photo-2", "photo-3"]


def test_c9b_contact_sheet_curation_and_visual_escalation_and_agreement(env):
    client = env["client"]
    author_headers = {"Authorization": f"Bearer {env['author_token']}"}
    admin_headers = {"Authorization": f"Bearer {env['admin_token']}"}
    photos = env["photos"]

    captured_kwargs = {}

    async def fake_curation_chat(db, **kwargs):
        captured_kwargs.update(kwargs)
        return AIJSONResult(
            data={
                "title": "北化四季光影手账",
                "subtitle": "从春樱到冬雪的色彩日记",
                "description": "记录昌平校区不同季节的光线流转。",
                "picks": [
                    {"ref": "P01", "reason": "春日樱花作为开篇，色调明快"},
                    {"ref": "P02", "reason": "秋日暖色晚霞承接节奏"},
                    {"ref": "P03", "reason": "冬日初雪收束静谧收尾"},
                ],
            },
            text="{}",
            provider="openai_compatible",
            model_id="deepseek-v4.1-flash",
            cost_usd=0.001,
            latency_ms=420,
        )

    with patch("app.services.curation_assistant.chat_json", new=fake_curation_chat):
        resp = client.post(
            "/api/v1/collections/assistant",
            headers=author_headers,
            json={
                "prompt": "做一份北化四季光影专辑",
                "feedback": "开头放最明亮的樱花",
                "previous_photo_ids": [photos[0].id],
            },
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["used_contact_sheet"] is True
    assert len(body["picks"]) == 3
    # 确认真正给 VLM 传了 Contact Sheet base64 图片且包含多轮微调指令
    assert captured_kwargs.get("image_base64")
    assert "开头放最明亮的樱花" in captured_kwargs.get("user", "")

    # 验证二阶段复核 _run_escalation 传入 image_base64
    from app.services import moderation, moderation_rules

    esc_kwargs = {}

    async def fake_esc_chat(db, **kwargs):
        esc_kwargs.update(kwargs)
        return AIJSONResult(
            data={
                "final_tier": "L2",
                "decision": "hold",
                "risk_points": ["需人工确认"],
                "needs_human": True,
                "confidence": 0.72,
                "reason": "复核确认需人工处理",
            },
            text="{}",
            provider="openai_compatible",
            model_id="deepseek-v4.1-flash",
        )

    async def _run_esc():
        async with env["SessionLocal"]() as db:
            p = await db.get(Photo, photos[0].id)
            with patch("app.services.moderation.chat_json", new=fake_esc_chat):
                await moderation._run_escalation(
                    db,
                    p,
                    moderation_rules.RuleResult(),
                    {"suggested_tier": "L2", "confidence": 0.4},
                )

    asyncio.run(_run_esc())
    assert esc_kwargs.get("image_base64"), "Escalation VLM must receive image_base64!"

    # 验证审核一致性指标（AI vs Human agreement / FP / FN）
    async def _seed_reviews():
        async with env["SessionLocal"]() as db:
            admin_id = env["admin"].id
            # 1) Agreed: AI L1 + Human approve
            db.add(
                ModerationReview(
                    photo_id=photos[0].id,
                    status="completed",
                    tier="L1",
                    suggested_tier="L1",
                    final_decision="approve",
                    reviewer_id=admin_id,
                )
            )
            # 2) False Positive: AI L2 + Human approve
            db.add(
                ModerationReview(
                    photo_id=photos[1].id,
                    status="completed",
                    tier="L2",
                    suggested_tier="L2",
                    final_decision="approve",
                    reviewer_id=admin_id,
                )
            )
            # 3) False Negative: AI L0 + Human reject
            db.add(
                ModerationReview(
                    photo_id=photos[2].id,
                    status="completed",
                    tier="L0",
                    suggested_tier="L0",
                    final_decision="reject",
                    reviewer_id=admin_id,
                )
            )
            await db.commit()

    asyncio.run(_seed_reviews())
    stats_resp = client.get("/api/v1/admin/moderation/stats?days=7", headers=admin_headers)
    assert stats_resp.status_code == 200
    agr = stats_resp.json()["agreement"]
    assert agr["reviewed_total"] == 3
    assert agr["agreed_count"] == 1
    assert agr["false_positive_count"] == 1
    assert agr["false_negative_count"] == 1


def test_c7_ai_photo_coach_histogram_and_caching(env):
    client = env["client"]
    author_headers = {"Authorization": f"Bearer {env['author_token']}"}
    pid = env["photos"][0].id

    # 初始无缓存
    g0 = client.get(f"/api/v1/photos/{pid}/critique")
    assert g0.status_code == 200
    assert g0.json() is None

    mock_chat = AsyncMock(
        return_value=AIJSONResult(
            data={
                "summary": "粉嫩樱花与柔和晨光配合得非常和谐。",
                "overall_tone": "清新暖粉晨光",
                "strengths": ["色彩纯净温柔", "主体鲜明"],
                "composition_tips": ["可以稍微放低机位增强纵深感"],
                "lighting_tips": ["高光部分控制良好，可微提暗部纹理"],
                "editing_suggestions": {
                    "exposure": "+0.1 EV",
                    "contrast": "+5",
                    "highlights": "-12",
                    "shadows": "+15",
                    "temperature": "+150K",
                    "saturation": "+4",
                    "note": "保留空气感，避免过饱和",
                },
            },
            text="{}",
            provider="openai_compatible",
            model_id="deepseek-v4.1-flash",
            cost_usd=0.0008,
        )
    )

    with patch("app.services.photo_coach.chat_json", new=mock_chat):
        p1 = client.post(f"/api/v1/photos/{pid}/critique", headers=author_headers)
        assert p1.status_code == 200, p1.text
        d1 = p1.json()
        assert d1["cached"] is False
        assert d1["metrics"]["mean_luminance"] > 0
        assert d1["critique"]["overall_tone"] == "清新暖粉晨光"
        assert mock_chat.await_count == 1

        # 第二次请求走缓存，0 次新模型调用
        p2 = client.post(f"/api/v1/photos/{pid}/critique", headers=author_headers)
        assert p2.status_code == 200
        assert p2.json()["cached"] is True
        assert mock_chat.await_count == 1

    # 匿名 GET 也能读到已缓存的点评
    g1 = client.get(f"/api/v1/photos/{pid}/critique")
    assert g1.status_code == 200
    assert g1.json()["critique"]["summary"].startswith("粉嫩樱花")
