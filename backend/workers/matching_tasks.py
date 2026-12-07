"""
Celery Matching Tasks
=====================
Runs two-stage auto-matching across all active candidate job alerts.
"""

import asyncio
import logging
from typing import Any, Dict

from backend.services.db_service import db
from backend.services.job_matcher import run_matching_for_alert
from backend.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


async def _match_async() -> Dict[str, Any]:
    alerts = await db.list_active_alerts()
    total_matches = 0
    for alert in alerts:
        try:
            matches = await run_matching_for_alert(alert)
            total_matches += len(matches)
        except Exception as exc:
            logger.warning(f"[MatchTask] Alert {alert.get('id')} failed: {exc}")
    return {
        "alerts_processed": len(alerts),
        "matches_saved": total_matches,
    }


@celery_app.task
def match_jobs_for_all_alerts() -> Dict[str, Any]:
    """Celery Beat task to match newly ingested jobs against active alerts."""
    return asyncio.run(_match_async())
