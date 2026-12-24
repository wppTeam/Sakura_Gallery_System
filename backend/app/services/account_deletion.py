"""账号注销（自助删除账号与内容）。

隐私政策承诺「可随时申请注销；注销后 30 天内删除账号与内容」。此前只有管理员
停用账号，没有作者自助注销的入口，这里补齐：

- 删除账号名下的全部作品，连同原图 / 缩略图 / 压缩图 / 响应式变体 / 脱敏图、
  AI 创作台草稿图一并清理；
- 删除作者自建专辑、收藏、通知、邮箱验证码；
- 保留审计日志与举报记录（举报人 / 操作人外键 ``ON DELETE SET NULL``，
  信息脱敏保留，满足合规追溯）；
- 禁止注销最后一位管理员（否则站点失去管理入口）；
- 单事务提交，任何一步失败整体回滚。
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_analysis import AIAnalysisTask
from app.models.aigc_generation import AIGCGeneration
from app.models.appeal import PhotoAppeal
from app.models.collection import Collection, CollectionPhoto
from app.models.community import PhotoComment, PhotoLike, UserFollow
from app.models.email_code import EmailVerificationCode
from app.models.favorite import Favorite
from app.models.notification import Notification
from app.models.permission import ResourcePermission
from app.models.photo import Photo
from app.models.photo_critique import PhotoCritique
from app.models.tag import PhotoTag
from app.models.tagging_task import TaggingTask, TaggingTaskItem
from app.models.taxonomy import PhotoClassification
from app.models.task import Task, TaskPhoto
from app.models.user import User
from app.services.aigc_generation import generated_dir
from app.services.audit import log_audit
from app.services.photo_assets import photo_asset_paths

logger = logging.getLogger(__name__)


class LastAdminError(RuntimeError):
    """试图注销站点最后一位管理员。"""


async def _count_other_active_admins(db: AsyncSession, user_id: str) -> int:
    result = await db.execute(
        select(func.count(User.id)).where(
            User.role == "admin",
            User.is_active.is_(True),
            User.id != user_id,
        )
    )
    return int(result.scalar() or 0)


def _remove_generation_files(generation_id: str) -> int:
    """删除 AI 创作台草稿图（本地 uploads/generated/<id>.<fmt>）。"""
    removed = 0
    try:
        base = generated_dir()
    except Exception as exc:  # noqa: BLE001 - 上传目录不可用时不影响账号注销
        logger.warning("account deletion: generated directory unavailable: %s", exc)
        return 0
    for path in base.glob(f"{generation_id}.*"):
        try:
            path.unlink()
            removed += 1
        except OSError as exc:
            logger.warning("account deletion: failed to remove %s: %s", path, exc)
    return removed


def _cleanup_files(
    storage: Any, asset_paths: list[str], generation_ids: list[str]
) -> tuple[int, int]:
    """事务提交后的尽力文件清理；失败只记录日志，不回滚账号删除。"""
    photo_files = 0
    generation_files = 0
    if asset_paths:
        try:
            photo_files = storage.delete_many(asset_paths)
        except Exception as exc:  # noqa: BLE001 - 注销已提交，文件失败不得反失败
            logger.warning("account deletion: photo asset cleanup failed: %s", exc)
    for generation_id in generation_ids:
        try:
            generation_files += _remove_generation_files(generation_id)
        except Exception as exc:  # noqa: BLE001 - 单个草稿失败不影响其余清理
            logger.warning(
                "account deletion: generation cleanup failed id=%s: %s", generation_id, exc
            )
    return photo_files, generation_files



async def _detach_legacy_references(
    db: AsyncSession,
    user: User,
    photo_ids: list[str],
) -> None:
    """清理旧版工作流（AI 分析 / 打标任务 / 任务清单）里指向该账号或作品的引用。

    这些表的外键是 ``NO ACTION``（老代码遗留），不先处理会让注销在最后一步
    触发外键约束失败。策略：
    - 作品的标签 / 分类关联直接删除（``photo_tags`` / ``photo_classifications`` 也是 NO ACTION）；
    - 指向用户作品的 AI 分析任务直接删除（作品都没了，建议任务没有意义）；
    - 由用户发起/复核、但属于别人作品的任务保留，仅解除关联；
    - 打标任务：用户创建的连同条目删除；用户只作为执行人的，改派给其他管理/审核账号；
    - 旧任务清单：用户创建的连同照片关联删除；其他任务里指向用户作品的关联删除。
    """
    # 作品的标签 / 分类关联也是 NO ACTION 外键，必须显式删除（ORM 关系不带级联）
    if photo_ids:
        await db.execute(delete(PhotoTag).where(PhotoTag.photo_id.in_(photo_ids)))
        await db.execute(
            delete(PhotoClassification).where(PhotoClassification.photo_id.in_(photo_ids))
        )

    # AI 分析任务
    if photo_ids:
        await db.execute(delete(AIAnalysisTask).where(AIAnalysisTask.photo_id.in_(photo_ids)))
    await db.execute(
        update(AIAnalysisTask).where(AIAnalysisTask.requested_by_id == user.id).values(requested_by_id=None)
    )
    await db.execute(
        update(AIAnalysisTask).where(AIAnalysisTask.reviewed_by_id == user.id).values(reviewed_by_id=None)
    )

    # 打标任务条目
    if photo_ids:
        await db.execute(delete(TaggingTaskItem).where(TaggingTaskItem.photo_id.in_(photo_ids)))
    await db.execute(
        update(TaggingTaskItem).where(TaggingTaskItem.reviewer_id == user.id).values(reviewer_id=None)
    )

    # 打标任务：创作者是该用户的，连条目一起删；仅执行人的，改派
    created_tasks = (
        await db.execute(select(TaggingTask.id).where(TaggingTask.creator_id == user.id))
    ).scalars().all()
    if created_tasks:
        await db.execute(delete(TaggingTaskItem).where(TaggingTaskItem.task_id.in_(created_tasks)))
        await db.execute(delete(TaggingTask).where(TaggingTask.id.in_(created_tasks)))
    assigned = (
        await db.execute(select(TaggingTask.id).where(TaggingTask.assignee_id == user.id))
    ).scalars().all()
    if assigned:
        replacement = (
            await db.execute(
                select(User.id)
                .where(User.is_active.is_(True), User.id != user.id, User.role.in_(("admin", "auditor")))
                .order_by(User.created_at.asc())
                .limit(1)
            )
        ).scalar()
        if replacement is None:
            raise LastAdminError("no_reassignee")
        await db.execute(
            update(TaggingTask).where(TaggingTask.id.in_(assigned)).values(assignee_id=replacement)
        )

    # 旧任务清单
    if photo_ids:
        await db.execute(delete(TaskPhoto).where(TaskPhoto.photo_id.in_(photo_ids)))
    own_task_ids = (
        await db.execute(select(Task.id).where(Task.creator_id == user.id))
    ).scalars().all()
    if own_task_ids:
        await db.execute(delete(TaskPhoto).where(TaskPhoto.task_id.in_(own_task_ids)))
        await db.execute(delete(Task).where(Task.id.in_(own_task_ids)))

    # 授权记录的授权人（被授权人 user_id 是 CASCADE，不需要处理）
    await db.execute(
        update(ResourcePermission)
        .where(ResourcePermission.created_by == user.id)
        .values(created_by=None)
    )


async def delete_account(
    db: AsyncSession,
    user: User,
    *,
    storage: Any,
    request: Optional[Any] = None,
) -> dict[str, int]:
    """删除账号及其内容，返回各资源清理数量。

    调用方负责校验身份与密码、捕获 :class:`LastAdminError` 并转换为 HTTP 状态码。
    """
    if user.role == "admin" and await _count_other_active_admins(db, user.id) == 0:
        raise LastAdminError("last_admin")

    stats = {
        "photos": 0,
        "photo_files": 0,
        "collections": 0,
        "favorites": 0,
        "generations": 0,
        "generation_files": 0,
        "notifications": 0,
        "email_codes": 0,
    }

    # 1) 旧版工作流引用（AI 分析 / 打标 / 任务清单）先解耦，否则外键会卡住删除
    photo_rows = (await db.execute(select(Photo).where(Photo.uploader_id == user.id))).scalars().all()
    photo_ids = [photo.id for photo in photo_rows]
    await _detach_legacy_references(db, user, photo_ids)

    # 2) 先汇总派生文件路径；实际 IO 必须在数据库事务提交后执行
    stats["photos"] = len(photo_rows)
    asset_paths: list[str] = []
    for photo in photo_rows:
        asset_paths.extend(photo_asset_paths(photo))

    # 3) AI 创作台草稿（先删数据库行，提交后再清理文件）
    generations = (
        await db.execute(select(AIGCGeneration).where(AIGCGeneration.user_id == user.id))
    ).scalars().all()
    stats["generations"] = len(generations)
    generation_ids = [generation.id for generation in generations]
    if generations:
        await db.execute(delete(AIGCGeneration).where(AIGCGeneration.user_id == user.id))

    # 4) 作者自建专辑（editorial 专辑 owner 为空，不受影响）
    owned = (await db.execute(select(Collection.id).where(Collection.owner_id == user.id))).scalars().all()
    if owned:
        await db.execute(delete(CollectionPhoto).where(CollectionPhoto.collection_id.in_(owned)))
        await db.execute(delete(Collection).where(Collection.id.in_(owned)))
    stats["collections"] = len(owned)

    # 5) 收藏、点赞、评论、关注、通知、邮箱验证码
    if photo_ids:
        await db.execute(delete(PhotoLike).where(PhotoLike.photo_id.in_(photo_ids)))
        await db.execute(delete(PhotoComment).where(PhotoComment.photo_id.in_(photo_ids)))
        await db.execute(delete(PhotoCritique).where(PhotoCritique.photo_id.in_(photo_ids)))
    await db.execute(delete(PhotoLike).where(PhotoLike.user_id == user.id))
    await db.execute(delete(PhotoComment).where(PhotoComment.user_id == user.id))
    await db.execute(
        delete(UserFollow).where(
            (UserFollow.follower_id == user.id) | (UserFollow.following_id == user.id)
        )
    )
    favorite_count = await db.execute(delete(Favorite).where(Favorite.user_id == user.id))
    stats["favorites"] = int(favorite_count.rowcount or 0)
    notif_count = await db.execute(delete(Notification).where(Notification.user_id == user.id))
    stats["notifications"] = int(notif_count.rowcount or 0)
    if user.email:
        code_count = await db.execute(
            delete(EmailVerificationCode).where(EmailVerificationCode.email == user.email.lower())
        )
        stats["email_codes"] = int(code_count.rowcount or 0)

    # 6) 作品行（标签/分类关联已在第 1 步显式删除；favorites / moderation_reviews /
    #    appeals / collection_photos 由数据库 ON DELETE CASCADE 清理）
    if photo_rows:
        await db.execute(delete(Photo).where(Photo.uploader_id == user.id))

    # 7) 审计日志（user_id 外键 ON DELETE SET NULL，记录保留）
    await log_audit(
        db,
        user_id=user.id,
        action="user.self_delete",
        resource_type="user",
        resource_id=user.id,
        detail=(
            "作者自助注销账号："
            f"作品 {stats['photos']} 件、专辑 {stats['collections']} 个、"
            f"收藏 {stats['favorites']} 条"
        ),
        request=request,
    )

    # 8) 最后才是账号行；提交后异步线程清理文件，失败不改变注销结果
    await db.execute(delete(User).where(User.id == user.id))
    await db.commit()
    stats["photo_files"], stats["generation_files"] = await run_in_threadpool(
        _cleanup_files, storage, asset_paths, generation_ids
    )
    return stats

