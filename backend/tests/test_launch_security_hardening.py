"""Launch regression cases, sharing the remix fixture's isolated SQLite and media store."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.core import deps, security
from app.main import app
from app.models.ai_usage import AIUsageEvent
from app.models.aigc_generation import AIGCGeneration
from app.models.audit_log import AuditLog
from app.models.collection import Collection
from app.models.moderation import ModerationReview
from app.models.photo import Photo
from app.models.user import User
from app.services import moderation_worker, photo_coach
from app.services.agent_search import tool_agent
from test_v14_remix_challenges import env  # noqa: F401


def headers(env, role="bob"):
    return {"Authorization": "Bearer " + env[role + "_token"]}


def transaction(env, fn):
    async def run():
        async with env["SessionLocal"]() as db:
            result = await fn(db)
            await db.commit()
            return result
    return asyncio.run(run())


def test_patch_batch_and_public_identity(env):
    client = env["client"]
    pid = env["p_bob"].id
    url = "/api/v1/photos/" + pid
    for status in ("approved", None, "deleted"):
        assert client.patch(url, headers=headers(env), json={"status": status}).status_code == 403
    assert client.patch(url, headers=headers(env, "admin"), json={"status": "bad"}).status_code == 400
    assert client.patch(url, headers=headers(env), json={"license": "bad"}).status_code == 400

    async def seed(db):
        p = await db.get(Photo, pid)
        p.author = "  "
        p.aigc_meta = {"source_work_id": env["p_sa"].id}
        db.add(Photo(filename="deleted", original_path="gone", uploader_id=p.uploader_id, status="deleted"))
    transaction(env, seed)
    assert client.patch(url, headers=headers(env), json={"license": "ARR"}).status_code == 400
    resp = client.post("/api/v1/photos/batch-license", headers=headers(env),
                       json={"only_unset": False, "license": "CC0"})
    assert resp.json()["updated"] == 0
    public = client.get("/api/v1/photos/public/" + pid)
    assert public.json()["author"] == env["bob"].display_name
    assert env["bob"].student_id not in public.text
    assert client.post("/api/v1/photos/batch-delete", headers=headers(env), json=[pid]).status_code == 403


def test_token_revocation_and_inactive(env):
    user = env["bob"]
    client = env["client"]
    def refresh(ver):
        token = security.create_refresh_token({"sub": user.student_id, "ver": ver})
        assert security.decode_refresh_token(token)["ver"] == ver
        return client.post("/api/v1/auth/refresh", json={"refresh_token": token}).status_code

    assert refresh(1) == 200
    assert refresh(None) == 401

    async def revoke(db):
        (await db.get(User, user.id)).token_version = 2
    transaction(env, revoke)
    assert refresh(1) == 401

    async def disable(db):
        assert await deps._get_user_from_token(env["bob_token"], db) is None
        (await db.get(User, user.id)).is_active = False
        token = security.create_access_token({"sub": user.student_id, "ver": 2})
        assert await deps.get_optional_current_user(token, db) is None
        assert await deps.get_optional_current_user_for_media(None, token, db) is None
        return token
    token = transaction(env, disable)
    resp = client.patch("/api/v1/photos/" + env["p_bob"].id,
                        headers={"Authorization": "Bearer " + token}, json={"title": "test"})
    assert resp.status_code == 400


def test_visual_guard_and_lineage(env):
    async def check(db):
        p = await db.get(Photo, env["p_sa"].id)
        p.status = "pending"
        with patch("app.services.storage.get_storage") as storage:
            for pid in (p.id, env["p_sens"].id, "absent"):
                assert await tool_agent._exec_visual_similar_by_photo_id(db, pid, filters={}, limit=2) == []
            storage.assert_not_called()
    transaction(env, check)
    assert env["client"].get(f"/api/v1/photos/{env['p_sens'].id}/lineage").status_code == 404


def test_four_step_search_and_fallback(env, monkeypatch):
    monkeypatch.setattr(tool_agent.settings, "AGENT_SEARCH_ENABLED", True)
    def turn(*tools):
        calls = [SimpleNamespace(id=str(i), name=name, arguments=args)
                 for i, (name, args) in enumerate(tools)]
        return SimpleNamespace(tool_calls=calls, assistant_message={}, content="")
    lexical = ("lexical_search", {"query": "东操场", "filters": "invalid", "limit": "many"})
    facets = ("inspect_facets", {})
    for turns in ([turn(lexical, facets), turn(facets, lexical), TimeoutError()], [TimeoutError()]):
        model = AsyncMock(side_effect=turns)
        monkeypatch.setattr(tool_agent, "chat_with_tools", model)
        response = env["client"].post("/api/v1/search/agent/stream", json={"q": "图书馆夜景"})
        assert response.headers["cache-control"] == "no-cache, no-transform"
        assert response.headers["x-accel-buffering"] == "no"
        assert "event: results" in response.text and "event: done" in response.text
        assert "event: error" not in response.text
        assert model.await_count == len(turns)
        if len(turns) > 1:
            assert env["bob"].display_name in response.text
            assert "agent_tools" in response.text


def test_publish_guard_inheritance_and_duplicate(env):
    async def seed(db):
        draft = AIGCGeneration(user_id=env["bob"].id, prompt="Face Swap", size_key="square",
                               model_id="test", status="succeeded", image_format="png",
                               image_path=env["p_bob"].original_path)
        db.add(draft)
        await db.flush()
        return draft.id
    gid = transaction(env, seed)
    def publish(**data):
        return env["client"].post(f"/api/v1/aigc/generations/{gid}/publish",
                                  headers=headers(env), json=data)
    assert publish().status_code == 400
    assert publish(consent_confirmed=False).status_code == 400
    for key in ("p_arr", "p_sens", "p_sa"):
        async def change(db):
            source = await db.get(Photo, env[key].id)
            if key == "p_sa":
                source.license = "BUCT-NC"
            (await db.get(AIGCGeneration, gid)).source_photo_id = source.id
        transaction(env, change)
        if key != "p_sa":
            assert publish(consent_confirmed=True).status_code == 400
    assert publish(consent_confirmed=True, challenge_slug="unknown").status_code == 400
    resp = publish(consent_confirmed=True, license="CC0")
    assert resp.json()["license"] == "BUCT-NC"
    assert publish(consent_confirmed=True).status_code == 409
    photo = transaction(env, lambda db: db.get(Photo, resp.json()["photo_id"]))
    assert photo.status == "pending"
    assert photo.aigc_meta["generation_id"] == gid and photo.aigc_meta["face_swap"]


def test_challenge_membership_audit_visibility_and_promotion(env):
    client = env["client"]
    admin = headers(env, "admin")
    pid = env["p_bob"].id
    result = client.post("/api/v1/admin/challenges", headers=admin,
                         json={"slug": "launch", "title": "新年征集"})
    cid = result.json()["id"]
    audit_id = transaction(env, lambda db: db.scalar(
        select(AuditLog.resource_id).where(AuditLog.action == "challenge.create")))
    assert audit_id == cid
    url = "/api/v1/admin/challenges/launch/promote/" + pid
    assert client.post(url, headers=admin).status_code == 400
    async def prepare(db):
        p = await db.get(Photo, pid)
        p.status = "pending"
        p.exif_data = {"_ai_caption": "夜景"}
        (await db.get(Collection, cid)).cover_photo_id = env["p_sens"].id
    transaction(env, prepare)
    public = "/api/v1/challenges/launch"
    assert not client.get(public).json()["cover_thumb_url"]
    assert not client.get("/api/v1/challenges").json()["items"][0]["cover_thumb_url"]
    def submit():
        return client.post(public + "/submit", headers=headers(env), json={"photo_id": pid})
    assert submit().is_success
    assert client.post(url, headers=admin).status_code == 400
    assert transaction(env, lambda db: db.get(Photo, pid)).status == "pending"
    assert client.post(f"/api/v1/admin/moderation/{pid}/decision", headers=admin,
                       json={"decision": "approve"}).is_success
    assert client.post(url, headers=admin).is_success
    async def hide(db):
        p = await db.get(Photo, pid)
        assert p.status == "approved" and "夜景" in p.search_document
        (await db.get(Collection, cid)).visibility = "private"
    transaction(env, hide)
    assert client.get(public).status_code == submit().status_code == 404


def test_coach_force_and_missing_storage(env, monkeypatch):
    async def fake_chat(db, **kw):
        db.add(AIUsageEvent(operation=kw["operation"], ref_id=kw["ref_id"], ref_type=kw["ref_type"]))
        return SimpleNamespace(data={}, model_id="fake", cost_usd=0)
    monkeypatch.setattr(photo_coach, "chat_json", fake_chat)
    from app.services.storage import get_storage
    monkeypatch.setattr(photo_coach, "get_storage", get_storage)
    async def check(db):
        p, user = env["p_bob"], env["bob"]
        with patch.object(get_storage(), "read_bytes", side_effect=FileNotFoundError):
            with pytest.raises(ValueError, match="不存在"):
                await photo_coach.generate_photo_critique(db, p, user)
        for _ in range(10):
            await photo_coach.generate_photo_critique(db, p, user, force=True)
        with pytest.raises(PermissionError):
            await photo_coach.generate_photo_critique(db, p, user, force=True)
        assert (await photo_coach.generate_photo_critique(db, p, user))[1]
    transaction(env, check)


def test_atomic_review_claim(env, monkeypatch):
    worker = moderation_worker
    monkeypatch.setattr(worker, "AsyncSessionLocal", env["SessionLocal"])
    monkeypatch.setattr(worker.settings, "MODERATION_ENABLED", True)
    pid = env["p_bob"].id
    async def seed(db):
        row = ModerationReview(photo_id=pid, status="queued")
        db.add(row)
        await db.flush()
        return row.id
    rid = transaction(env, seed)
    calls = []
    async def moderate(db, photo, row):
        assert row.status == "running"
        calls.append(row.id)
        await asyncio.sleep(0.05)
        row.status = "completed"
        return row
    monkeypatch.setattr(worker, "moderate_photo", moderate)
    async def race():
        await asyncio.gather(worker.run_moderation(pid, review_id=rid), worker.process_pending_reviews())
        await worker.run_moderation(pid, force=True, review_id=rid)
    asyncio.run(race())
    assert calls == [rid]


def test_production_docs_off():
    assert app.docs_url is app.redoc_url is app.openapi_url is None


def test_model_wait_has_no_open_session(env, monkeypatch):
    opened = 0
    attempts = []

    async def tracked():
        nonlocal opened
        async with env["SessionLocal"]() as db:
            opened += 1
            try:
                yield db
            finally:
                opened -= 1

    async def model(db, **kwargs):
        rows = await db.execute(select(Photo.id))
        assert rows.first()
        attempts.append(opened)
        db.add(AIUsageEvent(operation=kwargs["operation"]))
        await db.flush()
        attempts.append(opened)
        return SimpleNamespace(tool_calls=[], assistant_message={}, content="")

    monkeypatch.setitem(app.dependency_overrides, deps.get_db, tracked)
    monkeypatch.setattr(tool_agent.settings, "AGENT_SEARCH_ENABLED", True)
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    result = env["client"].post("/api/v1/search/agent/stream", json={"q": "樱花"})
    assert "event: results" in result.text
    assert attempts == [0, 0] and opened == 0
    assert transaction(env, lambda db: db.scalar(select(AIUsageEvent.operation))) == tool_agent.TOOL_AGENT_OPERATION


def test_challenge_window_and_file_rollback(env):
    from app.api.v1.endpoints import aigc
    from fastapi import BackgroundTasks
    from app.schemas.aigc_generation import AigcDirectPublishRequest

    async def seed(db):
        draft = AIGCGeneration(user_id=env["bob"].id, prompt="test", size_key="square",
                               model_id="test", status="succeeded", image_format="png",
                               image_path=env["p_bob"].original_path, source_photo_id=env["p_sa"].id)
        db.add(draft)
        db.add(Collection(slug="later", kind="challenge", title="明年", status="published",
                          visibility="public", challenge_starts_at=datetime.utcnow() + timedelta(days=1)))
        await db.flush()
        return draft.id
    gid = transaction(env, seed)
    response = env["client"].post(f"/api/v1/aigc/generations/{gid}/publish", headers=headers(env),
                                  json={"consent_confirmed": True, "challenge_slug": "later"})
    assert response.status_code == 400

    async def publish(db):
        await aigc.publish_generation_direct(
            gid, AigcDirectPublishRequest(consent_confirmed=True), BackgroundTasks(), db, env["bob"]
        )
    files = lambda: {p for p in env["upload_dir"].rglob("*") if p.is_file()}
    before = files()
    with patch.object(aigc, "notify_user", side_effect=RuntimeError("notification")):
        with pytest.raises(RuntimeError, match="notification"):
            transaction(env, publish)
    assert files() == before
    assert not transaction(env, lambda db: db.scalar(select(Photo.id).where(Photo.is_aigc.is_(True))))


def test_sensitive_authorization_and_sitemap(env, monkeypatch):
    from app import main
    from app.api.v1.endpoints.photos import can_access_photo_publicly
    monkeypatch.setattr(main, "AsyncSessionLocal", env["SessionLocal"])
    body = env["client"].get("/sitemap.xml").text
    for path in ("aigc", "challenges", "spectrum", "creators", "open-api"):
        assert f"/{path}</loc>" in body
    assert not transaction(env, lambda db: can_access_photo_publicly(
        db, env["p_sens"], env["bob"], "authorized_only"
    ))
