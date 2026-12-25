"""v2.0 增长、审核和存量治理回归。全部使用隔离 SQLite，无外部模型调用。"""
import asyncio
from datetime import datetime, timedelta
from unittest.mock import patch

from sqlalchemy import func, select, update

from app.api.v1.endpoints import photos
from app.models import (
    AigcQuotaGrant, AuditLog, Collection, CollectionPhoto, ModerationReview, Notification,
    Photo, PhotoClassification, PhotoTag, Tag, TaxonomyFacet, TaxonomyNode, User,
)
from app.services import first_publish_reward as reward, moderation, moderation_worker
from scripts import repair_season_mismatch as seasons, seed_demo, seed_v20_challenges as challenges
from test_launch_security_hardening import headers, transaction
from test_moderation_pipeline import (
    PHOTO_WORKER, _chat_factory, _fetch_all, _patch_pipeline, _prefilter, moderation_env,
)
from test_v14_remix_challenges import env  # noqa: F401

API = "/api/v1"
MOD = API + "/admin/moderation"


def test_auto_approval_rewards_once(moderation_env, monkeypatch):
    _patch_pipeline(monkeypatch, chat=_chat_factory({moderation.PREFILTER_OPERATION: _prefilter()}))
    for force in (False, True):
        review = asyncio.run(moderation_worker.run_moderation(PHOTO_WORKER, force=force))
        assert review.final_decision == "approve"
    grants = _fetch_all(moderation_env, select(AigcQuotaGrant))
    assert len(grants) == 1 and grants[0].amount == 1
    assert grants[0].reason == "first_publish_reward" and grants[0].granted_by is None
    notices = _fetch_all(moderation_env, select(Notification).where(Notification.type == reward.REWARD_REASON))
    assert len(notices) == 1 and notices[0].related_id == PHOTO_WORKER


def test_reward_savepoint_and_eligibility(env):
    async def check(db):
        p = await db.get(Photo, env["p_sa"].id)
        p.status = "pending"
        assert not await reward.grant_first_publish_reward_if_eligible(db, p)
        p.status = "approved"
        p.uploader_id = env["admin"].id
        assert not await reward.grant_first_publish_reward_if_eligible(db, p)
        p.uploader_id = env["alice"].id
        with patch.object(reward, "notify_user", side_effect=RuntimeError("unavailable")):
            assert not await reward.grant_first_publish_reward_if_eligible(db, p)
        assert not await db.scalar(select(AigcQuotaGrant.id))
        assert await reward.grant_first_publish_reward_if_eligible(db, p)
        assert not await reward.grant_first_publish_reward_if_eligible(db, p)
        other = await db.get(Photo, env["p_arr"].id)
        assert not await reward.grant_first_publish_reward_if_eligible(db, other)
        # 模拟并发事务在对方提交前已读到空台账。主键冲突只回滚奖励保存点。
        with patch.object(db, "scalar", side_effect=["user", None]):
            assert not await reward.grant_first_publish_reward_if_eligible(db, other)
        assert await db.scalar(select(func.count()).select_from(AigcQuotaGrant)) == 1
        assert await db.scalar(select(func.count()).select_from(Notification)) == 1
    transaction(env, check)


def test_landmark_cards_and_creator_badge(env):
    client = env["client"]
    alice = env["alice"]
    profile = API + "/creators/" + alice.username
    assert client.get(profile).json()["profile"]["first_publish_badge"]

    async def seed(db):
        a = await db.get(Photo, env["p_sa"].id)
        a.description = "静心亭和图书馆"
        a.search_document = "烟雨玉屏"
        a.exif_data = {"GPSInfo": "private-gps"}
        a.published_at = datetime(2020, 1, 1)
        db.add(Collection(id="pool", slug="campus-real", title="实景"))
        db.add(CollectionPhoto(collection_id="pool", photo_id=a.id))
        tag = Tag(name="二教钟楼")
        db.add(tag)
        await db.flush()
        db.add(PhotoTag(photo_id=a.id, tag_id=tag.id))
        (await db.get(Photo, env["p_arr"].id)).status = "pending"
        db.add(Photo(id="bell-ai", uploader_id=env["bob"].id, title="二教钟楼",
                     filename="generated.jpg", status="approved", is_aigc=True))
        for i in range(6):
            db.add(Photo(id=f"bell{i}", uploader_id=env["bob"].id,
                         title="二教钟楼", filename="private-name.jpg", status="approved",
                         published_at=datetime(2025, 1, i + 1)))
        for key in ("p_arr", "p_sens"):
            (await db.get(Photo, env[key].id)).title = "二教钟楼"
    transaction(env, seed)
    with patch.object(photos, "_uploader_public_info", wraps=photos._uploader_public_info) as info:
        response = client.get(API + "/collections/landmarks")
        assert response.status_code == 200, response.text
        assert info.await_count == 1
    data = response.json()
    assert data["total_photos"] == 8  # 多景只计一次，AI 图不计入实拍。
    places = {p["key"]: p for p in data["items"]}
    presets = client.get(API + "/aigc/studio-presets").json()["landmarks"]
    assert set(places) == {p["key"] for p in presets if p["key"] != "free_campus"}
    assert len(seed_demo.LANDMARK_KEYS) == len(seed_demo.SCENES)
    assert set(seed_demo.LANDMARK_KEYS) == set(places)
    for place in places.values():
        assert all(place[k] for k in ("name", "campus", "tag", "accent", "tint", "desc", "query"))
    assert list(places) == [
        "changping_library", "sakura_avenue", "mirror_lake", "yuping_mountain",
        "bell_tower", "chaoyang_main", "dorm_blossom", "playground_sunset",
    ]
    bell = places["bell_tower"]
    assert bell["photo_count"] == 7
    assert [p["id"] for p in bell["photos"]] == [env["p_sa"].id, "bell5", "bell4", "bell3"]
    assert bell["cover_photo"]["uploader_username"] == alice.username
    for place in list(places.values())[:4]:
        assert place["photo_count"] == 1 and place["cover_photo"]["id"] == env["p_sa"].id
    assert places["chaoyang_main"]["cover_photo"] is None
    for private in ("student_id", "exif_data", alice.student_id, alice.email, "private-gps", "private-name", env["p_arr"].id, env["p_sens"].id):
        assert private not in response.text

    async def hide(db):
        (await db.get(Photo, env["p_sa"].id)).privacy_level = "sensitive"
    transaction(env, hide)
    assert not client.get(profile).json()["profile"]["first_publish_badge"]


