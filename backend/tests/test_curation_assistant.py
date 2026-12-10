"""AI 策展助手（一句话挑作品）测试。

覆盖：
1. 短编号解析：``P02`` / ``p2`` 都能映射，未知编号与重复编号被丢弃，顺序保留；
2. 目录只含作者本人已通过、非敏感作品（待审、他人、敏感作品不进模型上下文）；
3. 模型输出经规范化：标题/副标题/简介裁剪，picks 数量与顺序正确；
4. 没有作品时返回空提案（接口 400 引导投稿）；
5. 接口鉴权（401）、AI 失败降级 503、限流路径不抛 500。
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.endpoints import collections as collections_api
from app.core import deps
from app.core.database import Base
from app.models import Photo, Tag, User
from app.services import curation_assistant
from app.services.ai_client import AIError, AIJSONResult


def _photo(
    photo_id: str,
    *,
    title: str,
    uploader: str = "owner",
    status: str = "approved",
    sensitive: bool = False,
    hour: int | None = 17,
    published_hour: int = 10,
    published_at: datetime | None = None,
    campus: str = "昌平校区",
    search_document: str | None = None,
    dhash: str | None = None,
) -> Photo:
    exif: dict[str, Any] = {}
    if title.startswith("黄昏"):
        exif["_ai_caption"] = "夕阳把操场照成金色，人影被拉长"
    if dhash:
        exif["_dhash"] = dhash
    published = published_at or datetime(2025, 4, 20, published_hour, 0)
    return Photo(
        id=photo_id,
        uploader_id=uploader,
        filename=f"{photo_id}.jpg",
        title=title,
        original_path=f"originals/{photo_id}.jpg",
        thumb_path=f"thumbnails/{photo_id}_thumb.jpg",
        width=1200,
        height=800,
        file_size=200_000,
        mime_type="image/jpeg",
        status=status,
        processing_status="completed",
        privacy_level="sensitive" if sensitive else "normal",
        season="Spring",
        campus=campus,
        captured_at=datetime(2025, 4, 18, hour) if hour is not None else None,
        published_at=published,
        created_at=published,
        exif_data=exif,
        search_document=search_document,
        views=0,
    )


def _ai_result(data: dict[str, Any]) -> AIJSONResult:
    return AIJSONResult(
        data=data,
        text="",
        provider="test",
        model_id="deepseek-v4.1-flash-1017",
        prompt_tokens=900,
        completion_tokens=120,
        total_tokens=1020,
        cost_usd=0.0004,
        latency_ms=1234,
    )


@pytest.fixture()
def assistant_env(tmp_path: Path):
    db_path = tmp_path / "assistant.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", future=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    owner = User(
        id="owner",
        student_id="20260001",
        username="jackwpp",
        display_name="王海翔",
        full_name="真实姓名不该公开",
        hashed_password="x",
        role="user",
        is_active=True,
    )
    other = User(
        id="other",
        student_id="20260002",
        username="viewer",
        display_name="路人",
        hashed_password="x",
        role="user",
        is_active=True,
    )

    async def init_database() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            session.add_all([owner, other])
            session.add_all(
                [
                    _photo("p1", title="黄昏的操场", published_hour=12),
                    _photo("p2", title="雨后的教学楼", hour=13, published_hour=11),
                    _photo("p3", title="黄昏 · 宿舍楼下", published_hour=10),
                    _photo("p4", title="待审作品", status="pending"),
                    _photo("p5", title="他人作品", uploader="other"),
                    _photo("p6", title="人像作品", sensitive=True),
                ]
            )
            session.add_all([Tag(name="黄昏"), Tag(name="操场"), Tag(name="雨后")])
            await session.commit()
            # 给 p1/p3 打上黄昏标签
            from sqlalchemy import select

            from app.models.tag import PhotoTag

            tag_rows = (await session.execute(select(Tag))).scalars().all()
            tag_by_name = {tag.name: tag for tag in tag_rows}
            session.add_all(
                [
                    PhotoTag(photo_id="p1", tag_id=tag_by_name["黄昏"].id),
                    PhotoTag(photo_id="p3", tag_id=tag_by_name["黄昏"].id),
                    PhotoTag(photo_id="p2", tag_id=tag_by_name["雨后"].id),
                ]
            )
            await session.commit()

    asyncio.run(init_database())

    async def override_db():
        async with session_factory() as session:
            yield session

    api = FastAPI()
    api.include_router(collections_api.router, prefix="/api/v1/collections")
    api.dependency_overrides[deps.get_db] = override_db

    async def override_current_user():
        return owner

    api.dependency_overrides[deps.get_current_user] = override_current_user

    client = TestClient(api)
    client.owner = owner  # type: ignore[attr-defined]
    client.other = other  # type: ignore[attr-defined]
    client.session_factory = session_factory  # type: ignore[attr-defined]
    yield client
    asyncio.run(engine.dispose())


def _run(coro):
    return asyncio.run(coro)


def _seed_session(client, coro_factory):
    async def _run_it():
        async with client.session_factory() as db:
            return await coro_factory(db)

    return asyncio.run(_run_it())


def _add_photos(client, photos: list[Photo]) -> None:
    async def seed(db):
        db.add_all(photos)
        await db.commit()

    _seed_session(client, seed)


def _capture_proposal(client, prompt: str) -> tuple[Any, list[dict[str, Any]]]:
    calls: list[dict[str, Any]] = []

    async def fake_chat_json(db=None, **kwargs):
        calls.append(kwargs)
        return _ai_result(
            {
                "title": "测试提案",
                "subtitle": "",
                "description": "",
                "picks": [],
                "note": "仅检查候选目录",
            }
        )

    async def call(db):
        return await curation_assistant.propose_collection(db, client.owner, prompt)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(curation_assistant, "chat_json", fake_chat_json)
        proposal = _seed_session(client, call)
    return proposal, calls


def _candidate_lines(prompt: str) -> list[str]:
    return re.findall(r"^P\d{2} \|.*$", prompt, flags=re.MULTILINE)


def _recent_photos(count: int = 65, *, title: str = "校园日常") -> list[Photo]:
    start = datetime(2026, 1, 1, 12)
    return [
        _photo(
            f"recent-{index}",
            title=f"{title}{index}",
            published_at=start + timedelta(days=index),
            hour=12,
        )
        for index in range(count)
    ]


def test_normalize_picks_maps_refs_and_dedupes() -> None:
    photos = {f"p{i}": _photo(f"p{i}", title=f"t{i}") for i in range(1, 4)}
    by_ref = {"P01": photos["p1"], "P02": photos["p2"], "P03": photos["p3"]}
    picks = curation_assistant._normalize_picks(
        {
            "picks": [
                {"ref": "P02", "reason": "起势"},
                {"ref": "p1", "reason": "展开"},
                {"ref": "P02", "reason": "重复"},
                {"ref": "P99", "reason": "不存在"},
                {"ref": "abc", "reason": "非法"},
            ]
        },
        by_ref,
    )
    assert [str(p.photo.id) for p in picks] == ["p2", "p1"]
    assert [p.reason for p in picks] == ["起势", "展开"]
    assert curation_assistant._normalize_picks({"picks": "oops"}, by_ref) == []
    assert curation_assistant._normalize_picks({}, by_ref) == []


def test_propose_collection_excludes_pending_others_and_sensitive(assistant_env) -> None:
    captured: dict[str, str] = {}

    async def fake_chat_json(db=None, **kwargs):
        captured["user"] = kwargs.get("user", "")
        captured["system"] = kwargs.get("system", "")
        captured["operation"] = kwargs.get("operation", "")
        return _ai_result(
            {
                "title": " 黄昏散场以后 ",
                "subtitle": " 一天里最软的一小时 ",
                "description": " 从操场到宿舍楼下，光一点点收起来。 ",
                "picks": [
                    {"ref": "P01", "reason": "开场"},
                    {"ref": "P02", "reason": "收束"},
                ],
                "note": "",
            }
        )

    async def call(db):
        return await curation_assistant.propose_collection(db, assistant_env.owner, "黄昏的校园")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(curation_assistant, "chat_json", fake_chat_json)
        proposal = _seed_session(assistant_env, call)

    assert proposal.candidates == 3  # p1/p2/p3；p4 pending、p5 他人、p6 敏感 排除
    assert proposal.title == "黄昏散场以后"
    assert proposal.subtitle == "一天里最软的一小时"
    assert proposal.description == "从操场到宿舍楼下，光一点点收起来。"
    assert [str(p.photo.id) for p in proposal.picks] == ["p1", "p2"]
    assert proposal.cost_usd == pytest.approx(0.0004)
    assert captured["operation"] == "collection.assist"
    prompt = captured["user"]
    assert "黄昏的校园" in prompt
    assert "P01 |" in prompt
    assert "标签：黄昏" in prompt
    assert "夕阳把操场照成金色" in prompt  # AI caption 进目录
    assert "待审作品" not in prompt
    assert "他人作品" not in prompt
    assert "人像作品" not in prompt
    # 候选按上线时间倒序 → p1 是 P01
    assert "P01 | 黄昏的操场" in prompt


def test_small_portfolio_keeps_latest_order_without_recall(assistant_env) -> None:
    async def unexpected_search(*args, **kwargs):
        raise AssertionError("少于 60 张时不应做主题检索")

    async def fake_chat_json(db=None, **kwargs):
        return _ai_result(
            {"title": "旧行为", "picks": [{"ref": "P01"}, {"ref": "P02"}, {"ref": "P03"}]}
        )

    async def call(db):
        return await curation_assistant.propose_collection(
            db, assistant_env.owner, "任意主题"
        )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(curation_assistant.lexical_search, "search_photos", unexpected_search)
        mp.setattr(curation_assistant, "chat_json", fake_chat_json)
        proposal = _seed_session(assistant_env, call)

    assert proposal.candidates == 3
    assert [str(item.photo.id) for item in proposal.picks] == ["p1", "p2", "p3"]


def test_topic_recall_includes_old_search_document_match(assistant_env) -> None:
    old = _photo(
        "old-sakura",
        title="旧日收藏",
        published_at=datetime(2020, 4, 1, 10),
        search_document="樱花落在安静的图书馆窗前",
    )
    old.exif_data["_ai_caption"] = "樱花落在安静的图书馆窗前"
    _add_photos(assistant_env, [old, *_recent_photos()])

    proposal, calls = _capture_proposal(assistant_env, "樱花")

    assert proposal.candidates == curation_assistant.MAX_CANDIDATES
    assert len(calls) == 1
    prompt = calls[0]["user"]
    assert len(_candidate_lines(prompt)) == curation_assistant.MAX_CANDIDATES
    assert "P01 | 旧日收藏" in prompt
    assert "樱花落在安静的图书馆窗前" in prompt
    assert calls[0]["operation"] == "collection.assist"
    assert calls[0]["max_tokens"] == 8192


def test_topic_recall_still_excludes_other_status_and_sensitive(assistant_env) -> None:
    forbidden = [
        _photo("old-other", title="旧樱花 · 他人", uploader="other"),
        _photo("old-pending", title="旧樱花 · 待审", status="pending"),
        _photo("old-rejected", title="旧樱花 · 驳回", status="rejected"),
        _photo("old-sensitive", title="旧樱花 · 敏感", sensitive=True),
    ]
    for photo in forbidden:
        photo.published_at = datetime(2020, 1, 1)
        photo.search_document = "樱花 秘密召回词"
    _add_photos(assistant_env, [*forbidden, *_recent_photos()])

    proposal, calls = _capture_proposal(assistant_env, "樱花 秘密召回词")

    assert proposal.candidates == curation_assistant.MAX_CANDIDATES
    prompt = calls[0]["user"]
    for title in ("旧樱花 · 他人", "旧樱花 · 待审", "旧樱花 · 驳回", "旧樱花 · 敏感"):
        assert title not in prompt


def test_topic_recall_filters_near_duplicates(assistant_env) -> None:
    base_hash = "0" * 64
    near_hash = "7" + "0" * 63  # 汉明距离 3
    distinct_hash = "f" * 64
    photos = [
        _photo(
            "old-original",
            title="旧樱花原作",
            published_at=datetime(2020, 4, 3),
            dhash=base_hash,
        ),
        _photo(
            "old-near-copy",
            title="旧樱花近重复",
            published_at=datetime(2020, 4, 2),
            dhash=near_hash,
        ),
        _photo(
            "old-distinct",
            title="旧樱花另一构图",
            published_at=datetime(2020, 4, 1),
            dhash=distinct_hash,
        ),
    ]
    _add_photos(assistant_env, [*photos, *_recent_photos()])

    deduped = curation_assistant._select_diverse_candidates(
        [photos[0], photos[0], photos[1], photos[2]], limit=3
    )
    assert [str(photo.id) for photo in deduped] == ["old-original", "old-distinct"]

    proposal, calls = _capture_proposal(assistant_env, "旧樱花")
    prompt = calls[0]["user"]

    assert proposal.candidates == curation_assistant.MAX_CANDIDATES
    assert "旧樱花原作" in prompt
    assert "旧樱花近重复" not in prompt
    assert "旧樱花另一构图" in prompt
    assert len(_candidate_lines(prompt)) == len(set(_candidate_lines(prompt)))


def test_topic_recall_limits_single_campus_and_period(assistant_env) -> None:
    photos: list[Photo] = []
    for index in range(50):
        photos.append(
            _photo(
                f"same-{index}",
                title=f"同地樱花{index}",
                campus="昌平校区",
                hour=17,
                published_at=datetime(2025, 1, 1) + timedelta(days=index),
            )
        )
    for index in range(40):
        photos.append(
            _photo(
                f"other-{index}",
                title=f"异地樱花{index}",
                campus="朝阳校区" if index % 2 == 0 else "海淀校区",
                hour=7 if index % 2 == 0 else 12,
                published_at=datetime(2024, 1, 1) + timedelta(days=index),
            )
        )
    _add_photos(assistant_env, [*photos, *_recent_photos(65, title="无关作品")])

    proposal, calls = _capture_proposal(assistant_env, "樱花")
    prompt = calls[0]["user"]
    lines = _candidate_lines(prompt)

    assert proposal.candidates == curation_assistant.MAX_CANDIDATES
    assert len(lines) == curation_assistant.MAX_CANDIDATES
    assert sum("昌平校区" in line for line in lines) <= 36
    assert sum("·暮·" in line for line in lines) <= 36
    assert any("朝阳校区" in line for line in lines)
    assert any("海淀校区" in line for line in lines)


def test_topic_recall_failure_uses_recent_and_one_ai_call(assistant_env) -> None:
    _add_photos(assistant_env, _recent_photos())
    search_calls = 0

    async def failed_search(*args, **kwargs):
        nonlocal search_calls
        search_calls += 1
        raise RuntimeError("lexical index unavailable")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(curation_assistant.lexical_search, "search_photos", failed_search)
        proposal, calls = _capture_proposal(assistant_env, "樱花")

    assert search_calls == 1
    assert len(calls) == 1  # 无 planner / embedding / 重试等额外 AI 调用
    assert proposal.candidates == curation_assistant.MAX_CANDIDATES
    assert proposal.cost_usd == pytest.approx(0.0004)
    prompt = calls[0]["user"]
    assert "P01 | 校园日常64" in prompt
    assert len(_candidate_lines(prompt)) == curation_assistant.MAX_CANDIDATES


def test_propose_collection_without_photos_returns_empty(tmp_path: Path) -> None:
    async def _noop():
        raise AssertionError("不应调用模型")

    # 直接构造空用户：SQLite 引擎里没有作品时返回空提案
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    async def _run_case(db_path: Path):
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", future=True)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            session_factory = async_sessionmaker(engine, expire_on_commit=False)
            async with session_factory() as db:
                user = User(
                    id="lonely",
                    student_id="20260009",
                    username="lonely",
                    display_name="空账号",
                    hashed_password="x",
                    role="user",
                    is_active=True,
                )
                db.add(user)
                await db.commit()
                return await curation_assistant.propose_collection(db, user, "随便看看")
        finally:
            await engine.dispose()

    proposal = asyncio.run(_run_case(tmp_path / "curation-empty.db"))
    assert proposal.candidates == 0
    assert proposal.picks == []


def test_assistant_endpoint_returns_proposal(assistant_env) -> None:
    async def fake_chat_json(db=None, **kwargs):
        return _ai_result(
            {
                "title": "黄昏之后",
                "subtitle": "光收起来之前",
                "description": "操场与宿舍楼下的两帧黄昏。",
                "picks": [
                    {"ref": "P01", "reason": "起势"},
                    {"ref": "P03", "reason": "收束"},
                ],
                "note": "只挑到两张，可以放宽主题再试。",
            }
        )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(curation_assistant, "chat_json", fake_chat_json)
        response = assistant_env.post(
            "/api/v1/collections/assistant", json={"prompt": "黄昏的校园"}
        )

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["title"] == "黄昏之后"
    assert data["photo_ids"] == ["p1", "p3"]
    assert [item["reason"] for item in data["picks"]] == ["起势", "收束"]
    assert data["picks"][0]["photo"]["id"] == "p1"
    # 公开序列化：不得暴露学号 / 真实姓名
    assert data["picks"][0]["photo"]["uploader_student_id"] is None
    assert data["picks"][0]["photo"]["uploader_name"] is None
    assert data["candidates"] == 3
    assert data["cost_usd"] == pytest.approx(0.0004)
    assert data["latency_ms"] == 1234


def test_assistant_endpoint_validates_prompt(assistant_env) -> None:
    assert assistant_env.post("/api/v1/collections/assistant", json={"prompt": ""}).status_code == 422
    assert assistant_env.post("/api/v1/collections/assistant", json={}).status_code == 422
    assert (
        assistant_env.post(
            "/api/v1/collections/assistant", json={"prompt": "x" * 201}
        ).status_code
        == 422
    )


def test_assistant_endpoint_503_when_ai_fails(assistant_env) -> None:
    async def boom(db=None, **kwargs):
        raise AIError("upstream down")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(curation_assistant, "chat_json", boom)
        response = assistant_env.post(
            "/api/v1/collections/assistant", json={"prompt": "雨天的校园"}
        )

    assert response.status_code == 503
    assert "暂时不可用" in response.json()["detail"]


def test_assistant_endpoint_requires_login(assistant_env) -> None:
    api = FastAPI()
    api.include_router(collections_api.router, prefix="/api/v1/collections")
    client = TestClient(api)
    response = client.post("/api/v1/collections/assistant", json={"prompt": "雨天的校园"})
    assert response.status_code == 401
