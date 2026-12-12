"""v1.2 开源协议、下载计数、5 色调色板、轻量社区（赞/评/关/快捷收入专辑）、北化邮箱认证与开源随机一图 API 测试。"""
from __future__ import annotations

import asyncio
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import Base, get_db as db_get_db
from app.core.deps import get_db as deps_get_db
from app.core.security import create_access_token, get_password_hash
from app.main import app
from app.models.collection import Collection
from app.models.photo import Photo
from app.models.user import User
from app.services.licenses import is_open_license, normalize_license
from app.services.spectrum import extract_palette_colors


def _colorful_jpeg_bytes(size=(640, 480)) -> bytes:
    im = Image.new("RGB", size, (232, 98, 140))
    draw = ImageDraw.Draw(im)
    draw.rectangle([0, 0, size[0] // 2, size[1] // 2], fill=(91, 143, 192))
    draw.rectangle([size[0] // 2, 0, size[0], size[1] // 2], fill=(79, 143, 106))
    draw.rectangle([0, size[1] // 2, size[0] // 2, size[1]], fill=(217, 154, 61))
    buf = BytesIO()
    im.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


@pytest.fixture()
def v12_client(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "DEBUG", True)
    monkeypatch.setattr(settings, "EMAIL_ENABLED", False)

    db_file = tmp_path / "v12.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    SessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _init():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with SessionLocal() as session:
            author = User(
                id="author-1",
                student_id="20240001",
                email="author@example.com",
                username="sakura_author",
                display_name="樱花作者",
                hashed_password=get_password_hash("Password123"),
                role="user",
                is_active=True,
            )
            viewer = User(
                id="viewer-1",
                student_id="20240002",
                email="viewer@example.com",
                username="sakura_viewer",
                display_name="看图同学",
                hashed_password=get_password_hash("Password123"),
                role="user",
                is_active=True,
            )
            session.add_all([author, viewer])
            await session.commit()

    asyncio.run(_init())

    async def _override_db():
        async with SessionLocal() as session:
            yield session

    app.dependency_overrides[db_get_db] = _override_db
    app.dependency_overrides[deps_get_db] = _override_db
    try:
        with TestClient(app) as client:
            yield client, {
                "author_token": create_access_token({"sub": "20240001"}),
                "viewer_token": create_access_token({"sub": "20240002"}),
                "session_maker": SessionLocal,
            }
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_license_normalization_and_palette_extraction(tmp_path):
    assert normalize_license("cc-by-4.0") == "CC-BY-4.0"
    assert normalize_license("CC0") == "CC0"
    assert is_open_license("CC-BY-4.0") is True
    assert is_open_license("ARR") is False
    with pytest.raises(ValueError):
        normalize_license("FAKE-LICENSE")

    img_path = tmp_path / "colorful.jpg"
    img_path.write_bytes(_colorful_jpeg_bytes())
    colors = extract_palette_colors(img_path, count=5)
    assert 3 <= len(colors) <= 5
    assert all(c.startswith("#") and len(c) == 7 for c in colors)


def test_upload_license_palette_downloads_and_open_random_api(v12_client):
    client, ctx = v12_client

    # 1. 协议列表端点
    lic_res = client.get("/api/v1/photos/licenses")
    assert lic_res.status_code == 200
    assert any(item["code"] == "CC-BY-4.0" for item in lic_res.json()["items"])

    # 2. 上传带 CC-BY-4.0 协议的作品，自动提取 5 色调色板
    up = client.post(
        "/api/v1/photos/upload",
        headers=_auth(ctx["author_token"]),
        files={"file": ("spring.jpg", _colorful_jpeg_bytes(), "image/jpeg")},
        data={
            "title": "春樱校园",
            "season": "Spring",
            "enable_ai": "false",
            "aigc_declared": "false",
            "license": "CC-BY-4.0",
        },
    )
    assert up.status_code == 201, up.text
    photo_id = up.json()["id"]

    # 模拟过审
    async def _approve():
        async with ctx["session_maker"]() as s:
            photo = await s.get(Photo, photo_id)
            photo.status = "approved"
            await s.commit()
    asyncio.run(_approve())

    # 3. 公开详情返回 license / license_info / palette_colors / downloads=0
    detail = client.get(f"/api/v1/photos/public/{photo_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["license"] == "CC-BY-4.0"
    assert body["license_info"]["is_open"] is True
    assert len(body["palette_colors"]) >= 3
    assert body["downloads"] == 0

    # 4. 下载两次，验证 downloads 原子自增
    assert client.get(f"/api/v1/photos/{photo_id}/download").status_code == 200
    assert client.get(f"/api/v1/photos/{photo_id}/download").status_code == 200
    detail2 = client.get(f"/api/v1/photos/public/{photo_id}")
    assert detail2.json()["downloads"] == 2

    # 5. 按 open_only=true 筛选公开列表
    pub = client.get("/api/v1/photos/public", params={"open_only": "true"})
    assert pub.status_code == 200
    assert any(item["id"] == photo_id for item in pub.json()["items"])

    # 6. A3 开源随机一图 API（JSON / redirect / SVG / stats）
    rnd = client.get("/api/v1/open/random", params={"format": "json"})
    assert rnd.status_code == 200
    rnd_json = rnd.json()
    assert rnd_json["id"] == photo_id
    assert rnd_json["license"] == "CC-BY-4.0"
    assert "CC BY 4.0" in rnd_json["attribution_text"]

    rnd_redir = client.get("/api/v1/open/random", params={"format": "redirect"}, follow_redirects=False)
    assert rnd_redir.status_code == 302

    rnd_svg = client.get("/api/v1/open/random", params={"format": "svg"})
    assert rnd_svg.status_code == 200
    assert "image/svg+xml" in rnd_svg.headers["content-type"]
    assert "<svg" in rnd_svg.text

    stats = client.get("/api/v1/open/stats")
    assert stats.status_code == 200
    assert stats.json()["open_cc_works"] == 1
    assert stats.json()["total_downloads"] == 2


def test_community_likes_comments_follows_quick_collection_and_buct_verify(v12_client):
    client, ctx = v12_client

    # 先种一张公开作品
    up = client.post(
        "/api/v1/photos/upload",
        headers=_auth(ctx["author_token"]),
        files={"file": ("campus.jpg", _colorful_jpeg_bytes(), "image/jpeg")},
        data={"title": "镜湖书柳", "enable_ai": "false", "aigc_declared": "false", "license": "CC0"},
    )
    photo_id = up.json()["id"]

    async def _approve_and_collection():
        async with ctx["session_maker"]() as s:
            photo = await s.get(Photo, photo_id)
            photo.status = "approved"
            col = Collection(
                id="col-viewer-1",
                slug="u-viewer-col",
                title="我喜欢的校园",
                kind="user",
                owner_id="viewer-1",
                status="published",
                visibility="public",
            )
            s.add(col)
            await s.commit()
    asyncio.run(_approve_and_collection())

    # 1. 点赞 + 幂等 + 取消点赞
    like1 = client.post(f"/api/v1/photos/{photo_id}/like", headers=_auth(ctx["viewer_token"]))
    assert like1.status_code == 200 and like1.json() == {"liked": True, "likes_count": 1}
    like2 = client.post(f"/api/v1/photos/{photo_id}/like", headers=_auth(ctx["viewer_token"]))
    assert like2.json()["likes_count"] == 1
    unlike = client.delete(f"/api/v1/photos/{photo_id}/like", headers=_auth(ctx["viewer_token"]))
    assert unlike.status_code == 200 and unlike.json() == {"liked": False, "likes_count": 0}

    # 2. 评论 + 回复 + 列表不含隐私字段 + 删除
    c1 = client.post(
        f"/api/v1/photos/{photo_id}/comments",
        headers=_auth(ctx["viewer_token"]),
        json={"content": "这张光线太温柔了！"},
    )
    assert c1.status_code == 201
    c1_id = c1.json()["id"]
    assert "student_id" not in c1.json()["author"]

    c2 = client.post(
        f"/api/v1/photos/{photo_id}/comments",
        headers=_auth(ctx["author_token"]),
        json={"content": "谢谢喜欢～", "parent_id": c1_id},
    )
    assert c2.status_code == 201 and c2.json()["parent_id"] == c1_id

    clist = client.get(f"/api/v1/photos/{photo_id}/comments")
    assert clist.status_code == 200 and clist.json()["total"] == 2

    del_res = client.delete(
        f"/api/v1/photos/{photo_id}/comments/{c1_id}",
        headers=_auth(ctx["viewer_token"]),
    )
    assert del_res.status_code == 204

    # 3. 关注创作者 + 创作者主页计数
    f_self = client.post("/api/v1/creators/sakura_author/follow", headers=_auth(ctx["author_token"]))
    assert f_self.status_code == 400
    f_ok = client.post("/api/v1/creators/sakura_author/follow", headers=_auth(ctx["viewer_token"]))
    assert f_ok.status_code == 200 and f_ok.json()["following"] is True and f_ok.json()["followers_count"] == 1

    # 4. 快捷收入我的专辑
    add1 = client.post(
        f"/api/v1/collections/col-viewer-1/photos/{photo_id}",
        headers=_auth(ctx["viewer_token"]),
    )
    assert add1.status_code == 200 and add1.json()["added"] is True
    add2 = client.post(
        f"/api/v1/collections/col-viewer-1/photos/{photo_id}",
        headers=_auth(ctx["viewer_token"]),
    )
    assert add2.status_code == 200 and add2.json()["added"] is False

    # 5. 北化校园邮箱认证徽章
    bad_domain = client.post(
        "/api/v1/user/buct-verify/send-code",
        headers=_auth(ctx["author_token"]),
        json={"campus_email": "someone@gmail.com"},
    )
    assert bad_domain.status_code == 400

    send_ok = client.post(
        "/api/v1/user/buct-verify/send-code",
        headers=_auth(ctx["author_token"]),
        json={"campus_email": "20240001@buct.edu.cn"},
    )
    assert send_ok.status_code == 200
    code = send_ok.json()["dev_code"]

    confirm_ok = client.post(
        "/api/v1/user/buct-verify/confirm",
        headers=_auth(ctx["author_token"]),
        json={"campus_email": "20240001@buct.edu.cn", "code": code},
    )
    assert confirm_ok.status_code == 200 and confirm_ok.json()["buct_verified"] is True

    # 创作者主页与作品详情立刻体现 buct_verified=True
    creator_res = client.get("/api/v1/creators/sakura_author")
    assert creator_res.status_code == 200
    assert creator_res.json()["profile"]["buct_verified"] is True
    assert creator_res.json()["profile"]["followers_count"] == 1
