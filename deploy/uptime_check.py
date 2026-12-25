#!/usr/bin/env python3
"""视觉百花 · 线上可用性与备份巡检（宿主仅标准库）

检查项：
  1) GET /health/ready      → 200，status=ready 且 checks.database=true
  2) GET /api/v1/photos/public?limit=1 → 200 且 JSON 可解析
  3) GET /sitemap.xml       → 200 且包含 <urlset
  4) 可选：本地磁盘水位、本地最新 PG dump 年龄
  5) 可选：COS 最新 PG dump 年龄（通过 backend 容器执行，不在宿主安装 boto3）

可选检查默认关闭，分别由 UPTIME_DISK_MAX_PERCENT、
UPTIME_PG_DUMP_MAX_AGE_HOURS、UPTIME_REMOTE_BACKUP_MAX_AGE_HOURS 开启。
磁盘路径默认为 /，可用 UPTIME_DISK_PATH 覆盖；dump 目录取 BACKUP_DIR；
COS 前缀取 BACKUP_REMOTE_PREFIX（默认 backups）。

失败时：邮件告警（Resend，读同目录 .env.prod 的 RESEND_API_KEY/RESEND_FROM），
同一故障 30 分钟内只告警一次；恢复时发一封恢复邮件。
状态写 <repo>/.tmp/sakura-uptime-state.json（只存时间戳与最近错误，不含凭据）。

用法：
  python3 deploy/uptime_check.py                # 巡检一次
  python3 deploy/uptime_check.py --strict-ops   # 磁盘 85%、本地 30h、远端 36h
  ALERT_EMAIL_TO=you@example.com python3 ...    # 指定收件人
  ALERT_EMAIL_TO= python3 ...                   # 只记日志、不发邮件
cron（每 5 分钟）：
  */5 * * * * cd $HOME/sakura-gallery && python3 deploy/uptime_check.py >> $HOME/sakura-uptime.log 2>&1
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

BASE_URL = os.environ.get("UPTIME_BASE_URL", "https://buct-sakura.cn").rstrip("/")
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATE = ROOT / ".tmp" / "sakura-uptime-state.json"
STATE_FILE = Path(os.environ.get("UPTIME_STATE_FILE", str(DEFAULT_STATE)))
ALERT_EMAIL = os.environ.get("ALERT_EMAIL_TO", "").strip()
ALERT_COOLDOWN_MINUTES = int(os.environ.get("ALERT_COOLDOWN_MINUTES", "30"))
TIMEOUT = float(os.environ.get("UPTIME_TIMEOUT", "15"))
ENV_FILE = Path(os.environ.get("ENV_FILE", str(ROOT / "deploy" / ".env.prod")))
DISK_MAX_PERCENT = os.environ.get("UPTIME_DISK_MAX_PERCENT", "").strip()
DISK_PATH = os.environ.get("UPTIME_DISK_PATH", "/")
PG_DUMP_MAX_AGE_HOURS = os.environ.get("UPTIME_PG_DUMP_MAX_AGE_HOURS", "").strip()
BACKUP_DIR = Path(os.environ.get("BACKUP_DIR", "/var/backups/sakura-gallery"))
REMOTE_BACKUP_MAX_AGE_HOURS = os.environ.get("UPTIME_REMOTE_BACKUP_MAX_AGE_HOURS", "").strip()
REMOTE_BACKUP_PREFIX = os.environ.get("BACKUP_REMOTE_PREFIX", "backups")
REMOTE_CHECK_TIMEOUT = float(os.environ.get("UPTIME_REMOTE_CHECK_TIMEOUT", "60"))


def log(message: str) -> None:
    stamp = datetime.now().astimezone().strftime("%F %T")
    print(f"[{stamp}] {message}", flush=True)


def http_get(path: str) -> tuple[int, str]:
    url = BASE_URL + path
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "SakuraGalleryUptime/1.0 (+https://buct-sakura.cn)"},
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as resp:
        return resp.status, resp.read(200_000).decode("utf-8", "replace")


def _optional_threshold(raw: str, name: str, errors: list[str], maximum: float | None = None) -> float | None:
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        errors.append(f"{name} 配置无效: 不是数值")
        return None
    if not math.isfinite(value) or value <= 0 or (maximum is not None and value > maximum):
        range_hint = f"0–{maximum:g}" if maximum is not None else "大于 0"
        errors.append(f"{name} 配置无效: 必须在 {range_hint} 范围内")
        return None
    return value


def check_disk_usage(*, strict_ops: bool = False) -> list[str]:
    errors: list[str] = []
    threshold = _optional_threshold(
        DISK_MAX_PERCENT or ("85" if strict_ops else ""), "UPTIME_DISK_MAX_PERCENT", errors, 100
    )
    if threshold is None:
        return errors
    try:
        usage = shutil.disk_usage(DISK_PATH)
        if usage.total <= 0:
            raise OSError("文件系统总容量为 0")
    except OSError as exc:
        errors.append(f"磁盘检查失败（{DISK_PATH}）: {exc}")
        return errors
    used_percent = usage.used / usage.total * 100
    if used_percent > threshold:
        errors.append(
            f"磁盘水位过高（{DISK_PATH}）: 已用 {used_percent:.1f}% > 阈值 {threshold:g}%"
        )
    return errors


def check_local_pg_dump(*, strict_ops: bool = False) -> list[str]:
    errors: list[str] = []
    threshold = _optional_threshold(
        PG_DUMP_MAX_AGE_HOURS or ("30" if strict_ops else ""), "UPTIME_PG_DUMP_MAX_AGE_HOURS", errors
    )
    if threshold is None:
        return errors
    try:
        dumps = [path for path in BACKUP_DIR.glob("pg-*.dump") if path.is_file()]
        if not dumps:
            errors.append(f"本地 PG 备份缺失: {BACKUP_DIR} 下没有 pg-*.dump")
            return errors
        latest = max(dumps, key=lambda path: path.stat().st_mtime)
        stat = latest.stat()
        if stat.st_size == 0:
            errors.append(f"本地最新 PG 备份为空: {latest}")
            return errors
        age_hours = max(0.0, (time.time() - stat.st_mtime) / 3600)
    except OSError as exc:
        errors.append(f"本地 PG 备份检查失败（{BACKUP_DIR}）: {exc}")
        return errors
    if age_hours > threshold:
        errors.append(
            f"本地最新 PG 备份过旧: {latest.name}，年龄 {age_hours:.1f}h > 阈值 {threshold:g}h"
        )
    return errors


def _run_host_command(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=REMOTE_CHECK_TIMEOUT,
        check=False,
    )


def _command_detail(result: subprocess.CompletedProcess) -> str:
    detail = (result.stderr.strip() or result.stdout.strip()).replace("\n", " | ")
    return detail[:400] if detail else f"exit={result.returncode}"


def check_remote_pg_dump(*, strict_ops: bool = False) -> list[str]:
    errors: list[str] = []
    threshold = _optional_threshold(
        REMOTE_BACKUP_MAX_AGE_HOURS or ("36" if strict_ops else ""), "UPTIME_REMOTE_BACKUP_MAX_AGE_HOURS", errors
    )
    if threshold is None:
        return errors

    compose = ["docker", "compose", "-f", str(ROOT / "deploy" / "docker-compose.prod.yml")]
    server_override = ROOT / "deploy" / "docker-compose.server.yml"
    if server_override.is_file():
        compose.extend(["-f", str(server_override)])
    compose.extend(["--env-file", str(ENV_FILE)])
    try:
        result = _run_host_command(compose + ["ps", "-q", "backend"])
        if result.returncode != 0:
            return [f"远端 PG 备份检查失败（查询 backend）: {_command_detail(result)}"]
        container_ids = result.stdout.strip().splitlines()
        if not container_ids:
            return ["远端 PG 备份检查失败: backend 容器未运行"]
        container_id = container_ids[0]

        container_script = f"/tmp/sakura-backup-check-{os.getpid()}.py"
        result = _run_host_command(
            ["docker", "cp", str(ROOT / "deploy" / "backup_upload.py"), f"{container_id}:{container_script}"]
        )
        if result.returncode != 0:
            return [f"远端 PG 备份检查失败（复制检查脚本）: {_command_detail(result)}"]
        try:
            result = _run_host_command(
                [
                    "docker",
                    "exec",
                    container_id,
                    "python",
                    container_script,
                    "--check-latest",
                    "--key",
                    REMOTE_BACKUP_PREFIX,
                    "--max-age-hours",
                    str(threshold),
                ]
            )
        finally:
            try:
                _run_host_command(["docker", "exec", container_id, "rm", "-f", container_script])
            except (OSError, subprocess.SubprocessError):
                pass
        if result.returncode != 0:
            return [f"远端 PG 备份检查失败: {_command_detail(result)}"]
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"远端 PG 备份检查失败（{type(exc).__name__}）"]
    return errors


def check_once(*, strict_ops: bool = False) -> list[str]:
    errors: list[str] = []

    try:
        status, body = http_get("/health/ready")
        payload = json.loads(body)
        checks = payload.get("checks") if isinstance(payload, dict) else None
        if (
            status != 200
            or not isinstance(payload, dict)
            or payload.get("status") != "ready"
            or not isinstance(checks, dict)
            or checks.get("database") is not True
        ):
            errors.append(f"/health/ready 异常: HTTP {status} body={body[:120]}")
    except Exception as exc:
        errors.append(f"/health/ready 请求失败: {exc}")

    try:
        status, body = http_get("/api/v1/photos/public?limit=1")
        if status != 200:
            errors.append(f"/api/v1/photos/public 异常: HTTP {status}")
        else:
            json.loads(body)
    except Exception as exc:
        errors.append(f"/api/v1/photos/public 请求失败: {exc}")

    try:
        status, body = http_get("/sitemap.xml")
        if status != 200 or "<urlset" not in body:
            errors.append(f"/sitemap.xml 异常: HTTP {status}")
    except Exception as exc:
        errors.append(f"/sitemap.xml 请求失败: {exc}")

    errors.extend(check_disk_usage(strict_ops=strict_ops))
    errors.extend(check_local_pg_dump(strict_ops=strict_ops))
    errors.extend(check_remote_pg_dump(strict_ops=strict_ops))
    return errors


def read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    if not ENV_FILE.is_file():
        return values
    for line in ENV_FILE.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def send_alert(subject: str, text: str) -> None:
    if not ALERT_EMAIL:
        log("未配置 ALERT_EMAIL_TO，跳过邮件告警")
        return
    env = read_env()
    api_key = env.get("RESEND_API_KEY", "").strip()
    sender = env.get("RESEND_FROM", "视觉百花 <noreply@buct-sakura.cn>").strip()
    if not api_key:
        log("未配置 RESEND_API_KEY，跳过邮件告警")
        return
    payload = json.dumps(
        {
            "from": sender,
            "to": [ALERT_EMAIL],
            "subject": subject,
            "text": text,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            resp.read()
        log(f"告警邮件已发送 → {ALERT_EMAIL}")
    except Exception as exc:  # 告警失败不能影响退出码语义
        log(f"告警邮件发送失败: {exc}")


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def save_state(state: dict) -> None:
    data = json.dumps(state, ensure_ascii=False)
    for candidate in (STATE_FILE, Path("/tmp") / "sakura-uptime-state.json"):
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            candidate.write_text(data)
            return
        except Exception as exc:
            log(f"状态写入失败（{candidate}）: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="巡检站点、磁盘及 PostgreSQL 备份")
    parser.add_argument(
        "--strict-ops", action="store_true",
        help="启用磁盘、本地和远端备份巡检，未设置阈值时使用 85%%、30h 和 36h",
    )
    # 库调用默认使用普通巡检，只有 CLI 入口读取进程参数。
    args = parser.parse_args(argv or [])
    state = load_state()
    errors: list[str] = []
    for attempt in (1, 2):
        errors = check_once(strict_ops=True) if args.strict_ops else check_once()
        if not errors:
            break
        if attempt == 1:
            log("首次巡检失败，10 秒后重试…")
            time.sleep(10)

    now = datetime.now().astimezone()
    if not errors:
        if state.get("down_since"):
            since = state["down_since"]
            send_alert("【视觉百花】站点已恢复正常", f"站点恢复正常。\n异常开始时间：{since}\n恢复时间：{now.isoformat()}")
            log("站点已恢复")
            state.pop("down_since", None)
            state.pop("last_alert_at", None)
        log(f"巡检通过：{BASE_URL}（{now.strftime('%F %T')}）")
        save_state(state)
        return 0

    detail = "\n".join(f"- {e}" for e in errors)
    log(f"巡检失败（{len(errors)} 项）：\n{detail}")
    state.setdefault("down_since", now.isoformat())
    last_alert = state.get("last_alert_at")
    cooldown = timedelta(minutes=ALERT_COOLDOWN_MINUTES)
    should_alert = True
    if last_alert:
        try:
            should_alert = now - datetime.fromisoformat(last_alert) >= cooldown
        except Exception:
            should_alert = True
    if should_alert:
        send_alert(
            "【视觉百花】站点异常告警",
            f"检测时间：{now.isoformat()}\n站点：{BASE_URL}\n失败项：\n{detail}\n\n"
            f"异常开始：{state['down_since']}（同一故障 {ALERT_COOLDOWN_MINUTES} 分钟内只告警一次）",
        )
        state["last_alert_at"] = now.isoformat()
    save_state(state)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
