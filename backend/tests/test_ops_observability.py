import importlib.util
import os
import shutil
import subprocess
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bash_path(path: Path) -> str:
    value = path.as_posix()
    if os.name == "nt" and value[1:3] == ":/":
        return f"/{value[0].lower()}{value[2:]}"
    return value


uptime = _load_script("uptime_check", ROOT / "deploy" / "uptime_check.py")
backup_upload = _load_script("backup_upload", ROOT / "deploy" / "backup_upload.py")


def test_optional_operational_checks_are_disabled_by_default(monkeypatch):
    monkeypatch.setattr(uptime, "DISK_MAX_PERCENT", "")
    monkeypatch.setattr(uptime, "PG_DUMP_MAX_AGE_HOURS", "")
    monkeypatch.setattr(uptime, "REMOTE_BACKUP_MAX_AGE_HOURS", "")

    def unexpected_call(*args, **kwargs):
        raise AssertionError("disabled check was executed")

    monkeypatch.setattr(uptime.shutil, "disk_usage", unexpected_call)
    monkeypatch.setattr(uptime, "_run_host_command", unexpected_call)
    assert uptime.check_disk_usage() == []
    assert uptime.check_local_pg_dump() == []
    assert uptime.check_remote_pg_dump() == []


def test_disk_watermark_check(monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(uptime.shutil, "disk_usage", lambda path: usage(100, 95, 5))
    monkeypatch.setattr(uptime, "DISK_MAX_PERCENT", "90")
    errors = uptime.check_disk_usage()
    assert len(errors) == 1
    assert "95.0%" in errors[0]

    monkeypatch.setattr(uptime, "DISK_MAX_PERCENT", "95")
    assert uptime.check_disk_usage() == []

    monkeypatch.setattr(uptime, "DISK_MAX_PERCENT", "not-a-number")
    assert "配置无效" in uptime.check_disk_usage()[0]


def test_local_pg_dump_age_check(monkeypatch, tmp_path):
    monkeypatch.setattr(uptime, "BACKUP_DIR", tmp_path)
    monkeypatch.setattr(uptime, "PG_DUMP_MAX_AGE_HOURS", "26")
    assert "没有" in uptime.check_local_pg_dump()[0]

    dump = tmp_path / "pg-20261210-030000.dump"
    dump.write_bytes(b"pg dump")
    assert uptime.check_local_pg_dump() == []

    old = (datetime.now() - timedelta(hours=48)).timestamp()
    dump.touch()
    dump.chmod(0o600)
    os.utime(dump, (old, old))
    assert "过旧" in uptime.check_local_pg_dump()[0]


class FakePaginator:
    def __init__(self, pages):
        self.pages = pages

    def paginate(self, **kwargs):
        yield from self.pages


class FakeClient:
    def __init__(self, objects):
        self.objects = objects

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return FakePaginator([{"Contents": self.objects}])


def test_remote_pg_dump_age_check(capsys):
    now = datetime(2026, 12, 10, 4, tzinfo=timezone.utc)
    objects = [
        {
            "Key": "backups/pg-20261208-030000.dump",
            "LastModified": now - timedelta(hours=48),
            "Size": 100,
        },
        {
            "Key": "backups/pg-20261210-020000.dump",
            "LastModified": now - timedelta(hours=2),
            "Size": 200,
        },
        {
            "Key": "backups/not-a-pg-dump.txt",
            "LastModified": now,
            "Size": 1,
        },
    ]
    client = FakeClient(objects)
    assert backup_upload.check_latest_backup(client, "bucket", "backups", 26, now) == 0
    assert "age_hours=2.0" in capsys.readouterr().out

    assert backup_upload.check_latest_backup(client, "bucket", "backups", 1, now) == 1
    assert "过旧" in capsys.readouterr().err


def test_remote_pg_dump_rejects_missing_empty_and_sanitizes_errors(capsys):
    now = datetime(2026, 12, 10, 4, tzinfo=timezone.utc)
    assert backup_upload.check_latest_backup(FakeClient([]), "bucket", "backups", 26, now) == 1
    assert "没有 PG dump" in capsys.readouterr().err

    empty = FakeClient(
        [{"Key": "backups/pg-20261210-020000.dump", "LastModified": now, "Size": 0}]
    )
    assert backup_upload.check_latest_backup(empty, "bucket", "backups", 26, now) == 1
    assert "为空" in capsys.readouterr().err

    class BrokenClient:
        def get_paginator(self, name):
            raise RuntimeError("must-not-leak-secret")

    assert backup_upload.check_latest_backup(BrokenClient(), "bucket", "backups", 26, now) == 1
    error = capsys.readouterr().err
    assert "RuntimeError" in error
    assert "must-not-leak-secret" not in error


def test_remote_check_runs_inside_backend_and_cleans_up(monkeypatch):
    monkeypatch.setattr(uptime, "REMOTE_BACKUP_MAX_AGE_HOURS", "26")
    calls = []

    def run(args):
        calls.append(args)
        if args[-2:] == ["-q", "backend"]:
            return subprocess.CompletedProcess(args, 0, stdout="backend-cid\n", stderr="")
        if args[:2] == ["docker", "cp"]:
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if "python" in args:
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="远端最新 PG 备份过旧")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(uptime, "_run_host_command", run)
    errors = uptime.check_remote_pg_dump()
    assert errors == ["远端 PG 备份检查失败: 远端最新 PG 备份过旧"]
    exec_call = next(args for args in calls if "python" in args)
    assert "--check-latest" in exec_call
    assert exec_call[2] == "backend-cid"
    assert calls[-1][-3:] == ["rm", "-f", exec_call[4]]


