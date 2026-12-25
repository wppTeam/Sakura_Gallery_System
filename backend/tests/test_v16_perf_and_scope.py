"""v1.6 性能、校园范围与媒体缓存回归，使用独立 SQLite 和临时媒体目录。"""
import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.responses import RedirectResponse

from app.api.v1.endpoints import admin_clusters, photos
from app.crud import photo as photo_crud
from app.models import Collection, CollectionPhoto, Photo
from app.models.photo_cluster import PhotoCluster
from app.models.tag import PhotoTag, Tag
from app.services import ai_client, vector_search, visual_similarity
from app.services.agent_search import tool_agent
from app.services.image_processing import _json_safe
from app.services.light_of_day import LIGHT_PERIODS
from app.services.spectrum import PALETTES
from scripts.repair_exif_nul import repair
from test_launch_security_hardening import headers, transaction
from test_v13_visual_agents import _parse_sse
from test_v14_remix_challenges import env  # noqa: F401


def add_album(db, slug, *pids, **kwargs):
    db.add(Collection(id=slug, slug=slug, title=slug, **kwargs))
    for position, pid in enumerate(pids):
        db.add(CollectionPhoto(collection_id=slug, photo_id=pid, position=position))


def ids(cards):
    return [card["id"] for card in cards]


def test_scope_fallback_visibility_position_and_total(env):
    client = env["client"]
    url = "/api/v1/photos/public"
    a, b, c, hidden = [env[k].id for k in ("p_sa", "p_arr", "p_bob", "p_sens")]

    def page(scope, **params):
        response = client.get(url, params={"scope": scope, **params})
        assert response.status_code == 200, response.text
        return response.json()

    assert page("all") == client.get(url).json()
    for scope in ("campus", "picks"):
        assert set(ids(page(scope)["items"])) == {a, b, c}

    async def seed(db):
        (await db.get(Photo, c)).is_aigc = True
        add_album(db, "campus-real", a, b, hidden)
        add_album(db, "campus-picks", hidden, c, status="draft")

    transaction(env, seed)
    assert set(ids(page("campus")["items"])) == {a, b}
    assert ids(page("picks")["items"]) == [a, b]

    async def publish(db):
        (await db.get(Collection, "campus-picks")).status = "published"

    transaction(env, publish)
    assert ids(page("picks")["items"]) == [a, b]  # 敏感及 AI 不能占据精选池
    assert page("campus", limit=1)["total"] == 3

    async def pick(db):
        db.add(CollectionPhoto(collection_id="campus-picks", photo_id=b, position=2))
        db.add(CollectionPhoto(collection_id="campus-picks", photo_id=a, position=3))

    transaction(env, pick)
    assert ids(page("picks")["items"]) == [b, a]
    assert page("picks", limit=1, skip=2)["items"] == []
    assert page("picks", limit=1)["total"] == 2
    assert page("campus", search=a)["total"] == 1
    assert client.get(url + "?scope=typo").status_code == 422


def test_spectrum_light_and_collection_batch(env):
    a, b, c, hidden = [env[k].id for k in ("p_sa", "p_arr", "p_bob", "p_sens")]
    slug = PALETTES[0].slug

    async def seed(db):
        add_album(db, slug, hidden, a, b, c, cover_photo_id=c)
        add_album(db, PALETTES[1].slug, b)
        add_album(db, "campus-real", hidden, c)
        add_album(db, LIGHT_PERIODS[0].slug, a, b, c)
        add_album(db, LIGHT_PERIODS[1].slug, hidden, b)
        tag = Tag(name="花")
        db.add(tag)
        await db.flush()
        db.add(PhotoTag(photo_id=a, tag_id=tag.id))

    transaction(env, seed)
    client = env["client"]
    url = "/api/v1/collections/"
    legacy = client.get(url + "spectrum").json()
    assert all("photos" not in band for band in legacy["palettes"])
    assert legacy == client.get(url + "spectrum?per_band=0").json()
    assert client.get(url + "spectrum?per_band=25").status_code == 422
    for path in ("spectrum?per_band=2", "light?scope=campus&per_period=1", slug, "public"):
        with (
            patch.object(photos, "_uploader_public_info", wraps=photos._uploader_public_info) as authors,
            patch.object(photo_crud, "get_tags_for_photos", wraps=photo_crud.get_tags_for_photos) as tags,
        ):
            response = client.get(url + path)
            assert response.status_code == 200, response.text
            assert authors.await_count == tags.await_count == 1
            assert hidden not in response.text
        data = response.json()
        if path.startswith("spectrum?"):
            band = data["palettes"][0]
            assert band["photo_count"] == 3 and band["cover"]["id"] == c
            assert ids(band["photos"]) == [a, b]
            assert band["photos"][0]["free_tags"] == ["花"]
            assert data["palettes"][-1]["photos"] == []
        elif path.startswith("light"):
            assert [ids(x["photos"]) for x in data["periods"]] == [[c], [b], [], []]
        elif path == slug:
            assert ids(data["photos"]) == [a, b, c]
            assert data["photos"][2]["author"] == env["bob"].display_name


