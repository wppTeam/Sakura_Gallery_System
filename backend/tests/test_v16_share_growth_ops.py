"""v1.6 分享卡可见性、匿名归因、征集和校园初始化回归。"""
import asyncio
from base64 import b64decode
from io import BytesIO
from pathlib import Path
import re
import runpy
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main
from app.core import deps
from app.core.config import get_settings
from app.core.database import Base
from app.models.collection import Collection, CollectionPhoto
from app.models.moderation import ModerationReview
from app.models.photo import Photo
from app.models.share_stats import ShareDaily
from app.models.user import User
from app.services import share_render, storage
from app.services.aigc_labeling import has_aigc_xmp
from scripts.seed_campus_picks import VERIFIED_IDS, seed

ROOT = Path(__file__).resolve().parents[2]
API = "/api/v1"
SHARE = API + "/share"


def photo(pid, **kw):
    return Photo(id=pid, uploader_id="owner", filename="hidden-name.jpg", **kw)


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "SITE_BASE_URL", "https://example.test")
    monkeypatch.setattr(cfg, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(cfg, "STORAGE_BACKEND", "local")
    storage.get_storage.cache_clear()
    Image.new("RGB", (180, 360), "#435685").save(tmp_path / "photo.jpg")
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/share.db")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(main, "AsyncSessionLocal", sessions)
    owner = User(id="owner", student_id="20261234", username="artist", display_name="花瓣",
                 full_name="private-name", email="user@example.test", role="admin",
                 is_active=True, hashed_password="x")

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions.begin() as db:
            db.add(owner)
            db.add_all([
                photo("public", status="approved", title='<img src="test">樱花', is_aigc=True,
                      aigc_meta={"prompt": "private-prompt", "prompt_public": False},
                      author="private-name", license="CC-BY-4.0", original_path="photo.jpg",
                      width=180, height=360, palette_colors=["#abcdef", "bad"],
                      exif_data={"Artist": "private-name", "GPS": "private-location", "Model": "A1",
                                 "_variants": {"640": {"width": 320, "height": 640}},
                                 "_spectrum": {"palette": "pink"}}),
                photo("other", status="approved", title="其他作品", original_path="photo.jpg"),
                photo("hidden", status="approved", privacy_level="sensitive", license="CC0"),
                photo("pending", status="pending", license="CC0"),
                photo("hold", status="pending"),
                photo("sensitive-pending", status="pending", privacy_level="sensitive"),
                Collection(id="contest", kind="challenge", slug="spring", title="春天"),
                Collection(id="album", slug="picks", title="精选", cover_photo_id="public"),
                Collection(slug="draft", title="草稿", status="draft"),
                Collection(slug="empty", title="空集"),
            ])
            await db.flush()
            for cid in ("album", "contest"):
                for i, pid in enumerate(("hidden", "pending", "other", "public")):
                    db.add(CollectionPhoto(collection_id=cid, photo_id=pid, position=i))
            for pid in ("pending", "sensitive-pending", "hold", "public"):
                db.add(ModerationReview(photo_id=pid, final_decision="hold" if pid == "hold" else None))

    async def database():
        async with sessions() as db:
            yield db

    asyncio.run(setup())
    app = main.app
    app.dependency_overrides[deps.get_db] = database
    try:
        with TestClient(app) as client:
            yield client, sessions, owner
    finally:
        app.dependency_overrides.clear()
        storage.get_storage.cache_clear()
        asyncio.run(engine.dispose())


def card_url(client, path):
    page = client.get(SHARE + "/entry/" + path, headers={"User-Agent": "MicroMessenger/8.0"})
    assert page.status_code == 200
    assert 'src="/share-entry.js"' in page.text and 'name="twitter:card"' in page.text
    image = re.search(r'property="og:image" content="([^"]+)"', page.text)[1]
    assert "/share-images/" in image
    return urlsplit(image).path.replace("/share-images/", SHARE + "/image/")


def test_canvas_label_round_trip(env):
    client, _, _ = env
    path = SHARE + "/assets/photo/"
    assert "canvas_label" not in client.get(path + "public").json()
    assert "canvas_label" not in client.get(path + "other?canvas=true").json()
    labels = client.get(path + "public?canvas=true").json()["canvas_label"]
    for fmt, offset in (("jpeg", 2), ("png", 33)):
        buf = BytesIO()
        Image.new("RGB", (12, 18), "pink").save(buf, format=fmt)
        raw = buf.getvalue()
        segment = b64decode(labels[fmt])
        assert b"<sakura:WorkID>public</sakura:WorkID>" in segment and b"private-" not in segment
        with Image.open(BytesIO(raw[:offset] + segment + raw[offset:])) as image:
            image.load()
            assert image.size == (12, 18)
            assert b"<sakura:IsAIGC>true" in image.info["xmp"]


def test_anonymous_citation_download_and_public_identity(env):
    client, sessions, _ = env

    async def seed_download():
        async with sessions.begin() as db:
            db.add(photo("ai-export", status="approved", is_aigc=True, license="CC0",
                         original_path="photo.jpg", mime_type="image/jpeg"))

    asyncio.run(seed_download())
    response = client.get(API + "/photos/ai-export/download", headers={"Origin": get_settings().ALLOWED_ORIGINS[0]})
    assert response.status_code == 200
    assert response.headers["X-AIGC-Implicit-Label"] == "xmp"
    assert "hidden-name" not in response.headers["Content-Disposition"]
    assert "x-aigc-implicit-label" in response.headers["access-control-expose-headers"].lower()
    assert has_aigc_xmp(response.content) and b"private-" not in response.content
    for scope in ("campus", "all", "picks"):
        feed = client.get(API + "/photos/public", params={"scope": scope})
        assert feed.status_code == 200
        assert "private-" not in feed.text and "hidden-name.jpg" not in feed.text
        assert all(item["author"] == "花瓣" and not item["original_path"] for item in feed.json()["items"])
    for query in ("skip=-1", "limit=-1", "limit=0"):
        assert client.get(API + "/photos/public?" + query).status_code == 422
    bad = client.get(SHARE + "/image/missing")
    assert bad.status_code == 404 and bad.headers["cache-control"] == "no-store"


def test_share_entry_and_assets(env):
    client, _, _ = env
    for kind, path in (
        ("home", "/"), ("spectrum", "/spectrum"), ("challenges", "/challenges"),
        ("open-api", "/open-api"), ("photo/public", "/photo/public"),
        ("collection/picks", "/collections/picks"), ("challenge/spring", "/challenges/spring"),
        ("creator/artist", "/u/artist"),
    ):
        html = client.get(SHARE + "/entry/" + kind).text
        assert f'name="sakura-redirect" content="{path}"' in html
        assert "<img" not in html and "private-" not in html and "20261234" not in html
    assert "/brand/og-share.jpg" in client.get(SHARE + "/entry/collection/empty").text
    for target in ("collection/draft", "photo/pending", "photo/hidden", "creator/missing"):
        for route in ("entry", "assets"):
            assert client.get(f"{SHARE}/{route}/{target}").status_code == 404
    response = client.get(SHARE + "/assets/collection/picks")
    assert "private-" not in response.text and "20261234" not in response.text
    items = response.json()["items"]
    assert [p["id"] for p in items] == ["public", "other"]
    assert items[0]["author"] == "花瓣" and items[0]["exif_data"] == {"Model": "A1"}
    assert items[0]["is_aigc"] and items[0]["license_url"].startswith("https://creativecommons.org/")
    assert items[0]["variants"]["640"]["width"] == 320
    assert len(items[0]["palette_colors"]) == 5
    assert items[0]["can_export"] and not items[1]["can_export"]
    assert client.get(SHARE + "/assets/photo/public,hidden").status_code == 404
    assert len(client.get(SHARE + "/assets/photo/other,public").json()["items"]) == 2
    sitemap = client.get("/sitemap.xml").text
    assert "/challenges/spring" in sitemap and "/collections/spring" not in sitemap


@pytest.mark.parametrize("change", [{"privacy_level": "sensitive"}, {"status": "rejected"}])
def test_og_image_revocation(env, tmp_path, change):
    client, sessions, _ = env
    paths = [card_url(client, kind) for kind in ("photo/public", "collection/picks")]
    for path in paths:
        r = client.get(path)
        assert r.status_code == 200 and Image.open(BytesIO(r.content)).size == (1200, 630)
        assert has_aigc_xmp(r.content) and b"private-" not in r.content
        assert client.get(path).content == r.content
        assert client.get(path.rsplit("/", 1)[0] + "/wrong.jpg").status_code == 404
    assert len(list((tmp_path / "share_cards").glob("*.jpg"))) == 2

    async def revoke():
        async with sessions.begin() as db:
            await db.execute(update(Photo).where(Photo.id == "public").values(**change))

    asyncio.run(revoke())
    for path in paths:
        revoked = client.get(path)
        assert revoked.status_code == 404 and revoked.headers["cache-control"] == "no-store"
    assert card_url(client, "collection/picks") != paths[1]


def test_missing_image_and_optional_qr(env, tmp_path, monkeypatch):
    client, _, _ = env
    monkeypatch.setattr(share_render, "segno", None)
    assert client.get(card_url(client, "photo/other")).status_code == 200
    (tmp_path / "photo.jpg").unlink()
    assert client.get(card_url(client, "photo/public")).status_code == 404


def test_share_stats_atomic_privacy(env):
    client, _, owner = env
    endpoint = API + "/stats/share"
    admin = API + "/admin/stats/share"
    event = dict(source="wechat", medium="social", campaign="spring", content="hero",
                 target_kind="challenge", event="landing")
    for _ in range(2):
        assert client.post(endpoint, json={"events": [event, event]}).status_code == 204
    for invalid in ({"ip": "127.0.0.1"}, {"user_id": "123"}, {"photo_id": "abc"},
                    {"source": "private"}, {"medium": "unknown-medium"}, {"event": "unknown"},
                    {"target_kind": "email"}, {"campaign": "https://example.test"},
                    {"content": VERIFIED_IDS[0]}):
        assert client.post(endpoint, json={"events": [event | invalid]}).status_code == 422
    assert client.post(endpoint, json={"events": [event] * 9}).status_code == 422
    assert set(ShareDaily.__table__.columns.keys()) == set(event) | {"day_cn", "n"}
    assert client.get(admin).status_code in (401, 403)
    main.app.dependency_overrides[deps.get_current_active_user] = lambda: owner
    owner.role = "user"
    assert client.get(admin).status_code == 403
    owner.role = "auditor"
    result = client.get(admin).json()
    assert result["totals"]["landing"] == result["items"][0]["landing"] == 4


def test_daily_open(env):
    client, _, _ = env
    url = API + "/open/random?cadence=daily"
    r = client.get(url, headers={"Origin": "https://blog.test"})
    assert r.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in r.headers
    data = r.json()
    assert data["id"] == client.get(url).json()["id"] == "public"
    assert client.get(url + "&palette=pink&aspect=portrait").json()["id"] == "public"
    assert data["is_aigc"] and data["aigc_label"] == "AI 生成"
    assert data["palette_colors"] == ["#abcdef"]
    assert "AI 生成" in client.get(url + "&format=svg").text
    assert "花瓣" in data["attribution_text"] and "private-" not in r.text


def test_queue_and_challenge(env):
    client, sessions, owner = env
    main.app.dependency_overrides[deps.get_current_active_user] = lambda: owner
    queue = API + "/admin/moderation/queue?actionable=true&limit=1"
    assert client.get(queue).json()["total"] == 2
    for level, pid in (("normal", "pending"), ("sensitive", "sensitive-pending")):
        data = client.get(queue + "&privacy_level=" + level).json()
        assert data["total"] == 1 and data["items"][0]["photo_id"] == pid
    promotion = client.post(API + "/admin/challenges/spring/promote/pending")
    assert promotion.status_code == 400 and "审核队列" in promotion.text

    async def populate():
        async with sessions.begin() as db:
            assert (await db.get(Photo, "pending")).status == "pending"
            for i in range(103):
                db.add(photo(f"entry{i}", status="approved"))
                db.add(CollectionPhoto(collection_id="contest", photo_id=f"entry{i}"))

    asyncio.run(populate())
    response = client.get(API + "/challenges/spring?skip=100&limit=7").json()
    assert response["entry_count"] == 105 and len(response["entries"]) == 5


def test_seed_campus_idempotent(env):
    _, sessions, _ = env

    async def check():
        async with sessions.begin() as db:
            db.add_all(photo(pid, status="approved") for pid in VERIFIED_IDS)
            for pid, title in (("yes", "二教玉兰"), ("no", "校园火车"), ("unrelated", "海边")):
                db.add(photo(pid, status="approved", campus="昌平校区", title=title))
            await db.flush()
            assert await seed(db) == (16, 12)
            assert not await db.scalar(select(Collection.id).where(Collection.slug == "campus-picks"))
            for _ in range(2):
                assert await seed(db, apply=True, include_campus_tagged=True) == (17, 12)
                await db.flush()
            for slug, ids in (("campus-picks", VERIFIED_IDS[:12]), ("campus-real", (*VERIFIED_IDS, "yes"))):
                col = await db.scalar(select(Collection).where(Collection.slug == slug))
                assert col.cover_photo_id in VERIFIED_IDS
                result = await db.scalars(select(CollectionPhoto.photo_id).where(
                    CollectionPhoto.collection_id == col.id).order_by(CollectionPhoto.position))
                assert tuple(result) == ids

    asyncio.run(check())


def test_nas_month(monkeypatch):
    monkeypatch.chdir(ROOT / "backend")
    month = runpy.run_path(str(ROOT / "scripts/upload_nas_selection.py"))["_month_num"]
    assert [month(s) for s in ("2025-02", "02", "2月", "2024-12", "2025")] == [2, 2, 2, 12, 9]


def test_nginx_share_routes():
    for name in ("aliyun-edge-vhost", "nginx.prod"):
        conf = (ROOT / f"deploy/{name}.conf").read_text()
        ua_map = conf.split("map $http_user_agent $sakura_share_bot")[1].split("}")[0].lower()
        assert "micromessenger" not in ua_map and "wechat" not in ua_map and "twitterbot" in ua_map
        assert "location ^~ /s/" in conf and "location ^~ /share-images/" in conf
        assert "/api/v1/share/entry/$1 last" in conf and "/api/v1/share/image/$1 last" in conf
