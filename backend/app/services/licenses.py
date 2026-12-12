"""开源与作品授权协议单源注册表（AGENTS.md §1 / §5）。

统一规范作品协议代码、展示名称、协议链接、可商用/可二创语义与开源判定，
供上传校验、作品序列化、开源随机一图 API、详情引用与 AI Remix 授权判定共用。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class LicenseSpec:
    code: str
    name: str
    short_name: str
    url: str
    summary: str
    allows_commercial: bool
    allows_derivative: bool
    requires_attribution: bool
    is_open: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


LICENSES: tuple[LicenseSpec, ...] = (
    LicenseSpec(
        code="CC0",
        name="CC0 1.0 公共领域奉献",
        short_name="CC0 1.0",
        url="https://creativecommons.org/publicdomain/zero/1.0/deed.zh-hans",
        summary="完全开源释放至公共领域，可自由下载、二创、商用，署名非强制但鼓励。",
        allows_commercial=True,
        allows_derivative=True,
        requires_attribution=False,
        is_open=True,
    ),
    LicenseSpec(
        code="CC-BY-4.0",
        name="CC BY 4.0 署名开源许可",
        short_name="CC BY 4.0",
        url="https://creativecommons.org/licenses/by/4.0/deed.zh-hans",
        summary="可自由共享、改编、AI 二创与商用，只需按规范署名原作者并标明协议。",
        allows_commercial=True,
        allows_derivative=True,
        requires_attribution=True,
        is_open=True,
    ),
    LicenseSpec(
        code="CC-BY-SA-4.0",
        name="CC BY-SA 4.0 署名-相同方式共享",
        short_name="CC BY-SA 4.0",
        url="https://creativecommons.org/licenses/by-sa/4.0/deed.zh-hans",
        summary="可自由共享、二创与商用，需署名原作者且衍生作品须以相同协议开源分享。",
        allows_commercial=True,
        allows_derivative=True,
        requires_attribution=True,
        is_open=True,
    ),
    LicenseSpec(
        code="BUCT-NC",
        name="北化校园非商用共享（署名-非商用）",
        short_name="CC BY-NC 4.0",
        url="https://creativecommons.org/licenses/by-nc/4.0/deed.zh-hans",
        summary="允许用于学习、答辩 PPT、社团海报等非商用场景，需署名，禁止商业用途。",
        allows_commercial=False,
        allows_derivative=True,
        requires_attribution=True,
        is_open=False,
    ),
    LicenseSpec(
        code="ARR",
        name="保留所有权利（仅限站内欣赏）",
        short_name="保留所有权利",
        url="",
        summary="默认保留全部著作权；转载、二次创作或任何使用前请先联系作者获得许可。",
        allows_commercial=False,
        allows_derivative=False,
        requires_attribution=True,
        is_open=False,
    ),
)

LICENSE_BY_CODE: dict[str, LicenseSpec] = {spec.code: spec for spec in LICENSES}
OPEN_LICENSE_CODES: tuple[str, ...] = tuple(spec.code for spec in LICENSES if spec.is_open)
REMIXABLE_LICENSE_CODES: tuple[str, ...] = tuple(
    spec.code for spec in LICENSES if spec.allows_derivative
)

_ALIASES: dict[str, str] = {
    "cc0": "CC0",
    "cc0-1.0": "CC0",
    "cc0 1.0": "CC0",
    "cc-by": "CC-BY-4.0",
    "cc-by-4.0": "CC-BY-4.0",
    "cc by 4.0": "CC-BY-4.0",
    "cc-by-sa": "CC-BY-SA-4.0",
    "cc-by-sa-4.0": "CC-BY-SA-4.0",
    "cc by-sa 4.0": "CC-BY-SA-4.0",
    "buct-nc": "BUCT-NC",
    "cc-by-nc": "BUCT-NC",
    "cc-by-nc-4.0": "BUCT-NC",
    "arr": "ARR",
    "all-rights-reserved": "ARR",
}


def normalize_license(raw: Optional[str]) -> Optional[str]:
    """把用户输入或别名规范为标准协议代码；空值返回 None，非法值抛 ValueError。"""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    canonical = _ALIASES.get(text.lower()) or (text if text in LICENSE_BY_CODE else None)
    if canonical is None:
        allowed = ", ".join(LICENSE_BY_CODE.keys())
        raise ValueError(f"不支持的授权协议「{text}」，可选：{allowed}")
    return canonical


def license_detail(code: Optional[str]) -> Optional[dict[str, Any]]:
    if not code:
        return None
    spec = LICENSE_BY_CODE.get(code)
    return spec.to_dict() if spec else None


def is_open_license(code: Optional[str]) -> bool:
    spec = LICENSE_BY_CODE.get(code or "")
    return bool(spec and spec.is_open)


def allows_remix(code: Optional[str]) -> bool:
    spec = LICENSE_BY_CODE.get(code or "")
    return bool(spec and spec.allows_derivative)


def list_licenses() -> list[dict[str, Any]]:
    return [spec.to_dict() for spec in LICENSES]
