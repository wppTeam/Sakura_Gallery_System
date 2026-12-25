from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_auditor_user, get_db
from app.core.rate_limit import limiter
from app.services.share_stats import ShareEvent, record_events, summary

router = APIRouter()


class ShareBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[ShareEvent] = Field(min_length=1, max_length=8)


@router.post("/stats/share", status_code=204, response_class=Response)
@limiter.limit("30/minute")
async def track(request: Request, payload: ShareBatch, db: AsyncSession = Depends(get_db)):
    await record_events(db, payload.events)
    return Response(status_code=204)


@router.get("/admin/stats/share", dependencies=[Depends(get_current_auditor_user)])
async def report(days: int = Query(14, ge=1, le=90), db: AsyncSession = Depends(get_db)):
    return await summary(db, days)
