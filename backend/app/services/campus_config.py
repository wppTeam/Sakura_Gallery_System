"""高校/站点配置加载器（开源可配置化单源）。

默认加载仓库内置的 ``backend/config/campus.default.json``（北京化工大学 / 视觉百花）；
外校社团自部署时，只需将环境变量 ``CAMPUS_CONFIG_PATH`` 指向自己的 JSON 文件，
即可零代码替换校名、校区、认证邮箱后缀、地标视觉锚点、四季花信与创作台风格配方。
"""
from __future__ import annotations

import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_PATH = Path(__file__).resolve().parents[1] / "config" / "campus.default.json"


@lru_cache(maxsize=2)
def _load_raw_config(override_path: str) -> dict[str, Any]:
    base: dict[str, Any] = {}
    if _DEFAULT_PATH.is_file():
        base = json.loads(_DEFAULT_PATH.read_text(encoding="utf-8"))
    if override_path:
        custom_path = Path(override_path)
        if custom_path.is_file():
            try:
                custom = json.loads(custom_path.read_text(encoding="utf-8"))
                if isinstance(custom, dict):
                    base = {**base, **custom}
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to parse CAMPUS_CONFIG_PATH=%s: %s", override_path, exc)
    return base


def get_campus_config() -> dict[str, Any]:
    override = (os.environ.get("CAMPUS_CONFIG_PATH") or "").strip()
    return _load_raw_config(override)


def get_landmark(key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    target = key.strip().lower()
    for item in get_campus_config().get("landmarks") or []:
        if str(item.get("key") or "").lower() == target:
            return item
    return None


def get_art_style(key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    target = key.strip().lower()
    for item in get_campus_config().get("art_styles") or []:
        if str(item.get("key") or "").lower() == target:
            return item
    return None


def get_light_mood(key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    target = key.strip().lower()
    for item in get_campus_config().get("light_moods") or []:
        if str(item.get("key") or "").lower() == target:
            return item
    return None


def get_season_preset(key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    target = key.strip().lower()
    for item in get_campus_config().get("seasons") or []:
        if str(item.get("key") or "").lower() == target:
            return item
    return None


def get_campus_email_domains() -> tuple[str, ...]:
    raw = get_campus_config().get("campus_email_domains") or ["@buct.edu.cn", "@mail.buct.edu.cn"]
    domains: list[str] = []
    for value in raw:
        domain = str(value).strip().lower().lstrip("@")
        if domain:
            domains.append(f"@{domain}")
    return tuple(domains)

