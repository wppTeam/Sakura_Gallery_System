"""
Image processing service for thumbnails, compression, responsive variants,
LQIP placeholders and EXIF sanitization.

AGENTS.md §6（必须遵守）:
1. 原图只读、保留原始构图 —— 任何派生物都不得裁切；
2. 只缩小不放大（never upscale）；
3. 缩略图 / 压缩图 / 变体按 EXIF Orientation 呈现正确方向，原图文件永不改写；
4. 派生物幂等：目标文件已存在则跳过，``force=True`` 时重建；
5. EXIF 入库前脱敏：GPSInfo / MakerNote / 序列号 / Artist 等一律剥离。

派生规格:
- 缩略图 ``create_thumbnail``      : JPEG，长边 640，≤1MB
- 压缩图 ``create_compressed``     : JPEG，长边 ≤1600，≤5MB
- 响应式变体 ``generate_variants`` : WebP 主用 + JPEG 兜底，长边 320/640/1080/1600/2400
- LQIP ``create_lqip``             : 长边 20 的 WebP data URI（免 blurhash 依赖）
"""
from __future__ import annotations

import base64
import contextlib
import io
import math
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from PIL import Image, ImageFilter, ImageOps
from PIL.ExifTags import TAGS

from app.core.config import get_settings

# 放行高像素相机原图，同时在解码前拦截异常解压炸弹。
Image.MAX_IMAGE_PIXELS = 80_000_000

settings = get_settings()


# 缩略图：前端瀑布流卡片使用，长边 640 足够 2x 屏
THUMBNAIL_LONG_EDGE = 640
THUMBNAIL_QUALITY = 82
THUMBNAIL_MAX_BYTES = 1024 * 1024  # 1MB

# 压缩图：详情页 / 未登录浏览，长边 1600 对齐变体档位
COMPRESSED_LONG_EDGE = 1600
COMPRESSED_QUALITY = 85
COMPRESSED_MAX_BYTES = 5 * 1024 * 1024  # 5MB

# 响应式变体档位（AGENTS.md §6）。只生成不超过原图长边的档位，绝不放大。
VARIANT_LONG_EDGES = (320, 640, 1080, 1600, 2400)
VARIANT_WEBP_QUALITY = 82
VARIANT_JPEG_QUALITY = 82

# LQIP：20px 内联占位图
LQIP_LONG_EDGE = 20
LQIP_QUALITY = 42

# EXIF 白名单：只保留摄影参数与时间，其余（尤其是 GPS）一律丢弃。
EXIF_WHITELIST = frozenset({
    # 机身与镜头
    "Make",
    "Model",
    "LensMake",
    "LensModel",
    "LensSpecification",
    "Software",
    # 时间
    "DateTime",
    "DateTimeOriginal",
    "DateTimeDigitized",
    "OffsetTime",
    "OffsetTimeOriginal",
    "OffsetTimeDigitized",
    "SubsecTime",
    "SubsecTimeOriginal",
    "SubsecTimeDigitized",
    # 曝光参数
    "ExposureTime",
    "FNumber",
    "ISOSpeedRatings",
    "PhotographicSensitivity",
    "FocalLength",
    "FocalLengthIn35mmFilm",
    "ExposureBiasValue",
    "ExposureProgram",
    "ExposureMode",
    "MeteringMode",
    "WhiteBalance",
    "Flash",
    "LightSource",
    "MaxApertureValue",
    "ShutterSpeedValue",
    "ApertureValue",
    "DigitalZoomRatio",
    # 尺寸 / 色彩
    "Orientation",
    "ColorSpace",
    "ExifImageWidth",
    "ExifImageHeight",
    "PixelXDimension",
    "PixelYDimension",
    # 场景
    "SceneCaptureType",
    "Contrast",
    "Saturation",
    "Sharpness",
    "SubjectDistanceRange",
})

