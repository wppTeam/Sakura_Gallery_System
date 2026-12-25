"""v1.4 C6 校园实景 AI Remix（含许可校验、服务端直发、SA 继承与血缘谱系）
+ B5 主题征集（含社区点赞榜单与管理员一键晋升 L1 精选）端到端测试。
"""
from __future__ import annotations

import asyncio
import io
import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base, get_db as db_get_db
from app.core.deps import get_db as deps_get_db
from app.core.security import create_access_token, get_password_hash
from app.main import app
from app.models.aigc_generation import AIGCGeneration
from app.models.collection import Collection, CollectionPhoto
from app.models.notification import Notification
from app.models.photo import Photo
from app.models.user import User
from app.services.storage import LocalStorageBackend


def _make_png(color=(242, 140, 175), size=(320, 240)) -> bytes:
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_file = tmp_path / "v14.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("app.services.storage.settings.UPLOAD_DIR", str(upload_dir))
    monkeypatch.setattr("app.api.v1.endpoints.aigc.settings.UPLOAD_DIR", str(upload_dir))
    monkeypatch.setattr("app.api.v1.endpoints.aigc.settings.MODERATION_ENABLED", False)
    storage = LocalStorageBackend()
    monkeypatch.setattr("app.services.storage.get_storage", lambda: storage)
    monkeypatch.setattr("app.api.v1.endpoints.aigc.get_storage", lambda: storage)

    async def _override_db():
        async with SessionLocal() as session:
            yield session

    app.dependency_overrides[deps_get_db] = _override_db
    app.dependency_overrides[db_get_db] = _override_db

    async def _seed():
        async with SessionLocal() as db:
            admin = User(
                id=str(uuid.uuid4()),
                student_id="2024880001",
                email="admin14@buct.edu.cn",
                username="admin_v14",
                display_name="管理员",
                hashed_password=get_password_hash("AdminPass123!"),
                role="admin",
                is_active=True,
            )
            alice = User(
                id=str(uuid.uuid4()),
                student_id="2024880002",
                email="alice14@buct.edu.cn",
                username="alice_v14",
                display_name="爱丽丝",
                hashed_password=get_password_hash("AlicePass123!"),
                role="user",
                is_active=True,
            )
            bob = User(
                id=str(uuid.uuid4()),
                student_id="2024880003",
                email="bob14@buct.edu.cn",
                username="bob_v14",
                display_name="鲍勃",
                hashed_password=get_password_hash("BobPass123!"),
                role="user",
                is_active=True,
            )
            db.add_all([admin, alice, bob])
            await db.flush()

            def _mk_photo(title: str, owner_id: str, lic: str, privacy: str = "normal", likes: int = 0) -> Photo:
                pid = str(uuid.uuid4())
                rel = f"thumbnails/{pid}_thumb.jpg"
                target = upload_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_make_png())
                return Photo(
                    id=pid,
                    title=title,
                    filename=f"{pid}.png",
                    original_path=rel,
                    thumb_path=rel,
                    compressed_path=rel,
                    width=320,
                    height=240,
                    season="Spring",
                    campus="昌平校区",
                    license=lic,
                    status="approved",
                    privacy_level=privacy,
                    uploader_id=owner_id,
                    likes_count=likes,
                    published_at=datetime.utcnow(),
                )

            p_sa = _mk_photo("樱花大道 CC-BY-SA", alice.id, "CC-BY-SA-4.0", likes=3)
            p_arr = _mk_photo("版权保留作品", alice.id, "ARR", likes=1)
            p_sens = _mk_photo("校园人像敏感", alice.id, "CC-BY-4.0", privacy="sensitive")
            p_bob = _mk_photo("东操场晚霞", bob.id, "CC-BY-4.0", likes=15)
            db.add_all([p_sa, p_arr, p_sens, p_bob])
            await db.commit()
            return {
                "admin": admin,
                "alice": alice,
                "bob": bob,
                "p_sa": p_sa,
                "p_arr": p_arr,
                "p_sens": p_sens,
                "p_bob": p_bob,
                "admin_token": create_access_token({"sub": admin.student_id}),
                "alice_token": create_access_token({"sub": alice.student_id}),
                "bob_token": create_access_token({"sub": bob.student_id}),
            }

    seeded = asyncio.run(_seed())
    from app.api.v1.endpoints import aigc as aigc_ep
    aigc_ep.limiter.reset()
    client = TestClient(app)
    yield {"client": client, "SessionLocal": SessionLocal, "upload_dir": upload_dir, **seeded}
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def test_c6_remix_license_enforcement_direct_publish_and_lineage(env):
    client = env["client"]
    bob_headers = {"Authorization": f"Bearer {env['bob_token']}"}

    # 1) 预设列表可公开读取
    presets = client.get("/api/v1/aigc/remix-presets")
    assert presets.status_code == 200
    assert any(item["key"] == "anime" for item in presets.json()["items"])

    with (
        patch("app.services.aigc_generation.generation_enabled", return_value=True),
        patch("app.api.v1.endpoints.aigc.run_generation", return_value=None),
    ):
        # 2) ARR 作品禁止二创（403）
        r_arr = client.post(
            "/api/v1/aigc/remix",
            headers=bob_headers,
            json={"source_photo_id": env["p_arr"].id, "style_preset": "anime"},
        )
        assert r_arr.status_code == 403

        # 3) Sensitive 人像禁止二创（403）
        r_sens = client.post(
            "/api/v1/aigc/remix",
            headers=bob_headers,
            json={"source_photo_id": env["p_sens"].id, "style_preset": "anime"},
        )
        assert r_sens.status_code == 403

        # 4) CC-BY-SA-4.0 允许二创（202）
        r_ok = client.post(
            "/api/v1/aigc/remix",
            headers=bob_headers,
            json={
                "source_photo_id": env["p_sa"].id,
                "style_preset": "sakura_bloom",
                "custom_prompt": "加上温柔的阳光光斑",
            },
        )
        assert r_ok.status_code == 202, r_ok.text
        gen_data = r_ok.json()
        gen_id = gen_data["id"]
        assert gen_data["source_photo_id"] == env["p_sa"].id
        assert gen_data["style_preset"] == "sakura_bloom"

    # 模拟后台生图完成并写入本地草稿文件
    async def _finish_gen():
        async with env["SessionLocal"]() as db:
            gen = await db.get(AIGCGeneration, gen_id)
            rel = f"generated/{gen_id}.png"
            target = env["upload_dir"] / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(_make_png((250, 185, 210)))
            gen.status = "succeeded"
            gen.image_path = rel
            gen.image_format = "png"
            gen.width = 320
            gen.height = 240
            await db.commit()

    asyncio.run(_finish_gen())

    # 5) 服务端直发：即使请求选 CC-BY-4.0，源作品为 CC-BY-SA-4.0 时自动继承 Share-Alike！
    pub = client.post(
        f"/api/v1/aigc/generations/{gen_id}/publish",
        headers=bob_headers,
        json={
            "title": "樱花满开二次元版",
            "prompt_public": True,
            "license": "CC-BY-4.0",
            "consent_confirmed": True,
        },
    )
    assert pub.status_code == 201, pub.text
    pub_data = pub.json()
    remix_photo_id = pub_data["photo_id"]
    assert pub_data["license"] == "CC-BY-SA-4.0"
    assert pub_data["source_work_id"] == env["p_sa"].id

    # 模拟过审，校验双向血缘谱系 & 原作者收到站内通知
    async def _approve_and_check_notif():
        async with env["SessionLocal"]() as db:
            p = await db.get(Photo, remix_photo_id)
            assert p.is_aigc is True
            assert p.aigc_meta["source_work_id"] == env["p_sa"].id
            p.status = "approved"
            p.published_at = datetime.utcnow()
            await db.commit()
            notifs = (
                await db.execute(
                    select(Notification).where(Notification.user_id == env["alice"].id)
                )
            ).scalars().all()
            assert any(
                n.type == "photo_remixed" and n.related_id == env["p_sa"].id and "二创" in n.title
                for n in notifs
            )

    asyncio.run(_approve_and_check_notif())

    # 6) 源作品血缘包含该二创；二创作品血缘回指源作品
    lin_src = client.get(f"/api/v1/photos/{env['p_sa'].id}/lineage")
    assert lin_src.status_code == 200
    assert lin_src.json()["allows_remix"] is True
    assert any(item["id"] == remix_photo_id for item in lin_src.json()["remixes"])

    lin_remix = client.get(f"/api/v1/photos/{remix_photo_id}/lineage")
    assert lin_remix.status_code == 200
    assert lin_remix.json()["source_work"]["id"] == env["p_sa"].id


