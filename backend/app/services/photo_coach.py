"""v1.3 C7：按需 AI 摄影小助教（Photo Coach）。

组合「Pillow 客观影调直方图分析 + 公开 EXIF 参数 + 视觉大模型看图」给出建设性点评：
- 优点肯定（strengths）
- 构图与视角建议（composition_tips）
- 用光与曝光建议（lighting_tips）
- 后期调色滑块参考（editing_suggestions：曝光/对比度/高光/阴影/色温/饱和度 + 简评）

成本与隐私约束：
- 结果缓存在 ``photo_critiques`` 表中，后续访客直接读取缓存，0 token 开销；
- 仅作者或管理员允许 ``force=True`` 强制重评；
- 不接受含未脱敏可识别人像的敏感图被普通访客调用（敏感图仅作者/管理员可点评）；
- 单用户每日限额 10 次新点评，防止刷额度。
"""
from __future__ import annotations

import asyncio
import base64
import io
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_usage import AIUsageEvent
from app.models.photo import Photo
from app.models.photo_critique import PhotoCritique
from app.models.user import User
from app.services.ai_client import AIError, chat_json
from app.services.storage import get_storage

logger = logging.getLogger(__name__)

COACH_OPERATION = "photo.critique"
COACH_DAILY_USER_LIMIT = 10

_COACH_SYSTEM = """你是「视觉百花 Sakura Gallery」（北化学生创作资源共享站）的摄影小助教。
你的任务是对学生作品给出真诚、具体、可落地的摄影点评与后期调色参考。
语气像友善的摄影社学长/学姐：先真诚肯定画面亮点，再给出 1–3 条切实可操作的构图、用光和后期调色建议，避免空洞套话和居高临下的说教。

只输出合法 JSON 对象，不要 markdown 代码块：
{
  "summary": "1–2 句整体评价（≤90 字）",
  "overall_tone": "画面氛围关键词，如 暖调逆光 / 清新日系 / 高反差夜景",
  "strengths": ["亮点 1（≤40 字）", "亮点 2"],
  "composition_tips": ["构图建议 1（≤55 字）"],
  "lighting_tips": ["用光/曝光建议 1（≤55 字）"],
  "editing_suggestions": {
    "exposure": "如 +0.2 EV 或 保持",
    "contrast": "如 +8 或 -5",
    "highlights": "如 -25（拉回天空细节）",
    "shadows": "如 +18（提亮暗部纹理）",
    "temperature": "如 +300K（偏暖）或 保持",
    "saturation": "如 +6 或 保持",
    "note": "一句话总结后期思路（≤60 字）"
  }
}"""


