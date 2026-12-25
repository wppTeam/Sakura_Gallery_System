"""
通知服务

提供便捷方法在业务逻辑中发送通知。
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.notification import create_notification
from app.models.notification import Notification


async def notify_user(
    db: AsyncSession,
    *,
    user_id: str,
    type: str,
    title: str,
    content: Optional[str] = None,
    related_id: Optional[str] = None,
):
    """
    发送站内通知给指定用户

    用法示例:
        await notify_user(db, user_id=uploader_id, type="photo_approved",
                          title="您的照片已通过审核", related_id=photo_id)
    """
    if type == "photo_liked" and related_id:
        # 点赞计数先由原子 UPDATE 串行化；取消后重新点赞不在 24 小时内重复打扰作者。
        recent = await db.scalar(
            select(Notification.id).where(
                Notification.user_id == user_id,
                Notification.related_id == related_id,
                Notification.type == type,
                Notification.content == content,
                Notification.created_at >= datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24),
            ).limit(1)
        )
        if recent:
            return
    await create_notification(
        db,
        user_id=user_id,
        type=type,
        title=title,
        content=content,
        related_id=related_id,
    )


async def notify_followers_on_photo_approved(db: AsyncSession, photo) -> int:
    """创作者的新作品过审发布后，向其关注者发送一条轻量上新通知（最多 50 人，失败静默）。"""
    if not getattr(photo, "uploader_id", None):
        return 0
    if (getattr(photo, "privacy_level", None) or "normal") == "sensitive":
        return 0
    try:
        from app.models.community import UserFollow
        from app.models.user import User

        follower_ids = list(
            (
                await db.execute(
                    select(UserFollow.follower_id)
                    .where(UserFollow.following_id == photo.uploader_id)
                    .limit(50)
                )
            ).scalars().all()
        )
        if not follower_ids:
            return 0
        uploader = await db.get(User, photo.uploader_id)
        author_label = (
            (uploader.display_name or uploader.username)
            if uploader is not None
            else (photo.author or "你关注的创作者")
        )
        title_label = photo.title or "新作品"
        for fid in follower_ids:
            if fid == photo.uploader_id:
                continue
            await create_notification(
                db,
                user_id=fid,
                type="system",
                title=f"{author_label} 发布了新作品",
                content=f"《{title_label}》已上线，快去看看吧。",
                related_id=photo.id,
            )
        return len(follower_ids)
    except Exception:  # noqa: BLE001 - 上新通知属增强能力，绝不阻断过审主流程
        return 0
