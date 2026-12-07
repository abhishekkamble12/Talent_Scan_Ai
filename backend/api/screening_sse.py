import json
import logging

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, StreamingResponse

from backend.core.config import settings
from backend.core.security import UserClaims, get_current_user
from backend.services.db_service import db
from backend.workers.screening_tasks import screen_all_candidates_task

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/api/jobs/{job_id}/screen")
async def trigger_screen(
    job_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Dispatch async Celery screening for all candidates in a job."""
    job = await db.get_job(job_id, org_id=current_user.org_id)
    if not job:
        return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

    task = screen_all_candidates_task.delay(job_id, org_id=current_user.org_id)
    return {"task_id": task.id, "job_id": job_id}


@router.get("/api/jobs/{job_id}/screen/stream")
async def stream_screen_progress(
    job_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Stream screening progress events for a job via Redis Pub/Sub SSE."""
    job = await db.get_job(job_id, org_id=current_user.org_id)
    if not job:
        return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

    candidates = await db.list_candidates_for_job(job_id, org_id=current_user.org_id)
    total = len(candidates)

    async def event_generator():
        # Early-completion guard: tasks may have finished before the SSE client connected.
        r_check = aioredis.from_url(settings.redis_url)
        try:
            completed_raw = await r_check.get(f"screening:{job_id}:completed")
            already_done = int(completed_raw or 0)
        except Exception:
            already_done = 0
        finally:
            await r_check.aclose()

        if total == 0:
            # No candidates — nothing to screen; return immediately.
            yield f"data: {json.dumps({'done': True, 'total': 0})}\n\n"
            return

        if already_done > 0 and already_done >= total:
            # All tasks finished before the client connected; skip pub/sub.
            yield f"data: {json.dumps({'done': True, 'total': total})}\n\n"
            return

        r = aioredis.from_url(settings.redis_url)
        try:
            async with r.pubsub() as ps:
                await ps.subscribe(f"screening:{job_id}")
                async for message in ps.listen():
                    if message.get("type") == "message":
                        raw = message["data"]
                        data = raw.decode() if isinstance(raw, (bytes, bytearray)) else str(raw)
                        yield f"data: {data}\n\n"
                        try:
                            parsed = json.loads(data)
                            if parsed.get("done"):
                                break
                        except json.JSONDecodeError:
                            continue
        finally:
            await r.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
