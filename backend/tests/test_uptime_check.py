"""Exercise the host script without network, Docker or production state."""

import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def uptime(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith(("UPTIME_", "ALERT_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path))
    script = Path(__file__).resolve().parents[2] / "deploy" / "uptime_check.py"
    spec = importlib.util.spec_from_file_location("uptime_check", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.STATE_FILE = tmp_path / "state.json"
    module.http_get = Mock(
        side_effect={
            "/health/ready": (200, '{"status":"ready","checks":{"database":true}}'),
            "/api/v1/photos/public?limit=1": (200, "[]"),
            "/sitemap.xml": (200, "<urlset/>"),
        }.__getitem__
    )
    module._run_host_command = Mock(
        return_value=SimpleNamespace(returncode=0, stdout="backend")
    )
    module.send_alert = Mock()
    monkeypatch.setattr(module.time, "sleep", Mock())
    return module


def test_disk_boundary(uptime, monkeypatch):
    uptime.DISK_MAX_PERCENT = "80"
    usage = SimpleNamespace(total=100, used=80)
    monkeypatch.setattr(uptime.shutil, "disk_usage", Mock(return_value=usage))
    assert uptime.check_disk_usage() == []
    usage.used += 1
    assert "81.0% > 阈值 80%" in uptime.check_disk_usage()[0]


def test_latest_backup_age(uptime, monkeypatch, tmp_path):
    uptime.PG_DUMP_MAX_AGE_HOURS = "12"
    assert "缺失" in uptime.check_local_pg_dump()[0]
    dump = tmp_path / "pg-today.dump"
    dump.touch()
    assert "为空" in uptime.check_local_pg_dump()[0]
    dump.write_bytes(b"data")
    monkeypatch.setattr(uptime.time, "time", lambda: dump.stat().st_mtime + 13 * 3600)
    assert "13.0h > 阈值 12h" in uptime.check_local_pg_dump()[0]
    uptime.PG_DUMP_MAX_AGE_HOURS = "13"
    assert uptime.check_local_pg_dump() == []


@pytest.mark.parametrize(
    "status,body",
    [
        (503, '{"status":"ready","checks":{"database":true}}'),
        (200, '{"status":"down","checks":{"database":true}}'),
        (200, '{"status":"ready","checks":{"database":1}}'),
        (200, '{"status":"ready","checks":{"database":false}}'),
        (200, '{"status":"ready"}'),
        (200, "[]"),
        (200, "not JSON"),
    ],
)
def test_readiness_requires_database_boolean(uptime, status, body):
    uptime.http_get.side_effect = [(status, body), (200, "[]"), (200, "<urlset/>")]
    errors = uptime.check_once()
    assert len(errors) == 1 and "/health/ready" in errors[0]


def test_strict_ops_defaults_and_overrides(uptime, monkeypatch, tmp_path):
    disk = Mock(return_value=SimpleNamespace(total=100, used=86))
    monkeypatch.setattr(uptime.shutil, "disk_usage", disk)
    dump = tmp_path / "pg-yesterday.dump"
    dump.write_bytes(b"data")
    then = uptime.time.time() - 31 * 3600
    os.utime(dump, (then, then))

    assert uptime.main([]) == 0
    disk.assert_not_called()
    uptime._run_host_command.assert_not_called()
    assert uptime.main(["--strict-ops"]) == 1
    detail = uptime.send_alert.call_args.args[1]
    assert "阈值 85%" in detail and "阈值 30h" in detail
    assert uptime._run_host_command.call_args_list[-2].args[0][-2:] == [
        "--max-age-hours",
        "36.0",
    ]

    uptime.DISK_MAX_PERCENT = "90"
    uptime.PG_DUMP_MAX_AGE_HOURS = "32"
    uptime.REMOTE_BACKUP_MAX_AGE_HOURS = "40"
    assert uptime.main(["--strict-ops"]) == 0
    assert uptime._run_host_command.call_args_list[-2].args[0][-1] == "40.0"
    assert "恢复" in uptime.send_alert.call_args.args[0]
