"""v1.5 测试：高校可配置化、AI 创作工坊 2.0 校园配方与 VLM 空间构图锚定、
作者批量设置开源协议、关注者上新通知与存量数据激活幂等性。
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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.database import Base, get_db as db_get_db
from app.core.deps import get_db as deps_get_db
from app.core.security import create_access_token, get_password_hash
from app.main import app
from app.models.collection import Collection
from app.models.community import UserFollow
from app.models.notification import Notification
from app.models.photo import Photo
from app.models.user import User
from app.services.ai_client import AIJSONResult
from app.services.launch_activation import (
    activate_admin_seed_licenses,
    backfill_palettes_batch,
    ensure_inaugural_challenges,
)
from app.services.notification import notify_followers_on_photo_approved
from app.services.storage import LocalStorageBackend


def _make_jpeg(color=(236, 130, 170), size=(240, 180)) -> bytes:
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_file = tmp_path / "v15.db"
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
    monkeypatch.setattr("app.services.aigc_prompt.get_storage", lambda: storage)
    monkeypatch.setattr("app.services.launch_activation.get_storage", lambda: storage)

    async def _override_db():
        async with SessionLocal() as session:
            yield session

    app.dependency_overrides[deps_get_db] = _override_db
    app.dependency_overrides[db_get_db] = _override_db

    async def _seed():
        async with SessionLocal() as db:
            admin = User(
                id=str(uuid.uuid4()),
                student_id="2024770001",
                email="admin15@buct.edu.cn",
                username="admin_v15",
                display_name="视觉百花编辑部",
                hashed_password=get_password_hash("AdminPass123!"),
                role="admin",
                is_active=True,
            )
            creator = User(
                id=str(uuid.uuid4()),
                student_id="2024770002",
                email="creator15@buct.edu.cn",
                username="creator_v15",
                display_name="樱花摄影师",
                hashed_password=get_password_hash("CreatorPass123!"),
                role="user",
                is_active=True,
            )
            fan = User(
                id=str(uuid.uuid4()),
                student_id="2024770003",
                email="fan15@buct.edu.cn",
                username="fan_v15",
                display_name="校园粉丝",
                hashed_password=get_password_hash("FanPass123!"),
                role="user",
                is_active=True,
            )
            db.add_all([admin, creator, fan])
            await db.flush()

            db.add(UserFollow(follower_id=fan.id, following_id=creator.id))

            admin_photos = []
            for i in range(11):
                pid = str(uuid.uuid4())
                rel = f"thumbnails/{pid}_thumb.jpg"
                target = upload_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_make_jpeg((230 - i * 5, 140, 175)))
                p = Photo(
                    id=pid,
                    title=f"昌平校园风景 {i + 1}",
                    filename=f"seed_{i}.jpg",
                    original_path=rel,
                    thumb_path=rel,
                    compressed_path=rel,
                    width=240,
                    height=180,
                    campus="昌平校区",
                    season="Spring",
                    status="approved",
                    privacy_level="normal",
                    uploader_id=admin.id,
                    license=None,
                    palette_colors=None,
                    published_at=datetime.utcnow(),
                )
                db.add(p)
                admin_photos.append(p)

            c_unset = Photo(
                id=str(uuid.uuid4()),
                title="作者旧作未设协议",
                filename="old.jpg",
                original_path="thumbnails/old.jpg",
                thumb_path="thumbnails/old.jpg",
                status="approved",
                privacy_level="normal",
                uploader_id=creator.id,
                license=None,
                published_at=datetime.utcnow(),
            )
            c_arr = Photo(
                id=str(uuid.uuid4()),
                title="作者旧作保留版权",
                filename="arr.jpg",
                original_path="thumbnails/arr.jpg",
                thumb_path="thumbnails/arr.jpg",
                status="approved",
                privacy_level="normal",
                uploader_id=creator.id,
                license="ARR",
                published_at=datetime.utcnow(),
            )
            db.add_all([c_unset, c_arr])
            await db.commit()
            return {
                "admin": admin,
                "creator": creator,
                "fan": fan,
                "admin_photos": admin_photos,
                "c_unset": c_unset,
                "c_arr": c_arr,
                "admin_token": create_access_token({"sub": admin.student_id}),
                "creator_token": create_access_token({"sub": creator.student_id}),
            }

    seeded = asyncio.run(_seed())
    from app.api.v1.endpoints import aigc as aigc_ep
    aigc_ep.limiter.reset()
    client = TestClient(app)
    yield {"client": client, "SessionLocal": SessionLocal, **seeded}
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def test_campus_config_studio_presets_and_vlm_remix_anchor(env):
    client = env["client"]
    creator_headers = {"Authorization": f"Bearer {env['creator_token']}"}

    # 1) 公开高校配置
    cfg = client.get("/api/v1/open/campus-config")
    assert cfg.status_code == 200, cfg.text
    cfg_data = cfg.json()
    assert cfg_data["university_name"] == "北京化工大学"
    assert any(l["key"] == "changping_library" for l in cfg_data["landmarks"])

    # 2) AI 创作工坊 2.0 配方接口
    presets = client.get("/api/v1/aigc/studio-presets")
    assert presets.status_code == 200, presets.text
    p_data = presets.json()
    assert len(p_data["landmarks"]) >= 6
    assert len(p_data["art_styles"]) >= 5
    assert len(p_data["licenses"]) >= 4

    # 3) 用昌平曲面图书馆 + 新海诚二次元画风发起生图，确认自动注入 S 形曲面建筑锚点
    with (
        patch("app.services.aigc_generation.generation_enabled", return_value=True),
        patch("app.api.v1.endpoints.aigc.run_generation", return_value=None),
    ):
        g = client.post(
            "/api/v1/aigc/generations",
            headers=creator_headers,
            json={
                "prompt": "樱花飘落",
                "size": "landscape",
                "landmark_key": "changping_library",
                "style_key": "anime_shinkai",
                "season_key": "Spring",
                "light_key": "dusk",
            },
        )
        assert g.status_code == 202, g.text
        composed = g.json()["prompt"]
        assert "S形" in composed or "曲面" in composed
        assert "新海诚" in composed

    # 4) 先激活管理员种子协议 → 再发起 Remix 并确认 VLM 空间构图蓝图被注入
    async def _activate_first():
        async with env["SessionLocal"]() as db:
            await activate_admin_seed_licenses(db)

    asyncio.run(_activate_first())

    fake_vlm = AsyncMock(
        return_value=AIJSONResult(
            data={
                "camera_angle": "低角度广角仰拍",
                "subject_geometry": "S形深红横带曲面图书馆主楼",
                "layout_layers": "前景樱花枝条、中景草坪矮墙、远景曲面幕墙",
                "lighting_mood": "暖金色暮光",
            },
            text="{}",
            provider="openai_compatible",
            model_id="deepseek-v4.1-flash",
        )
    )
    with (
        patch("app.services.aigc_generation.generation_enabled", return_value=True),
        patch("app.api.v1.endpoints.aigc.run_generation", return_value=None),
        patch("app.services.aigc_prompt.chat_json", new=fake_vlm),
    ):
        rm = client.post(
            "/api/v1/aigc/remix",
            headers=creator_headers,
            json={
                "source_photo_id": env["admin_photos"][0].id,
                "style_preset": "watercolor",
            },
        )
        assert rm.status_code == 202, rm.text
        assert "低角度广角仰拍" in rm.json()["prompt"]
        assert "曲面图书馆" in rm.json()["prompt"]


def test_batch_license_launch_activation_and_follower_notify(env):
    client = env["client"]
    creator_headers = {"Authorization": f"Bearer {env['creator_token']}"}

    # 1) 作者一键给未设协议的旧作设 CC-BY-4.0（不覆盖已选 ARR）
    res = client.post(
        "/api/v1/photos/batch-license",
        headers=creator_headers,
        json={"license": "CC-BY-4.0", "only_unset": True},
    )
    assert res.status_code == 200, res.text
    assert res.json()["updated"] == 1

    async def _check_all():
        async with env["SessionLocal"]() as db:
            u1 = await db.get(Photo, env["c_unset"].id)
            u2 = await db.get(Photo, env["c_arr"].id)
            assert u1.license == "CC-BY-4.0"
            assert u2.license == "ARR"

            # 2) 存量激活幂等验证（seed licenses + inaugural challenges + palettes）
            lic1 = await activate_admin_seed_licenses(db)
            assert lic1 == 11
            lic2 = await activate_admin_seed_licenses(db)
            assert lic2 == 0  # 幂等

            ch1 = await ensure_inaugural_challenges(db)
            assert ch1 == 2
            ch2 = await ensure_inaugural_challenges(db)
            assert ch2 == 0  # 幂等

            p_upd, _ = await backfill_palettes_batch(db, limit=20)
            assert p_upd >= 11
            sample = await db.get(Photo, env["admin_photos"][0].id)
            assert isinstance(sample.palette_colors, list) and len(sample.palette_colors) >= 1

            # 3) 关注者上新通知
            sent = await notify_followers_on_photo_approved(db, u1)
            await db.commit()
            assert sent == 1
            notifs = (
                await db.execute(
                    select(Notification).where(Notification.user_id == env["fan"].id)
                )
            ).scalars().all()
            assert any("发布了新作品" in n.title for n in notifs)

    asyncio.run(_check_all())