def compute_image_metrics_sync(raw_bytes: bytes) -> dict[str, Any]:
    """用 Pillow + numpy（可选回退纯 Pillow）计算客观直方图与影调指标。"""
    from PIL import Image, ImageOps, ImageStat

    with Image.open(io.BytesIO(raw_bytes)) as im:
        im = ImageOps.exif_transpose(im)
        orig_w, orig_h = im.size
        rgb = im.convert("RGB")
        sample = rgb.copy()
        sample.thumbnail((320, 320), Image.Resampling.BILINEAR)

        gray = sample.convert("L")
        hist = gray.histogram()  # 256 bins
        total_px = max(1, sum(hist))
        highlight_clip = sum(hist[245:]) / total_px * 100.0
        shadow_crush = sum(hist[:12]) / total_px * 100.0
        stat_l = ImageStat.Stat(gray)
        mean_luma = float(stat_l.mean[0]) if stat_l.mean else 0.0
        std_luma = float(stat_l.stddev[0]) if stat_l.stddev else 0.0

        hsv = sample.convert("HSV")
        stat_hsv = ImageStat.Stat(hsv)
        mean_sat = (float(stat_hsv.mean[1]) / 255.0 * 100.0) if len(stat_hsv.mean) > 1 else 0.0

        # 构造适合 VLM 阅读的压缩 JPEG（长边 ≤ 1024）
        vlm_img = rgb.copy()
        vlm_img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        vlm_img.save(buf, format="JPEG", quality=82, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    return {
        "metrics": {
            "width": orig_w,
            "height": orig_h,
            "aspect_ratio": round(orig_w / orig_h, 3) if orig_h else None,
            "mean_luminance": round(mean_luma, 1),
            "contrast_std": round(std_luma, 1),
            "highlight_clip_pct": round(highlight_clip, 2),
            "shadow_crush_pct": round(shadow_crush, 2),
            "saturation_pct": round(mean_sat, 1),
        },
        "image_base64": b64,
    }


def _public_exif_summary(photo: Photo) -> str:
    exif = photo.exif_data if isinstance(photo.exif_data, dict) else {}
    bits = []
    for label, keys in (
        ("相机", ("Model", "CameraModel", "camera_model")),
        ("镜头", ("LensModel", "lens")),
        ("焦距", ("FocalLength", "focal_length")),
        ("光圈", ("FNumber", "Aperture", "aperture")),
        ("快门", ("ExposureTime", "ShutterSpeed", "shutter_speed")),
        ("ISO", ("ISOSpeedRatings", "ISO", "iso")),
    ):
        for k in keys:
            v = exif.get(k)
            if v not in (None, ""):
                bits.append(f"{label}: {v}")
                break
    return " · ".join(bits) if bits else "无拍摄参数（可能为手机/修图后或 AIGC）"


def _normalize_critique(raw: dict[str, Any]) -> dict[str, Any]:
    def _str_list(val: object, limit: int = 4) -> list[str]:
        if not isinstance(val, list):
            return []
        return [str(x).strip()[:120] for x in val if str(x or "").strip()][:limit]

    editing_raw = raw.get("editing_suggestions")
    editing = editing_raw if isinstance(editing_raw, dict) else {}
    return {
        "summary": str(raw.get("summary") or "").strip()[:220],
        "overall_tone": str(raw.get("overall_tone") or "").strip()[:40],
        "strengths": _str_list(raw.get("strengths"), 4),
        "composition_tips": _str_list(raw.get("composition_tips"), 3),
        "lighting_tips": _str_list(raw.get("lighting_tips"), 3),
        "editing_suggestions": {
            "exposure": str(editing.get("exposure") or "保持").strip()[:40],
            "contrast": str(editing.get("contrast") or "保持").strip()[:40],
            "highlights": str(editing.get("highlights") or "保持").strip()[:50],
            "shadows": str(editing.get("shadows") or "保持").strip()[:50],
            "temperature": str(editing.get("temperature") or "保持").strip()[:40],
            "saturation": str(editing.get("saturation") or "保持").strip()[:40],
            "note": str(editing.get("note") or "").strip()[:140],
        },
    }


async def get_cached_critique(db: AsyncSession, photo_id: str) -> PhotoCritique | None:
    return (
        await db.execute(select(PhotoCritique).where(PhotoCritique.photo_id == photo_id))
    ).scalars().first()


async def generate_photo_critique(
    db: AsyncSession,
    photo: Photo,
    user: User,
    *,
    force: bool = False,
) -> tuple[PhotoCritique, bool]:
    """返回 (PhotoCritique, from_cache)。"""
    photo_id = photo.id
    existing = await get_cached_critique(db, photo_id)
    if existing is not None and not force:
        return existing, True

    # 每次渠道调用按请求人计费，东八区零点重置。PG 行锁串行化同一用户的额度检查。
    if getattr(user, "role", None) != "admin":
        await db.execute(select(User.id).where(User.id == user.id).with_for_update())
        local_now = datetime.utcnow() + timedelta(hours=8)
        since = local_now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=8)
        used = (
            await db.execute(
                select(func.count())
                .select_from(AIUsageEvent)
                .where(
                    AIUsageEvent.operation == COACH_OPERATION,
                    AIUsageEvent.ref_type == "user",
                    AIUsageEvent.ref_id == user.id,
                    AIUsageEvent.created_at >= since,
                )
            )
        ).scalar_one()
        if int(used or 0) >= COACH_DAILY_USER_LIMIT:
            raise PermissionError(
                f"今日 AI 摄影小助教额度（{COACH_DAILY_USER_LIMIT} 次）已用完，明天再来吧"
            )

    key = photo.compressed_path or photo.thumb_path or photo.original_path
    if not key:
        raise ValueError("该作品缺少可分析的图片文件")

    storage = get_storage()
    try:
        raw_bytes = await asyncio.to_thread(storage.read_bytes, key)
    except FileNotFoundError as exc:
        raise ValueError("作品图片文件不存在，无法点评") from exc
    analyzed = await asyncio.to_thread(compute_image_metrics_sync, raw_bytes)
    metrics = analyzed["metrics"]
    if isinstance(photo.palette_colors, list) and photo.palette_colors:
        metrics["palette_colors"] = photo.palette_colors[:5]

    exif_text = _public_exif_summary(photo)
    user_prompt = (
        f"作品标题：{photo.title or '未命名'}\n"
        f"拍摄/作品信息：{exif_text}\n"
        f"客观直方图分析：平均亮度 {metrics['mean_luminance']}/255，"
        f"对比度标准差 {metrics['contrast_std']}，"
        f"高光溢出 {metrics['highlight_clip_pct']}%，"
        f"暗部欠曝 {metrics['shadow_crush_pct']}%，"
        f"平均饱和度 {metrics['saturation_pct']}%\n"
        "请结合真实画面与上述数据给出真诚、可落地的摄影点评与后期调色参考，只输出 JSON。"
    )

    try:
        ai_res = await chat_json(
            db,
            operation=COACH_OPERATION,
            system=_COACH_SYSTEM,
            user=user_prompt,
            image_base64=analyzed["image_base64"],
            image_mime="image/jpeg",
            max_tokens=2048,
            temperature=0.35,
            fallback_models=["qwen3-vl-plus"],
            ref_type="user",
            ref_id=user.id,
        )
    finally:
        # Persist each channel attempt even if parsing or cache insertion fails.
        await db.commit()
    critique_data = _normalize_critique(ai_res.data if isinstance(ai_res.data, dict) else {})

    now = datetime.utcnow()
    if existing is not None:
        existing.requested_by_id = user.id
        existing.metrics = metrics
        existing.critique = critique_data
        existing.model_id = ai_res.model_id
        existing.cost_usd = float(ai_res.cost_usd or 0.0)
        existing.updated_at = now
        row = existing
    else:
        row = PhotoCritique(
            photo_id=photo.id,
            requested_by_id=user.id,
            metrics=metrics,
            critique=critique_data,
            model_id=ai_res.model_id,
            cost_usd=float(ai_res.cost_usd or 0.0),
            created_at=now,
            updated_at=now,
        )
        db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        cached = await get_cached_critique(db, photo_id)
        if cached is None:
            raise
        return cached, True
    await db.refresh(row)
    return row, False
