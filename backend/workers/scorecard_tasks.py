import asyncio
import logging
from typing import Any, Dict

from backend.services.scorecard_service import generate_interview_scorecard
from backend.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=5)
def generate_scorecard_task(self, session_id: str) -> Dict[str, Any]:
    """Celery task to generate and persist an interview scorecard."""
    try:
        return asyncio.run(generate_interview_scorecard(session_id))
    except Exception as exc:
        logger.warning("Scorecard task failed for session %s: %s", session_id, exc)
        raise self.retry(exc=exc)
