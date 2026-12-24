"""上线前后端收口回归：鉴权、并发幂等、IO 与公开响应安全。"""
from __future__ import annotations

import asyncio
import shutil
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Request, UploadFile
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.v1.endpoints import community, profile as profile_api
from app.api.v1.endpoints.open_api import _build_svg_card
from app.api.v1.endpoints.stats import _get_client_ip, _view_cache
from app.core.config import get_settings
from app.core.database import Base, get_db as db_get_db
from app.core.deps import get_db as deps_get_db
from app.core.rate_limit import limiter
from app.core.security import create_access_token
from app.main import app
from app.models.aigc_generation import AIGCGeneration
from app.models.collection import Collection, CollectionPhoto
from app.models.permission import PermissionType, ResourcePermission, ResourceType
from app.models.photo import Photo
from app.models.system_config import ConfigKeys, PortraitVisibility, SystemConfig
from app.models.user import User
from app.services import account_deletion, campus_config, launch_activation


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [(b"x-forwarded-for", b"198.51.100.200")],
            "client": ("203.0.113.10", 12345),
            "server": ("testserver", 80),
            "scheme": "http",
            "query_string": b"",
        }
    )


def _auth(student_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token({'sub': student_id, 'ver': 1})}"}


@pytest.fixture()
def hardening_env(tmp_path: Path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "AI_ENABLED", False)
    monkeypatch.setattr(settings, "MODERATION_ENABLED", False)
    limiter.reset()
    _view_cache.clear()

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'hardening.db'}")
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with SessionLocal() as db:
            db.add_all(
                [
                    User(
                        id="author",
                        student_id="20269001",
                        username="hardening_author",
                        display_name="作者",
                        email="old@example.com",
                        email_verified=True,
                        hashed_password="x",
                        role="user",
                        is_active=True,
                        token_version=1,
                    ),
                    User(
                        id="viewer",
                        student_id="20269002",
                        username="hardening_viewer",
                        display_name="访客",
                        email="viewer@example.com",
                        hashed_password="x",
                        role="user",
                        is_active=True,
                        token_version=1,
                    ),
                    User(
                        id="inactive",
                        student_id="20269003",
                        username="hardening_inactive",
                        hashed_password="x",
                        role="user",
                        is_active=False,
                        token_version=1,
                    ),
                ]
            )
            db.add_all(
                [
                    Photo(
                        id="normal-photo",
                        uploader_id="author",
                        filename="normal.jpg",
                        title="普通作品",
                        original_path="originals/normal.jpg",
                        thumb_path="thumbnails/normal.jpg",
                        status="approved",
                        privacy_level="normal",
                        license="CC0",
                        palette_colors=["#112233", 'red"><script>alert(1)</script>'],
                        width=1200,
                        height=800,
                    ),
                    Photo(
                        id="sensitive-photo",
                        uploader_id="author",
                        filename="portrait.jpg",
                        title="人像作品",
                        original_path="originals/portrait.jpg",
                        thumb_path="thumbnails/portrait.jpg",
                        status="approved",
                        privacy_level="sensitive",
                        category="Portrait",
                        width=1200,
                        height=800,
                    ),
                    Photo(
                        id="pending-photo",
                        uploader_id="author",
                        filename="pending.jpg",
                        title="待审作品",
                        original_path="originals/pending.jpg",
                        thumb_path="thumbnails/pending.jpg",
                        status="pending",
                        privacy_level="normal",
                        width=1200,
                        height=800,
                    ),
                ]
            )
            db.add(
                Collection(
                    id="collection-hardening",
                    slug="hardening-collection",
                    title="加固测试专辑",
                    kind="user",
                    owner_id="author",
                    status="published",
                    visibility="public",
                )
            )
            db.add_all(
                [
                    CollectionPhoto(
                        collection_id="collection-hardening",
                        photo_id="normal-photo",
                        position=0,
                    ),
                    CollectionPhoto(
                        collection_id="collection-hardening",
                        photo_id="sensitive-photo",
                        position=1,
                    ),
                    CollectionPhoto(
                        collection_id="collection-hardening",
                        photo_id="pending-photo",
                        position=2,
                    ),
                ]
            )
            db.add(
                SystemConfig(
                    key=ConfigKeys.PORTRAIT_VISIBILITY,
                    value=PortraitVisibility.AUTHORIZED_ONLY,
                )
            )
            db.add(
                AIGCGeneration(
                    id="generation-hardening",
                    user_id="author",
                    prompt="樱花",
                    size_key="square",
                    status="succeeded",
                    provider="test",
                    model_id="test-model",
                    image_format="png",
                )
            )
            await db.commit()

    asyncio.run(_seed())

    async def _override_db():
        async with SessionLocal() as session:
            yield session

    app.dependency_overrides[db_get_db] = _override_db
    app.dependency_overrides[deps_get_db] = _override_db
    try:
        with TestClient(app) as client:
            yield {"client": client, "SessionLocal": SessionLocal}
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def test_svg_sandbox_headers_and_hex_palette(hardening_env):
    client = hardening_env["client"]
    response = client.get("/api/v1/open/random", params={"format": "svg"})
    assert response.status_code == 200, response.text
    assert response.headers["Content-Security-Policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    )
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert 'fill="#112233"' in response.text
    assert "<script>" not in response.text

    fallback = _build_svg_card(
        title="测试",
        author="作者",
        license_label="CC0",
        palette_colors=["red", "#12345", "url(https://evil.example)"],
        site_url="https://example.com",
    )
    assert 'fill="#e8628c"' in fallback
    assert "evil.example" not in fallback


def test_profile_email_change_resets_verification(hardening_env):
    client = hardening_env["client"]
    headers = _auth("20269001")
    unchanged = client.put(
        "/api/v1/user/profile", headers=headers, json={"display_name": "新昵称"}
    )
    assert unchanged.status_code == 200
    assert unchanged.json()["email_verified"] is True

    changed = client.put(
        "/api/v1/user/profile", headers=headers, json={"email": "new@example.com"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["email"] == "new@example.com"
    assert changed.json()["email_verified"] is False


@pytest.mark.asyncio
async def test_avatar_limit_uses_bounded_read(monkeypatch):
    monkeypatch.setattr(profile_api, "_AVATAR_MAX_BYTES", 16)
    upload = UploadFile(file=BytesIO(b"x"), filename="avatar.png")
    read = AsyncMock(return_value=b"x" * 17)
    monkeypatch.setattr(upload, "read", read)

    with pytest.raises(HTTPException) as exc_info:
        await profile_api.upload_avatar.__wrapped__(
            request=_request(),
            file=upload,
            db=object(),
            current_user=SimpleNamespace(id="user-1"),
        )
    assert exc_info.value.status_code == 400
    read.assert_awaited_once_with(17)


def test_avatar_path_cannot_escape_upload_root(tmp_path, monkeypatch):
    monkeypatch.setattr(profile_api.settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    with pytest.raises(HTTPException) as exc_info:
        profile_api._resolve_avatar_path("../outside.webp")
    assert exc_info.value.status_code == 404


def test_campus_email_domains_normalize_at_prefix(monkeypatch):
    monkeypatch.setattr(
        campus_config,
        "get_campus_config",
        lambda: {"campus_email_domains": ["buct.edu.cn", " @Mail.BUCT.edu.cn "]},
    )
    assert campus_config.get_campus_email_domains() == (
        "@buct.edu.cn",
        "@mail.buct.edu.cn",
    )
    assert profile_api._is_buct_campus_email("student@buct.edu.cn") is True
    assert profile_api._is_buct_campus_email("student@evilbuct.edu.cn") is False


def test_sensitive_community_access_and_explicit_permission(hardening_env):
    client = hardening_env["client"]
    viewer_headers = _auth("20269002")
    assert client.get("/api/v1/photos/sensitive-photo/like").status_code == 404
    assert client.get("/api/v1/photos/sensitive-photo/like", headers=viewer_headers).status_code == 404
    assert client.post("/api/v1/photos/sensitive-photo/like", headers=viewer_headers).status_code == 404
    assert client.get("/api/v1/photos/sensitive-photo/comments", headers=viewer_headers).status_code == 404
    assert client.post(
        "/api/v1/photos/sensitive-photo/comments",
        headers=viewer_headers,
        json={"content": "不应允许"},
    ).status_code == 404
    assert client.get(
        "/api/v1/photos/sensitive-photo/like", headers=_auth("20269001")
    ).status_code == 200

    async def _grant() -> None:
        async with hardening_env["SessionLocal"]() as db:
            db.add(
                ResourcePermission(
                    user_id="viewer",
                    resource_type=ResourceType.CATEGORY,
                    resource_key="Portrait",
                    permission_type=PermissionType.VIEW,
                )
            )
            await db.commit()

    asyncio.run(_grant())
    allowed = client.get("/api/v1/photos/sensitive-photo/like", headers=viewer_headers)
    assert allowed.status_code == 200, allowed.text


def test_photo_collections_hide_sensitive_and_pending(hardening_env):
    client = hardening_env["client"]
    assert client.get("/api/v1/photos/sensitive-photo/collections").json() == {"items": []}
    assert client.get(
        "/api/v1/photos/sensitive-photo/collections", headers=_auth("20269002")
    ).json() == {"items": []}
    assert client.get("/api/v1/photos/pending-photo/collections").json() == {"items": []}
    normal = client.get("/api/v1/photos/normal-photo/collections")
    assert normal.status_code == 200
    assert [item["slug"] for item in normal.json()["items"]] == ["hardening-collection"]


def test_favorite_view_and_report_reject_inaccessible_targets(hardening_env):
    client = hardening_env["client"]
    headers = _auth("20269002")
    for photo_id in ("pending-photo", "sensitive-photo"):
        assert client.post(f"/api/v1/photos/{photo_id}/favorite", headers=headers).status_code == 404
        assert client.get(f"/api/v1/photos/{photo_id}/favorite", headers=headers).status_code == 404
        assert client.post(f"/api/v1/stats/view/{photo_id}", headers=headers).status_code == 404
        report = client.post(
            "/api/v1/reports",
            headers=headers,
            json={
                "target_type": "photo",
                "target_id": photo_id,
                "reason_code": "copyright",
                "reason_text": "不可见对象不应被探测",
            },
        )
        assert report.status_code == 404

    assert client.post("/api/v1/photos/normal-photo/favorite", headers=headers).status_code == 200
    viewed = client.post("/api/v1/stats/view/normal-photo")
    assert viewed.status_code == 200 and viewed.json()["views"] == 1
    report = client.post(
        "/api/v1/reports",
        json={
            "target_type": "photo",
            "target_id": "normal-photo",
            "reason_code": "copyright",
            "reason_text": "公开作品可以正常投诉",
        },
    )
    assert report.status_code == 201, report.text


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def scalar(self):
        return self.value


class _RaceSession:
    """按真实端点的查询顺序模拟另一个事务先提交唯一键冲突。"""

    def __init__(self, results):
        self._results = iter(results)
        self.rolled_back = False
        self.added = []

    def add(self, item) -> None:
        self.added.append(item)

    async def execute(self, _statement):
        return _ScalarResult(next(self._results))

    async def commit(self) -> None:
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    async def rollback(self) -> None:
        self.rolled_back = True


@pytest.mark.asyncio
async def test_like_and_follow_unique_conflicts_are_idempotent(monkeypatch):
    monkeypatch.setattr(community, "notify_user", AsyncMock())
    viewer = User(id="viewer", username="viewer", is_active=True)
    photo = Photo(
        id="race-photo",
        uploader_id="author",
        status="approved",
        privacy_level="normal",
    )
    like_db = _RaceSession([photo, None, None, "existing-like", 1])
    liked = await community.like_photo.__wrapped__(
        photo_id=photo.id,
        request=_request(),
        db=like_db,
        current_user=viewer,
    )
    assert like_db.rolled_back is True
    assert liked.liked is True and liked.likes_count == 1

    creator = User(id="creator", username="creator", is_active=True)
    follow_db = _RaceSession([creator, None, "existing-follow", 3, 2])
    followed = await community.follow_creator.__wrapped__(
        username="creator",
        request=_request(),
        db=follow_db,
        current_user=viewer,
    )
    assert follow_db.rolled_back is True
    assert followed.following is True
    assert followed.followers_count == 3 and followed.following_count == 2


def test_account_deletion_commits_before_threaded_file_cleanup(hardening_env, monkeypatch):
    events: list[str] = []
    original_commit = AsyncSession.commit

    async def _commit_spy(session):
        events.append("commit")
        await original_commit(session)

    async def _threadpool_spy(func, *args, **kwargs):
        events.append("threadpool")
        return func(*args, **kwargs)

    class _Storage:
        def delete_many(self, paths):
            events.append("delete_many")
            return len(paths)

    def _remove_generation(generation_id: str) -> int:
        events.append(f"remove_generation:{generation_id}")
        return 1

    monkeypatch.setattr(AsyncSession, "commit", _commit_spy)
    monkeypatch.setattr(account_deletion, "run_in_threadpool", _threadpool_spy)
    monkeypatch.setattr(account_deletion, "_remove_generation_files", _remove_generation)

    async def _delete() -> dict[str, int]:
        async with hardening_env["SessionLocal"]() as db:
            user = await db.get(User, "author")
            return await account_deletion.delete_account(db, user, storage=_Storage())

    stats = asyncio.run(_delete())
    assert events == [
        "commit",
        "threadpool",
        "delete_many",
        "remove_generation:generation-hardening",
    ]
    assert stats["photos"] == 3
    assert stats["generation_files"] == 1


@pytest.mark.asyncio
async def test_startup_activation_lock_uses_dedicated_connection(monkeypatch):
    events = []

    class LockConnection:
        async def scalar(self, _statement, params):
            events.append(("lock", params["key"]))
            return True

        async def execute(self, _statement, params):
            events.append(("unlock", params["key"]))

        async def commit(self):
            events.append("unlock_commit")

    class LockContext:
        async def __aenter__(self):
            events.append("lock_connect")
            return LockConnection()

        async def __aexit__(self, *_args):
            events.append("lock_close")

    class BusinessSession:
        async def __aenter__(self):
            events.append("business_enter")
            return self

        async def __aexit__(self, *_args):
            events.append("business_exit")

    async def fake_licenses(_db):
        events.append("licenses")
        return 0

    async def fake_challenges(_db):
        events.append("challenges")
        return 0

    async def fake_backfill(_db, *, limit):
        assert limit == 30
        return 0, 0

    monkeypatch.setattr(launch_activation.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(
        launch_activation,
        "engine",
        SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql"),
            connect=LockContext,
        ),
    )
    monkeypatch.setattr(launch_activation, "AsyncSessionLocal", BusinessSession)
    monkeypatch.setattr(launch_activation, "activate_admin_seed_licenses", fake_licenses)
    monkeypatch.setattr(launch_activation, "ensure_inaugural_challenges", fake_challenges)
    monkeypatch.setattr(launch_activation, "backfill_palettes_batch", fake_backfill)

    await launch_activation.run_startup_activation_background()

    assert events[:2] == ["lock_connect", ("lock", launch_activation._ACTIVATION_LOCK_KEY)]
    assert events[-3:] == [
        ("unlock", launch_activation._ACTIVATION_LOCK_KEY),
        "unlock_commit",
        "lock_close",
    ]
    assert events.index("licenses") < events.index(("unlock", launch_activation._ACTIVATION_LOCK_KEY))
    assert "business_enter" in events and "business_exit" in events


def test_palette_read_failure_remains_retryable(hardening_env, monkeypatch):
    class _UnavailableStorage:
        def read_bytes(self, _key):
            raise OSError("temporary storage failure")

    monkeypatch.setattr(launch_activation, "get_storage", lambda: _UnavailableStorage())

    async def _run() -> None:
        async with hardening_env["SessionLocal"]() as db:
            updated, skipped = await launch_activation.backfill_palettes_batch(db)
            assert (updated, skipped) == (0, 1)
            photo = await db.get(Photo, "sensitive-photo")
            assert photo.palette_colors is None

    asyncio.run(_run())


@pytest.mark.asyncio
async def test_stage_upload_suffix_and_chunked_size_limit(tmp_path, monkeypatch):
    from app.services import storage as storage_service

    monkeypatch.setattr(storage_service.settings, "MAX_UPLOAD_SIZE", 4)
    directories = iter([tmp_path / "staged-ok", tmp_path / "staged-too-big"])

    def _mkdtemp(prefix: str) -> str:
        directory = next(directories)
        directory.mkdir()
        return str(directory)

    monkeypatch.setattr(storage_service.tempfile, "mkdtemp", _mkdtemp)
    staged = await storage_service.stage_photo_upload(
        UploadFile(file=BytesIO(b"abc"), filename="vector.svg")
    )
    _, staged_path, _, extension = staged
    assert extension == ".bin"
    assert Path(staged_path).read_bytes() == b"abc"
    shutil.rmtree(Path(staged_path).parent)

    with pytest.raises(HTTPException) as exc_info:
        await storage_service.stage_photo_upload(
            UploadFile(file=BytesIO(b"12345"), filename="photo.png")
        )
    assert exc_info.value.status_code == 413
    assert not (tmp_path / "staged-too-big").exists()


def test_client_ip_ignores_spoofed_forwarded_header():
    assert _get_client_ip(_request()) == "203.0.113.10"


def test_tag_limit_bounds_and_inactive_collection_access(hardening_env):
    client = hardening_env["client"]
    assert client.get("/api/v1/tags/public", params={"limit": 0}).status_code == 422
    assert client.get("/api/v1/tags/public", params={"limit": 101}).status_code == 422
    assert client.get("/api/v1/tags/public", params={"limit": 100}).status_code == 200
    inactive = client.get("/api/v1/collections/mine", headers=_auth("20269003"))
    assert inactive.status_code == 400


def test_image_decode_pixel_ceiling():
    import app.services.image_processing  # noqa: F401

    assert Image.MAX_IMAGE_PIXELS == 80_000_000