def test_latest_stats_safe_revalidation_and_mixed_batch(env):
    client = env["client"]
    auth = headers(env, "admin")
    unsafe = ["warn", "block", "missing", "ai", "portrait", "held", "escalated", "failed", "running", "queued", "none"]
    unsafe += ["unchecked", "error", "person", "declared", "review", "warnings", "tierless"]
    async def seed(db):
        old = datetime(2025, 1, 1)
        for pid in [*unsafe, "ok", "stale"]:
            db.add(Photo(
                id=pid, uploader_id=env["alice"].id, filename="x.jpg",
                captured_at=datetime(2025, 5, 1, 7),
                is_aigc=pid == "ai", privacy_level="sensitive" if pid == "portrait" else "normal",
            ))
            if pid == "none":
                continue
            rules = {"blocked": False, "hits": [], "checked": True}
            if pid == "unchecked":
                del rules["checked"]
            if pid == "declared":
                rules["aigc_declaration"] = {"declared": True}
            if pid == "warnings":
                rules["warnings"] = ["duplicate"]
            if pid in ("warn", "block"):
                rules["hits"].append({"severity": pid})
            db.add(ModerationReview(
                id="z-" + pid, photo_id=pid, created_at=old,
                status=pid if pid in ("failed", "running", "queued") else "completed",
                suggested_tier="L0", tier={"escalated": "L1", "tierless": None}.get(pid, "L0"),
                error="failed" if pid == "error" else None,
                prefilter={"has_identifiable_person": True} if pid == "person" else None,
                escalation={"needs_human": True} if pid == "review" else None,
                final_decision="hold" if pid == "held" else None,
                rules=None if pid == "missing" else rules,
            ))
            db.add(ModerationReview(id="a-" + pid, photo_id=pid, created_at=old, status="failed"))
        db.add(ModerationReview(photo_id=env["p_bob"].id, status="failed"))
    transaction(env, seed)
    stats = client.get(MOD + "/stats?days=1", headers=auth).json()
    queue = client.get(MOD + "/queue?actionable=true&limit=100", headers=auth).json()
    assert stats["pending_total"] == len(unsafe) + 2
    assert stats["pending_actionable"] == queue["total"] == len(unsafe)
    assert {r["photo_id"] for r in queue["items"] if r["safe_l0"]} == {"ok", "stale"}
    ok = next(r for r in queue["items"] if r["photo_id"] == "ok")
    assert ok["photo"]["privacy_level"] == "normal" and ok["photo"]["is_aigc"] is False
    assert ok["suggested_tier"] == ok["tier"] == "L0"
    assert ok["status"] == "completed" and ok["rules"]["checked"]
    assert stats["pending_latest_failed"] == stats["pending_no_review"] == 1
    assert stats["pending_latest_running"] == stats["l0_safe_count"] == 2

    async def change(db):
        db.add(ModerationReview(photo_id="stale", status="running"))
    transaction(env, change)
    url = MOD + "/batch-approve-safe"
    assert client.post(url, json={"photo_ids": ["ok"]}, headers=headers(env)).status_code == 403
    assert client.post(url, json={"photo_ids": ["ok"] * 51}, headers=auth).status_code == 422
    pids = [*unsafe, "stale", "absent", "ok", "ok"]
    data = client.post(url, json={"photo_ids": pids}, headers=auth).json()
    assert data["approved"] == 1 and data["skipped"] == len(pids) - 1
    assert [item["photo_id"] for item in data["results"]] == pids
    assert data["results"][-2]["approved"]
    assert all(item["reason"] == "不符合 L0 安全批审条件" for item in data["results"] if not item["approved"])

    async def verify(db):
        assert (await db.get(Photo, "ok")).status == "approved"
        assert (await db.get(ModerationReview, "z-ok")).final_decision == "approve"
        assert await db.scalar(select(AuditLog.action).where(AuditLog.resource_id == "ok")) == "moderation.approve"
        assert set(await db.scalars(select(Notification.type))) == {"photo_approved", "first_publish_reward"}
        assert await db.scalar(select(CollectionPhoto.photo_id)) == "ok"
        assert await db.scalar(select(AigcQuotaGrant.amount)) == 1
    transaction(env, verify)
    assert client.get(MOD + "/stats", headers=auth).json()["l0_safe_count"] == 0