def test_redirect_and_local_media_cache(env, monkeypatch):
    client = env["client"]
    pid = env["p_bob"].id
    url = f"/api/v1/photos/{pid}/image/"

    class Signed:
        def build_media_response(self, path, *, cache_control):
            return RedirectResponse("https://example.invalid/file", headers={"Cache-Control": cache_control})

    monkeypatch.setattr(photos, "get_storage", Signed)
    for kind in ("original", "thumbnail", "compressed", "variant/320"):
        response = client.get(url + kind, follow_redirects=False)
        assert response.status_code == 307
        assert response.headers["cache-control"] == "private, no-store"

    async def local(db):
        (await db.get(Photo, pid)).original_path = "originals/other.jpg"

    transaction(env, local)
    from app.services.storage import get_storage
    monkeypatch.setattr(photos, "get_storage", get_storage)
    thumb = url + "thumbnail"
    assert "immutable" in client.get(thumb).headers["cache-control"]
    assert client.get(thumb, headers=headers(env)).headers["cache-control"] == "private, no-store"
    assert client.get(thumb + "?access_token=x").headers["cache-control"] == "private, no-store"

    async def pending(db):
        (await db.get(Photo, pid)).status = "pending"

    transaction(env, pending)
    assert client.get(thumb, headers=headers(env)).headers["cache-control"] == "private, no-store"


def test_json_safe_nul_recursion():
    class Embedded:
        def __str__(self):
            return "a\x00b"

    payload = {"k\x00": ["春\x00天", (b"foo\x00", Embedded())], "_variants": {"320": True},
               "_spectrum": {}, "_dhash": "abc", "_lqip": r"\u0000"}
    assert _json_safe(payload) == {**{k: v for k, v in payload.items() if k.startswith("_")},
                                   "k": ["春天", ["foo", "ab"]]}


def test_exif_repair_dry_run_batch_and_idempotency(env, capsys):
    pid = env["p_sa"].id

    async def seed(db):
        (await db.get(Photo, pid)).exif_data = {
            "private\x00field": [None, {"_variants": "secret\x00value"}], "_lqip": r"\u0000",
        }

    transaction(env, seed)

    def run(apply):
        return asyncio.run(repair(apply=apply, batch_size=1, session_factory=env["SessionLocal"]))

    assert run(False) == (4, 1, 0, 0)
    assert run(True) == (4, 1, 1, 0)
    assert run(True) == (4, 0, 0, 0)
    assert "secret" not in capsys.readouterr().out
    assert transaction(env, lambda db: db.get(Photo, pid)).exif_data == {
        "privatefield": [None, {"_variants": "secretvalue"}], "_lqip": r"\u0000",
    }


def test_fast_offset_stable_ties(env):
    async def seed(db):
        db.add_all([
            Photo(id=f"tie-{i:03d}", title="分页测试", status="approved", filename="photo",
                  uploader_id=env["bob"].id, created_at=datetime(2026, 1, 1))
            for i in reversed(range(110))
        ])

    transaction(env, seed)
    response = env["client"].get("/api/v1/search?mode=fast&q=分页测试&limit=4&offset=103")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total"] == 110
    assert ids(data["results"]) == [f"tie-{i}" for i in range(103, 107)]


def test_preview_sse_public_cards_and_skip_context(env, monkeypatch):
    monkeypatch.setattr(tool_agent.settings, "AGENT_SEARCH_ENABLED", True)
    model = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(tool_agent, "chat_with_tools", model)
    url = "/api/v1/search/agent/stream"

    def stream(q, **kwargs):
        response = env["client"].post(url, json={"q": q, **kwargs})
        events = _parse_sse(response.text)
        assert [e[0] for e in events[-2:]] == ["results", "done"]
        return events

    events = stream("东操场")
    assert events[0][0] == "preview"
    preview = events[0][1]
    assert preview["search_mode"] == "preview_lexical"
    assert preview["label"] and preview["query_time_ms"] < 1000
    assert preview["results"][0]["author"] == env["bob"].display_name
    assert preview["results"][0]["thumb_url"]
    assert preview["results"][0]["filename"] is None
    assert ids(preview["results"]) == ids(events[-2][1]["results"])
    assert tool_agent.TOOL_AGENT_TOTAL_BUDGET_SECONDS == 18.0
    assert model.await_args.kwargs["timeout"] == 10.0
    assert events[-2][1]["fallback_reason"] == "tool_agent_timeout"
    assert "preview" not in dict(stream("东操场", history=["上次"]))
    assert "preview" not in dict(stream("#2 东操场"))


