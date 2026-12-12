"""性能优化项专项单测：X-Accel-Redirect、流式 AIGC XMP、DB dHash 查重、向量缓存与有界浏览缓存。"""
from __future__ import annotations

from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.api.v1.endpoints import stats as stats_endpoint
from app.core.config import get_settings
from app.services import aigc_labeling, moderation_rules, storage, vector_search


def _make_image_file(path: Path, fmt: str = "JPEG", size=(320, 240)) -> Path:
    img = Image.new("RGB", size, (210, 120, 145))
    img.save(path, format=fmt)
    return path


def test_local_storage_x_accel_redirect_and_fallback(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    thumb = tmp_path / "thumbnails" / "abc_thumb.jpg"
    thumb.parent.mkdir(parents=True, exist_ok=True)
    _make_image_file(thumb, "JPEG")

    backend = storage.LocalStorageBackend()

    # 默认留空：退回 FileResponse
    monkeypatch.setattr(settings, "MEDIA_X_ACCEL_PREFIX", "")
    resp_file = backend.build_media_response("thumbnails/abc_thumb.jpg")
    assert "x-accel-redirect" not in {k.lower() for k in resp_file.headers}
    assert resp_file.headers["cache-control"] == "public, max-age=31536000, immutable"

    # 启用 X-Accel-Redirect：返回零字节重定向头，支持自定义隐私 Cache-Control
    monkeypatch.setattr(settings, "MEDIA_X_ACCEL_PREFIX", "/_internal_uploads")
    resp_accel = backend.build_media_response(
        "thumbnails/abc_thumb.jpg",
        cache_control="private, max-age=0, must-revalidate",
    )
    assert resp_accel.headers["X-Accel-Redirect"] == "/_internal_uploads/thumbnails/abc_thumb.jpg"
    assert resp_accel.headers["Cache-Control"] == "private, max-age=0, must-revalidate"
    assert resp_accel.body == b""


@pytest.mark.parametrize(
    ("fmt", "ext", "expected_mime", "expect_written"),
    [
        ("JPEG", "jpg", "image/jpeg", True),
        ("PNG", "png", "image/png", True),
        ("WEBP", "webp", "image/webp", True),
        ("GIF", "gif", "image/gif", False),
    ],
)
def test_stream_embed_aigc_label_to_file(tmp_path, fmt, ext, expected_mime, expect_written):
    src = _make_image_file(tmp_path / f"src.{ext}", fmt=fmt)
    dst = tmp_path / f"dst.{ext}"
    packet = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF>'
        '<rdf:Description><sakura:IsAIGC>true</sakura:IsAIGC></rdf:Description>'
        '</rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
    ).encode("utf-8")

    mime, written = aigc_labeling.embed_aigc_label_to_file(str(src), str(dst), None, packet)
    assert mime == expected_mime
    assert written is expect_written

    out_bytes = dst.read_bytes()
    if expect_written:
        assert aigc_labeling.has_aigc_xmp(out_bytes)
        # 确认写入后仍可被 Pillow 正常解码
        with Image.open(BytesIO(out_bytes)) as verified:
            assert verified.size == (320, 240)
    else:
        assert out_bytes == src.read_bytes()


@pytest.mark.asyncio
async def test_find_near_duplicates_prefers_db_dhash_without_disk_io(monkeypatch):
    moderation_rules.clear_dhash_cache()
    target_hash = "a" * 64

    class _FakeResult:
        def all(self):
            return [
                ("p-existing", "thumbnails/p.jpg", "originals/p.jpg", {"_dhash": target_hash})
            ]

    class _FakeDB:
        async def execute(self, stmt):
            return _FakeResult()

    def _forbid_hash(*args, **kwargs):
        raise AssertionError("should not read files when exif_data['_dhash'] is stored")

    monkeypatch.setattr(moderation_rules, "_hash_stored_photo", _forbid_hash)
    hits = await moderation_rules.find_near_duplicates(_FakeDB(), target_hash, exclude_photo_id="p-new")
    assert len(hits) == 1
    assert hits[0].code == "near_duplicate"
    assert hits[0].severity == "block"


@pytest.mark.asyncio
async def test_vector_cache_reuses_loaded_vectors_across_queries():
    vector_search.clear_vector_cache()
    blob = vector_search.encode_vector([1.0, 0.0, 0.0, 0.0])
    call_count = 0

    class _FakeResult:
        def all(self):
            return [("p1", blob)]

    class _FakeDB:
        bind = object()

        async def execute(self, stmt):
            nonlocal call_count
            call_count += 1
            return _FakeResult()

    db = _FakeDB()
    ids1, m1 = await vector_search.load_matrix(db, ["p1"], model="test-model")
    ids2, m2 = await vector_search.load_matrix(db, ["p1"], model="test-model")
    assert call_count == 1
    assert ids1 == ids2 == ["p1"]
    assert m1 is not None and m2 is not None
    assert np.allclose(m1, m2)


def test_stats_view_cache_prunes_when_exceeding_max(monkeypatch):
    stats_endpoint._view_cache.clear()
    monkeypatch.setattr(stats_endpoint, "VIEW_CACHE_MAX_SIZE", 8)
    old = datetime.utcnow() - timedelta(minutes=10)
    for idx in range(10):
        stats_endpoint._view_cache[(f"10.0.0.{idx}", "photo-1")] = old
    assert stats_endpoint._should_count_view("10.0.0.99", "photo-1") is True
    assert len(stats_endpoint._view_cache) <= 8
