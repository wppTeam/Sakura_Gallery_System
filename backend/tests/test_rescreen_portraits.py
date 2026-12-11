"""NAS 人像复扫脚本的调度回归测试。"""
from datetime import datetime
from importlib import util as importlib_util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from app.services.ai_client import AIJSONResult
from app.services.upload_preflight import PreviewAnalysis

_spec = importlib_util.spec_from_file_location(
    "rescreen_portraits", Path(__file__).parents[2] / "scripts" / "rescreen_portraits.py"
)
rescreen_portraits = importlib_util.module_from_spec(_spec)
_spec.loader.exec_module(rescreen_portraits)


class _SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_args):
        return None


def test_scan_actually_analyzes_each_pending_photo(tmp_path, monkeypatch):
    photo = SimpleNamespace(
        id="photo-1",
        title="测试作品",
        created_at=datetime(2026, 11, 27),
    )
    result = MagicMock()
    result.scalars.return_value.all.return_value = [photo]
    session = SimpleNamespace(
        execute=AsyncMock(return_value=result),
        commit=AsyncMock(),
    )
    monkeypatch.setattr(
        rescreen_portraits,
        "AsyncSessionLocal",
        lambda: _SessionContext(session),
    )
    monkeypatch.setattr(rescreen_portraits, "_nas_photo_ids", lambda _path: [photo.id])
    monkeypatch.setattr(rescreen_portraits, "_read_preview", lambda _photo: b"jpeg")
    analysis = PreviewAnalysis(
        data={
            "has_identifiable_person": True,
            "confidence": 0.94,
            "suggested_tier": "L2",
            "reason": "含可识别人物",
        },
        dhash="0" * 64,
        result=AIJSONResult(
            data={},
            text="{}",
            provider="test",
            model_id="deepseek-v4.1-flash-1017",
            latency_ms=10,
        ),
    )
    analyze = AsyncMock(return_value=analysis)
    monkeypatch.setattr(rescreen_portraits, "analyze_preview_data", analyze)
    report_path = tmp_path / "report.json"
    args = SimpleNamespace(
        state=tmp_path / "state.json",
        report=report_path,
        force=False,
        limit=0,
        concurrency=1,
    )

    assert rescreen_portraits.asyncio.run(rescreen_portraits.scan(args)) == 0
    analyze.assert_awaited_once()
    import json

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["items"]["photo-1"]["status"] == "completed"
    assert report["items"]["photo-1"]["has_identifiable_person"] is True
    session.commit.assert_awaited_once()