def test_tool_timeout_keeps_hits(env, monkeypatch):
    monkeypatch.setattr(tool_agent.settings, "AGENT_SEARCH_ENABLED", True)
    monkeypatch.setattr(tool_agent, "TOOL_AGENT_TOTAL_BUDGET_SECONDS", 1.35)
    timeouts = []

    async def chat(*args, timeout, **kwargs):
        timeouts.append(timeout)
        if len(timeouts) == 1:
            call = SimpleNamespace(name="lexical_search", arguments={"query": "东操场"}, id="1")
            return SimpleNamespace(tool_calls=[call], assistant_message={})
        await asyncio.sleep(10)
        pytest.fail("model exceeded its budget")

    monkeypatch.setattr(tool_agent, "chat_with_tools", chat)

    async def run():
        return [ev async for ev in tool_agent.stream_tool_agent_search(env["SessionLocal"], query="其他")]

    events = asyncio.run(asyncio.wait_for(run(), timeout=1.5))
    assert 0 < timeouts[1] < timeouts[0] <= 0.351
    assert events[-2]["data"]["hits"][0].photo_id == env["p_bob"].id
    assert events[-2]["data"]["fallback_reason"] == "explainer_failed"
    assert "1 件相关作品" in events[-2]["data"]["explanation"]
    assert events[-1]["event"] == "done"


def test_tool_summary_error_keeps_both_rounds(env, monkeypatch):
    monkeypatch.setattr(tool_agent.settings, "AGENT_SEARCH_ENABLED", True)
    calls = []

    async def chat(*args, tool_choice, **kwargs):
        calls.append(tool_choice)
        if tool_choice == "none":
            raise RuntimeError("summary unavailable")
        query = "东操场" if len(calls) == 1 else "樱花大道"
        call = SimpleNamespace(name="lexical_search", arguments={"query": query}, id=str(len(calls)))
        return SimpleNamespace(tool_calls=[call], assistant_message={})

    monkeypatch.setattr(tool_agent, "chat_with_tools", chat)

    async def run():
        return [ev async for ev in tool_agent.stream_tool_agent_search(env["SessionLocal"], query="校园")]

    result = asyncio.run(run())[-2]["data"]
    assert calls == ["auto", "auto", "none"]
    assert result["fallback_reason"] == "explainer_failed"
    assert {hit.photo_id for hit in result["hits"]} == {env["p_sa"].id, env["p_bob"].id}
    assert "2 件相关作品" in result["explanation"]


def test_http_pool_reuses_only_in_same_loop(monkeypatch):
    monkeypatch.setattr(ai_client, "_http_client", None)
    monkeypatch.setattr(ai_client, "_http_loop", None)
    real_client = httpx.AsyncClient
    created = []

    def factory(*, limits):
        assert (limits.max_connections, limits.max_keepalive_connections, limits.keepalive_expiry) == (16, 6, 30)
        client = real_client(limits=limits, transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})))
        created.append(client)
        return client

    monkeypatch.setattr(ai_client.httpx, "AsyncClient", factory)

    async def run():
        assert ai_client._get_http_client() is ai_client._get_http_client()

    asyncio.run(run())
    asyncio.run(run())
    assert len(created) == 2
    async def shutdown():
        client = ai_client._get_http_client()
        await ai_client.close_http_client()
        assert client.is_closed and ai_client._http_client is None

    asyncio.run(shutdown())
    for client in created:
        asyncio.run(client.aclose())


def test_vector_loads_only_top_ids(env, monkeypatch):
    pid = env["p_sa"].id
    monkeypatch.setattr(vector_search, "load_matrix", AsyncMock(return_value=([pid], object())))
    monkeypatch.setattr(vector_search, "cosine_top_k", lambda *a, **kw: [(pid, 0.95)])
    loaded = AsyncMock(wraps=visual_similarity._load_candidates_and_tags)
    monkeypatch.setattr(visual_similarity, "_load_candidates_and_tags", loaded)
    probe = visual_similarity.VisualProbe("probe", {}, 320, 240)
    hits = transaction(env, lambda db: visual_similarity.search_visual(db, probe, query_vector=[1.0]))
    assert [hit.photo.id for hit in hits] == [pid]
    assert loaded.await_count == 1 and loaded.await_args.kwargs["photo_ids"] == [pid]


def test_clusters_batch_covers_and_tags(env):
    async def seed(db):
        pids = (env["p_sa"].id, env["p_bob"].id, env["p_arr"].id, env["p_sens"].id)
        db.add_all([PhotoCluster(cluster_id=i % 2, photo_id=pid, distance=i, model="test")
                    for i, pid in enumerate(pids)])

    transaction(env, seed)
    with (
        patch.object(photo_crud, "get_tags_for_photos", wraps=photo_crud.get_tags_for_photos) as tags,
        patch.object(admin_clusters, "serialize_photos_admin", wraps=photos.serialize_photos_admin) as cards,
    ):
        data = env["client"].get("/api/v1/admin/clusters", headers=headers(env, "admin")).json()
        assert data["total_photos"] == 3
        assert [ids(c["covers"]) for c in data["clusters"]] == [
            [env["p_sa"].id, env["p_arr"].id], [env["p_bob"].id],
        ]
        assert tags.await_count == cards.await_count == 1