def test_remote_check_requires_running_backend(monkeypatch):
    monkeypatch.setattr(uptime, "REMOTE_BACKUP_MAX_AGE_HOURS", "26")
    monkeypatch.setattr(
        uptime,
        "_run_host_command",
        lambda args: subprocess.CompletedProcess(args, 0, stdout="", stderr=""),
    )
    assert uptime.check_remote_pg_dump() == ["远端 PG 备份检查失败: backend 容器未运行"]


@pytest.mark.parametrize(
    ("response", "should_fail"),
    [
        ((200, '{"status":"ready","checks":{"database":true}}'), False),
        ((200, '<!doctype html><title>SPA</title>'), True),
        ((200, '{"status":"ready","checks":{"database":false}}'), True),
        ((200, '{"status":"not_ready","checks":{"database":true}}'), True),
        ((503, '{"status":"ready","checks":{"database":true}}'), True),
    ],
)
def test_readiness_requires_ready_json_and_database(monkeypatch, response, should_fail):
    monkeypatch.setattr(uptime, "DISK_MAX_PERCENT", "")
    monkeypatch.setattr(uptime, "PG_DUMP_MAX_AGE_HOURS", "")
    monkeypatch.setattr(uptime, "REMOTE_BACKUP_MAX_AGE_HOURS", "")

    def fake_http_get(path):
        if path == "/health/ready":
            return response
        if path.startswith("/api/v1/photos/public"):
            return 200, "[]"
        if path == "/sitemap.xml":
            return 200, "<urlset></urlset>"
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr(uptime, "http_get", fake_http_get)
    errors = uptime.check_once()
    assert any(error.startswith("/health/ready") for error in errors) is should_fail


def test_operational_errors_reuse_alert_cooldown_and_recovery(monkeypatch, tmp_path):
    monkeypatch.setattr(uptime, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(uptime.time, "sleep", lambda seconds: None)
    alerts = []
    monkeypatch.setattr(uptime, "send_alert", lambda subject, text: alerts.append((subject, text)))
    outcomes = iter(
        [
            ["本地最新 PG 备份过旧"],
            ["本地最新 PG 备份过旧"],
            ["本地最新 PG 备份过旧"],
            ["本地最新 PG 备份过旧"],
            [],
        ]
    )
    monkeypatch.setattr(uptime, "check_once", lambda: next(outcomes))

    assert uptime.main() == 1
    assert uptime.main() == 1
    assert uptime.main() == 0
    assert len(alerts) == 2
    assert "本地最新 PG 备份过旧" in alerts[0][1]
    assert "恢复" in alerts[1][0]


@pytest.mark.parametrize(
    ("backend_running", "upload_status", "remote", "expected_success"),
    [
        ("0", "0", "auto", False),
        ("1", "17", "auto", False),
        ("1", "0", "auto", True),
        ("0", "0", "0", True),
    ],
)
def test_backup_remote_failures_set_exit_status(
    tmp_path, backend_running, upload_status, remote, expected_success
):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash is required for backup simulation")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(
        """#!/usr/bin/env bash
set -u
if [ "${1:-}" = "compose" ]; then
  case " $* " in
    *" exec -T postgres "*)
      printf 'fake-pg-dump'
      exit 0
      ;;
    *" ps -q backend "*)
      if [ "$FAKE_BACKEND_RUNNING" = "1" ]; then
        printf 'fake-backend\\n'
      fi
      exit 0
      ;;
  esac
fi
if [ "${1:-}" = "cp" ]; then
  exit 0
fi
if [ "${1:-}" = "exec" ]; then
  case " $* " in
    *" python /tmp/backup_upload.py "*)
      cat >/dev/null
      exit "$FAKE_UPLOAD_STATUS"
      ;;
  esac
fi
exit 0
"""
    )
    docker.chmod(0o755)
    env_file = tmp_path / "backup.env"
    env_file.write_text("STORAGE_BACKEND=hybrid\nS3_ACCESS_KEY=test-only\n")
    backup_dir = tmp_path / "backups"
    env = os.environ.copy()
    path = f"{fake_bin}{os.pathsep}{env['PATH']}"
    if os.name == "nt":
        path = f"{_bash_path(fake_bin)}:/usr/bin:/bin"
    env.update(
        {
            "PATH": path,
            "ENV_FILE": _bash_path(env_file),
            "BACKUP_DIR": _bash_path(backup_dir),
            "BACKUP_KEEP_DAYS": "0",
            "BACKUP_REMOTE": remote,
            "FAKE_BACKEND_RUNNING": backend_running,
            "FAKE_UPLOAD_STATUS": upload_status,
        }
    )
    result = subprocess.run(
        [bash, _bash_path(ROOT / "deploy" / "backup.sh")],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert (result.returncode == 0) is expected_success, output
    assert len(list(backup_dir.glob("pg-*.dump"))) == 1
    if not expected_success and remote == "auto":
        assert "错误：" in output
        assert "备份结束" not in output
