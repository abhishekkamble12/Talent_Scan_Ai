"""
Job Ingestor Service
====================
Fetches live job postings from JSearch (RapidAPI) and computes deterministic
content hashes for deduplication before storing in `job_feed`.
"""

import hashlib
import logging
import re
from dataclasses import dataclass
from typing import List, Optional

import httpx

from backend.core.config import settings

logger = logging.getLogger(__name__)

JSEARCH_SEARCH_URL = "https://jsearch.p.rapidapi.com/search"


@dataclass
class RawJob:
    source: str
    external_id: str
    title: str
    company: str
    location: str
    is_remote: bool
    apply_url: str
    jd_text: str
    posted_at: Optional[str] = None


def _normalize_part(value: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def compute_content_hash(company: str, title: str, location: str) -> str:
    """Compute a deterministic 32-char hex SHA-256 hash of normalized company|title|location."""
    normalized = f"{_normalize_part(company)}|{_normalize_part(title)}|{_normalize_part(location)}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]


def _format_jsearch_location(item: dict, fallback_location: str) -> str:
    parts = [item.get("job_city"), item.get("job_state"), item.get("job_country")]
    joined = ", ".join(str(p).strip() for p in parts if p and str(p).strip())
    if joined:
        return joined
    return str(item.get("job_location") or fallback_location or "").strip()


async def fetch_jsearch_jobs(
    keywords: str,
    location: str,
    num_pages: int = 2,
) -> List[RawJob]:
    """Fetch jobs from JSearch RapidAPI. Returns [] when disabled or unconfigured."""
    api_key = (settings.jsearch_api_key or "").strip()
    if not api_key or settings.use_local_doubles:
        return []

    query = f"{keywords} in {location}".strip() if location else keywords.strip()
    headers = {
        "X-RapidAPI-Key": api_key,
        "X-RapidAPI-Host": "jsearch.p.rapidapi.com",
    }
    params = {
        "query": query,
        "page": "1",
        "num_pages": str(max(1, int(num_pages))),
    }

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(JSEARCH_SEARCH_URL, headers=headers, params=params)
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        logger.warning(f"[JobIngestor] JSearch request failed for '{query}': {exc}")
        return []

    raw_items = payload.get("data") or []
    jobs: List[RawJob] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("job_title") or "").strip()
        jd_text = str(item.get("job_description") or "").strip()
        if not title or not jd_text:
            continue

        jobs.append(
            RawJob(
                source="jsearch",
                external_id=str(item.get("job_id") or "").strip(),
                title=title,
                company=str(item.get("employer_name") or "").strip(),
                location=_format_jsearch_location(item, location),
                is_remote=bool(item.get("job_is_remote", False)),
                apply_url=str(item.get("job_apply_link") or "").strip(),
                jd_text=jd_text,
                posted_at=item.get("job_posted_at_datetime_utc"),
            )
        )
    return jobs
