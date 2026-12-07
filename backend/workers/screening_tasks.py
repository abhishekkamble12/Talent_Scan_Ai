import asyncio
import json
import logging
import threading
from typing import Optional

import redis as _redis

from backend.core.config import settings
from backend.scoring_service import score_candidate_against_job
from backend.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

# --- Persistent per-process event loop -------------------------------------------
# asyncio.run() creates and destroys a new event loop on every call, which tears
# down the asyncpg connection pool. We use a single loop per Celery worker process.
_loop_lock = threading.Lock()
_worker_loop: asyncio.AbstractEventLoop | None = None


def _run_async(coro):
    """Run a coroutine on a persistent per-process event loop."""
    global _worker_loop
    with _loop_lock:
        if _worker_loop is None or _worker_loop.is_closed():
            _worker_loop = asyncio.new_event_loop()
        loop = _worker_loop
    return loop.run_until_complete(coro)


def _get_redis_client():
    """Return a synchronous Redis client for publishing screening progress."""
    return _redis.from_url(settings.redis_url)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=5)
def screen_candidate_task(
    self,
    candidate_id: str,
    job_id: str,
    total: int,
    index: int,
    org_id: Optional[str] = None,
):
    """Score a single candidate against a job and publish an SSE event to Redis."""
    r = _get_redis_client()
    channel = f"screening:{job_id}"
    counter_key = f"screening:{job_id}:completed"

    try:
        scored = _run_async(
            score_candidate_against_job(candidate_id, job_id, org_id=org_id)
        )
        event = {
            "candidate_id": candidate_id,
            "candidate_name": scored.get("name") or scored.get("filename"),
            "fit_score": scored.get("fit_score", 0),
            "must_haves_met": scored.get("must_haves_met", 0),
            "must_haves_total": scored.get("must_haves_total", 0),
            "gaps": scored.get("gaps", ""),
            "current": index + 1,
            "total": total,
            "progress_percent": int(((index + 1) / max(total, 1)) * 100),
            "done": False,
        }
        r.publish(channel, json.dumps(event))

        completed = r.incr(counter_key)
        r.expire(counter_key, 3600)
        if completed >= total:
            r.publish(channel, json.dumps({"done": True, "total": total}))

        return event
    except Exception as exc:
        logger.warning(f"Screening task failed for candidate {candidate_id}: {exc}")
        r.publish(
            channel,
            json.dumps(
                {
                    "candidate_id": candidate_id,
                    "error": str(exc),
                    "current": index + 1,
                    "total": total,
                    "done": False,
                }
            ),
        )
        if self.request.retries >= self.max_retries:
            completed = r.incr(counter_key)
            r.expire(counter_key, 3600)
            if completed >= total:
                r.publish(channel, json.dumps({"done": True, "total": total}))
        raise self.retry(exc=exc)


@celery_app.task
def screen_all_candidates_task(job_id: str, org_id: Optional[str] = None):
    """Fan out screening tasks for all candidates belonging to a job."""
    from backend.services.db_service import db

    r = _get_redis_client()
    channel = f"screening:{job_id}"
    r.delete(f"screening:{job_id}:completed")

    candidates = _run_async(db.list_candidates_for_job(job_id, org_id=org_id))
    total = len(candidates)
    if total == 0:
        r.publish(channel, json.dumps({"done": True, "total": 0}))
        return {"total": 0}

    for idx, cand in enumerate(candidates):
        screen_candidate_task.delay(cand["id"], job_id, total, idx, org_id=org_id)

    return {"total": total}
