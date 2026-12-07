"""
Celery Ingestion Tasks
======================
Periodically fetches live jobs, deduplicates by content hash, extracts structured
requirements, computes embeddings, and inserts into `job_feed`.
"""

import asyncio
import logging
from typing import Any, Dict, List, Tuple

from backend.job_service import extract_requirements_from_jd
from backend.services.db_service import db
from backend.services.job_ingestor import compute_content_hash, fetch_jsearch_jobs
from backend.services.vector_service import embed_text
from backend.workers.celery_app import celery_app

logger = logging.getLogger(__name__)

INGEST_QUERIES: List[Tuple[str, str]] = [
    ("software engineer", "India"),
    ("data engineer", "India"),
    ("backend developer", "remote"),
    ("full stack developer", "India"),
]


async def ingest_single_query(
    keywords: str,
    location: str,
    num_pages: int = 1,
) -> int:
    """Fetch, deduplicate, extract criteria, embed, and store jobs for one query."""
    jobs = await fetch_jsearch_jobs(keywords, location, num_pages=num_pages)
    inserted = 0

    for job in jobs:
        content_hash = compute_content_hash(job.company, job.title, job.location)
        if await db.job_feed_exists(content_hash):
            continue

        jd_text = job.jd_text or ""
        _, criteria = await extract_requirements_from_jd(jd_text[:4000])
        embedding = await embed_text(jd_text[:2000])
        await db.insert_job_feed(job, content_hash, criteria, embedding)
        inserted += 1

    return inserted


async def _ingest_async() -> Dict[str, Any]:
    total_inserted = 0
    for keywords, location in INGEST_QUERIES:
        try:
            total_inserted += await ingest_single_query(keywords, location, num_pages=1)
        except Exception as exc:
            logger.warning(f"[IngestTask] Query ({keywords}, {location}) failed: {exc}")
    return {"inserted": total_inserted}


@celery_app.task
def ingest_jobs_task() -> Dict[str, Any]:
    """Celery Beat task to ingest fresh jobs across configured queries."""
    return asyncio.run(_ingest_async())
