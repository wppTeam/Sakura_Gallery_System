"""hybrid 存储路由测试：热本地 / 冷 S3，persist 拆写不双写。"""

import os
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.services import storage as st


@pytest.fixture()
def hybrid_env(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "hybrid")
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "S3_ENDPOINT", "http://minio.invalid")
    monkeypatch.setattr(settings, "S3_BUCKET", "test-bucket")
    monkeypatch.setattr(settings, "S3_ACCESS_KEY", "ak")
    monkeypatch.setattr(settings, "S3_SECRET_KEY", "sk")
    st.get_storage.cache_clear()
    backend = st.HybridStorageBackend()

    uploaded = {}

    class FakeClient:
        def upload_file(self, path, bucket, key, ExtraArgs=None):
            uploaded[key] = Path(path).read_bytes()

        def delete_object(self, Bucket=None, Key=None):
            uploaded.pop(Key, None)

        def delete_objects(self, Bucket=None, Delete=None):
            for obj in Delete.get("Objects", []):
                uploaded.pop(obj["Key"], None)
            return {"Deleted": Delete.get("Objects", [])}

        def head_bucket(self, Bucket=None):
            return {}

        def generate_presigned_url(self, operation, Params=None, ExpiresIn=None):
            return f"https://fake.presign/{Params.get('Key')}"

    backend.s3.client = FakeClient()
    yield backend, uploaded, tmp_path
    st.get_storage.cache_clear()


def _stage(tmp_path, name="orig.jpg", data=b"fake-original-bytes"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_cold_routing_table(hybrid_env):
    backend, _, _ = hybrid_env
    assert backend._cold("originals/a.jpg")
    assert backend._cold("uploads/originals/a.jpg")
    assert not backend._cold("thumbnails/a_thumb.jpg")
    assert not backend._cold("uploads/thumbnails/a_thumb.jpg")
    assert not backend._cold("variants/a_640.webp")
    assert not backend._cold("redacted/a_redacted.jpg")


def test_persist_splits_without_double_write(hybrid_env, tmp_path):
    backend, uploaded, tmp = hybrid_env
    staged = _stage(tmp)
    thumb = _stage(tmp, "thumb.jpg", b"thumb")
    media = backend.persist_photo_files("uuid1", staged, thumb)
    assert media.original_path == "originals/uuid1.jpg"
    assert media.thumb_path == "thumbnails/uuid1_thumb.jpg"
    assert media.file_size == len(b"fake-original-bytes")
    assert "originals/uuid1.jpg" in uploaded
    assert not (tmp / "uploads" / "originals" / "uuid1.jpg").exists()
    assert (tmp / "uploads" / "thumbnails" / "uuid1_thumb.jpg").exists()
    assert not any(k.startswith("thumbnails/") for k in uploaded)


def test_delete_routes_by_prefix(hybrid_env, tmp_path):
    backend, uploaded, tmp = hybrid_env
    staged = _stage(tmp)
    thumb = _stage(tmp, "thumb.jpg", b"thumb")
    backend.persist_photo_files("uuid2", staged, thumb)
    assert backend.delete_many(["originals/uuid2.jpg", "thumbnails/uuid2_thumb.jpg"]) == 2
    assert "originals/uuid2.jpg" not in uploaded
    assert not (tmp / "uploads" / "thumbnails" / "uuid2_thumb.jpg").exists()


def test_media_response_and_presign_routing(hybrid_env, tmp_path):
    backend, uploaded, tmp = hybrid_env
    hot = tmp / "uploads" / "thumbnails" / "x_thumb.jpg"
    hot.parent.mkdir(parents=True, exist_ok=True)
    hot.write_bytes(b"hot")
    resp = backend.build_media_response("thumbnails/x_thumb.jpg")
    assert resp.status_code == 200
    assert "immutable" in resp.headers["cache-control"]
    assert backend.presign_url("thumbnails/x_thumb.jpg") is None
    cold = backend.build_media_response("originals/x.jpg")
    assert cold.status_code == 307
    assert backend.presign_url("originals/x.jpg") is not None


def test_local_copy_routing(hybrid_env, tmp_path):
    backend, _, tmp = hybrid_env
    hot = tmp / "uploads" / "compressed" / "y_compressed.jpg"
    hot.parent.mkdir(parents=True, exist_ok=True)
    hot.write_bytes(b"hot")
    with backend.local_copy("compressed/y_compressed.jpg") as p:
        assert Path(p).read_bytes() == b"hot"