"""作品向量回填（上传后台任务 / 存量脚本共用）。

读缩略图 → 缩到长边 640 → 百炼多模态 embedding → L2 归一化落 photo_embeddings。
与以图搜图查询侧同一输入口径（640 缩略图），保证向量可比。
失败只记 warning，绝不影响上传 / 审核主链路。
"""

from __future__ import annotations

import base64
import io
import logging

from starlette.concurrency import run_in_threadpool

from app.core.database import AsyncSessionLocal
from app.models.photo import Photo
from app.services.embedding_client import embed_image, embedding_enabled
from app.services.storage import get_storage
from app.services.vector_search import upsert_photo_embedding

logger = logging.getLogger(__name__)


def _thumbnail_base64(path: str) -> str:
    from PIL import Image

    storage = get_storage()
    with storage.local_copy(path) as local_path:
        with Image.open(local_path) as image:
            image = image.convert("RGB")
            image.thumbnail((640, 640))
            buf = io.BytesIO()
            image.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


async def embed_photo_by_id(photo_id: str) -> bool:
    """为单张作品补向量；成功返回 True。自带会话，供 BackgroundTasks 调用。"""
    if not embedding_enabled():
        return False
    try:
        async with AsyncSessionLocal() as db:
            photo = await db.get(Photo, photo_id)
            if photo is None or not photo.thumb_path:
                return False
            b64 = await run_in_threadpool(_thumbnail_base64, photo.thumb_path)
            vector = await embed_image(db, image_base64=b64, ref_id=photo_id)
            if vector is None:
                return False
            await upsert_photo_embedding(db, photo_id, vector)
            await db.commit()
            return True
    except Exception:  # noqa: BLE001 - 向量化是增强能力
        logger.warning("embed photo failed: photo=%s", photo_id, exc_info=True)
        return False