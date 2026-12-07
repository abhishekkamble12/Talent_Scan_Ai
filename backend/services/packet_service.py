import secrets
from datetime import datetime, timedelta, timezone
from typing import List

from backend.services.db_service import db


async def create_hiring_packet(
    job_id: str,
    candidate_ids: List[str],
    org_id: str,
    expires_in_days: int = 14,
) -> dict:
    """Build a public-safe hiring manager packet for up to 3 shortlisted candidates."""
    candidates = []
    selected_ids: List[str] = []
    for cid in candidate_ids[:3]:
        c = await db.get_candidate(cid, org_id=org_id)
        if not c:
            continue
        selected_ids.append(c["id"])
        # Strip internal recruiter notes — keep only public-safe fields
        candidates.append(
            {
                "id": c["id"],
                "name": c.get("name") or c.get("filename"),
                "fit_score": c.get("fit_score", 0),
                "summary": c.get("summary", ""),
                "gaps": c.get("gaps", ""),
                "must_haves_met": c.get("must_haves_met", 0),
                "must_haves_total": c.get("must_haves_total", 0),
                "requirements": c.get("requirements", []),
                "interview_questions": c.get("interview_questions", []),
                "risk_flags": c.get("risk_flags", []),
                "skills": c.get("skills", []),
                "years_exp": c.get("years_exp", 0),
                "education": c.get("education", ""),
                "github_data": c.get("github_data"),
            }
        )

    token = secrets.token_urlsafe(22)
    job = await db.get_job(job_id, org_id=org_id)
    packet_json = {
        "job_id": job_id,
        "job_title": job["title"] if job else "",
        "candidates": candidates,
    }
    expires_at = datetime.now(timezone.utc) + timedelta(days=max(1, expires_in_days))
    await db.create_hiring_packet(
        job_id=job_id,
        org_id=org_id,
        candidate_ids=selected_ids,
        packet_json=packet_json,
        token=token,
        expires_at=expires_at,
    )
    return {
        "share_token": token,
        "packet_url": f"/?packet={token}",
        "candidate_count": len(candidates),
    }
