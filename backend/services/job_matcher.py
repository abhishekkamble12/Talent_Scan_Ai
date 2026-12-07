"""
Two-Stage Auto-Matcher Service
==============================
Stage 1: Vector pre-filter (pgvector HNSW in Postgres, cosine distance in-memory).
Stage 2: Deep LLM/heuristic requirement scoring on top 10 candidates.
"""

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from backend.core.config import settings
from backend.core.supabase_client import get_pool
from backend.scoring_service import score_candidate_against_job
from backend.services.db_service import db
from backend.services.vector_service import _cosine_distance, embed_text

logger = logging.getLogger(__name__)

COSINE_THRESHOLD = 0.32  # cosine distance < 0.32 => cosine similarity > 0.68


async def stage1_vector_prefilter(
    resume_embedding: List[float],
    limit: int = 50,
) -> List[str]:
    """Return job_feed IDs within COSINE_THRESHOLD of resume_embedding, sorted closest first."""
    if not resume_embedding:
        return []

    if settings.use_local_doubles or not settings.is_cloud_db_configured:
        feed_res = await db.list_job_feed(limit=500)
        items = feed_res.get("items", []) if isinstance(feed_res, dict) else (feed_res or [])
        scored: List[tuple[float, str]] = []
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=31)
        for item in items:
            # Apply the same 31-minute recency filter as the Postgres branch
            ingested_raw = item.get("ingested_at")
            if ingested_raw:
                try:
                    ingested_dt = datetime.fromisoformat(str(ingested_raw))
                    if ingested_dt.tzinfo is None:
                        ingested_dt = ingested_dt.replace(tzinfo=timezone.utc)
                    if ingested_dt < cutoff:
                        continue
                except (ValueError, TypeError):
                    pass  # malformed timestamp — include the item
            emb = item.get("embedding")
            if not emb:
                continue
            dist = _cosine_distance(resume_embedding, emb)
            if dist < COSINE_THRESHOLD:
                scored.append((dist, str(item["id"])))
        scored.sort(key=lambda pair: pair[0])
        return [job_id for _, job_id in scored[:limit]]

    q_vec = json.dumps([float(x) for x in resume_embedding])
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id::text AS id
            FROM job_feed
            WHERE embedding IS NOT NULL
              AND (embedding <=> $1::vector) < $2
              AND ingested_at > now() - interval '31 minutes'
            ORDER BY (embedding <=> $1::vector) ASC
            LIMIT $3
            """,
            q_vec,
            COSINE_THRESHOLD,
            int(limit),
        )
    return [str(r["id"]) for r in rows]


async def score_feed_job_against_resume(
    resume_id: str,
    job_feed_id: str,
    alert: dict,
) -> Optional[Dict[str, Any]]:
    """Score a single job_feed item against a candidate resume and save if above threshold."""
    jf = await db.get_job_feed(job_feed_id)
    if not jf:
        return None

    org_id = alert.get("org_id")
    temp_job = await db.create_temp_job_from_feed(jf, alert["user_id"], org_id)
    scored = await score_candidate_against_job(resume_id, temp_job["id"], org_id=org_id)

    threshold = alert.get("min_score_threshold", 68)
    if scored.get("fit_score", 0) >= threshold:
        return await db.save_job_match(alert["id"], resume_id, job_feed_id, scored)
    return None


async def run_matching_for_alert(alert: dict) -> List[Dict[str, Any]]:
    """Run Stage 1 vector prefilter and Stage 2 scoring (max 10 jobs) for an alert."""
    resume_id = alert.get("resume_id")
    if not resume_id:
        return []

    resume = await db.get_candidate(resume_id)
    if not resume:
        return []

    parsed_text = (resume.get("parsed_text") or "").strip()
    if not parsed_text:
        return []

    r_emb = await embed_text(parsed_text[:2000])
    candidate_job_ids = await stage1_vector_prefilter(r_emb, limit=50)

    matches: List[Dict[str, Any]] = []
    for jf_id in candidate_job_ids[:10]:
        try:
            match = await score_feed_job_against_resume(resume_id, jf_id, alert)
            if match is not None:
                matches.append(match)
        except Exception as exc:
            logger.warning(
                f"[JobMatcher] Failed scoring job_feed={jf_id} for alert={alert.get('id')}: {exc}"
            )
    return matches