def test_b5_challenges_leaderboard_and_admin_promote(env):
    client = env["client"]
    admin_headers = {"Authorization": f"Bearer {env['admin_token']}"}
    alice_headers = {"Authorization": f"Bearer {env['alice_token']}"}
    bob_headers = {"Authorization": f"Bearer {env['bob_token']}"}

    # 1) 管理员创建进行中的主题征集
    now = datetime.utcnow()
    created = client.post(
        "/api/v1/admin/challenges",
        headers=admin_headers,
        json={
            "title": "北化春樱影像征集 2026",
            "subtitle": "拍下你眼中的第一朵樱花",
            "description": "面向全校同学征集春日摄影与合规 AI 二创作品。",
            "rules": "原创或合规 AIGC；支持 CC-BY 4.0 共享。",
            "slug": "sakura-2026",
            "starts_at": (now - timedelta(days=1)).isoformat(),
            "ends_at": (now + timedelta(days=14)).isoformat(),
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["phase"] == "active"

    # 2) 公开列表可见
    lst = client.get("/api/v1/challenges")
    assert lst.status_code == 200
    assert any(c["slug"] == "sakura-2026" for c in lst.json()["items"])

    # 3) Alice 和 Bob 分别投稿自己的作品（Bob 的作品点赞数 15 > Alice 的 3）
    s1 = client.post(
        "/api/v1/challenges/sakura-2026/submit",
        headers=alice_headers,
        json={"photo_id": env["p_sa"].id},
    )
    assert s1.status_code == 200 and s1.json()["added"] is True

    s2 = client.post(
        "/api/v1/challenges/sakura-2026/submit",
        headers=bob_headers,
        json={"photo_id": env["p_bob"].id},
    )
    assert s2.status_code == 200 and s2.json()["added"] is True

    # 4) 按最热（popular）排序时 Bob 的 15 赞作品排第 1
    det = client.get("/api/v1/challenges/sakura-2026?sort=popular")
    assert det.status_code == 200
    entries = det.json()["entries"]
    assert len(entries) == 2
    assert entries[0]["id"] == env["p_bob"].id
    assert entries[0]["likes_count"] == 15

    # 5) 管理员一键晋升 Bob 的作品到 L1 精选
    promo = client.post(
        f"/api/v1/admin/challenges/sakura-2026/promote/{env['p_bob'].id}",
        headers=admin_headers,
    )
    assert promo.status_code == 200, promo.text
    assert promo.json()["added_to_featured"] is True
    assert promo.json()["featured_slug"] == "featured-picks"

    # 校验精选集与获奖通知已落库
    async def _verify_featured():
        async with env["SessionLocal"]() as db:
            feat = (
                await db.execute(select(Collection).where(Collection.slug == "featured-picks"))
            ).scalars().first()
            assert feat is not None
            cp = (
                await db.execute(
                    select(CollectionPhoto).where(
                        CollectionPhoto.collection_id == feat.id,
                        CollectionPhoto.photo_id == env["p_bob"].id,
                    )
                )
            ).scalars().first()
            assert cp is not None
            notifs = (
                await db.execute(
                    select(Notification).where(Notification.user_id == env["bob"].id)
                )
            ).scalars().all()
            assert any("精选" in n.title for n in notifs)

    asyncio.run(_verify_featured())