def test_notification_types_and_daily_relike(env):
    client = env["client"]
    pid = env["p_sa"].id
    base = f"{API}/photos/{pid}"
    bob = headers(env)
    alice = headers(env, "alice")
    for _ in range(2):
        assert client.post(base + "/like", headers=bob).json()["liked"]
        assert not client.delete(base + "/like", headers=bob).json()["liked"]
    comment = client.post(base + "/comments", headers=bob, json={"content": "光线好美！"}).json()
    reply = client.post(base + "/comments", headers=alice, json={"content": "谢谢！", "parent_id": comment["id"]})
    assert reply.status_code == 201
    follow = API + "/creators/" + env["alice"].username + "/follow"
    assert client.post(follow, headers=bob).status_code == 200
    with patch("app.services.email_codes.verify_code"):
        response = client.post(API + "/user/buct-verify/confirm", headers=bob,
                               json={"campus_email": "author@buct.edu.cn", "code": "123456"})
        assert response.status_code == 200, response.text

    async def check(db):
        rows = (await db.scalars(select(Notification))).all()
        assert len(rows) == 5
        assert {n.type: n.related_id for n in rows} == {
            "photo_liked": pid, "photo_commented": pid, "comment_replied": pid,
            "user_followed": env["bob"].username, "buct_verified": None,
        }
        assert all(env["bob"].student_id not in (n.content or "") for n in rows)
        await db.execute(update(Notification).where(Notification.type == "photo_liked")
                         .values(created_at=datetime.utcnow() - timedelta(hours=25)))
        (await db.get(User, env["admin"].id)).username = None
    transaction(env, check)
    assert client.post(base + "/like", headers=bob).status_code == 200
    assert client.post(follow, headers=headers(env, "admin")).status_code == 200

    async def counts(db):
        assert await db.scalar(select(func.count()).select_from(Notification).where(Notification.type == "photo_liked")) == 2
        assert await db.scalar(select(Notification.id).where(
            Notification.type == "user_followed", Notification.related_id.is_(None),
        ))
    transaction(env, counts)


def test_season_repair_and_challenge_seed(env):
    assert [seasons.season_for_month(i) for i in range(1, 13)] == (
        ["Winter"] * 2 + ["Spring"] * 3 + ["Summer"] * 3 + ["Autumn"] * 3 + ["Winter"]
    )
    pid = env["p_sa"].id

    async def seed(db):
        db.add(TaxonomyFacet(id=1, key="season", name="季节"))
        db.add(TaxonomyNode(id=1, key="spring", name="春季", facet_id=1))
        db.add(TaxonomyNode(id=2, key="winter", name="冬季", facet_id=1))
        db.add(PhotoClassification(photo_id=pid, facet_id=1, node_id=1))
        photo = await db.get(Photo, pid)
        photo.captured_at = datetime(2026, 12, 1)
        photo.search_document = "旧值"
        photo.exif_data = {"_ai_caption": "夜雪"}
        excluded = await db.get(Photo, env["p_arr"].id)
        excluded.status = "pending"
        excluded.captured_at = photo.captured_at
    transaction(env, seed)

    factory = env["SessionLocal"]
    assert asyncio.run(seasons.repair(session_factory=factory)) == (1, 1, 0)
    assert asyncio.run(seasons.repair(session_factory=factory, apply=True)) == (1, 1, 1)
    assert asyncio.run(seasons.repair(session_factory=factory, apply=True)) == (1, 0, 0)
    assert asyncio.run(challenges.seed(session_factory=factory)) == 0
    assert asyncio.run(challenges.seed(session_factory=factory, apply=True)) == 2
    async def verify(db):
        photo = await db.get(Photo, pid)
        assert (photo.season, photo.search_document) == ("Winter", "夜雪")
        assert (await db.get(Photo, env["p_arr"].id)).season == "Spring"
        assert (await db.scalars(select(PhotoClassification.node_id))).all() == [2]
        cols = (await db.scalars(select(Collection))).all()
        assert {c.slug for c in cols} == {"buct-before-8am-2026", "buct-liuhu-parallel-2026"}
        for col in cols:
            assert col.kind == "challenge" and col.status == "published"
            assert col.challenge_ends_at - col.challenge_starts_at == timedelta(days=60)
            col.title = "人工编辑"
    transaction(env, verify)
    assert asyncio.run(challenges.seed(session_factory=factory, apply=True)) == 0
    async def unchanged(db):
        assert (await db.scalars(select(Collection.title))).all() == ["人工编辑"] * 2
    transaction(env, unchanged)
