"""AI 审核管理端 API。

给审核人员（admin / auditor）使用：

- ``GET  /moderation/queue``          人工审核队列（每张照片取最新一次 agent 结论）
- ``GET  /moderation/{photo_id}``     单张照片的最新审核详情（三层依据 + 用量）
- ``POST /moderation/{photo_id}/run`` 重新触发审核（异步，202）
- ``POST /moderation/{photo_id}/decision`` 人工终判（approve / reject / hold）
- ``GET  /moderation/stats``          近 N 天统计（级别分布、延迟、token、成本、预算）

所有响应只含 ``username`` 级别公开身份，不返回学号 / 真实姓名 / 完整 EXIF。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Literal, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_current_auditor_user, get_db
from app.models.ai_usage import AIUsageEvent
from app.models.moderation import ModerationReview
from app.models.photo import Photo
from app.models.user import User
from app.services.audit import log_audit
from app.services.curation import sync_photo_curation
from app.services.first_publish_reward import grant_first_publish_reward_if_eligible
from app.services.moderation import VALID_TIERS
from app.services.moderation_worker import (
    enqueue_moderation,
    get_latest_review,
    process_pending_reviews,
)
from app.services.notification import notify_user
from app.services.search_index import refresh_search_document

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/moderation", tags=["AI 审核"])
settings = get_settings()

MODERATION_OPERATION_PREFIX = "moderation."
MODERATION_BATCH_RERUN_LIMIT = 100

# 媒体地址与 photos 路由保持一致；前端 getImageUrl 会自行补 API base
MEDIA_URL_PREFIX = "/api/v1/photos"

DecisionLiteral = Literal["approve", "reject", "hold"]
TierLiteral = Literal["L0", "L1", "L2"]


# ---------------------------------------------------------------------------
# Schemas（仅本模块使用，不新增全局 schema 文件）
# ---------------------------------------------------------------------------

class ModerationUploaderBrief(BaseModel):
    """上传者公开身份：只放 username / display_name，禁止学号与真实姓名。"""

    username: Optional[str] = None
    display_name: Optional[str] = None


class ModerationPhotoBrief(BaseModel):
    """队列里的照片摘要（公开身份字段，不含学号/真实姓名/EXIF）。"""

    id: str
    title: Optional[str] = None
    filename: Optional[str] = None
    status: Optional[str] = None
    processing_status: Optional[str] = None
    privacy_level: Optional[str] = None
    is_aigc: Optional[bool] = None
    category: Optional[str] = None
    season: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    thumb_path: Optional[str] = None
    thumb_url: Optional[str] = None
    uploader: Optional[ModerationUploaderBrief] = None
    created_at: Optional[datetime] = None


class ModerationReviewOut(BaseModel):
    id: str
    photo_id: str
    status: str
    tier: Optional[str] = None
    suggested_tier: Optional[str] = None
    rules: Optional[dict[str, Any]] = None
    prefilter: Optional[dict[str, Any]] = None
    escalation: Optional[dict[str, Any]] = None
    final_decision: Optional[str] = None
    final_tier: Optional[str] = None
    reviewer_id: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    provider: Optional[str] = None
    model_id: Optional[str] = None
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    error: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    photo: Optional[ModerationPhotoBrief] = None
    safe_l0: bool = False


class ModerationQueueResponse(BaseModel):
    items: list[ModerationReviewOut]
    total: int
    limit: int
    offset: int


class ModerationRunResponse(BaseModel):
    ok: bool = True
    photo_id: str
    review_id: Optional[str] = None
    status: str = "queued"
    message: str = "审核任务已入队"


class ModerationBatchRerunRequest(BaseModel):
    """批量重跑目标：明确 IDs，或当前最新状态为 failed 的筛选。"""

    photo_ids: Optional[list[str]] = Field(
        default=None,
        min_length=1,
        max_length=MODERATION_BATCH_RERUN_LIMIT,
        description="照片 ID 列表；与 status 二选一",
    )
    status_filter: Optional[Literal["failed"]] = Field(
        default=None,
        alias="status",
        description="失败筛选；不传 photo_ids 时选择当前全部失败记录",
    )

    @model_validator(mode="after")
    def validate_target(self):
        if (self.photo_ids is None) == (self.status_filter is None):
            raise ValueError("photo_ids 与 status=failed 必须且只能提供一个")
        return self


class ModerationBatchRerunItemResult(BaseModel):
    photo_id: str
    ok: bool
    review_id: Optional[str] = None
    status: Optional[str] = None
    error: Optional[str] = None


class ModerationBatchRerunResponse(BaseModel):
    ok: bool = True
    processed: int
    succeeded: int
    failed: int
    items: list[ModerationBatchRerunItemResult]


class ModerationDecisionRequest(BaseModel):
    decision: DecisionLiteral
    reason: Optional[str] = Field(None, max_length=1000, description="人工判定理由（写入审计日志）")
    final_tier: Optional[TierLiteral] = Field(None, description="人工确认的发布级别")


class SafeApprovalRequest(BaseModel):
    photo_ids: list[str] = Field(min_length=1, max_length=50)


class SafeApprovalResult(BaseModel):
    photo_id: str
    approved: bool
    reason: str | None = None


class SafeApprovalResponse(BaseModel):
    approved: int
    skipped: int
    results: list[SafeApprovalResult]


class ModerationBatchDecisionRequest(BaseModel):
    """批量人工终判请求（一次最多 50 张）。"""

    photo_ids: list[str] = Field(..., min_length=1, max_length=50, description="照片 ID 列表")
    decision: DecisionLiteral
    reason: Optional[str] = Field(None, max_length=1000, description="统一理由（写入审计日志）")
    final_tier: Optional[TierLiteral] = Field(None, description="统一确认的发布级别")


class ModerationBatchItemResult(BaseModel):
    photo_id: str
    ok: bool
    decision: Optional[str] = None
    error: Optional[str] = None


class ModerationBatchDecisionResponse(BaseModel):
    ok: bool = True
    processed: int
    succeeded: int
    failed: int
    items: list[ModerationBatchItemResult]


class ModerationDrainResponse(BaseModel):
    ok: bool = True
    processed: int
    message: str = "已消费审核队列中的待办"


class ModerationAgreementStats(BaseModel):
    """AI 建议与人工终判的一致性统计（误杀/漏判观测）。"""

    reviewed_total: int = 0
    agreed_count: int = 0
    agreement_rate: float = 0.0
    false_positive_count: int = 0
    false_positive_rate: float = 0.0
    false_negative_count: int = 0
    false_negative_rate: float = 0.0


class PendingStats(BaseModel):
    pending_total: int = 0
    pending_actionable: int = 0
    pending_latest_failed: int = 0
    pending_latest_running: int = 0
    pending_no_review: int = 0
    l0_safe_count: int = 0


class ModerationStatsResponse(PendingStats):
    days: int
    total: int
    by_tier: dict[str, int]
    by_status: dict[str, int]
    pending_human: int
    avg_latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    today_calls: int
    daily_budget: int
    remaining_calls: Optional[int] = None
    agreement: ModerationAgreementStats = Field(default_factory=ModerationAgreementStats)


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------

def _thumb_url(photo: Photo) -> Optional[str]:
    """缩略图地址（相对路径，前端补 API base）；无缩略图时回退原图。"""
    if not (photo.thumb_path or photo.original_path):
        return None
    return f"{MEDIA_URL_PREFIX}/{photo.id}/image/thumbnail"


def _uploader_brief(user: User | None) -> Optional[ModerationUploaderBrief]:
    """上传者公开身份。User 暂无 username/display_name 列时返回空对象（不泄露学号/真名）。"""
    if user is None:
        return None
    return ModerationUploaderBrief(
        username=getattr(user, "username", None),
        display_name=getattr(user, "display_name", None),
    )


def _photo_brief(
    photo: Photo | None,
    uploader: User | None = None,
) -> Optional[ModerationPhotoBrief]:
    if photo is None:
        return None
    return ModerationPhotoBrief(
        id=photo.id,
        title=photo.title,
        filename=photo.filename,
        status=photo.status,
        processing_status=photo.processing_status,
        privacy_level=photo.privacy_level,
        is_aigc=photo.is_aigc,
        category=photo.category,
        season=photo.season,
        width=photo.width,
        height=photo.height,
        thumb_path=photo.thumb_path,
        thumb_url=_thumb_url(photo),
        uploader=_uploader_brief(uploader),
        created_at=photo.created_at,
    )


def _review_out(
    review: ModerationReview,
    photo: Photo | None = None,
    uploader: User | None = None,
) -> ModerationReviewOut:
    target_photo = photo if photo is not None else review.photo
    return ModerationReviewOut(
        id=review.id,
        photo_id=review.photo_id,
        status=review.status,
        tier=review.tier,
        suggested_tier=review.suggested_tier,
        rules=review.rules,
        prefilter=review.prefilter,
        escalation=review.escalation,
        final_decision=review.final_decision,
        final_tier=review.final_tier,
        reviewer_id=review.reviewer_id,
        reviewed_at=review.reviewed_at,
        provider=review.provider,
        model_id=review.model_id,
        latency_ms=review.latency_ms or 0,
        prompt_tokens=review.prompt_tokens or 0,
        completion_tokens=review.completion_tokens or 0,
        cost_usd=review.cost_usd or 0.0,
        error=review.error,
        created_at=review.created_at,
        updated_at=review.updated_at,
        photo=_photo_brief(target_photo, uploader),
        safe_l0=target_photo is not None and _safe_l0(
            target_photo.status, target_photo.privacy_level, target_photo.is_aigc, review,
        ),
    )


# ---------------------------------------------------------------------------
# 队列 / 详情
# ---------------------------------------------------------------------------

def _queue_base():
    """每张照片只保留最新 review 的查询底座（窗口函数，SQLite/PG 均支持）。"""
    ranked = select(
        ModerationReview.id.label("id"),
        func.row_number()
        .over(
            partition_by=ModerationReview.photo_id,
            order_by=(ModerationReview.created_at.desc(), ModerationReview.id.desc()),
        )
        .label("rn"),
    ).subquery()
    return (
        select(ModerationReview)
        .join(ranked, ModerationReview.id == ranked.c.id)
        .where(ranked.c.rn == 1)
    )


@router.get("/queue", response_model=ModerationQueueResponse, summary="人工审核队列")
async def get_moderation_queue(
    status_filter: Optional[str] = Query(
        None, alias="status", description="review 状态筛选：queued/running/completed/failed"
    ),
    tier: Optional[str] = Query(None, description="建议级别筛选：L0/L1/L2"),
    actionable: bool = False,
    privacy_level: Optional[Literal["normal", "sensitive"]] = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(get_current_auditor_user),
):
    """按 review.created_at 倒序返回每张照片的最新审核记录。"""
    base = _queue_base()
    if actionable or privacy_level:
        base = base.join(Photo, Photo.id == ModerationReview.photo_id)
    if actionable:
        base = base.where(ModerationReview.final_decision.is_(None), Photo.status == "pending")
    if privacy_level:
        base = base.where(func.coalesce(Photo.privacy_level, "normal") == privacy_level)
    if status_filter:
        base = base.where(ModerationReview.status == status_filter)
    if tier:
        base = base.where(ModerationReview.tier == tier)

    total = (
        await db.execute(select(func.count()).select_from(base.subquery()))
    ).scalar_one()
    stmt = (
        base.order_by(ModerationReview.created_at.desc(), ModerationReview.id.desc())
        .offset(offset)
        .limit(min(limit, 100))
    )
    reviews = (await db.execute(stmt)).scalars().unique().all()
    uploader_ids = {review.photo.uploader_id for review in reviews if review.photo is not None}
    uploaders: dict[str, User] = {}
    if uploader_ids:
        uploaders = {
            user.id: user
            for user in (
                await db.execute(select(User).where(User.id.in_(uploader_ids)))
            ).scalars()
        }
    items = [
        _review_out(
            review,
            uploader=uploaders.get(review.photo.uploader_id) if review.photo else None,
        )
        for review in reviews
    ]
    return ModerationQueueResponse(
        items=items,
        total=int(total or 0),
        limit=limit,
        offset=offset,
    )


@router.post(
    "/drain",
    response_model=ModerationDrainResponse,
    summary="手动消费审核队列",
    description=(
        "立即领取并处理一批 queued 审核记录（内嵌 worker 平时已自动轮询）。"
        "用于运维排障：重启后确认积压已清空，或在关闭内嵌 worker 时手动推进。"
    ),
)
async def drain_moderation_queue(
    limit: int = Query(5, ge=1, le=50, description="本次最多处理的条数"),
    _current_user: User = Depends(get_current_auditor_user),
):
    processed = await process_pending_reviews(limit=limit)
    return ModerationDrainResponse(processed=processed)


def _safe_l0(photo_status, privacy_level, is_aigc, review) -> bool:
    """统计和提交共用。规则证据缺失、人工挂起或合并后升档均不快批。"""
    if (
        photo_status != "pending" or privacy_level != "normal" or is_aigc is not False
        or review is None or review.status != "completed" or review.final_decision is not None
        or review.error or review.suggested_tier != "L0" or review.tier != "L0"
    ):
        return False
    rules = review.rules
    if (
        not isinstance(rules, dict) or rules.get("checked") is not True
        or rules.get("blocked") is not False or rules.get("blocks") or rules.get("warnings")
    ):
        return False
    declaration = rules.get("aigc_declaration") or {}
    prefilter = review.prefilter or {}
    escalation = review.escalation or {}
    if not all(isinstance(value, dict) for value in (declaration, prefilter, escalation)):
        return False
    if (
        declaration.get("declared") or prefilter.get("likely_aigc")
        or prefilter.get("sensitive_content") or prefilter.get("sensitive")
        or prefilter.get("has_identifiable_person") or prefilter.get("watermark")
        or prefilter.get("copyright_risk") in ("medium", "high")
        or escalation.get("needs_human") or escalation.get("decision") in ("reject", "hold")
        or escalation.get("final_tier") in ("L1", "L2")
    ):
        return False
    hits = rules.get("hits")
    return (
        rules.get("max_severity") in (None, "none", "info")
        and isinstance(hits, list)
        and all(isinstance(hit, dict) and hit.get("severity") == "info" for hit in hits)
    )


async def _pending_stats(db: AsyncSession, latest) -> PendingStats:
    """当前积压不受 days 窗口限制。左连接保留未入队作品，仅流式读取判定所需列。"""
    stats = PendingStats()
    stmt = (
        select(
            Photo.status.label("photo_status"), Photo.privacy_level, Photo.is_aigc,
            latest.c.status, latest.c.final_decision,
            latest.c.suggested_tier, latest.c.tier, latest.c.rules,
            latest.c.error, latest.c.prefilter, latest.c.escalation,
        )
        .outerjoin(latest, latest.c.photo_id == Photo.id)
        .where(Photo.status == "pending")
        .execution_options(yield_per=250)
    )
    async for row in await db.stream(stmt):
        stats.pending_total += 1
        if row.status is None:
            stats.pending_no_review += 1
            continue
        # 与 /queue?actionable=true 保持同一口径，failed/running 是其中的状态细分。
        if row.final_decision is None:
            stats.pending_actionable += 1
        if row.status == "failed":
            stats.pending_latest_failed += 1
        elif row.status in ("queued", "running"):
            stats.pending_latest_running += 1
        elif _safe_l0(row.photo_status, row.privacy_level, row.is_aigc, row):
            stats.l0_safe_count += 1
    return stats


@router.get("/stats", response_model=ModerationStatsResponse, summary="审核统计")
async def get_moderation_stats(
    days: int = Query(7, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(get_current_auditor_user),
):
    """近 N 天的级别 / 状态分布、平均延迟、token、成本与当日预算使用。"""
    since = datetime.utcnow() - timedelta(days=days)
    window = (ModerationReview.created_at >= since)
    total = (
        await db.execute(select(func.count()).select_from(ModerationReview).where(window))
    ).scalar_one()

    by_tier = {"L0": 0, "L1": 0, "L2": 0}
    for tier_value, count in (
        await db.execute(
            select(ModerationReview.tier, func.count())
            .where(window)
            .group_by(ModerationReview.tier)
        )
    ).all():
        if tier_value in by_tier:
            by_tier[tier_value] = int(count)

    by_status: dict[str, int] = {}
    for status_value, count in (
        await db.execute(
            select(ModerationReview.status, func.count())
            .where(window)
            .group_by(ModerationReview.status)
        )
    ).all():
        by_status[str(status_value)] = int(count)

    aggregates = (
        await db.execute(
            select(
                func.avg(ModerationReview.latency_ms),
                func.coalesce(func.sum(ModerationReview.prompt_tokens), 0),
                func.coalesce(func.sum(ModerationReview.completion_tokens), 0),
                func.coalesce(func.sum(ModerationReview.cost_usd), 0.0),
            ).where(window)
        )
    ).one()

    latest_reviews = _queue_base().subquery()
    pending_human = (
        await db.execute(
            select(func.count())
            .select_from(latest_reviews)
            .where(latest_reviews.c.final_decision.is_(None))
        )
    ).scalar_one()

    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    today_calls = (
        await db.execute(
            select(func.count())
            .select_from(AIUsageEvent)
            .where(
                AIUsageEvent.operation.like(f"{MODERATION_OPERATION_PREFIX}%"),
                AIUsageEvent.created_at >= today_start,
            )
        )
    ).scalar_one()

    budget = int(settings.MODERATION_DAILY_CALL_BUDGET or 0)
    remaining = max(0, budget - int(today_calls or 0)) if budget > 0 else None

    # AI vs 人工终判一致性统计（仅计入有人工 reviewer_id 的终判记录）
    human_rows = (
        await db.execute(
            select(
                ModerationReview.tier,
                ModerationReview.suggested_tier,
                ModerationReview.final_decision,
            ).where(
                window,
                ModerationReview.final_decision.is_not(None),
                ModerationReview.reviewer_id.is_not(None),
            )
        )
    ).all()
    reviewed_total = len(human_rows)
    agreed_count = 0
    fp_count = 0  # AI 判 L2（高风险拦截），人工最终通过
    fn_count = 0  # AI 建议 L0/L1（低/中风险），人工最终驳回
    for tier_v, suggested_v, decision_v in human_rows:
        ai_tier = (tier_v or suggested_v or "L1").upper()
        dec = (decision_v or "").lower()
        if ai_tier == "L2":
            if dec == "approve":
                fp_count += 1
            else:
                agreed_count += 1
        else:
            if dec == "reject":
                fn_count += 1
            else:
                agreed_count += 1

    agreement = ModerationAgreementStats(
        reviewed_total=reviewed_total,
        agreed_count=agreed_count,
        agreement_rate=round(agreed_count / reviewed_total, 4) if reviewed_total else 0.0,
        false_positive_count=fp_count,
        false_positive_rate=round(fp_count / reviewed_total, 4) if reviewed_total else 0.0,
        false_negative_count=fn_count,
        false_negative_rate=round(fn_count / reviewed_total, 4) if reviewed_total else 0.0,
    )

    pending = await _pending_stats(db, latest_reviews)
    return ModerationStatsResponse(
        **pending.model_dump(),
        days=days,
        total=int(total or 0),
        by_tier=by_tier,
        by_status=by_status,
        pending_human=int(pending_human or 0),
        avg_latency_ms=round(float(aggregates[0] or 0.0), 1),
        prompt_tokens=int(aggregates[1] or 0),
        completion_tokens=int(aggregates[2] or 0),
        cost_usd=round(float(aggregates[3] or 0.0), 6),
        today_calls=int(today_calls or 0),
        daily_budget=budget,
        remaining_calls=remaining,
        agreement=agreement,
    )


@router.get("/{photo_id}", response_model=ModerationReviewOut, summary="单张照片审核详情")
async def get_moderation_detail(
    photo_id: str,
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(get_current_auditor_user),
):
    """返回指定照片最新一次审核记录（含规则 / 快筛 / 复核三层依据）。"""
    photo = await db.get(Photo, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="照片不存在")
    review = await get_latest_review(db, photo_id)
    if review is None:
        raise HTTPException(status_code=404, detail="该照片暂无审核记录，可先触发重跑")
    uploader = await db.get(User, photo.uploader_id) if photo.uploader_id else None
    return _review_out(review, photo, uploader)


# ---------------------------------------------------------------------------
# 重跑 / 人工终判
# ---------------------------------------------------------------------------

@router.post(
    "/batch-rerun",
    response_model=ModerationBatchRerunResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="批量重跑失败的 AI 审核",
)
async def batch_rerun_moderation(
    payload: ModerationBatchRerunRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    """把失败作品逐条写入持久化队列；不在请求内执行 AI，也不自动重跑新失败。"""
    if not settings.MODERATION_ENABLED:
        raise HTTPException(status_code=409, detail="AI 审核未启用（MODERATION_ENABLED=false）")

    if payload.photo_ids is not None:
        target_ids = payload.photo_ids
    else:
        failed_latest = _queue_base().where(ModerationReview.status == "failed").subquery()
        failed_total = (
            await db.execute(select(func.count()).select_from(failed_latest))
        ).scalar_one()
        if int(failed_total or 0) > MODERATION_BATCH_RERUN_LIMIT:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"当前失败 {failed_total} 条，超过单次上限 "
                    f"{MODERATION_BATCH_RERUN_LIMIT}，请使用明确 photo_ids 分批重跑"
                ),
            )
        target_ids = list(
            (
                await db.execute(
                    select(failed_latest.c.photo_id)
                    .order_by(failed_latest.c.created_at.desc(), failed_latest.c.id.desc())
                    .limit(MODERATION_BATCH_RERUN_LIMIT)
                )
            ).scalars()
        )

    results: list[ModerationBatchRerunItemResult] = []
    seen: set[str] = set()
    current_user_id = current_user.id
    for photo_id in target_ids:
        if photo_id in seen:
            results.append(
                ModerationBatchRerunItemResult(
                    photo_id=photo_id, ok=False, error="重复的照片 ID，已跳过"
                )
            )
            continue
        seen.add(photo_id)
        try:
            # PG 锁定照片行，串行化同一作品的并发批量重跑，避免重复新建 queued。
            photo = (
                await db.execute(
                    select(Photo).where(Photo.id == photo_id).with_for_update()
                )
            ).scalar_one_or_none()
            if photo is None:
                await db.rollback()
                results.append(
                    ModerationBatchRerunItemResult(
                        photo_id=photo_id, ok=False, error="照片不存在"
                    )
                )
                continue

            previous = await get_latest_review(db, photo_id)
            if previous is None:
                await db.rollback()
                results.append(
                    ModerationBatchRerunItemResult(
                        photo_id=photo_id, ok=False, error="该照片暂无审核记录"
                    )
                )
                continue
            if previous.final_decision in ("approve", "reject"):
                await db.rollback()
                results.append(
                    ModerationBatchRerunItemResult(
                        photo_id=photo_id, ok=False, error="该照片已有终判，不能重跑"
                    )
                )
                continue
            if photo.status != "pending":
                await db.rollback()
                results.append(
                    ModerationBatchRerunItemResult(
                        photo_id=photo_id, ok=False, error="仅允许重跑待审核作品"
                    )
                )
                continue
            if previous.status != "failed":
                previous_status = previous.status
                await db.rollback()
                results.append(
                    ModerationBatchRerunItemResult(
                        photo_id=photo_id,
                        ok=False,
                        error=f"仅支持重跑最新审核失败的作品（当前状态：{previous_status}）",
                    )
                )
                continue

            review = ModerationReview(photo_id=photo_id, status="queued")
            db.add(review)
            await db.flush()
            await log_audit(
                db,
                user_id=current_user_id,
                action="moderation.batch_rerun",
                resource_type="photo",
                resource_id=photo_id,
                detail=json.dumps(
                    {"review_id": review.id, "previous_review_id": previous.id},
                    ensure_ascii=False,
                ),
            )
            await db.commit()
            results.append(
                ModerationBatchRerunItemResult(
                    photo_id=photo_id,
                    ok=True,
                    review_id=review.id,
                    status=review.status,
                )
            )
        except Exception as exc:  # noqa: BLE001 - 单条入队失败不影响其它作品
            await db.rollback()
            logger.warning("批量重跑入队失败 photo=%s: %s", photo_id, exc, exc_info=True)
            results.append(
                ModerationBatchRerunItemResult(
                    photo_id=photo_id, ok=False, error="入队失败，请稍后重试"
                )
            )

    succeeded = sum(1 for item in results if item.ok)
    return ModerationBatchRerunResponse(
        processed=len(results),
        succeeded=succeeded,
        failed=len(results) - succeeded,
        items=results,
    )


@router.post(
    "/{photo_id}/run",
    response_model=ModerationRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="重新触发 AI 审核",
)
async def run_moderation_for_photo(
    photo_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    """异步重跑审核：立即返回 202，结论稍后写回 moderation_reviews。"""
    if not settings.MODERATION_ENABLED:
        raise HTTPException(status_code=409, detail="AI 审核未启用（MODERATION_ENABLED=false）")
    photo = await db.get(Photo, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="照片不存在")

    review = ModerationReview(photo_id=photo_id, status="queued")
    db.add(review)
    await db.flush()
    await log_audit(
        db,
        user_id=current_user.id,
        action="moderation.run",
        resource_type="photo",
        resource_id=photo_id,
        detail=json.dumps({"review_id": review.id}, ensure_ascii=False),
    )
    await db.commit()
    await db.refresh(review)

    enqueued = await enqueue_moderation(
        db, background_tasks, photo_id, force=True, review_id=review.id
    )
    if not enqueued:
        raise HTTPException(status_code=503, detail="审核任务入队失败，请稍后重试")
    return ModerationRunResponse(photo_id=photo_id, review_id=review.id)


async def _apply_decision(
    db: AsyncSession,
    photo: Photo,
    review: ModerationReview,
    *,
    decision: str,
    reason: Optional[str],
    final_tier: Optional[str],
    request: Request,
    reviewer_id: str,
) -> None:
    """把人工终判写进 review / photo，并记审计与通知（不 commit，由调用方决定事务边界）。"""
    resolved_tier = final_tier or review.tier or "L2"
    if resolved_tier not in VALID_TIERS:  # 双保险：Pydantic 已限制
        resolved_tier = "L2"

    review.final_decision = decision
    review.final_tier = resolved_tier
    review.tier = resolved_tier
    review.reviewer_id = reviewer_id
    review.reviewed_at = datetime.utcnow()
    if decision == "hold" and review.status != "completed":
        review.status = "completed"

    if decision == "approve":
        photo.status = "approved"
        photo.published_at = photo.published_at or datetime.utcnow()
        await refresh_search_document(db, photo)
    elif decision == "reject":
        photo.status = "rejected"
    # hold：照片保持 pending，等待上传者补充材料或下一轮复审

    # 策展自动归档：approve 加入「光的一日 / 樱色光谱」，reject 从这两个自动策展里移出
    await sync_photo_curation(db, photo)

    detail = {
        "decision": decision,
        "final_tier": resolved_tier,
        "review_id": review.id,
        "reason": reason,
    }
    await log_audit(
        db,
        user_id=reviewer_id,
        action=f"moderation.{decision}",
        resource_type="photo",
        resource_id=photo.id,
        detail=json.dumps(detail, ensure_ascii=False),
        request=request,
    )
    if decision in ("approve", "reject"):
        await notify_user(
            db,
            user_id=photo.uploader_id,
            type="photo_approved" if decision == "approve" else "photo_rejected",
            title="您的照片已通过审核" if decision == "approve" else "您的照片未通过审核",
            content=(reason or "")[:500] or None,
            related_id=photo.id,
        )
        if decision == "approve":
            from app.services.notification import notify_followers_on_photo_approved
            await notify_followers_on_photo_approved(db, photo)
            await grant_first_publish_reward_if_eligible(db, photo)


@router.post("/{photo_id}/decision", response_model=ModerationReviewOut, summary="人工终判")
async def decide_moderation(
    photo_id: str,
    payload: ModerationDecisionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    """人工终判：approve 放行 / reject 拒绝 / hold 继续挂起等补充材料。"""
    photo = await db.get(Photo, photo_id)
    if photo is None:
        raise HTTPException(status_code=404, detail="照片不存在")

    review = await get_latest_review(db, photo_id)
    if review is None:
        review = ModerationReview(photo_id=photo_id, status="completed")
        db.add(review)
        await db.flush()

    if review.final_decision in ("approve", "reject"):
        raise HTTPException(status_code=409, detail="该照片已有终判，不能重复决策")

    await _apply_decision(
        db,
        photo,
        review,
        decision=payload.decision,
        reason=payload.reason,
        final_tier=payload.final_tier,
        request=request,
        reviewer_id=current_user.id,
    )
    await db.commit()
    await db.refresh(review)
    return _review_out(review, photo)


@router.post("/batch-approve-safe", response_model=SafeApprovalResponse,
             response_model_exclude_none=True, summary="仅放行通过安全复核的 L0 作品")
async def batch_approve_safe(
    payload: SafeApprovalRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    reviewer_id = current_user.id  # rollback 后 ORM 对象会过期
    results = []
    for pid in payload.photo_ids:
        try:
            # 先锁照片，再读取最新审核，避免使用列表页过时的审核快照。
            photo = await db.get(Photo, pid, with_for_update=True, populate_existing=True)
            review = await get_latest_review(db, pid, lock=True) if photo else None
            if not photo or not _safe_l0(photo.status, photo.privacy_level, photo.is_aigc, review):
                await db.rollback()
                results.append(SafeApprovalResult(
                    photo_id=pid, approved=False, reason="不符合 L0 安全批审条件",
                ))
                continue
            await _apply_decision(
                db, photo, review, decision="approve", reason="L0 安全批量放行",
                final_tier="L0", request=request, reviewer_id=reviewer_id,
            )
            await db.commit()
            results.append(SafeApprovalResult(photo_id=pid, approved=True))
        except Exception:
            await db.rollback()
            logger.warning("安全批审失败 photo=%s", pid, exc_info=True)
            results.append(SafeApprovalResult(
                photo_id=pid, approved=False, reason="处理失败，请稍后重试",
            ))
    approved = sum(item.approved for item in results)
    return SafeApprovalResponse(
        approved=approved, skipped=len(results) - approved, results=results,
    )


@router.post(
    "/batch-decision",
    response_model=ModerationBatchDecisionResponse,
    summary="批量人工终判",
)
async def batch_decide_moderation(
    payload: ModerationBatchDecisionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_auditor_user),
):
    """批量 approve / reject / hold。

    逐条独立提交：某一张失败（不存在 / 已有终判 / 异常）不会影响其它照片，
    结果里逐条返回 ``ok`` 与 ``error``，前端据此报告。
    """
    results: list[ModerationBatchItemResult] = []
    reviewer_id = current_user.id
    for photo_id in payload.photo_ids:
        photo = await db.get(Photo, photo_id)
        if photo is None:
            results.append(
                ModerationBatchItemResult(photo_id=photo_id, ok=False, error="照片不存在")
            )
            continue
        try:
            review = await get_latest_review(db, photo_id)
            if review is None:
                review = ModerationReview(photo_id=photo_id, status="completed")
                db.add(review)
                await db.flush()
            if review.final_decision in ("approve", "reject"):
                results.append(
                    ModerationBatchItemResult(
                        photo_id=photo_id, ok=False, error="该照片已有终判，不能重复决策"
                    )
                )
                continue
            await _apply_decision(
                db,
                photo,
                review,
                decision=payload.decision,
                reason=payload.reason,
                final_tier=payload.final_tier,
                request=request,
                reviewer_id=reviewer_id,
            )
            await db.commit()
            results.append(
                ModerationBatchItemResult(
                    photo_id=photo_id, ok=True, decision=payload.decision
                )
            )
        except Exception as exc:  # noqa: BLE001 - 逐条容错，把原因带回前端
            await db.rollback()
            logger.warning("批量终判失败 photo=%s: %s", photo_id, exc)
            results.append(
                ModerationBatchItemResult(
                    photo_id=photo_id, ok=False, error="处理失败，请稍后重试"
                )
            )

    succeeded = sum(1 for item in results if item.ok)
    return ModerationBatchDecisionResponse(
        ok=True,
        processed=len(results),
        succeeded=succeeded,
        failed=len(results) - succeeded,
        items=results,
    )


__all__ = ["router"]
