"""匿名分享页。缓存命中前同样重新检查作品可见性和版本。"""
from base64 import b64encode
import logging

from fastapi import APIRouter, Depends, Response
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.deps import get_db
from app.models.photo import Photo
from app.services.aigc_labeling import build_xmp_packet, jpeg_xmp_segment, png_xmp_chunk
from app.services.share_context import NO_STORE, load_context, unavailable
from app.services.share_html import share_html
from app.services.share_render import render_card

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/photo/{photo_id}", include_in_schema=False)
async def share_photo_page(photo_id: str, db: AsyncSession = Depends(get_db)):
    ctx = await load_context(db, "photo", photo_id)
    return HTMLResponse(share_html(ctx, redirect=False), headers=NO_STORE)


@router.get("/collection/{slug}", include_in_schema=False)
async def share_collection_page(slug: str, db: AsyncSession = Depends(get_db)):
    ctx = await load_context(db, "collection", slug)
    return HTMLResponse(share_html(ctx, redirect=False), headers=NO_STORE)


@router.get("/entry/{kind}", response_class=HTMLResponse)
@router.get("/entry/{kind}/{key}", response_class=HTMLResponse)
async def entry(kind: str, key: str = "", db: AsyncSession = Depends(get_db)):
    ctx = await load_context(db, kind, key)
    return HTMLResponse(share_html(ctx, redirect=True), headers=NO_STORE)


@router.get("/image/{kind}/{key}/{rev}.jpg", response_class=Response)
async def image(kind: str, key: str, rev: str, db: AsyncSession = Depends(get_db)):
    ctx = await load_context(db, kind, key)
    if not ctx.cover or ctx.rev != rev:
        raise unavailable()
    # 释放读取事务，避免对象存储下载期间占着数据库连接。
    await db.close()
    try:
        data = await run_in_threadpool(render_card, ctx)
    except Exception:
        logger.warning("分享卡生成失败", exc_info=True)
        raise unavailable() from None
    # 冷缓存合成可能耗时数秒，期间下架或更换封面也不能再发出旧图。
    if (await load_context(db, kind, key)).rev != rev:
        raise unavailable()
    return Response(data, media_type="image/jpeg", headers=NO_STORE)


@router.get("/assets/{kind}/{key}")
async def assets(
    kind: str, key: str, response: Response, canvas: bool = False, db: AsyncSession = Depends(get_db),
):
    ctx = await load_context(db, kind, key, assets=True)
    response.headers.update(NO_STORE)
    result = {
        "kind": ctx.kind, "key": ctx.key, "title": ctx.title, "path": ctx.path,
        "image_url": ctx.image, "items": [work.asset() for work in ctx.works],
    }
    # 画布重新编码会移除原始元数据。只为本次所选 AI 作品生成一份公开标识，
    # 不读取原图、不带提示词。前端将标准 APP1 / iTXt 段插入浏览器导出的文件。
    ai = [work for work in ctx.works if work.photo.is_aigc]
    if canvas and kind == "photo" and ai:
        ids = ",".join(work.photo.id for work in ai)
        author = ai[0].author if len(ai) == 1 else "视觉百花创作者"
        packet = build_xmp_packet(Photo(id=ids), creator=author).encode("utf-8")
        jpeg = jpeg_xmp_segment(packet)
        if jpeg is None:
            raise unavailable()
        result["canvas_label"] = {
            "jpeg": b64encode(jpeg).decode("ascii"),
            "png": b64encode(png_xmp_chunk(packet)).decode("ascii"),
        }
    return result