# 明确禁止入库的敏感字段（即使将来白名单误加也要挡住）。用于测试与审计。
EXIF_FORBIDDEN_FIELDS = frozenset({
    "GPSInfo",
    "MakerNote",
    "UserComment",
    "Artist",
    "Copyright",
    "ImageDescription",
    "XPAuthor",
    "XPComment",
    "XPKeywords",
    "XPSubject",
    "XPTitle",
    "CameraOwnerName",
    "BodySerialNumber",
    "LensSerialNumber",
    "SerialNumber",
    "ImageUniqueID",
    "HostComputer",
    "OwnerName",
    "SensitivityType",
})

# 这些标签在 EXIF 中是有理数（numerator/denominator），入库前统一转 float
_RATIONAL_EXIF_KEYS = frozenset({
    "ExposureTime",
    "FNumber",
    "FocalLength",
    "ExposureBiasValue",
    "MaxApertureValue",
    "ApertureValue",
    "ShutterSpeedValue",
    "DigitalZoomRatio",
})


def _release_memory() -> None:
    """把 Pillow 大图解码占过的堆页还给操作系统（glibc malloc_trim）。

    24MP 原图解码后 glibc 会把 arena 留在进程里，RSS 可能长期停在数百 MB；
    2c4g 上再叠加并发上传就容易被 cgroup OOM kill。每次处理完主动 trim，
    RSS 能回落到接近处理前水平（非 glibc 平台静默跳过）。
    """
    # 非 glibc 平台（musl 等）没有 malloc_trim，释放失败不影响主流程
    with contextlib.suppress(Exception):  # pragma: no cover - 依赖平台 libc
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)


def _json_safe(value: Any) -> Any:
    """把 EXIF 中的 bytes / IFDRational / tuple 转成 JSON 可序列化值。"""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        # 大疆等机型 EXIF 会写 NaN/Inf；PG jsonb 拒绝非有限浮点
        return value if math.isfinite(value) else None
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8").replace("\x00", "")
        except UnicodeDecodeError:
            return None
    # IFDRational / Fraction 等有理数
    if hasattr(value, "numerator") and hasattr(value, "denominator"):
        try:
            result = round(float(value), 6)
            return result if math.isfinite(result) else None
        except (TypeError, ValueError, ZeroDivisionError):
            return None
    if isinstance(value, (tuple, list)):
        items = [_json_safe(item) for item in value]
        return [item for item in items if item is not None]
    if isinstance(value, dict):
        cleaned: Dict[str, Any] = {}
        for key, item in value.items():
            safe_item = _json_safe(item)
            if safe_item is not None:
                cleaned[str(key).replace("\x00", "")] = safe_item
        return cleaned
    try:
        return str(value).replace("\x00", "")
    except Exception:  # pragma: no cover - 防御性兜底
        return None


def _read_exif(image_path: str) -> Dict[str, Any]:
    """读取原始 EXIF（可读键名），不做脱敏。"""
    raw_exif: Dict[str, Any] = {}
    try:
        with Image.open(image_path) as img:
            exif_raw = img._getexif()
    except Exception:
        return raw_exif
    if not exif_raw:
        return raw_exif
    for tag_id, value in exif_raw.items():
        name = TAGS.get(tag_id, str(tag_id))
        raw_exif[name] = value
    return raw_exif


