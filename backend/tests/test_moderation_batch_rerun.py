"""批量重跑失败审核的接口与 worker 回归测试。"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import deps
from app.core.config import get_settings
from app.core.database import Base
from app.core.security import create_access_token
from app.main import app
from app.models.moderation import ModerationReview
from app.models.photo import Photo
from app.models.user import User
from app.services import moderation_worker as mw


@dataclass
class RerunEnv:
    client: TestClient
    factory: async_sessionmaker


@pytest.fixture
def rerun_env(tmp_path: Path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "MODERATION_ENABLED", True)
    monkeypatch.setattr(settings, "MODERATION_QUEUE_MODE", "durable")
    monkeypatch.setattr(settings, "MODERATION_WORKER_EMBEDDED", False)
    monkeypatch.setattr(settings, "MODERATION_RETRY", 0)
    monkeypatch.setattr(settings, "AI_ENABLED", False)

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'batch-rerun.db').as_posix()}", future=True
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as db:
            db.add_all(
                [
                    User(
                        id="rerun-auditor",
                        student_id="20269911",
                        email="rerun-auditor@example.com",
                        full_name="审核员",
                        username="rerun_auditor",
                        role="auditor",
                        is_active=True,
                        hashed_password="x",
                        token_version=1,
                    ),
                    User(
                        id="rerun-user",
                        student_id="20269912",
                        email="rerun-user@example.com",
                        full_name="普通用户",
                        username="rerun_user",
                        role="user",
                        is_active=True,
                        hashed_password="x",
                        token_version=1,
                    ),
                ]
            )
            specs = [
                ("failed-a", "failed", None, "pending"),
                ("failed-b", "failed", None, "pending"),
                ("completed", "completed", None, "pending"),
                ("queued", "queued", None, "pending"),
                ("finalized", "failed", "approve", "approved"),
                ("no-review", None, None, "pending"),
                ("history-completed", "failed", None, "pending"),
            ]
            for photo_id, review_status, final_decision, photo_status in specs:
                photo = Photo(
                    id=photo_id,
                    uploader_id="rerun-user",
                    filename=f"{photo_id}.jpg",
                    title=photo_id,
                    status=photo_status,
                    original_path=f"originals/{photo_id}.jpg",
                    width=100,
                    height=100,
                )
                db.add(photo)
                await db.flush()
                if review_status is not None:
                    db.add(
                        ModerationReview(
                            photo_id=photo_id,
                            status=review_status,
                            final_decision=final_decision,
                            tier="L1",
                            suggested_tier="L1",
                        )
                    )
            db.add(
                ModerationReview(
                    photo_id="history-completed",
                    status="completed",
                    tier="L1",
                    suggested_tier="L1",
                    created_at=datetime.utcnow() + timedelta(seconds=1),
                )
            )
            await db.commit()

    asyncio.run(seed())

    async def override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[deps.get_db] = override_get_db
    with TestClient(app) as client:
        yield RerunEnv(client=client, factory=factory)
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def _token(student_id: str = "20269911") -> str:
    return create_access_token({"sub": student_id, "ver": 1})


def _headers(student_id: str = "20269911") -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(student_id)}"}


def _post_rerun(env: RerunEnv, payload: dict, student_id: str = "20269911"):
    return env.client.post(
        "/api/v1/admin/moderation/batch-rerun",
        json=payload,
        headers=_headers(student_id),
    )


def _queued_ids(env: RerunEnv) -> list[str]:
    async def query() -> list[str]:
        async with env.factory() as db:
            return list(
                (
                    await db.execute(
                        select(ModerationReview.photo_id).where(
                            ModerationReview.status == "queued",
                            ModerationReview.photo_id != "queued",
                        )
                    )
                ).scalars()
            )

    return asyncio.run(query())


def test_batch_rerun_explicit_ids_reports_each_result(rerun_env: RerunEnv):
    response = _post_rerun(
        rerun_env,
        {
            "photo_ids": [
                "failed-a",
                "completed",
                "queued",
                "missing",
                "failed-a",
                "no-review",
                "finalized",
                "failed-b",
            ]
        },
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["processed"] == 8
    assert body["succeeded"] == 2
    assert body["failed"] == 6
    assert [item["ok"] for item in body["items"]] == [
        True,
        False,
        False,
        False,
        False,
        False,
        False,
        True,
    ]
    errors = [item["error"] for item in body["items"] if not item["ok"]]
    assert any("当前状态：completed" in error for error in errors)
    assert any("当前状态：queued" in error for error in errors)
    assert any("不存在" in error for error in errors)
    assert any("重复" in error for error in errors)
    assert any("暂无审核记录" in error for error in errors)
    assert any("已有终判" in error for error in errors)
    assert sorted(_queued_ids(rerun_env)) == ["failed-a", "failed-b"]

    async def check_history() -> None:
        async with rerun_env.factory() as db:
            old_failed = (
                await db.execute(
                    select(func.count())
                    .select_from(ModerationReview)
                    .where(
                        ModerationReview.photo_id.in_(["failed-a", "failed-b"]),
                        ModerationReview.status == "failed",
                    )
                )
            ).scalar_one()
            assert old_failed == 2

    asyncio.run(check_history())


def test_batch_rerun_failed_filter_uses_only_latest_review(rerun_env: RerunEnv):
    response = _post_rerun(rerun_env, {"status": "failed"})
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["processed"] == 3
    assert body["succeeded"] == 2
    assert {item["photo_id"] for item in body["items"]} == {
        "failed-a",
        "failed-b",
        "finalized",
    }
    assert sorted(_queued_ids(rerun_env)) == ["failed-a", "failed-b"]


def test_batch_rerun_enforces_target_validation_and_hard_limit(rerun_env: RerunEnv):
    assert _post_rerun(rerun_env, {}).status_code == 422
    assert _post_rerun(rerun_env, {"photo_ids": []}).status_code == 422
    assert _post_rerun(
        rerun_env, {"photo_ids": ["failed-a"], "status": "failed"}
    ).status_code == 422
    assert _post_rerun(
        rerun_env, {"photo_ids": [f"photo-{index}" for index in range(101)]}
    ).status_code == 422
    assert _queued_ids(rerun_env) == []


def test_batch_rerun_failed_filter_rejects_more_than_limit(rerun_env: RerunEnv):
    async def seed_failures() -> None:
        async with rerun_env.factory() as db:
            for index in range(101):
                photo_id = f"extra-failed-{index}"
                db.add(
                    Photo(
                        id=photo_id,
                        uploader_id="rerun-user",
                        filename=f"{photo_id}.jpg",
                        status="pending",
                    )
                )
                await db.flush()
                db.add(ModerationReview(photo_id=photo_id, status="failed"))
            await db.commit()

    asyncio.run(seed_failures())
    response = _post_rerun(rerun_env, {"status": "failed"})
    assert response.status_code == 400
    assert "超过单次上限 100" in response.json()["detail"]
    assert _queued_ids(rerun_env) == []


def test_batch_rerun_rolls_back_only_the_failed_item(
    rerun_env: RerunEnv, monkeypatch
):
    from app.api.v1.endpoints import moderation as moderation_api

    original_log_audit = moderation_api.log_audit

    async def fail_second_item(*args, **kwargs):
        if kwargs.get("resource_id") == "failed-b":
            raise RuntimeError("injected audit failure")
        return await original_log_audit(*args, **kwargs)

    monkeypatch.setattr(moderation_api, "log_audit", fail_second_item)
    response = _post_rerun(rerun_env, {"photo_ids": ["failed-a", "failed-b"]})
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["succeeded"] == 1
    assert body["failed"] == 1
    assert body["items"][1]["error"] == "入队失败，请稍后重试"
    assert _queued_ids(rerun_env) == ["failed-a"]


def test_batch_rerun_requires_auditor_and_enabled_moderation(
    rerun_env: RerunEnv, monkeypatch
):
    anonymous = rerun_env.client.post(
        "/api/v1/admin/moderation/batch-rerun", json={"photo_ids": ["failed-a"]}
    )
    assert anonymous.status_code == 401
    assert _post_rerun(
        rerun_env, {"photo_ids": ["failed-a"]}, student_id="20269912"
    ).status_code == 403

    monkeypatch.setattr(get_settings(), "MODERATION_ENABLED", False)
    disabled = _post_rerun(rerun_env, {"photo_ids": ["failed-a"]})
    assert disabled.status_code == 409
    assert _queued_ids(rerun_env) == []


def test_batch_rerun_repeat_request_reuses_existing_queued_work(rerun_env: RerunEnv):
    first = _post_rerun(rerun_env, {"photo_ids": ["failed-a"]})
    assert first.status_code == 202
    assert first.json()["succeeded"] == 1

    second = _post_rerun(rerun_env, {"photo_ids": ["failed-a"]})
    assert second.status_code == 202
    assert second.json()["succeeded"] == 0
    assert second.json()["failed"] == 1
    assert "当前状态：queued" in second.json()["items"][0]["error"]
    assert _queued_ids(rerun_env) == ["failed-a"]


def test_batch_rerun_recovers_225_failed_photos_in_bounded_chunks(rerun_env: RerunEnv):
    photo_ids = [f"bulk-225-{index:03d}" for index in range(225)]

    async def seed_failures() -> None:
        async with rerun_env.factory() as db:
            db.add_all(
                [
                    Photo(
                        id=photo_id,
                        uploader_id="rerun-user",
                        filename=f"{photo_id}.jpg",
                        status="pending",
                    )
                    for photo_id in photo_ids
                ]
            )
            await db.flush()
            db.add_all(
                [
                    ModerationReview(photo_id=photo_id, status="failed")
                    for photo_id in photo_ids
                ]
            )
            await db.commit()

    asyncio.run(seed_failures())
    outcomes = []
    for offset in range(0, len(photo_ids), 100):
        response = _post_rerun(
            rerun_env, {"photo_ids": photo_ids[offset : offset + 100]}
        )
        assert response.status_code == 202, response.text
        assert response.json()["processed"] <= 100
        outcomes.extend(response.json()["items"])

    assert len(outcomes) == 225
    assert all(item["ok"] for item in outcomes)
    assert len({item["review_id"] for item in outcomes}) == 225

    async def count_new_queue_rows() -> int:
        async with rerun_env.factory() as db:
            return int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(ModerationReview)
                        .where(
                            ModerationReview.photo_id.in_(photo_ids),
                            ModerationReview.status == "queued",
                        )
                    )
                ).scalar_one()
            )

    assert asyncio.run(count_new_queue_rows()) == 225


def test_batch_rerun_worker_consumes_each_new_review_once(
    rerun_env: RerunEnv, monkeypatch
):
    calls: list[str] = []

    async def fake_moderate_photo(db, photo, review):
        calls.append(photo.id)
        review.status = "completed"
        review.tier = "L1"
        review.suggested_tier = "L1"
        review.provider = "mock"
        review.model_id = "mock-model"
        await db.flush()
        return review

    monkeypatch.setattr(mw, "AsyncSessionLocal", rerun_env.factory)
    monkeypatch.setattr(mw, "moderate_photo", fake_moderate_photo)

    response = _post_rerun(rerun_env, {"photo_ids": ["failed-b", "failed-a"]})
    assert response.status_code == 202, response.text
    queued_review_ids = {item["review_id"] for item in response.json()["items"]}

    assert asyncio.run(mw.process_pending_reviews(limit=10)) == 3
    assert asyncio.run(mw.process_pending_reviews(limit=10)) == 0
    assert sorted(calls) == ["failed-a", "failed-b", "queued"]
    assert all(calls.count(photo_id) == 1 for photo_id in calls)

    async def check_completed() -> None:
        async with rerun_env.factory() as db:
            reviews = (
                (
                    await db.execute(
                        select(ModerationReview).where(
                            ModerationReview.id.in_(queued_review_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(reviews) == 2
            assert {review.status for review in reviews} == {"completed"}
            assert {review.provider for review in reviews} == {"mock"}

    asyncio.run(check_completed())
