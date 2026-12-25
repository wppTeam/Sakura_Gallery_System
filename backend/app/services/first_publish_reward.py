"""首作通过后赠送一次 AI 创作额度，随审核事务提交。"""
import logging
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.aigc_quota import AigcQuotaGrant
from app.models.photo import Photo
from app.models.user import User
from app.services.notification import notify_user

logger = logging.getLogger(__name__)
REWARD_REASON = "first_publish_reward"


async def grant_first_publish_reward_if_eligible(db: AsyncSession, photo: Photo) -> bool:
    """查询兼容已有台账；并发首次发放由确定性的台账主键兜底。"""
    try:
        if photo.status != "approved" or not photo.uploader_id:
            return False
        uid = photo.uploader_id
        # 将奖励与通知放在同一个保存点，任一写入失败均不影响外层审核。
        async with db.begin_nested():
            role = await db.scalar(select(User.role).where(User.id == uid))
            if not role or role == "admin":
                return False
            existing = await db.scalar(
                select(AigcQuotaGrant.id).where(
                    AigcQuotaGrant.user_id == uid, AigcQuotaGrant.reason == REWARD_REASON
                ).limit(1)
            )
            if existing:
                return False
            grant_id = str(uuid5(NAMESPACE_URL, f"sakura-gallery/{REWARD_REASON}/{uid}"))
            db.add(AigcQuotaGrant(
                id=grant_id, user_id=uid, amount=1, reason=REWARD_REASON, granted_by=None,
            ))
            await db.flush()
            await notify_user(
                db, user_id=uid, type=REWARD_REASON, related_id=photo.id,
                title="首作过审纪念 · 获赠 1 次 AI 创作额度",
                content="恭喜你的首件作品通过审核！赠送的 1 次生图额度已到账，今日基础额度用完后自动使用。",
            )
        return True
    except Exception:
        logger.warning("首作奖励发放失败", exc_info=True)
        return False
