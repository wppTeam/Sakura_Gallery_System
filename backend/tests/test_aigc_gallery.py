"""公开 AIGC 作品频道的筛选、提示词与隐私边界测试。"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import deps
from app.core.database import Base
from app.core.security import create_access_token, get_password_hash
from app.main import app
from app.models import Photo, User


@pytest.fixture
def aigc_gallery_client(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'aigc-gallery.db').as_posix()}", future=True
    )
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def init_database() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            owner = User(
                id="aigc-gallery-owner",
                student_id="20260031",
                email="gallery-owner@buct.edu.cn",
                username="gallery_owner",
                display_name="生成作者",
                hashed_password=get_password_hash("password123"),
                role="user",
                is_active=True,
            )
            privileged = User(
                id="aigc-gallery-privileged",
                student_id="20260032",
                email="gallery-viewer@buct.edu.cn",
                username="gallery_viewer",
                display_name="白名单访客",
                hashed_password=get_password_hash("password123"),
                role="user",
                is_active=True,
                sensitive_access=True,
            )
            session.add_all([owner, privileged])

            def work(
                work_id: str,
                *,
                is_aigc: bool,
                status: str = "approved",
                privacy_level: str = "normal",
                prompt: str | None = None,
                prompt_public: bool = False,
            ) -> Photo:
                return Photo(
                    id=work_id,
                    uploader_id=owner.id,
                    filename=f"{work_id}.jpg",
                    title=work_id,
                    original_path=f"originals/{work_id}.jpg",
                    thumb_path=f"thumbnails/{work_id}.jpg",
                    width=1200,
                    height=800,
                    status=status,
                    processing_status="completed",
                    privacy_level=privacy_level,
                    is_aigc=is_aigc,
                    aigc_label="AI 生成" if is_aigc else None,
                    aigc_meta=(
                        {
                            "model": "qwen-image-3.0-pro",
                            "provider": "阿里云百炼",
                            "prompt": prompt,
                            "prompt_public": prompt_public,
                            "consent_confirmed": True,
                        }
                        if is_aigc
                        else None
                    ),
                )

            session.add_all(
                [
                    work(
                        "aigc-public",
                        is_aigc=True,
                        prompt="樱花树下，春天的校园，柔光",
                        prompt_public=True,
                    ),
                    work(
                        "aigc-private",
                        is_aigc=True,
                        prompt="不应出现在公开响应里的私有提示词",
                    ),
                    work(
                        "aigc-sensitive",
                        is_aigc=True,
                        privacy_level="sensitive",
                        prompt="人像作品公开提示词",
                        prompt_public=True,
                    ),
                    work("aigc-pending", is_aigc=True, status="pending"),
                    work("aigc-rejected", is_aigc=True, status="rejected"),
                    work("plain-photo", is_aigc=False),
                ]
            )
            await session.commit()

    asyncio.run(init_database())

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[deps.get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()
        asyncio.run(engine.dispose())


def _public_ids(client: TestClient, query: str, token: str | None = None) -> set[str]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = client.get(f"/api/v1/photos/public?limit=100&{query}", headers=headers)
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["items"]}


def test_aigc_filter_only_returns_approved_non_sensitive_aigc(aigc_gallery_client):
    assert _public_ids(aigc_gallery_client, "kind=aigc") == {
        "aigc-public",
        "aigc-private",
    }


def test_photo_filter_excludes_aigc(aigc_gallery_client):
    assert _public_ids(aigc_gallery_client, "kind=photo") == {"plain-photo"}
    invalid = aigc_gallery_client.get("/api/v1/photos/public?kind=unknown")
    assert invalid.status_code == 422


def test_aigc_list_exposes_model_and_only_public_prompts(aigc_gallery_client):
    response = aigc_gallery_client.get("/api/v1/photos/public?kind=aigc&limit=100")
    assert response.status_code == 200
    assert response.json()["total"] == 2
    items = {item["id"]: item for item in response.json()["items"]}

    public = items["aigc-public"]
    assert public["aigc_label"] == "AI 生成"
    assert public["aigc_meta"]["model"] == "qwen-image-3.0-pro"
    assert public["aigc_meta"]["provider"] == "阿里云百炼"
    assert public["aigc_meta"]["prompt"] == "樱花树下，春天的校园，柔光"
    assert "prompt_public" not in public["aigc_meta"]
    assert "consent_confirmed" not in public["aigc_meta"]

    assert "prompt" not in items["aigc-private"]["aigc_meta"]
    assert "不应出现在公开响应里的私有提示词" not in response.text


def test_aigc_filter_keeps_sensitive_out_for_whitelisted_user(aigc_gallery_client):
    token = create_access_token({"sub": "20260032"})

    assert "aigc-sensitive" in _public_ids(aigc_gallery_client, "", token)
    assert "aigc-sensitive" not in _public_ids(
        aigc_gallery_client, "kind=aigc&include_sensitive=true", token
    )

    anonymous = aigc_gallery_client.get("/api/v1/photos/public/aigc-sensitive")
    assert anonymous.status_code == 404
    detail = aigc_gallery_client.get(
        "/api/v1/photos/public/aigc-sensitive",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert detail.status_code == 200
    assert detail.json()["is_redacted"] is False
