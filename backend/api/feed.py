import logging
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from backend.core.config import settings
from backend.core.security import UserClaims, get_current_user
from backend.schemas import JobAlertCreate, JobFeedIngestRequest
from backend.services.db_service import db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/feed", tags=["feed"])


@router.get("/jobs")
async def list_feed_jobs(
    keywords: Optional[str] = Query(default=None),
    location: Optional[str] = Query(default=None),
    is_remote: Optional[bool] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """List ingested jobs from the live job feed with optional filters and pagination."""
    return await db.list_job_feed(
        keywords=keywords,
        location=location,
        is_remote=is_remote,
        limit=limit,
        offset=offset,
    )


@router.post("/alerts")
async def create_or_update_job_alert(
    body: JobAlertCreate,
    user: UserClaims = Depends(get_current_user),
):
    """Create or update a candidate job alert tied to a resume."""
    return await db.create_or_update_alert(
        user_id=user.user_id,
        resume_id=body.resume_id,
        keywords=body.keywords,
        locations=body.locations,
        min_score_threshold=body.min_score_threshold,
        is_active=body.is_active,
    )


@router.get("/alerts")
async def list_job_alerts(
    user: UserClaims = Depends(get_current_user),
):
    """List all job alerts belonging to the authenticated user."""
    alerts = await db.list_alerts_for_user(user.user_id)
    return {"alerts": alerts, "total": len(alerts)}


@router.post("/ingest")
async def trigger_feed_ingest(
    body: Optional[JobFeedIngestRequest] = Body(default=None),
    user: UserClaims = Depends(get_current_user),
):
    """Trigger job feed ingestion via Celery or inline when running with local doubles."""
    from backend.workers.ingest_tasks import ingest_jobs_task, ingest_single_query

    keywords = body.keywords if body else "software engineer"
    location = body.location if body else "India"
    num_pages = body.num_pages if body else 1

    if settings.use_local_doubles:
        ingested = await ingest_single_query(keywords, location, num_pages=num_pages)
        return {"status": "completed", "ingested": ingested}

    try:
        task = ingest_jobs_task.delay()
        return {"status": "queued", "task_id": str(task.id)}
    except Exception as exc:
        logger.warning("Celery broker unavailable for feed ingest (%s); running inline.", exc)
        try:
            ingested = await ingest_single_query(keywords, location, num_pages=num_pages)
            return {"status": "completed", "ingested": ingested}
        except Exception as inner_exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to ingest job feed: {inner_exc}",
            ) from inner_exc


@router.get("/matches/{alert_id}")
async def list_alert_matches(
    alert_id: str,
    user: UserClaims = Depends(get_current_user),
):
    """List matched job feed items for a specific alert owned by the authenticated user."""
    matches = await db.list_matches_for_alert(alert_id, user.user_id)
    return {"matches": matches, "total": len(matches)}