def sanitize_exif(exif_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    按白名单脱敏 EXIF。

    - 只保留 :data:`EXIF_WHITELIST` 中的摄影参数；
    - GPSInfo / MakerNote / 机身与镜头序列号 / Artist 等一律丢弃；
    - 输出保证 ``json.dumps`` 可序列化。
    """
    cleaned: Dict[str, Any] = {}
    for key, value in (exif_data or {}).items():
        if key in EXIF_FORBIDDEN_FIELDS or key not in EXIF_WHITELIST:
            continue
        if key in _RATIONAL_EXIF_KEYS and isinstance(value, (tuple, list)) and len(value) == 2:
            try:
                value = float(value[0]) / float(value[1]) if float(value[1]) else None
            except (TypeError, ValueError, ZeroDivisionError):
                value = None
        safe_value = _json_safe(value)
        if safe_value is not None and safe_value != "":
            cleaned[key] = safe_value
    return cleaned


def extract_safe_exif(image_path: str) -> Dict[str, Any]:
    """读取并脱敏 EXIF；入库必须使用这个函数。"""
    return sanitize_exif(_read_exif(image_path))


def extract_exif(image_path: str) -> Dict[str, Any]:
    """
    读取原始 EXIF（未脱敏，仅白名单过滤之外的兼容入口）。

    .. deprecated::
        公开响应 / 入库请使用 :func:`extract_safe_exif`。
        此函数保留仅为兼容旧脚本与诊断用途。
    """
    return {
        key: _json_safe(value)
        for key, value in _read_exif(image_path).items()
        if _json_safe(value) is not None
    }


def _display_size(image_path: str) -> tuple[int, int]:
    """返回按 EXIF Orientation 校正后的显示尺寸（不裁切原图文件）。"""
    with Image.open(image_path) as img:
        width, height = img.size
        try:
            orientation = img.getexif().get(0x0112)
        except Exception:
            orientation = None
    if orientation in (5, 6, 7, 8):
        width, height = height, width
    return width, height


def _load_oriented(image_path: str) -> Image.Image:
    """打开图片并按 EXIF Orientation 校正方向（返回独立图像，原文件不动）。"""
    with Image.open(image_path) as src:
        img = ImageOps.exif_transpose(src)
        img.load()
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    return img


def _resize_long_edge(img: Image.Image, long_edge: int) -> Image.Image:
    """等比缩放到指定长边；原图长边不足时原样返回（绝不放大）。"""
    width, height = img.size
    current = max(width, height)
    if current <= long_edge:
        return img
    scale = long_edge / float(current)
    new_width = max(1, int(round(width * scale)))
    new_height = max(1, int(round(height * scale)))
    return img.resize((new_width, new_height), Image.Resampling.LANCZOS)


def _write_jpeg_with_limit(
    img: Image.Image,
    target_path: str,
    start_quality: int = 82,
    max_size_bytes: int = THUMBNAIL_MAX_BYTES,
) -> int:
    """写渐进式 JPEG，按质量阶梯回退直到不超过 max_size_bytes。返回文件字节数。"""
    size = 0
    for quality in (start_quality, 78, 72, 66, 60, 52):
        img.save(target_path, "JPEG", quality=quality, optimize=True, progressive=True)
        size = os.path.getsize(target_path)
        if size <= max_size_bytes:
            return size
    return size


def _save_thumbnail_from_image(
    source_img: Image.Image,
    thumb_path: str,
    max_width: int = THUMBNAIL_LONG_EDGE,
    quality: int = THUMBNAIL_QUALITY,
    max_size_bytes: int = THUMBNAIL_MAX_BYTES,
) -> tuple[str, int, int, Image.Image]:
    img = _resize_long_edge(source_img, max_width)
    Path(thumb_path).parent.mkdir(parents=True, exist_ok=True)
    _write_jpeg_with_limit(img, thumb_path, start_quality=quality, max_size_bytes=max_size_bytes)
    width, height = img.size
    return thumb_path, width, height, img


def _save_compressed_from_image(
    source_img: Image.Image,
    compressed_path: str,
    max_size_bytes: int = COMPRESSED_MAX_BYTES,
    max_long_edge: int = COMPRESSED_LONG_EDGE,
) -> tuple[str, int, int, int, Image.Image]:
    img = _resize_long_edge(source_img, max_long_edge)
    Path(compressed_path).parent.mkdir(parents=True, exist_ok=True)

    edge = max(img.size)
    size = _write_jpeg_with_limit(
        img,
        compressed_path,
        start_quality=COMPRESSED_QUALITY,
        max_size_bytes=max_size_bytes,
    )
    while size > max_size_bytes and edge > 800:
        edge = max(800, int(edge * 0.85))
        img = _resize_long_edge(img, edge)
        size = _write_jpeg_with_limit(
            img,
            compressed_path,
            start_quality=70,
            max_size_bytes=max_size_bytes,
        )
    width, height = img.size
    return compressed_path, width, height, size, img


def create_thumbnail(
    image_path: str,
    thumb_path: str,
    max_width: int = THUMBNAIL_LONG_EDGE,
    quality: int = THUMBNAIL_QUALITY,
    max_size_bytes: int = THUMBNAIL_MAX_BYTES,
) -> tuple[str, int, int]:
    """
    生成等比缩略图（长边=``max_width``，不裁切，不放大）。

    Args:
        image_path: 原图路径
        thumb_path: 缩略图输出路径（JPEG）
        max_width: 缩略图长边上限
        quality: JPEG 初始质量
        max_size_bytes: 文件大小上限

    Returns:
        tuple: ``(thumb_path, thumb_width, thumb_height)``
    """
    img = _load_oriented(image_path)
    out_path, width, height, _ = _save_thumbnail_from_image(
        img, thumb_path, max_width=max_width, quality=quality, max_size_bytes=max_size_bytes
    )
    return out_path, width, height


def create_compressed(
    image_path: str,
    compressed_path: str,
    max_size_bytes: int = COMPRESSED_MAX_BYTES,
    max_long_edge: int = COMPRESSED_LONG_EDGE,
) -> tuple[str, int, int, int]:
    """
    生成详情页用压缩图：长边 ≤ ``max_long_edge``（默认 1600），文件 ≤ ``max_size_bytes``。

    不裁切、不放大；质量不够时逐级降质量，再逐级缩小尺寸（不低于 800 长边）。

    Returns:
        tuple: ``(compressed_path, width, height, file_size_bytes)``
    """
    img = _load_oriented(image_path)
    out_path, width, height, size, _ = _save_compressed_from_image(
        img, compressed_path, max_size_bytes=max_size_bytes, max_long_edge=max_long_edge
    )
    return out_path, width, height, size


def _generate_variants_from_image(
    source_img: Image.Image,
    output_dir: str,
    stem: str,
    sizes: Optional[Sequence[int]] = None,
    webp_quality: int = VARIANT_WEBP_QUALITY,
    jpeg_quality: int = VARIANT_JPEG_QUALITY,
    force: bool = False,
) -> tuple[Dict[int, Dict[str, Any]], Optional[Image.Image], Optional[Image.Image]]:
    requested = tuple(sizes) if sizes else VARIANT_LONG_EDGES
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    img = source_img
    native_long_edge = max(img.size)
    targets = sorted({int(size) for size in requested if 0 < int(size) <= native_long_edge})
    if not targets:
        targets = [native_long_edge]

    variants: Dict[int, Dict[str, Any]] = {}
    img_1600: Optional[Image.Image] = None
    img_640: Optional[Image.Image] = None
    # 从大到小逐级缩放（避免每次从 6000px 原图重采样），同时缓存 ≤1600 / ≤640 供后续复用
    for size in sorted(targets, reverse=True):
        img = _resize_long_edge(img, size)
        if img_1600 is None and max(img.size) <= COMPRESSED_LONG_EDGE:
            img_1600 = img
        if img_640 is None and max(img.size) <= THUMBNAIL_LONG_EDGE:
            img_640 = img
        webp_path = out_dir / f"{stem}_{size}.webp"
        jpeg_path = out_dir / f"{stem}_{size}.jpg"
        already_exists = (
            not force
            and webp_path.exists()
            and jpeg_path.exists()
            and webp_path.stat().st_size > 0
            and jpeg_path.stat().st_size > 0
        )
        if not already_exists:
            img.save(webp_path, "WEBP", quality=webp_quality, method=4)
            img.save(jpeg_path, "JPEG", quality=jpeg_quality, optimize=True, progressive=True)
        width, height = img.size
        variants[size] = {
            "width": width,
            "height": height,
            "webp": str(webp_path),
            "jpeg": str(jpeg_path),
            "webp_bytes": os.path.getsize(webp_path),
            "jpeg_bytes": os.path.getsize(jpeg_path),
        }
    return variants, img_1600, img_640


def generate_variants(
    image_path: str,
    output_dir: str,
    photo_uuid: Optional[str] = None,
    sizes: Optional[Sequence[int]] = None,
    webp_quality: int = VARIANT_WEBP_QUALITY,
    jpeg_quality: int = VARIANT_JPEG_QUALITY,
    force: bool = False,
) -> Dict[int, Dict[str, Any]]:
    """
    生成响应式变体：每个档位同时输出 WebP（主用）与 JPEG（兜底）。

    - 档位默认 ``320/640/1080/1600/2400``；
    - 只生成不超过原图长边的档位（原图小于 320 时用原长边一档），绝不放大；
    - 不裁切，按 EXIF Orientation 输出。

    Returns:
        dict: ``{size: {"width", "height", "webp", "jpeg", "webp_bytes", "jpeg_bytes"}}``
    """
    stem = photo_uuid or Path(image_path).stem
    img = _load_oriented(image_path)
    variants, _, _ = _generate_variants_from_image(
        img,
        output_dir,
        stem=stem,
        sizes=sizes,
        webp_quality=webp_quality,
        jpeg_quality=jpeg_quality,
        force=force,
    )
    return variants


def create_redacted_images(
    original_path: str,
    output_dir: str,
    photo_uuid: str,
    *,
    long_edge: int = 1600,
    thumb_edge: int = 640,
    force: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """生成人像脱敏图：强高斯模糊 + 像素化，确保无法辨认被摄者。

    只缩小不放大、保留原始构图（不裁切），与原图一样按 EXIF Orientation 呈现。
    输出 ``{output_dir}/{uuid}_redacted.jpg``（长边 1600）与
    ``{uuid}_redacted_thumb.jpg``（长边 640）。已存在则跳过，``force=True`` 重建。
    """
    os.makedirs(output_dir, exist_ok=True)
    results: Dict[str, Dict[str, Any]] = {}
    targets = (("redacted", long_edge), ("redacted_thumb", thumb_edge))
    pending = [
        (name, edge)
        for name, edge in targets
        if force or not os.path.exists(os.path.join(output_dir, f"{photo_uuid}_{name}.jpg"))
    ]
    if not pending:
        for name, _edge in targets:
            path = os.path.join(output_dir, f"{photo_uuid}_{name}.jpg")
            with Image.open(path) as existing:
                results[name] = {"path": path, "width": existing.width, "height": existing.height}
        return results

    img = _load_oriented(original_path)
    try:
        for name, edge in pending:
            resized = _resize_long_edge(img, edge)
            # 模糊半径按短边比例，缩略图也足够强（短边 6% ≈ 人像完全不可辨认）
            radius = max(8.0, min(resized.size) * 0.06)
            blurred = resized.filter(ImageFilter.GaussianBlur(radius=radius))
            # 轻度像素化叠加：即使大半径模糊仍残留轮廓，也看不出五官
            small = blurred.resize(
                (max(8, blurred.width // 14), max(8, blurred.height // 14)),
                Image.Resampling.BILINEAR,
            )
            pixelated = small.resize(blurred.size, Image.Resampling.NEAREST)
            path = os.path.join(output_dir, f"{photo_uuid}_{name}.jpg")
            pixelated.convert("RGB").save(
                path, "JPEG", quality=80, optimize=True, progressive=True
            )
            results[name] = {
                "path": path,
                "width": pixelated.width,
                "height": pixelated.height,
            }
    finally:
        _release_memory()
    return results


def _build_placeholder_from_image(source_img: Image.Image) -> tuple[str, str]:
    """从内存中的图像生成 20px 内联占位图 data URI 与主色，避免重复解码原图。"""
    img = _resize_long_edge(source_img, LQIP_LONG_EDGE)
    buffer = io.BytesIO()
    img.save(buffer, "WEBP", quality=LQIP_QUALITY, method=4)
    data_uri = "data:image/webp;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    color_img = img.resize((1, 1), Image.Resampling.BILINEAR)
    red, green, blue = color_img.getpixel((0, 0))[:3]
    return data_uri, "#{:02x}{:02x}{:02x}".format(red, green, blue)


def _build_placeholder(image_path: str) -> tuple[str, str]:
    """生成 20px 内联占位图 data URI 与主色，用于消除加载跳动。"""
    return _build_placeholder_from_image(_load_oriented(image_path))


def create_lqip(image_path: str) -> str:
    """生成 LQIP 内联占位图（``data:image/webp;base64,...``，长边 ≤ 20px）。"""
    return _build_placeholder(image_path)[0]


def create_lqip_meta(image_path: str) -> Dict[str, str]:
    """生成 LQIP 占位图 + 主色，返回 ``{"lqip": data_uri, "color": "#rrggbb"}``。"""
    data_uri, color = _build_placeholder(image_path)
    return {"lqip": data_uri, "color": color}


def get_image_dimensions(image_path: str) -> tuple[int, int]:
    """读取原图像素尺寸（不做 Orientation 校正，保持历史语义）。"""
    with Image.open(image_path) as img:
        return img.size


def extract_date_taken(exif_data: Dict[str, Any]) -> Optional[datetime]:
    """从（已脱敏的）EXIF 中解析拍摄时间。"""
    for field in ("DateTimeOriginal", "DateTime", "DateTimeDigitized"):
        value = (exif_data or {}).get(field)
        if not value or not isinstance(value, str):
            continue
        try:
            return datetime.strptime(value, "%Y:%m:%d %H:%M:%S")
        except ValueError:
            continue
    return None


_IMAGE_FORMAT_MIME = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
    "GIF": "image/gif",
}


def _detect_image_mime(path: str) -> Optional[str]:
    """按 Pillow 解析出的真实格式返回 MIME（客户端 Content-Type 不可信）。"""
    try:
        with Image.open(path) as image:
            return _IMAGE_FORMAT_MIME.get((image.format or "").upper())
    except Exception:  # noqa: BLE001
        return None


def process_uploaded_image(
    original_path: str,
    photo_uuid: str,
    output_dir: Optional[str] = None,
    *,
    variants_dir: Optional[str] = None,
    generate_placeholder: bool = True,
    force: bool = False,
    strict: bool = False,
) -> Dict[str, Any]:
    """
    处理上传图：方向校正尺寸、脱敏 EXIF、缩略图、压缩图、LQIP（可选变体）。

    保持向后兼容：原有三个位置参数 ``(original_path, photo_uuid, output_dir)``
    与返回字典键 ``width/height/thumb_path/compressed_path/exif_data/captured_at``
    均不变；新增键 ``lqip``、``lqip_color``、``variants``。

    Args:
        original_path: 原图路径（只读，不会被改写）
        photo_uuid: 照片 UUID，用于派生文件名
        output_dir: 缩略图/压缩图输出目录，默认 ``uploads/thumbnails``
        variants_dir: 指定时生成 WebP/JPEG 响应式变体到该目录
        generate_placeholder: 是否生成 LQIP（``exif_data["_lqip"]``）
        force: 已存在的派生物是否重建（默认幂等跳过）
        strict: 为 True 时异常向上抛出（种子脚本/测试使用）

    Returns:
        dict: 处理结果
    """
    results: Dict[str, Any] = {
        "width": None,
        "height": None,
        "thumb_path": None,
        "compressed_path": None,
        "exif_data": {},
        "captured_at": None,
        "lqip": None,
        "lqip_color": None,
        "variants": {},
        "mime_type": None,
        "spectrum": None,
        "palette_colors": [],
        "dhash": None,
    }

    try:
        # 0. 真实格式（客户端声明的 Content-Type 可能是错的，如 PNG 命名为 .jpg）
        results["mime_type"] = _detect_image_mime(original_path)

        # 1. 显示尺寸（按 Orientation 校正，不裁切）
        width, height = _display_size(original_path)
        results["width"] = width
        results["height"] = height

        # 2. 脱敏 EXIF + 拍摄时间
        exif_data = extract_safe_exif(original_path)
        results["exif_data"] = exif_data
        results["captured_at"] = extract_date_taken(exif_data)

        # 3–6. 单次解码原图，按 2400 → 1600 → 1080 → 640 → 320 → 20px 级联下采样，
        # 避免对 24MP 原图重复解码 4 次造成 CPU 与 512m 内存峰值翻倍。
        derived_dir = Path(output_dir) if output_dir else (Path(settings.UPLOAD_DIR) / "thumbnails")
        derived_dir.mkdir(parents=True, exist_ok=True)

        thumb_path = derived_dir / f"{photo_uuid}_thumb.jpg"
        compressed_path = derived_dir / f"{photo_uuid}_compressed.jpg"
        need_thumb = force or not thumb_path.exists() or thumb_path.stat().st_size == 0
        need_compressed = force or not compressed_path.exists() or compressed_path.stat().st_size == 0

        base_img: Optional[Image.Image] = None
        img_1600: Optional[Image.Image] = None
        img_640: Optional[Image.Image] = None

        if variants_dir or need_compressed or need_thumb or generate_placeholder:
            base_img = _load_oriented(original_path)

        if variants_dir and base_img is not None:
            variants, img_1600, img_640 = _generate_variants_from_image(
                base_img, variants_dir, stem=photo_uuid, force=force
            )
            results["variants"] = variants

        # 压缩图（长边 ≤1600）：复用已下采样的 1600px 图，再立刻释放超大原图对象
        if need_compressed and base_img is not None:
            comp_source = img_1600 if img_1600 is not None else base_img
            _, _, _, _, img_1600 = _save_compressed_from_image(comp_source, str(compressed_path))
        results["compressed_path"] = str(compressed_path)

        # 缩略图（长边 640）：复用已下采样的 640px 或 1600px 图
        if need_thumb and base_img is not None:
            thumb_source = img_640 or img_1600 or base_img
            _, _, _, img_640 = _save_thumbnail_from_image(thumb_source, str(thumb_path))
        results["thumb_path"] = str(thumb_path)

        # 提前释放完整原图内存，后续 LQIP 只用 640px 小图
        lqip_source = img_640 or img_1600 or base_img
        base_img = None
        img_1600 = None

        # LQIP 内联占位图
        if generate_placeholder and lqip_source is not None:
            lqip_uri, lqip_color = _build_placeholder_from_image(lqip_source)
            results["lqip"] = lqip_uri
            results["lqip_color"] = lqip_color
            exif_data["_lqip"] = lqip_uri
            exif_data["_lqip_color"] = lqip_color
        lqip_source = None
        img_640 = None

        # 视觉签名：缩略图 dhash，供「视觉相似」与审核查重使用（失败不影响上传）
        try:
            from app.services.visual_similarity import compute_dhash

            signature_source = results["thumb_path"] or results["compressed_path"] or original_path
            dhash = compute_dhash(str(signature_source))
            if dhash:
                results["dhash"] = dhash
                exif_data["_dhash"] = dhash
        except Exception:  # noqa: BLE001 - 签名是锦上添花
            pass

        # 樱色光谱 + 5 色灵感调色板：用缩略图采样主色（失败不影响上传）
        try:
            from app.services.spectrum import classify_image, extract_palette_colors

            spectrum_source = (
                results["thumb_path"] if results.get("thumb_path") else original_path
            )
            spectrum = classify_image(str(spectrum_source))
            if spectrum:
                results["spectrum"] = spectrum
                exif_data["_spectrum"] = spectrum
            palette_colors = extract_palette_colors(str(spectrum_source), count=5)
            if palette_colors:
                results["palette_colors"] = palette_colors
        except Exception:  # noqa: BLE001 - 采样是锦上添花
            pass

    except Exception as exc:  # noqa: BLE001 - 上传流程不应因单图失败而整体失败
        if strict:
            raise
        print(f"Error processing image: {exc}")
    finally:
        _release_memory()

    return results
