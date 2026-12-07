"""
Async TalentScan Database Layer (PostgreSQL + In-Memory Test Double)
====================================================================
Provides an async relational data access layer backed by asyncpg/PostgreSQL in
cloud mode and a full relational InMemoryDBBackend for offline tests/local dev.

Preserves all existing API response shapes (job.requirements, cand.requirements,
cand.score_breakdown, comparison matrix, analytics funnel, shareable scorecards)
while enforcing strict multi-tenant org_id isolation and safe UUID parsing.
"""

from __future__ import annotations

import copy
import json
import secrets
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Protocol

from backend.core.config import settings
from backend.core.supabase_client import get_pool


def _parse_uuid(value: Optional[Any]) -> Optional[uuid.UUID]:
    """Safely parse a string or UUID into a uuid.UUID; return None if invalid."""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return uuid.UUID(cleaned)
    except (ValueError, AttributeError, TypeError):
        return None


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_val(val: Any) -> Any:
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, datetime):
        return val.isoformat()
    return val


def _row_to_dict(row: Any) -> Dict[str, Any]:
    if row is None:
        return {}
    return {k: _serialize_val(v) for k, v in dict(row).items()}


def _parse_json_list(val: Any) -> List[Any]:
    if val is None:
        return []
    if isinstance(val, list):
        return list(val)
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


def _parse_dt(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str) and val:
        try:
            dt = datetime.fromisoformat(val)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return _now_dt()


def _extract_raw_job(job: Any) -> Dict[str, Any]:
    """Extract fields from a RawJob dataclass or dict."""
    def _get(key: str, default: Any = None) -> Any:
        if isinstance(job, dict):
            return job.get(key, default)
        return getattr(job, key, default)

    return {
        "source": _get("source") or "jsearch",
        "external_id": _get("external_id"),
        "title": _get("title") or "",
        "company": _get("company"),
        "location": _get("location"),
        "is_remote": bool(_get("is_remote", False)),
        "apply_url": _get("apply_url"),
        "jd_text": _get("jd_text") or "",
        "posted_at": _get("posted_at"),
    }


def _normalize_gaps_json(scored: Dict[str, Any]) -> List[Any]:
    """Normalize scored['gaps_json'] or scored['gaps'] into a JSON-serializable list."""
    raw = scored.get("gaps_json")
    if raw is None:
        raw = scored.get("gaps")
    if raw is None:
        return []
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            return []
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
        return [cleaned]
    return []


def _reconstruct_requirements(
    evidence_json: Any,
    criteria: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Map evaluations.evidence_json + job_criteria into legacy cand['requirements']."""
    evidence_list = _parse_json_list(evidence_json)
    if not evidence_list:
        return []

    crit_by_id: Dict[str, Dict[str, Any]] = {str(c["id"]): c for c in criteria}
    sort_index: Dict[str, int] = {str(c["id"]): idx for idx, c in enumerate(criteria)}

    reconstructed: List[Dict[str, Any]] = []
    for ev in evidence_list:
        if not isinstance(ev, dict):
            continue
        req_id = str(ev.get("requirement_id") or "")
        crit = crit_by_id.get(req_id)
        category = (
            (crit.get("category") if crit else None)
            or ev.get("category")
            or ev.get("requirement_category")
            or "must_have"
        )
        req_text = (crit.get("text") if crit else None) or ev.get("requirement_text") or ""
        reconstructed.append(
            {
                "requirement_id": req_id,
                "requirement_text": req_text,
                "category": category,
                "requirement_category": category,
                "verdict": ev.get("verdict", "missing"),
                "evidence_quote": ev.get("evidence_quote", ""),
                "page_number": ev.get("page_number", 1),
                "confidence": ev.get("confidence", "high"),
                "reasoning": ev.get("reasoning", ""),
            }
        )

    reconstructed.sort(key=lambda item: sort_index.get(item["requirement_id"], 999999))
    return reconstructed


def _reconstruct_score_breakdown(
    evidence_json: Any,
    criteria: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Map evaluations.evidence_json + job_criteria into list-view score_breakdown chips."""
    evidence_list = _parse_json_list(evidence_json)
    if not evidence_list:
        return []

    crit_by_id: Dict[str, Dict[str, Any]] = {str(c["id"]): c for c in criteria}
    sort_index: Dict[str, int] = {str(c["id"]): idx for idx, c in enumerate(criteria)}

    breakdown: List[Dict[str, Any]] = []
    for ev in evidence_list:
        if not isinstance(ev, dict):
            continue
        req_id = str(ev.get("requirement_id") or "")
        crit = crit_by_id.get(req_id)
        category = (
            (crit.get("category") if crit else None)
            or ev.get("category")
            or ev.get("requirement_category")
            or "must_have"
        )
        req_text = (crit.get("text") if crit else None) or ev.get("requirement_text") or ""
        breakdown.append(
            {
                "verdict": ev.get("verdict", "missing"),
                "category": category,
                "text": req_text,
                "requirement_id": req_id,
            }
        )

    breakdown.sort(key=lambda item: sort_index.get(item["requirement_id"], 999999))
    return breakdown


def _format_candidate_org_item(row: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure both resumes columns and CandidatePool.jsx aliases are present."""
    name = row.get("name") or ""
    filename = row.get("filename") or ""
    skills = row.get("skills") or ""
    years_exp = float(row.get("years_exp") or 0.0)
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "org_id": row.get("org_id"),
        "filename": filename,
        "file_url": row.get("file_url"),
        "name": name,
        "candidate_name": name or filename,
        "email": row.get("email", ""),
        "phone": row.get("phone", ""),
        "skills": skills,
        "top_skills": skills,
        "education": row.get("education", ""),
        "years_exp": years_exp,
        "estimated_years_exp": years_exp,
        "status": row.get("status", "new"),
        "notes": row.get("notes", ""),
        "fit_score": int(row.get("fit_score") or 0),
        "summary": row.get("summary", ""),
        "gaps": row.get("gaps", ""),
        "must_haves_met": int(row.get("must_haves_met") or 0),
        "must_haves_total": int(row.get("must_haves_total") or 0),
        "nice_to_haves_met": int(row.get("nice_to_haves_met") or 0),
        "nice_to_haves_total": int(row.get("nice_to_haves_total") or 0),
        "interview_questions": _parse_json_list(row.get("interview_questions")),
        "risk_flags": _parse_json_list(row.get("risk_flags")),
        "source": row.get("source", "direct_upload"),
        "created_at": row.get("created_at", ""),
        "updated_at": row.get("updated_at", ""),
    }


def _build_public_share_payload(cand: Dict[str, Any], job_title: str) -> Dict[str, Any]:
    """Sanitize a candidate dict for public share viewing (strips all notes)."""
    return {
        "id": cand["id"],
        "name": cand.get("name") or cand.get("filename", "Candidate"),
        "filename": cand.get("filename", ""),
        "job_id": cand.get("job_id"),
        "job_title": job_title,
        "fit_score": cand.get("fit_score", 0),
        "summary": cand.get("summary", ""),
        "gaps": cand.get("gaps", ""),
        "status": cand.get("status", "new"),
        "must_haves_met": cand.get("must_haves_met", 0),
        "must_haves_total": cand.get("must_haves_total", 0),
        "nice_to_haves_met": cand.get("nice_to_haves_met", 0),
        "nice_to_haves_total": cand.get("nice_to_haves_total", 0),
        "skills": cand.get("skills", ""),
        "years_exp": cand.get("years_exp", 0.0),
        "education": cand.get("education", ""),
        "requirements": cand.get("requirements", []),
        "interview_questions": cand.get("interview_questions", []),
        "risk_flags": cand.get("risk_flags", []),
        "created_at": cand.get("created_at", ""),
        "is_public_share": True,
    }


def _compute_job_analytics(
    job_id: str,
    job_title: str,
    candidates: List[Dict[str, Any]],
    stage_events: List[Dict[str, Any]],
) -> Dict[str, Any]:
    total_candidates = len(candidates)
    counts = {"new": 0, "shortlisted": 0, "maybe": 0, "rejected": 0}
    screened_count = 0
    score_sum = 0

    for c in candidates:
        st = c.get("status", "new")
        counts[st] = counts.get(st, 0) + 1
        if (c.get("fit_score") or 0) > 0:
            screened_count += 1
        score_sum += c.get("fit_score") or 0

    avg_score = round(score_sum / total_candidates, 1) if total_candidates > 0 else 0
    shortlisted_count = counts.get("shortlisted", 0)
    reviewed_count = shortlisted_count + counts.get("maybe", 0) + counts.get("rejected", 0)

    funnel = [
        {"stage": "Total Resumes", "count": total_candidates, "pct": 100},
        {
            "stage": "Auto-Screened",
            "count": screened_count,
            "pct": round((screened_count / total_candidates * 100), 1) if total_candidates > 0 else 0,
        },
        {
            "stage": "Recruiter Review",
            "count": reviewed_count,
            "pct": round((reviewed_count / total_candidates * 100), 1) if total_candidates > 0 else 0,
        },
        {
            "stage": "Shortlisted",
            "count": shortlisted_count,
            "pct": round((shortlisted_count / total_candidates * 100), 1) if total_candidates > 0 else 0,
        },
    ]

    cand_events: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for ev in stage_events:
        cand_key = str(ev.get("resume_id") or ev.get("candidate_id") or "")
        cand_events[cand_key].append(ev)

    hours_to_shortlist: List[float] = []
    hours_to_decision: List[float] = []
    for events in cand_events.values():
        if not events:
            continue
        first_time = _parse_dt(events[0].get("changed_at"))
        for ev in events[1:]:
            ev_time = _parse_dt(ev.get("changed_at"))
            diff_hours = (ev_time - first_time).total_seconds() / 3600.0
            hours_to_decision.append(diff_hours)
            if ev.get("to_stage") == "shortlisted":
                hours_to_shortlist.append(diff_hours)

    avg_hours_to_shortlist = round(sum(hours_to_shortlist) / len(hours_to_shortlist), 1) if hours_to_shortlist else 0.5
    avg_hours_to_decision = round(sum(hours_to_decision) / len(hours_to_decision), 1) if hours_to_decision else 0.8

    gap_freq: Dict[str, int] = defaultdict(int)
    for c in candidates:
        if c.get("status") in ("rejected", "maybe"):
            g = c.get("gaps", "")
            if g:
                for part in g.split(";"):
                    cleaned = part.strip().strip(".")
                    if cleaned and len(cleaned) > 2:
                        gap_freq[cleaned] += 1

    top_dropoffs = sorted(
        [{"reason": k, "count": v} for k, v in gap_freq.items()],
        key=lambda x: x["count"],
        reverse=True,
    )[:5]

    sources: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"total": 0, "shortlisted": 0, "score_sum": 0})
    for c in candidates:
        src = c.get("source") or "direct_upload"
        sources[src]["total"] += 1
        if c.get("status") == "shortlisted":
            sources[src]["shortlisted"] += 1
        sources[src]["score_sum"] += c.get("fit_score") or 0

    source_quality = []
    for src, d in sources.items():
        tot = d["total"]
        sh = d["shortlisted"]
        source_quality.append(
            {
                "source": src.replace("_", " ").title(),
                "total": tot,
                "shortlisted": sh,
                "conversion_pct": round((sh / tot) * 100, 1) if tot > 0 else 0,
                "avg_score": round(d["score_sum"] / tot, 1) if tot > 0 else 0,
            }
        )

    return {
        "job_id": job_id,
        "job_title": job_title,
        "total_candidates": total_candidates,
        "counts_by_status": counts,
        "avg_fit_score": avg_score,
        "funnel": funnel,
        "time_in_stage": {
            "avg_hours_to_shortlist": avg_hours_to_shortlist,
            "avg_hours_to_decision": avg_hours_to_decision,
            "total_transitions_logged": len(stage_events),
        },
        "top_dropoffs": top_dropoffs,
        "source_quality": sorted(source_quality, key=lambda s: s["shortlisted"], reverse=True),
    }


def _build_comparison_matrix(
    job: Dict[str, Any],
    candidates: List[Dict[str, Any]],
) -> Dict[str, Any]:
    requirements = job.get("requirements", [])
    matrix = []
    for req in requirements:
        row_data: Dict[str, Any] = {
            "requirement_id": req["id"],
            "requirement_text": req["text"],
            "category": req["category"],
            "candidates": {},
        }
        for cand in candidates:
            score = next(
                (s for s in cand.get("requirements", []) if s.get("requirement_id") == req["id"]),
                None,
            )
            if score:
                row_data["candidates"][cand["id"]] = {
                    "verdict": score.get("verdict", "missing"),
                    "evidence_quote": score.get("evidence_quote") or "",
                    "page_number": score.get("page_number"),
                    "confidence": score.get("confidence", "high"),
                    "reasoning": score.get("reasoning") or "",
                    "unscored": False,
                }
            else:
                row_data["candidates"][cand["id"]] = {
                    "verdict": "missing",
                    "evidence_quote": "",
                    "page_number": None,
                    "confidence": "low",
                    "reasoning": "",
                    "unscored": True,
                }
        matrix.append(row_data)

    return {
        "job_id": job["id"],
        "job_title": job["title"],
        "candidates": [
            {
                "id": c["id"],
                "name": c.get("name") or c.get("filename", ""),
                "filename": c.get("filename", ""),
                "fit_score": c.get("fit_score", 0),
                "status": c.get("status", "new"),
                "must_haves_met": c.get("must_haves_met", 0),
                "must_haves_total": c.get("must_haves_total", 0),
            }
            for c in candidates
        ],
        "requirements": requirements,
        "matrix": matrix,
    }


class DBBackend(Protocol):
    async def ensure_user_and_org(
        self,
        supabase_auth_id: str,
        email: str = "",
        full_name: Optional[str] = None,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]: ...

    async def create_job(
        self,
        job_id: str,
        title: str,
        description: str,
        org_id: str,
        owner_id: Optional[str] = None,
        workspace_type: str = "recruiter",
    ) -> Dict[str, Any]: ...

    async def get_job(self, job_id: str, org_id: Optional[str] = None) -> Optional[Dict[str, Any]]: ...

    async def list_jobs(self, org_id: str) -> List[Dict[str, Any]]: ...

    async def update_job(
        self,
        job_id: str,
        org_id: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]: ...

    async def delete_job(self, job_id: str, org_id: str) -> bool: ...

    async def set_requirements(
        self,
        job_id: str,
        requirements: List[Dict[str, Any]],
        org_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]: ...

    async def add_candidate(self, candidate_data: Dict[str, Any]) -> Dict[str, Any]: ...

    async def get_candidate(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]: ...

    async def list_candidates_for_job(
        self,
        job_id: str,
        org_id: Optional[str] = None,
        status: Optional[str] = None,
        min_score: Optional[int] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]: ...

    async def list_candidates_for_org(
        self, org_id: str, job_id: Optional[str] = None
    ) -> List[Dict[str, Any]]: ...

    async def update_candidate_status_notes(
        self,
        candidate_id: str,
        org_id: Optional[str] = None,
        status: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]: ...

    async def update_candidate_name(
        self, candidate_id: str, name: str, org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]: ...

    async def update_candidate_github_data(
        self, candidate_id: str, data: Dict[str, Any], org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]: ...

    async def delete_candidate(
        self, candidate_id_or_filename: str, org_id: str
    ) -> Optional[Dict[str, Any]]: ...

    async def create_or_get_share_token(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> Dict[str, Any]: ...

    async def disable_share_token(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> bool: ...

    async def get_candidate_by_share_token(self, token: str) -> Optional[Dict[str, Any]]: ...

    async def create_hiring_packet(
        self,
        job_id: str,
        org_id: str,
        candidate_ids: List[str],
        packet_json: Dict[str, Any],
        token: str,
        expires_at: Optional[datetime] = None,
    ) -> Dict[str, Any]: ...

    async def get_hiring_packet_by_token(self, token: str) -> Optional[Dict[str, Any]]: ...

    async def get_job_analytics(
        self, job_id: str, org_id: Optional[str] = None
    ) -> Dict[str, Any]: ...

    async def save_candidate_scores(
        self,
        candidate_id: str,
        fit_score: int,
        summary: str,
        gaps: str,
        must_haves_met: int,
        must_haves_total: int,
        nice_to_haves_met: int,
        nice_to_haves_total: int,
        evidence_json: Optional[List[Dict[str, Any]]] = None,
        interview_questions: Optional[List[str]] = None,
        risk_flags: Optional[List[Dict[str, Any]]] = None,
        scores_list: Optional[List[Dict[str, Any]]] = None,
        org_id: Optional[str] = None,
    ) -> None: ...

    async def get_comparison_matrix(
        self,
        job_id: str,
        candidate_ids: List[str],
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]: ...

    async def reset_org_data(self, org_id: str) -> List[str]: ...

    async def job_feed_exists(self, content_hash: str) -> bool: ...

    async def insert_job_feed(
        self,
        job: Any,
        content_hash: str,
        criteria: List[Dict[str, Any]],
        embedding: Optional[List[float]],
    ) -> Dict[str, Any]: ...

    async def get_job_feed(self, job_feed_id: str) -> Optional[Dict[str, Any]]: ...

    async def list_job_feed(
        self,
        keywords: Optional[str] = None,
        location: Optional[str] = None,
        is_remote: Optional[bool] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]: ...

    async def create_or_update_alert(
        self,
        user_id: str,
        resume_id: str,
        keywords: List[str],
        locations: List[str],
        min_score_threshold: int = 68,
        is_active: bool = True,
    ) -> Dict[str, Any]: ...

    async def list_alerts_for_user(self, user_id: str) -> List[Dict[str, Any]]: ...

    async def list_active_alerts(self) -> List[Dict[str, Any]]: ...

    async def create_temp_job_from_feed(
        self,
        jf: Dict[str, Any],
        user_id: str,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]: ...

    async def save_job_match(
        self,
        alert_id: str,
        resume_id: str,
        job_feed_id: str,
        scored: Dict[str, Any],
    ) -> Dict[str, Any]: ...

    async def list_matches_for_alert(
        self,
        alert_id: str,
        user_id: str,
    ) -> List[Dict[str, Any]]: ...

    async def list_problems(self) -> List[Dict[str, Any]]: ...

    async def get_problem(self, problem_id: str) -> Optional[Dict[str, Any]]: ...

    async def save_problem(self, problem: Dict[str, Any]) -> Dict[str, Any]: ...

    async def save_submission(self, data: Dict[str, Any]) -> Dict[str, Any]: ...

    async def get_latest_submission(self, session_id: str) -> Optional[Dict[str, Any]]: ...

    async def create_interview_session(self, data: Dict[str, Any]) -> Dict[str, Any]: ...

    async def get_interview_session(self, session_id: str) -> Optional[Dict[str, Any]]: ...

    async def end_interview_session(self, session_id: str) -> Optional[Dict[str, Any]]: ...

    async def save_scorecard(
        self,
        session_id: str,
        scorecard: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]: ...

    async def update_interview_transcript(self, session_id: str, transcript: list) -> None: ...


# ─────────────────────────────────────────────────────────────────────────────
# In-Memory Relational Backend (Test Double & Local Dev)
# ─────────────────────────────────────────────────────────────────────────────


class InMemoryDBBackend:
    """Relational in-memory store with org_id isolation, FK cascades, and joins."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.users: Dict[str, Dict[str, Any]] = {}
        self.organizations: Dict[str, Dict[str, Any]] = {}
        self.org_members: Dict[tuple[str, str], Dict[str, Any]] = {}
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.job_criteria: Dict[str, Dict[str, Any]] = {}
        self.resumes: Dict[str, Dict[str, Any]] = {}
        self.evaluations: Dict[tuple[str, str], Dict[str, Any]] = {}
        self.stage_history: List[Dict[str, Any]] = []
        self.hiring_packets: Dict[str, Dict[str, Any]] = {}
        self.job_feed: Dict[str, Dict[str, Any]] = {}
        self.job_alerts: Dict[str, Dict[str, Any]] = {}
        self.job_matches: Dict[str, Dict[str, Any]] = {}
        self.coding_problems: Dict[str, Dict[str, Any]] = {}
        self.code_submissions: List[Dict[str, Any]] = []
        self.interview_sessions: Dict[str, Dict[str, Any]] = {}
        self._load_problems_seed()

    def _load_problems_seed(self) -> None:
        from pathlib import Path

        seed_path = Path(__file__).resolve().parent.parent / "data" / "problems_seed.json"
        if not seed_path.exists():
            return
        try:
            items = json.loads(seed_path.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(items, list):
            return
        for item in items:
            if isinstance(item, dict) and item.get("id"):
                pid = str(item["id"])
                self.coding_problems[pid] = copy.deepcopy(item)

    async def ensure_user_and_org(
        self,
        supabase_auth_id: str,
        email: str = "",
        full_name: Optional[str] = None,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = _now_dt().isoformat()
        existing_user = next(
            (u for u in self.users.values() if u["supabase_auth_id"] == supabase_auth_id),
            None,
        )
        if existing_user is None:
            user_id = str(uuid.uuid4())
            existing_user = {
                "id": user_id,
                "supabase_auth_id": supabase_auth_id,
                "email": email or f"{supabase_auth_id}@users.local",
                "full_name": full_name or "",
                "role_mode": "recruiter",
                "plan_tier": "free",
                "created_at": now,
            }
            self.users[user_id] = existing_user
        else:
            if email and not existing_user.get("email"):
                existing_user["email"] = email
            if full_name and not existing_user.get("full_name"):
                existing_user["full_name"] = full_name

        user_id = existing_user["id"]
        requested_org_uuid = _parse_uuid(org_id)

        if requested_org_uuid is not None:
            org_key = str(requested_org_uuid)
            org = self.organizations.get(org_key)
            if org is None:
                display = full_name or existing_user.get("full_name") or existing_user.get("email") or "Personal"
                org = {
                    "id": org_key,
                    "name": f"{display}'s Workspace",
                    "owner_id": user_id,
                    "plan_tier": existing_user.get("plan_tier", "free"),
                    "created_at": now,
                }
                self.organizations[org_key] = org
            member = self.org_members.get((org_key, user_id))
            if member is None:
                role = "owner" if org.get("owner_id") == user_id else "member"
                member = {"org_id": org_key, "user_id": user_id, "role": role}
                self.org_members[(org_key, user_id)] = member
            return {
                "user_id": user_id,
                "org_id": org["id"],
                "org_name": org["name"],
                "role": member["role"],
                "role_mode": existing_user.get("role_mode", "recruiter"),
                "plan_tier": org.get("plan_tier", "free"),
            }

        # Look for existing membership
        for (m_org_id, m_user_id), member in self.org_members.items():
            if m_user_id == user_id and m_org_id in self.organizations:
                org = self.organizations[m_org_id]
                return {
                    "user_id": user_id,
                    "org_id": org["id"],
                    "org_name": org["name"],
                    "role": member["role"],
                    "role_mode": existing_user.get("role_mode", "recruiter"),
                    "plan_tier": org.get("plan_tier", "free"),
                }

        # Create personal workspace
        new_org_id = str(uuid.uuid4())
        display = full_name or existing_user.get("full_name") or existing_user.get("email") or "Personal"
        org = {
            "id": new_org_id,
            "name": f"{display}'s Workspace",
            "owner_id": user_id,
            "plan_tier": existing_user.get("plan_tier", "free"),
            "created_at": now,
        }
        self.organizations[new_org_id] = org
        self.org_members[(new_org_id, user_id)] = {
            "org_id": new_org_id,
            "user_id": user_id,
            "role": "owner",
        }
        return {
            "user_id": user_id,
            "org_id": new_org_id,
            "org_name": org["name"],
            "role": "owner",
            "role_mode": existing_user.get("role_mode", "recruiter"),
            "plan_tier": org.get("plan_tier", "free"),
        }

    async def create_job(
        self,
        job_id: str,
        title: str,
        description: str,
        org_id: str,
        owner_id: Optional[str] = None,
        workspace_type: str = "recruiter",
    ) -> Dict[str, Any]:
        job_uuid = _parse_uuid(job_id)
        org_uuid = _parse_uuid(org_id)
        if job_uuid is None or org_uuid is None:
            raise ValueError("job_id and org_id must be valid UUIDs")
        owner_uuid = _parse_uuid(owner_id)
        if workspace_type not in ("recruiter", "candidate"):
            workspace_type = "recruiter"

        now = _now_dt().isoformat()
        j_key = str(job_uuid)
        o_key = str(org_uuid)
        if o_key not in self.organizations:
            self.organizations[o_key] = {
                "id": o_key,
                "name": "Workspace",
                "owner_id": str(owner_uuid) if owner_uuid else None,
                "plan_tier": "free",
                "created_at": now,
            }

        self.jobs[j_key] = {
            "id": j_key,
            "owner_id": str(owner_uuid) if owner_uuid else None,
            "org_id": o_key,
            "workspace_type": workspace_type,
            "title": title,
            "description": description,
            "created_at": now,
            "updated_at": now,
        }
        job = await self.get_job(j_key, org_id=o_key)
        assert job is not None
        return job

    def _get_criteria_for_job(self, job_id: str) -> List[Dict[str, Any]]:
        reqs = [copy.deepcopy(c) for c in self.job_criteria.values() if c["job_id"] == job_id]
        reqs.sort(key=lambda r: (r.get("sort_order", 0), r.get("id", "")))
        return reqs

    async def get_job(self, job_id: str, org_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        job_uuid = _parse_uuid(job_id)
        if job_uuid is None:
            return None
        j_key = str(job_uuid)
        job = self.jobs.get(j_key)
        if not job:
            return None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or job.get("org_id") != str(org_uuid):
                return None

        result = copy.deepcopy(job)
        result["requirements"] = self._get_criteria_for_job(j_key)
        result["candidates_count"] = sum(1 for r in self.resumes.values() if r["job_id"] == j_key)
        return result

    async def list_jobs(self, org_id: str) -> List[Dict[str, Any]]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return []
        o_key = str(org_uuid)
        matching = [j for j in self.jobs.values() if j.get("org_id") == o_key]
        matching.sort(key=lambda j: j.get("updated_at", ""), reverse=True)
        out: List[Dict[str, Any]] = []
        for j in matching:
            item = copy.deepcopy(j)
            item["requirements"] = self._get_criteria_for_job(j["id"])
            item["candidates_count"] = sum(1 for r in self.resumes.values() if r["job_id"] == j["id"])
            out.append(item)
        return out

    async def update_job(
        self,
        job_id: str,
        org_id: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        job_uuid = _parse_uuid(job_id)
        org_uuid = _parse_uuid(org_id)
        if job_uuid is None or org_uuid is None:
            return None
        j_key = str(job_uuid)
        job = self.jobs.get(j_key)
        if not job or job.get("org_id") != str(org_uuid):
            return None

        if title is not None:
            job["title"] = title
        if description is not None:
            job["description"] = description
        job["updated_at"] = _now_dt().isoformat()
        return await self.get_job(j_key, org_id=str(org_uuid))

    async def delete_job(self, job_id: str, org_id: str) -> bool:
        job_uuid = _parse_uuid(job_id)
        org_uuid = _parse_uuid(org_id)
        if job_uuid is None or org_uuid is None:
            return False
        j_key = str(job_uuid)
        job = self.jobs.get(j_key)
        if not job or job.get("org_id") != str(org_uuid):
            return False

        del self.jobs[j_key]
        for crit_id in [k for k, v in self.job_criteria.items() if v["job_id"] == j_key]:
            del self.job_criteria[crit_id]
        resume_ids = [k for k, v in self.resumes.items() if v["job_id"] == j_key]
        for r_id in resume_ids:
            del self.resumes[r_id]
        for ev_key in [k for k in self.evaluations if k[1] == j_key or k[0] in resume_ids]:
            del self.evaluations[ev_key]
        self.stage_history = [ev for ev in self.stage_history if ev["job_id"] != j_key]
        for pkt_id in [k for k, v in self.hiring_packets.items() if v["job_id"] == j_key]:
            del self.hiring_packets[pkt_id]
        return True

    async def set_requirements(
        self,
        job_id: str,
        requirements: List[Dict[str, Any]],
        org_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        job_uuid = _parse_uuid(job_id)
        if job_uuid is None:
            return []
        j_key = str(job_uuid)
        job = self.jobs.get(j_key)
        if not job:
            return []
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or job.get("org_id") != str(org_uuid):
                return []

        for crit_id in [k for k, v in self.job_criteria.items() if v["job_id"] == j_key]:
            del self.job_criteria[crit_id]

        for idx, req in enumerate(requirements):
            req_uuid = _parse_uuid(req.get("id")) or uuid.uuid4()
            req_id = str(req_uuid)
            category = req.get("category", "must_have")
            if category not in ("must_have", "nice_to_have"):
                category = "must_have"
            raw_weight = req.get("weight")
            weight = float(raw_weight) if isinstance(raw_weight, (int, float)) else (0.75 if category == "must_have" else 0.25)
            sort_order = int(req.get("sort_order", idx))
            self.job_criteria[req_id] = {
                "id": req_id,
                "job_id": j_key,
                "text": (req.get("text") or "").strip(),
                "category": category,
                "weight": weight,
                "sort_order": sort_order,
            }

        job["updated_at"] = _now_dt().isoformat()
        return self._get_criteria_for_job(j_key)

    async def add_candidate(self, candidate_data: Dict[str, Any]) -> Dict[str, Any]:
        job_uuid = _parse_uuid(candidate_data.get("job_id"))
        org_uuid = _parse_uuid(candidate_data.get("org_id"))
        if job_uuid is None or org_uuid is None:
            raise ValueError("candidate_data requires valid job_id and org_id UUIDs")
        filename = candidate_data.get("filename")
        if not filename:
            raise ValueError("candidate_data requires filename")

        j_key = str(job_uuid)
        o_key = str(org_uuid)
        job = self.jobs.get(j_key)
        if not job or job.get("org_id") != o_key:
            raise ValueError(f"Job {j_key} not found in organization {o_key}")

        cand_uuid = _parse_uuid(candidate_data.get("id")) or uuid.uuid4()
        c_key = str(cand_uuid)
        owner_uuid = _parse_uuid(candidate_data.get("owner_id"))
        now = _now_dt().isoformat()
        init_status = candidate_data.get("status", "new")
        if init_status not in ("new", "shortlisted", "maybe", "rejected"):
            init_status = "new"

        self.resumes[c_key] = {
            "id": c_key,
            "owner_id": str(owner_uuid) if owner_uuid else None,
            "org_id": o_key,
            "job_id": j_key,
            "filename": filename,
            "file_url": candidate_data.get("file_url"),
            "parsed_text": candidate_data.get("parsed_text"),
            "github_url": candidate_data.get("github_url"),
            "github_data": copy.deepcopy(candidate_data.get("github_data")),
            "is_master_profile": bool(candidate_data.get("is_master_profile", False)),
            "name": candidate_data.get("name", ""),
            "email": candidate_data.get("email", ""),
            "phone": candidate_data.get("phone", ""),
            "skills": candidate_data.get("skills", ""),
            "education": candidate_data.get("education", ""),
            "years_exp": float(candidate_data.get("years_exp", 0.0) or 0.0),
            "status": init_status,
            "notes": candidate_data.get("notes", ""),
            "fit_score": int(candidate_data.get("fit_score", 0) or 0),
            "summary": candidate_data.get("summary", ""),
            "gaps": candidate_data.get("gaps", ""),
            "must_haves_met": int(candidate_data.get("must_haves_met", 0) or 0),
            "must_haves_total": int(candidate_data.get("must_haves_total", 0) or 0),
            "nice_to_haves_met": int(candidate_data.get("nice_to_haves_met", 0) or 0),
            "nice_to_haves_total": int(candidate_data.get("nice_to_haves_total", 0) or 0),
            "interview_questions": list(candidate_data.get("interview_questions") or []),
            "risk_flags": copy.deepcopy(list(candidate_data.get("risk_flags") or [])),
            "source": candidate_data.get("source", "direct_upload"),
            "share_token": candidate_data.get("share_token"),
            "share_enabled": bool(candidate_data.get("share_enabled", False)),
            "created_at": now,
            "updated_at": now,
        }

        self.stage_history.append(
            {
                "id": str(uuid.uuid4()),
                "resume_id": c_key,
                "job_id": j_key,
                "org_id": o_key,
                "from_stage": None,
                "to_stage": init_status,
                "changed_at": now,
            }
        )
        cand = await self.get_candidate(c_key, org_id=o_key)
        assert cand is not None
        return cand

    async def get_candidate(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return None
        c_key = str(cand_uuid)
        row = self.resumes.get(c_key)
        if not row:
            return None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or row.get("org_id") != str(org_uuid):
                return None

        cand = copy.deepcopy(row)
        cand["interview_questions"] = _parse_json_list(cand.get("interview_questions"))
        cand["risk_flags"] = _parse_json_list(cand.get("risk_flags"))

        ev = self.evaluations.get((c_key, cand["job_id"]))
        criteria = self._get_criteria_for_job(cand["job_id"])
        cand["requirements"] = _reconstruct_requirements(ev.get("evidence_json") if ev else [], criteria)
        if ev:
            if not cand.get("interview_questions") and ev.get("interview_questions"):
                cand["interview_questions"] = _parse_json_list(ev.get("interview_questions"))
            if not cand.get("risk_flags") and ev.get("risk_flags_json"):
                cand["risk_flags"] = _parse_json_list(ev.get("risk_flags_json"))
        return cand

    async def list_candidates_for_job(
        self,
        job_id: str,
        org_id: Optional[str] = None,
        status: Optional[str] = None,
        min_score: Optional[int] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        job_uuid = _parse_uuid(job_id)
        if job_uuid is None:
            return []
        j_key = str(job_uuid)
        org_str: Optional[str] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return []
            org_str = str(org_uuid)

        criteria = self._get_criteria_for_job(j_key)
        matching = []
        for row in self.resumes.values():
            if row["job_id"] != j_key:
                continue
            if org_str is not None and row.get("org_id") != org_str:
                continue
            if status and row.get("status") != status:
                continue
            if min_score is not None and (row.get("fit_score") or 0) < min_score:
                continue
            matching.append(row)

        matching.sort(key=lambda c: (c.get("fit_score") or 0, c.get("updated_at", "")), reverse=True)

        candidates: List[Dict[str, Any]] = []
        for r in matching:
            c = copy.deepcopy(r)
            c["interview_questions"] = _parse_json_list(c.get("interview_questions"))
            c["risk_flags"] = _parse_json_list(c.get("risk_flags"))
            ev = self.evaluations.get((c["id"], j_key))
            c["score_breakdown"] = _reconstruct_score_breakdown(
                ev.get("evidence_json") if ev else [], criteria
            )
            if search:
                s_lower = search.lower()
                text_blob = (
                    f"{c.get('name', '')} {c.get('skills', '')} "
                    f"{c.get('education', '')} {c.get('filename', '')}"
                ).lower()
                if s_lower not in text_blob:
                    continue
            candidates.append(c)
        return candidates

    async def list_candidates_for_org(
        self, org_id: str, job_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return []
        o_key = str(org_uuid)
        j_key: Optional[str] = None
        if job_id is not None:
            job_uuid = _parse_uuid(job_id)
            if job_uuid is None:
                return []
            j_key = str(job_uuid)

        rows = [
            r
            for r in self.resumes.values()
            if r.get("org_id") == o_key and (j_key is None or r.get("job_id") == j_key)
        ]
        rows.sort(key=lambda r: (r.get("fit_score") or 0, r.get("updated_at", "")), reverse=True)
        return [_format_candidate_org_item(r) for r in rows]

    async def update_candidate_status_notes(
        self,
        candidate_id: str,
        org_id: Optional[str] = None,
        status: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if status is not None and status not in ("new", "shortlisted", "maybe", "rejected"):
            raise ValueError(f"Invalid candidate status: {status}")
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return None
        c_key = str(cand_uuid)
        row = self.resumes.get(c_key)
        if not row:
            return None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or row.get("org_id") != str(org_uuid):
                return None

        now = _now_dt().isoformat()
        old_status = row.get("status", "new")
        if status is not None:
            row["status"] = status
        if notes is not None:
            row["notes"] = notes
        row["updated_at"] = now

        ev = self.evaluations.get((c_key, row["job_id"]))
        if ev is not None:
            if status is not None:
                ev["status"] = status
            if notes is not None:
                ev["recruiter_notes"] = notes
            ev["updated_at"] = now

        if status is not None and status != old_status:
            self.stage_history.append(
                {
                    "id": str(uuid.uuid4()),
                    "resume_id": c_key,
                    "job_id": row["job_id"],
                    "org_id": row["org_id"],
                    "from_stage": old_status,
                    "to_stage": status,
                    "changed_at": now,
                }
            )
        return await self.get_candidate(c_key, org_id=org_id)

    async def update_candidate_name(
        self, candidate_id: str, name: str, org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return None
        c_key = str(cand_uuid)
        row = self.resumes.get(c_key)
        if not row:
            return None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or row.get("org_id") != str(org_uuid):
                return None

        clean_name = name.strip()
        if clean_name:
            row["name"] = clean_name
            row["updated_at"] = _now_dt().isoformat()
        return await self.get_candidate(c_key, org_id=org_id)

    async def update_candidate_github_data(
        self, candidate_id: str, data: Dict[str, Any], org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return None
        c_key = str(cand_uuid)
        row = self.resumes.get(c_key)
        if not row:
            return None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or row.get("org_id") != str(org_uuid):
                return None
        row["github_data"] = dict(data)
        if data.get("profile_url") and not row.get("github_url"):
            row["github_url"] = data["profile_url"]
        row["updated_at"] = _now_dt().isoformat()
        return await self.get_candidate(c_key, org_id=org_id)

    async def delete_candidate(
        self, candidate_id_or_filename: str, org_id: str
    ) -> Optional[Dict[str, Any]]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None or not candidate_id_or_filename:
            return None
        o_key = str(org_uuid)

        cand_uuid = _parse_uuid(candidate_id_or_filename)
        target: Optional[Dict[str, Any]] = None
        if cand_uuid is not None:
            row = self.resumes.get(str(cand_uuid))
            if row and row.get("org_id") == o_key:
                target = row
        else:
            target = next(
                (
                    r
                    for r in self.resumes.values()
                    if r.get("org_id") == o_key and r.get("filename") == candidate_id_or_filename
                ),
                None,
            )

        if not target:
            return None

        c_key = target["id"]
        meta = {
            "id": c_key,
            "file_url": target.get("file_url"),
            "filename": target.get("filename"),
        }
        del self.resumes[c_key]
        for ev_key in [k for k in self.evaluations if k[0] == c_key]:
            del self.evaluations[ev_key]
        self.stage_history = [ev for ev in self.stage_history if ev["resume_id"] != c_key]
        return meta

    async def create_or_get_share_token(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> Dict[str, Any]:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            raise ValueError(f"Candidate {candidate_id} not found.")
        c_key = str(cand_uuid)
        row = self.resumes.get(c_key)
        if not row:
            raise ValueError(f"Candidate {candidate_id} not found.")
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or row.get("org_id") != str(org_uuid):
                raise ValueError(f"Candidate {candidate_id} not found.")

        token = row.get("share_token")
        if not token or not row.get("share_enabled"):
            token = secrets.token_urlsafe(18)
            now = _now_dt().isoformat()
            row["share_token"] = token
            row["share_enabled"] = True
            row["updated_at"] = now
            ev = self.evaluations.get((c_key, row["job_id"]))
            if ev is not None:
                ev["share_token"] = token
                ev["share_enabled"] = True
                ev["updated_at"] = now

        return {
            "candidate_id": c_key,
            "share_token": token,
            "share_url": f"/?share={token}",
            "share_enabled": True,
        }

    async def disable_share_token(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> bool:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return False
        c_key = str(cand_uuid)
        row = self.resumes.get(c_key)
        if not row:
            return False
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or row.get("org_id") != str(org_uuid):
                return False

        now = _now_dt().isoformat()
        row["share_enabled"] = False
        row["updated_at"] = now
        ev = self.evaluations.get((c_key, row["job_id"]))
        if ev is not None:
            ev["share_enabled"] = False
            ev["updated_at"] = now
        return True

    async def get_candidate_by_share_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        row = next(
            (r for r in self.resumes.values() if r.get("share_token") == token and r.get("share_enabled")),
            None,
        )
        if not row:
            ev_match = next(
                (e for e in self.evaluations.values() if e.get("share_token") == token and e.get("share_enabled")),
                None,
            )
            if not ev_match:
                return None
            row = self.resumes.get(ev_match["resume_id"])
            if not row:
                return None

        cand = await self.get_candidate(row["id"])
        if not cand:
            return None
        job = self.jobs.get(row["job_id"])
        job_title = job["title"] if job else "Job Position"
        return _build_public_share_payload(cand, job_title)

    async def create_hiring_packet(
        self,
        job_id: str,
        org_id: str,
        candidate_ids: List[str],
        packet_json: Dict[str, Any],
        token: str,
        expires_at: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        packet_id = str(uuid.uuid4())
        now = _now_dt().isoformat()
        row = {
            "id": packet_id,
            "job_id": job_id,
            "org_id": org_id,
            "candidate_ids": list(candidate_ids),
            "packet_json": packet_json,
            "share_token": token,
            "created_at": now,
            "expires_at": expires_at.isoformat() if expires_at else None,
        }
        self.hiring_packets[token] = row
        return dict(row)

    async def get_hiring_packet_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        row = self.hiring_packets.get(token)
        if not row:
            return None
        exp = row.get("expires_at")
        if exp:
            exp_dt = _parse_dt(exp)
            if exp_dt < _now_dt():
                return None
        return dict(row)

    async def get_job_analytics(
        self, job_id: str, org_id: Optional[str] = None
    ) -> Dict[str, Any]:
        job = await self.get_job(job_id, org_id=org_id)
        if not job:
            return {"error": f"Job {job_id} not found."}
        j_key = job["id"]
        candidates = [r for r in self.resumes.values() if r["job_id"] == j_key]
        events = [ev for ev in self.stage_history if ev["job_id"] == j_key]
        events.sort(key=lambda ev: ev.get("changed_at", ""))
        return _compute_job_analytics(j_key, job["title"], candidates, events)

    async def save_candidate_scores(
        self,
        candidate_id: str,
        fit_score: int,
        summary: str,
        gaps: str,
        must_haves_met: int,
        must_haves_total: int,
        nice_to_haves_met: int,
        nice_to_haves_total: int,
        evidence_json: Optional[List[Dict[str, Any]]] = None,
        interview_questions: Optional[List[str]] = None,
        risk_flags: Optional[List[Dict[str, Any]]] = None,
        scores_list: Optional[List[Dict[str, Any]]] = None,
        org_id: Optional[str] = None,
    ) -> None:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return
        c_key = str(cand_uuid)
        row = self.resumes.get(c_key)
        if not row:
            return
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None or row.get("org_id") != str(org_uuid):
                return

        evidence = evidence_json if evidence_json is not None else (scores_list or [])
        normalized_evidence = [
            {
                "requirement_id": str(item.get("requirement_id", "")),
                "verdict": item.get("verdict", "missing"),
                "evidence_quote": item.get("evidence_quote", ""),
                "page_number": item.get("page_number", 1),
                "confidence": item.get("confidence", "high"),
                "reasoning": item.get("reasoning", ""),
                **({"requirement_text": item["requirement_text"]} if "requirement_text" in item else {}),
                **({"category": item["category"]} if "category" in item else {}),
            }
            for item in evidence
        ]

        now = _now_dt().isoformat()
        iq = list(interview_questions or [])
        rf = copy.deepcopy(list(risk_flags or []))

        row["fit_score"] = int(fit_score)
        row["summary"] = summary
        row["gaps"] = gaps
        row["must_haves_met"] = int(must_haves_met)
        row["must_haves_total"] = int(must_haves_total)
        row["nice_to_haves_met"] = int(nice_to_haves_met)
        row["nice_to_haves_total"] = int(nice_to_haves_total)
        row["interview_questions"] = iq
        row["risk_flags"] = rf
        row["updated_at"] = now

        eval_key = (c_key, row["job_id"])
        existing_eval = self.evaluations.get(eval_key)
        self.evaluations[eval_key] = {
            "id": existing_eval["id"] if existing_eval else str(uuid.uuid4()),
            "resume_id": c_key,
            "job_id": row["job_id"],
            "org_id": row["org_id"],
            "fit_score": int(fit_score),
            "summary": summary,
            "gaps": gaps,
            "evidence_json": normalized_evidence,
            "risk_flags_json": rf,
            "interview_questions": iq,
            "rewritten_bullets_json": existing_eval.get("rewritten_bullets_json", []) if existing_eval else [],
            "recruiter_notes": row.get("notes", ""),
            "share_token": row.get("share_token"),
            "share_enabled": bool(row.get("share_enabled", False)),
            "status": row.get("status", "new"),
            "created_at": existing_eval["created_at"] if existing_eval else now,
            "updated_at": now,
        }

    async def get_comparison_matrix(
        self,
        job_id: str,
        candidate_ids: List[str],
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        job = await self.get_job(job_id, org_id=org_id)
        if not job:
            return {"error": "Job not found"}
        candidates = []
        for c_id in candidate_ids:
            cand = await self.get_candidate(c_id, org_id=org_id)
            if cand:
                candidates.append(cand)
        return _build_comparison_matrix(job, candidates)

    async def reset_org_data(self, org_id: str) -> List[str]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return []
        o_key = str(org_uuid)

        file_urls = [
            r["file_url"]
            for r in self.resumes.values()
            if r.get("org_id") == o_key and r.get("file_url")
        ]

        job_ids = [k for k, v in self.jobs.items() if v.get("org_id") == o_key]
        for j_id in job_ids:
            await self.delete_job(j_id, o_key)

        for r_id in [k for k, v in self.resumes.items() if v.get("org_id") == o_key]:
            del self.resumes[r_id]
        for ev_key in [k for k, v in self.evaluations.items() if v.get("org_id") == o_key]:
            del self.evaluations[ev_key]
        self.stage_history = [ev for ev in self.stage_history if ev.get("org_id") != o_key]
        for pkt_id in [k for k, v in self.hiring_packets.items() if v.get("org_id") == o_key]:
            del self.hiring_packets[pkt_id]
        return file_urls

    async def job_feed_exists(self, content_hash: str) -> bool:
        return any(item.get("content_hash") == content_hash for item in self.job_feed.values())

    async def insert_job_feed(
        self,
        job: Any,
        content_hash: str,
        criteria: List[Dict[str, Any]],
        embedding: Optional[List[float]],
    ) -> Dict[str, Any]:
        fields = _extract_raw_job(job)
        now = _now_dt().isoformat()
        posted_at = fields["posted_at"]
        if isinstance(posted_at, datetime):
            posted_at = posted_at.isoformat()
        elif posted_at is not None and not isinstance(posted_at, str):
            posted_at = str(posted_at)

        existing = next(
            (item for item in self.job_feed.values() if item.get("content_hash") == content_hash),
            None,
        )
        if existing is not None:
            return copy.deepcopy(existing)

        jf_id = str(uuid.uuid4())
        record: Dict[str, Any] = {
            "id": jf_id,
            "source": fields["source"],
            "external_id": fields["external_id"],
            "content_hash": content_hash,
            "title": fields["title"],
            "company": fields["company"],
            "location": fields["location"],
            "is_remote": fields["is_remote"],
            "apply_url": fields["apply_url"],
            "jd_text": fields["jd_text"],
            "embedding": list(embedding) if embedding is not None else None,
            "criteria_json": copy.deepcopy(criteria or []),
            "posted_at": posted_at,
            "ingested_at": now,
        }
        self.job_feed[jf_id] = record
        return copy.deepcopy(record)

    async def get_job_feed(self, job_feed_id: str) -> Optional[Dict[str, Any]]:
        jf_uuid = _parse_uuid(job_feed_id)
        if jf_uuid is None:
            return None
        item = self.job_feed.get(str(jf_uuid))
        return copy.deepcopy(item) if item else None

    async def list_job_feed(
        self,
        keywords: Optional[str] = None,
        location: Optional[str] = None,
        is_remote: Optional[bool] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        kw = keywords.strip().lower() if keywords and keywords.strip() else None
        loc = location.strip().lower() if location and location.strip() else None

        filtered: List[Dict[str, Any]] = []
        for item in self.job_feed.values():
            if kw:
                haystack = " ".join(
                    [
                        str(item.get("title") or ""),
                        str(item.get("company") or ""),
                        str(item.get("jd_text") or ""),
                    ]
                ).lower()
                if kw not in haystack:
                    continue
            if loc:
                if loc not in str(item.get("location") or "").lower():
                    continue
            if is_remote is not None:
                if bool(item.get("is_remote")) != bool(is_remote):
                    continue
            filtered.append(copy.deepcopy(item))

        filtered.sort(
            key=lambda x: str(x.get("posted_at") or x.get("ingested_at") or ""),
            reverse=True,
        )
        total = len(filtered)
        page = filtered[max(0, offset) : max(0, offset) + max(0, limit)]
        return {
            "items": page,
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    async def create_or_update_alert(
        self,
        user_id: str,
        resume_id: str,
        keywords: List[str],
        locations: List[str],
        min_score_threshold: int = 68,
        is_active: bool = True,
    ) -> Dict[str, Any]:
        u_key = str(_parse_uuid(user_id) or (user_id.strip() if isinstance(user_id, str) else ""))
        r_key = str(_parse_uuid(resume_id) or (resume_id.strip() if isinstance(resume_id, str) else ""))
        if not u_key or not r_key:
            raise ValueError("user_id and resume_id must be non-empty strings")

        existing = next(
            (
                a
                for a in self.job_alerts.values()
                if a.get("user_id") == u_key and a.get("resume_id") == r_key
            ),
            None,
        )
        if existing is not None:
            existing["keywords"] = list(keywords or [])
            existing["locations"] = list(locations or [])
            existing["min_score_threshold"] = int(min_score_threshold)
            existing["is_active"] = bool(is_active)
            return copy.deepcopy(existing)

        alert_id = str(uuid.uuid4())
        alert = {
            "id": alert_id,
            "user_id": u_key,
            "resume_id": r_key,
            "keywords": list(keywords or []),
            "locations": list(locations or []),
            "min_score_threshold": int(min_score_threshold),
            "is_active": bool(is_active),
            "created_at": _now_dt().isoformat(),
        }
        self.job_alerts[alert_id] = alert
        return copy.deepcopy(alert)

    async def list_alerts_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        u_key = str(_parse_uuid(user_id) or (user_id.strip() if isinstance(user_id, str) else ""))
        if not u_key:
            return []
        alerts = [copy.deepcopy(a) for a in self.job_alerts.values() if a.get("user_id") == u_key]
        alerts.sort(key=lambda a: str(a.get("created_at") or ""), reverse=True)
        return alerts

    async def list_active_alerts(self) -> List[Dict[str, Any]]:
        alerts = [copy.deepcopy(a) for a in self.job_alerts.values() if a.get("is_active", True)]
        alerts.sort(key=lambda a: str(a.get("created_at") or ""), reverse=True)
        return alerts

    async def create_temp_job_from_feed(
        self,
        jf: Dict[str, Any],
        user_id: str,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        u_key = str(_parse_uuid(user_id) or (user_id.strip() if isinstance(user_id, str) else ""))
        if not u_key:
            raise ValueError("user_id must be a non-empty string")

        resolved_org_id: Optional[str] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is not None:
                resolved_org_id = str(org_uuid)
        if resolved_org_id is None:
            for o_id, member_u_id in self.org_members.keys():
                if member_u_id == u_key:
                    resolved_org_id = o_id
                    break
        if resolved_org_id is None:
            resolved_org_id = str(uuid.uuid4())

        job_id = str(uuid.uuid4())
        await self.create_job(
            job_id=job_id,
            title=str(jf.get("title") or "Matched Job"),
            description=str(jf.get("jd_text") or ""),
            org_id=resolved_org_id,
            owner_id=u_key,
            workspace_type="candidate",
        )
        criteria = _parse_json_list(jf.get("criteria_json"))
        if criteria:
            await self.set_requirements(job_id, criteria, org_id=resolved_org_id)

        job = await self.get_job(job_id, org_id=resolved_org_id)
        assert job is not None
        return job

    async def save_job_match(
        self,
        alert_id: str,
        resume_id: str,
        job_feed_id: str,
        scored: Dict[str, Any],
    ) -> Dict[str, Any]:
        a_key = str(_parse_uuid(alert_id) or (alert_id.strip() if isinstance(alert_id, str) else ""))
        r_key = str(_parse_uuid(resume_id) or (resume_id.strip() if isinstance(resume_id, str) else ""))
        j_key = str(_parse_uuid(job_feed_id) or (job_feed_id.strip() if isinstance(job_feed_id, str) else ""))
        if not a_key or not r_key or not j_key:
            raise ValueError("alert_id, resume_id, and job_feed_id must be non-empty strings")

        fit_score = int(scored.get("fit_score") or 0)
        summary = str(scored.get("summary") or "")
        gaps_json = _normalize_gaps_json(scored)
        status = str(scored.get("status") or "matched")

        existing = next(
            (
                m
                for m in self.job_matches.values()
                if m.get("alert_id") == a_key
                and m.get("resume_id") == r_key
                and m.get("job_feed_id") == j_key
            ),
            None,
        )
        if existing is not None:
            existing["fit_score"] = fit_score
            existing["summary"] = summary
            existing["gaps_json"] = gaps_json
            existing["status"] = status
            return copy.deepcopy(existing)

        match_id = str(uuid.uuid4())
        match = {
            "id": match_id,
            "alert_id": a_key,
            "resume_id": r_key,
            "job_feed_id": j_key,
            "fit_score": fit_score,
            "summary": summary,
            "gaps_json": gaps_json,
            "status": status,
            "created_at": _now_dt().isoformat(),
        }
        self.job_matches[match_id] = match
        return copy.deepcopy(match)

    async def list_matches_for_alert(
        self,
        alert_id: str,
        user_id: str,
    ) -> List[Dict[str, Any]]:
        a_key = str(_parse_uuid(alert_id) or (alert_id.strip() if isinstance(alert_id, str) else ""))
        u_key = str(_parse_uuid(user_id) or (user_id.strip() if isinstance(user_id, str) else ""))
        if not a_key or not u_key:
            return []

        alert = self.job_alerts.get(a_key)
        if not alert or alert.get("user_id") != u_key:
            return []

        results: List[Dict[str, Any]] = []
        for m in self.job_matches.values():
            if m.get("alert_id") != a_key:
                continue
            item = copy.deepcopy(m)
            jf = self.job_feed.get(m.get("job_feed_id", ""))
            if jf:
                item["job_title"] = jf.get("title")
                item["company"] = jf.get("company")
                item["location"] = jf.get("location")
                item["is_remote"] = jf.get("is_remote", False)
                item["apply_url"] = jf.get("apply_url")
                item["source"] = jf.get("source")
                item["posted_at"] = jf.get("posted_at")
            results.append(item)

        results.sort(
            key=lambda x: (int(x.get("fit_score") or 0), str(x.get("created_at") or "")),
            reverse=True,
        )
        return results

    async def list_problems(self) -> List[Dict[str, Any]]:
        return [copy.deepcopy(p) for p in self.coding_problems.values()]

    async def get_problem(self, problem_id: str) -> Optional[Dict[str, Any]]:
        p_uuid = _parse_uuid(problem_id)
        key = str(p_uuid) if p_uuid is not None else str(problem_id)
        prob = self.coding_problems.get(key)
        return copy.deepcopy(prob) if prob else None

    async def save_problem(self, problem: Dict[str, Any]) -> Dict[str, Any]:
        pid = str(_parse_uuid(problem.get("id")) or uuid.uuid4())
        record = copy.deepcopy(problem)
        record["id"] = pid
        self.coding_problems[pid] = record
        return record

    async def save_submission(self, data: Dict[str, Any]) -> Dict[str, Any]:
        sub_id = str(_parse_uuid(data.get("id")) or uuid.uuid4())
        now = _now_dt().isoformat()
        record = {
            "id": sub_id,
            "session_id": str(data.get("session_id") or ""),
            "problem_id": str(data.get("problem_id") or ""),
            "language": str(data.get("language") or "python"),
            "source_code": str(data.get("source_code") or ""),
            "tests_passed": int(data.get("tests_passed") or 0),
            "tests_total": int(data.get("tests_total") or 0),
            "runtime_ms": data.get("runtime_ms"),
            "ai_feedback": data.get("ai_feedback"),
            "created_at": now,
        }
        self.code_submissions.append(record)
        return copy.deepcopy(record)

    async def get_latest_submission(self, session_id: str) -> Optional[Dict[str, Any]]:
        s_uuid = _parse_uuid(session_id)
        s_key = str(s_uuid) if s_uuid is not None else str(session_id)
        matches = [
            s for s in self.code_submissions
            if str(s.get("session_id") or "") == s_key
        ]
        if not matches:
            return None
        return copy.deepcopy(matches[-1])

    async def create_interview_session(self, data: Dict[str, Any]) -> Dict[str, Any]:
        sess_id = str(_parse_uuid(data.get("id")) or uuid.uuid4())
        now = _now_dt().isoformat()
        record = {
            "id": sess_id,
            "user_id": str(data.get("user_id") or ""),
            "job_id": str(data["job_id"]) if data.get("job_id") else None,
            "resume_id": str(data["resume_id"]) if data.get("resume_id") else None,
            "problem_id": str(data["problem_id"]) if data.get("problem_id") else None,
            "room_name": str(data.get("room_name") or ""),
            "status": str(data.get("status") or "pending"),
            "final_scorecard_json": data.get("final_scorecard_json"),
            "created_at": now,
            "ended_at": data.get("ended_at"),
        }
        self.interview_sessions[sess_id] = record
        return copy.deepcopy(record)

    async def get_interview_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        s_uuid = _parse_uuid(session_id)
        key = str(s_uuid) if s_uuid is not None else str(session_id)
        sess = self.interview_sessions.get(key)
        return copy.deepcopy(sess) if sess else None

    async def end_interview_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        s_uuid = _parse_uuid(session_id)
        key = str(s_uuid) if s_uuid is not None else str(session_id)
        sess = self.interview_sessions.get(key)
        if not sess:
            return None
        sess["status"] = "ended"
        sess["ended_at"] = _now_dt().isoformat()
        return copy.deepcopy(sess)

    async def save_scorecard(
        self,
        session_id: str,
        scorecard: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        s_uuid = _parse_uuid(session_id)
        key = str(s_uuid) if s_uuid is not None else str(session_id)
        sess = self.interview_sessions.get(key)
        if not sess:
            return None
        sess["final_scorecard_json"] = copy.deepcopy(scorecard)
        return copy.deepcopy(sess)

    async def update_interview_transcript(self, session_id: str, transcript: list) -> None:
        s_uuid = _parse_uuid(session_id)
        key = str(s_uuid) if s_uuid is not None else str(session_id)
        if key in self.interview_sessions:
            self.interview_sessions[key]["transcript_json"] = list(transcript)


# ─────────────────────────────────────────────────────────────────────────────
# PostgreSQL AsyncPG Backend (Production Cloud Database)
# ─────────────────────────────────────────────────────────────────────────────


class PostgresDBBackend:
    """Async PostgreSQL backend using asyncpg pool with JSONB/JSON codecs."""

    async def ensure_user_and_org(
        self,
        supabase_auth_id: str,
        email: str = "",
        full_name: Optional[str] = None,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        pool = await get_pool()
        requested_org_uuid = _parse_uuid(org_id)
        async with pool.acquire() as conn:
            async with conn.transaction():
                user_row = await conn.fetchrow(
                    """
                    SELECT id, supabase_auth_id, email, full_name, role_mode, plan_tier
                    FROM users
                    WHERE supabase_auth_id = $1
                    """,
                    supabase_auth_id,
                )
                if user_row is None:
                    new_user_id = uuid.uuid4()
                    safe_email = email or f"{supabase_auth_id}@users.local"
                    user_row = await conn.fetchrow(
                        """
                        INSERT INTO users (id, supabase_auth_id, email, full_name, role_mode, plan_tier)
                        VALUES ($1, $2, $3, $4, 'recruiter', 'free')
                        ON CONFLICT (supabase_auth_id) DO UPDATE
                            SET email = COALESCE(NULLIF(EXCLUDED.email, ''), users.email),
                                full_name = COALESCE(NULLIF(EXCLUDED.full_name, ''), users.full_name)
                        RETURNING id, supabase_auth_id, email, full_name, role_mode, plan_tier
                        """,
                        new_user_id,
                        supabase_auth_id,
                        safe_email,
                        full_name or "",
                    )

                user_uuid = user_row["id"]
                display = (
                    full_name
                    or user_row["full_name"]
                    or user_row["email"]
                    or "Personal"
                )

                if requested_org_uuid is not None:
                    org_row = await conn.fetchrow(
                        "SELECT id, name, owner_id, plan_tier FROM organizations WHERE id = $1",
                        requested_org_uuid,
                    )
                    if org_row is None:
                        org_row = await conn.fetchrow(
                            """
                            INSERT INTO organizations (id, name, owner_id, plan_tier)
                            VALUES ($1, $2, $3, $4)
                            ON CONFLICT (id) DO UPDATE SET name = organizations.name
                            RETURNING id, name, owner_id, plan_tier
                            """,
                            requested_org_uuid,
                            f"{display}'s Workspace",
                            user_uuid,
                            user_row["plan_tier"] or "free",
                        )
                    default_role = "owner" if org_row["owner_id"] == user_uuid else "member"
                    await conn.execute(
                        """
                        INSERT INTO org_members (org_id, user_id, role)
                        VALUES ($1, $2, $3)
                        ON CONFLICT (org_id, user_id) DO NOTHING
                        """,
                        org_row["id"],
                        user_uuid,
                        default_role,
                    )
                    member_row = await conn.fetchrow(
                        "SELECT role FROM org_members WHERE org_id = $1 AND user_id = $2",
                        org_row["id"],
                        user_uuid,
                    )
                    return {
                        "user_id": str(user_uuid),
                        "org_id": str(org_row["id"]),
                        "org_name": org_row["name"],
                        "role": member_row["role"] if member_row else default_role,
                        "role_mode": user_row["role_mode"] or "recruiter",
                        "plan_tier": org_row["plan_tier"] or "free",
                    }

                existing_membership = await conn.fetchrow(
                    """
                    SELECT o.id, o.name, o.plan_tier, om.role
                    FROM org_members om
                    JOIN organizations o ON o.id = om.org_id
                    WHERE om.user_id = $1
                    ORDER BY o.created_at ASC
                    LIMIT 1
                    """,
                    user_uuid,
                )
                if existing_membership is not None:
                    return {
                        "user_id": str(user_uuid),
                        "org_id": str(existing_membership["id"]),
                        "org_name": existing_membership["name"],
                        "role": existing_membership["role"] or "member",
                        "role_mode": user_row["role_mode"] or "recruiter",
                        "plan_tier": existing_membership["plan_tier"] or "free",
                    }

                new_org_id = uuid.uuid4()
                org_row = await conn.fetchrow(
                    """
                    INSERT INTO organizations (id, name, owner_id, plan_tier)
                    VALUES ($1, $2, $3, $4)
                    RETURNING id, name, plan_tier
                    """,
                    new_org_id,
                    f"{display}'s Workspace",
                    user_uuid,
                    user_row["plan_tier"] or "free",
                )
                await conn.execute(
                    """
                    INSERT INTO org_members (org_id, user_id, role)
                    VALUES ($1, $2, 'owner')
                    ON CONFLICT (org_id, user_id) DO NOTHING
                    """,
                    org_row["id"],
                    user_uuid,
                )
                return {
                    "user_id": str(user_uuid),
                    "org_id": str(org_row["id"]),
                    "org_name": org_row["name"],
                    "role": "owner",
                    "role_mode": user_row["role_mode"] or "recruiter",
                    "plan_tier": org_row["plan_tier"] or "free",
                }

    async def create_job(
        self,
        job_id: str,
        title: str,
        description: str,
        org_id: str,
        owner_id: Optional[str] = None,
        workspace_type: str = "recruiter",
    ) -> Dict[str, Any]:
        job_uuid = _parse_uuid(job_id)
        org_uuid = _parse_uuid(org_id)
        if job_uuid is None or org_uuid is None:
            raise ValueError("job_id and org_id must be valid UUIDs")
        owner_uuid = _parse_uuid(owner_id)
        if workspace_type not in ("recruiter", "candidate"):
            workspace_type = "recruiter"

        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO jobs (id, owner_id, org_id, workspace_type, title, description)
                VALUES ($1, $2, $3, $4, $5, $6)
                """,
                job_uuid,
                owner_uuid,
                org_uuid,
                workspace_type,
                title,
                description,
            )
        job = await self.get_job(str(job_uuid), org_id=str(org_uuid))
        assert job is not None
        return job

    async def _fetch_job_criteria(self, conn: Any, job_uuid: uuid.UUID) -> List[Dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, job_id, text, category, weight, sort_order
            FROM job_criteria
            WHERE job_id = $1
            ORDER BY sort_order ASC, id ASC
            """,
            job_uuid,
        )
        return [_row_to_dict(r) for r in rows]

    async def get_job(self, job_id: str, org_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        job_uuid = _parse_uuid(job_id)
        if job_uuid is None:
            return None
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return None

        pool = await get_pool()
        async with pool.acquire() as conn:
            if org_uuid is not None:
                row = await conn.fetchrow(
                    """
                    SELECT id, owner_id, org_id, workspace_type, title, description, created_at, updated_at
                    FROM jobs
                    WHERE id = $1 AND org_id = $2
                    """,
                    job_uuid,
                    org_uuid,
                )
            else:
                row = await conn.fetchrow(
                    """
                    SELECT id, owner_id, org_id, workspace_type, title, description, created_at, updated_at
                    FROM jobs
                    WHERE id = $1
                    """,
                    job_uuid,
                )
            if not row:
                return None
            job = _row_to_dict(row)
            job["requirements"] = await self._fetch_job_criteria(conn, job_uuid)
            c_count = await conn.fetchval("SELECT COUNT(*) FROM resumes WHERE job_id = $1", job_uuid)
            job["candidates_count"] = int(c_count or 0)
            return job

    async def list_jobs(self, org_id: str) -> List[Dict[str, Any]]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return []

        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, owner_id, org_id, workspace_type, title, description, created_at, updated_at
                FROM jobs
                WHERE org_id = $1
                ORDER BY updated_at DESC
                """,
                org_uuid,
            )
            jobs: List[Dict[str, Any]] = []
            for r in rows:
                j = _row_to_dict(r)
                j_uuid = r["id"]
                j["requirements"] = await self._fetch_job_criteria(conn, j_uuid)
                c_count = await conn.fetchval("SELECT COUNT(*) FROM resumes WHERE job_id = $1", j_uuid)
                j["candidates_count"] = int(c_count or 0)
                jobs.append(j)
            return jobs

    async def update_job(
        self,
        job_id: str,
        org_id: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        job_uuid = _parse_uuid(job_id)
        org_uuid = _parse_uuid(org_id)
        if job_uuid is None or org_uuid is None:
            return None

        pool = await get_pool()
        async with pool.acquire() as conn:
            if title is not None and description is not None:
                res = await conn.execute(
                    """
                    UPDATE jobs SET title = $1, description = $2, updated_at = now()
                    WHERE id = $3 AND org_id = $4
                    """,
                    title,
                    description,
                    job_uuid,
                    org_uuid,
                )
            elif title is not None:
                res = await conn.execute(
                    "UPDATE jobs SET title = $1, updated_at = now() WHERE id = $2 AND org_id = $3",
                    title,
                    job_uuid,
                    org_uuid,
                )
            elif description is not None:
                res = await conn.execute(
                    "UPDATE jobs SET description = $1, updated_at = now() WHERE id = $2 AND org_id = $3",
                    description,
                    job_uuid,
                    org_uuid,
                )
            else:
                res = "UPDATE 1"
            if res == "UPDATE 0":
                return None
        return await self.get_job(str(job_uuid), org_id=str(org_uuid))

    async def delete_job(self, job_id: str, org_id: str) -> bool:
        job_uuid = _parse_uuid(job_id)
        org_uuid = _parse_uuid(org_id)
        if job_uuid is None or org_uuid is None:
            return False

        pool = await get_pool()
        async with pool.acquire() as conn:
            res = await conn.execute(
                "DELETE FROM jobs WHERE id = $1 AND org_id = $2",
                job_uuid,
                org_uuid,
            )
            return res != "DELETE 0"

    async def set_requirements(
        self,
        job_id: str,
        requirements: List[Dict[str, Any]],
        org_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        job_uuid = _parse_uuid(job_id)
        if job_uuid is None:
            return []
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return []

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                if org_uuid is not None:
                    exists = await conn.fetchval(
                        "SELECT 1 FROM jobs WHERE id = $1 AND org_id = $2",
                        job_uuid,
                        org_uuid,
                    )
                else:
                    exists = await conn.fetchval("SELECT 1 FROM jobs WHERE id = $1", job_uuid)
                if not exists:
                    return []

                await conn.execute("DELETE FROM job_criteria WHERE job_id = $1", job_uuid)
                rows_to_insert = []
                for idx, req in enumerate(requirements):
                    req_uuid = _parse_uuid(req.get("id")) or uuid.uuid4()
                    category = req.get("category", "must_have")
                    if category not in ("must_have", "nice_to_have"):
                        category = "must_have"
                    raw_weight = req.get("weight")
                    weight = (
                        float(raw_weight)
                        if isinstance(raw_weight, (int, float))
                        else (0.75 if category == "must_have" else 0.25)
                    )
                    sort_order = int(req.get("sort_order", idx))
                    rows_to_insert.append(
                        (
                            req_uuid,
                            job_uuid,
                            (req.get("text") or "").strip(),
                            category,
                            weight,
                            sort_order,
                        )
                    )
                if rows_to_insert:
                    await conn.executemany(
                        """
                        INSERT INTO job_criteria (id, job_id, text, category, weight, sort_order)
                        VALUES ($1, $2, $3, $4, $5, $6)
                        """,
                        rows_to_insert,
                    )
                await conn.execute("UPDATE jobs SET updated_at = now() WHERE id = $1", job_uuid)
                return await self._fetch_job_criteria(conn, job_uuid)

    async def add_candidate(self, candidate_data: Dict[str, Any]) -> Dict[str, Any]:
        job_uuid = _parse_uuid(candidate_data.get("job_id"))
        org_uuid = _parse_uuid(candidate_data.get("org_id"))
        if job_uuid is None or org_uuid is None:
            raise ValueError("candidate_data requires valid job_id and org_id UUIDs")
        filename = candidate_data.get("filename")
        if not filename:
            raise ValueError("candidate_data requires filename")

        cand_uuid = _parse_uuid(candidate_data.get("id")) or uuid.uuid4()
        owner_uuid = _parse_uuid(candidate_data.get("owner_id"))
        init_status = candidate_data.get("status", "new")
        if init_status not in ("new", "shortlisted", "maybe", "rejected"):
            init_status = "new"

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                exists = await conn.fetchval(
                    "SELECT 1 FROM jobs WHERE id = $1 AND org_id = $2",
                    job_uuid,
                    org_uuid,
                )
                if not exists:
                    raise ValueError(f"Job {job_uuid} not found in organization {org_uuid}")

                await conn.execute(
                    """
                    INSERT INTO resumes (
                        id, owner_id, org_id, job_id, filename, file_url, parsed_text,
                        github_url, github_data, is_master_profile, name, email, phone,
                        skills, education, years_exp, status, notes, fit_score, summary,
                        gaps, must_haves_met, must_haves_total, nice_to_haves_met,
                        nice_to_haves_total, interview_questions, risk_flags, source,
                        share_token, share_enabled
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6, $7,
                        $8, $9, $10, $11, $12, $13,
                        $14, $15, $16, $17, $18, $19, $20,
                        $21, $22, $23, $24,
                        $25, $26, $27, $28,
                        $29, $30
                    )
                    """,
                    cand_uuid,
                    owner_uuid,
                    org_uuid,
                    job_uuid,
                    filename,
                    candidate_data.get("file_url"),
                    candidate_data.get("parsed_text"),
                    candidate_data.get("github_url"),
                    candidate_data.get("github_data"),
                    bool(candidate_data.get("is_master_profile", False)),
                    candidate_data.get("name", ""),
                    candidate_data.get("email", ""),
                    candidate_data.get("phone", ""),
                    candidate_data.get("skills", ""),
                    candidate_data.get("education", ""),
                    float(candidate_data.get("years_exp", 0.0) or 0.0),
                    init_status,
                    candidate_data.get("notes", ""),
                    int(candidate_data.get("fit_score", 0) or 0),
                    candidate_data.get("summary", ""),
                    candidate_data.get("gaps", ""),
                    int(candidate_data.get("must_haves_met", 0) or 0),
                    int(candidate_data.get("must_haves_total", 0) or 0),
                    int(candidate_data.get("nice_to_haves_met", 0) or 0),
                    int(candidate_data.get("nice_to_haves_total", 0) or 0),
                    list(candidate_data.get("interview_questions") or []),
                    list(candidate_data.get("risk_flags") or []),
                    candidate_data.get("source", "direct_upload"),
                    candidate_data.get("share_token"),
                    bool(candidate_data.get("share_enabled", False)),
                )
                await conn.execute(
                    """
                    INSERT INTO stage_history (id, resume_id, job_id, org_id, from_stage, to_stage)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    """,
                    uuid.uuid4(),
                    cand_uuid,
                    job_uuid,
                    org_uuid,
                    None,
                    init_status,
                )

        cand = await self.get_candidate(str(cand_uuid), org_id=str(org_uuid))
        assert cand is not None
        return cand

    async def get_candidate(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return None
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return None

        pool = await get_pool()
        async with pool.acquire() as conn:
            if org_uuid is not None:
                row = await conn.fetchrow(
                    "SELECT * FROM resumes WHERE id = $1 AND org_id = $2",
                    cand_uuid,
                    org_uuid,
                )
            else:
                row = await conn.fetchrow("SELECT * FROM resumes WHERE id = $1", cand_uuid)
            if not row:
                return None

            cand = _row_to_dict(row)
            cand["interview_questions"] = _parse_json_list(cand.get("interview_questions"))
            cand["risk_flags"] = _parse_json_list(cand.get("risk_flags"))

            job_uuid = row["job_id"]
            ev_row = await conn.fetchrow(
                "SELECT * FROM evaluations WHERE resume_id = $1 AND job_id = $2",
                cand_uuid,
                job_uuid,
            )
            criteria = await self._fetch_job_criteria(conn, job_uuid)
            cand["requirements"] = _reconstruct_requirements(
                ev_row["evidence_json"] if ev_row else [],
                criteria,
            )
            if ev_row:
                if not cand["interview_questions"] and ev_row["interview_questions"]:
                    cand["interview_questions"] = _parse_json_list(ev_row["interview_questions"])
                if not cand["risk_flags"] and ev_row["risk_flags_json"]:
                    cand["risk_flags"] = _parse_json_list(ev_row["risk_flags_json"])
            return cand

    async def list_candidates_for_job(
        self,
        job_id: str,
        org_id: Optional[str] = None,
        status: Optional[str] = None,
        min_score: Optional[int] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        job_uuid = _parse_uuid(job_id)
        if job_uuid is None:
            return []
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return []

        conditions = ["job_id = $1"]
        params: List[Any] = [job_uuid]
        idx = 2
        if org_uuid is not None:
            conditions.append(f"org_id = ${idx}")
            params.append(org_uuid)
            idx += 1
        if status:
            conditions.append(f"status = ${idx}")
            params.append(status)
            idx += 1
        if min_score is not None:
            conditions.append(f"fit_score >= ${idx}")
            params.append(min_score)
            idx += 1

        sql = (
            f"SELECT * FROM resumes WHERE {' AND '.join(conditions)} "
            "ORDER BY fit_score DESC, updated_at DESC"
        )

        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
            criteria = await self._fetch_job_criteria(conn, job_uuid)
            ev_rows = await conn.fetch(
                "SELECT resume_id, evidence_json FROM evaluations WHERE job_id = $1",
                job_uuid,
            )
            ev_by_resume = {str(e["resume_id"]): e["evidence_json"] for e in ev_rows}

            candidates: List[Dict[str, Any]] = []
            for r in rows:
                c = _row_to_dict(r)
                c["interview_questions"] = _parse_json_list(c.get("interview_questions"))
                c["risk_flags"] = _parse_json_list(c.get("risk_flags"))
                c["score_breakdown"] = _reconstruct_score_breakdown(
                    ev_by_resume.get(c["id"], []),
                    criteria,
                )
                if search:
                    s_lower = search.lower()
                    text_blob = (
                        f"{c.get('name', '')} {c.get('skills', '')} "
                        f"{c.get('education', '')} {c.get('filename', '')}"
                    ).lower()
                    if s_lower not in text_blob:
                        continue
                candidates.append(c)
            return candidates

    async def list_candidates_for_org(
        self, org_id: str, job_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return []
        job_uuid: Optional[uuid.UUID] = None
        if job_id is not None:
            job_uuid = _parse_uuid(job_id)
            if job_uuid is None:
                return []

        pool = await get_pool()
        async with pool.acquire() as conn:
            if job_uuid is not None:
                rows = await conn.fetch(
                    """
                    SELECT * FROM resumes
                    WHERE org_id = $1 AND job_id = $2
                    ORDER BY fit_score DESC, updated_at DESC
                    """,
                    org_uuid,
                    job_uuid,
                )
            else:
                rows = await conn.fetch(
                    """
                    SELECT * FROM resumes
                    WHERE org_id = $1
                    ORDER BY fit_score DESC, updated_at DESC
                    """,
                    org_uuid,
                )
            return [_format_candidate_org_item(_row_to_dict(r)) for r in rows]

    async def update_candidate_status_notes(
        self,
        candidate_id: str,
        org_id: Optional[str] = None,
        status: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if status is not None and status not in ("new", "shortlisted", "maybe", "rejected"):
            raise ValueError(f"Invalid candidate status: {status}")
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return None
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return None

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                if org_uuid is not None:
                    row = await conn.fetchrow(
                        "SELECT status, job_id, org_id FROM resumes WHERE id = $1 AND org_id = $2",
                        cand_uuid,
                        org_uuid,
                    )
                else:
                    row = await conn.fetchrow(
                        "SELECT status, job_id, org_id FROM resumes WHERE id = $1",
                        cand_uuid,
                    )
                if not row:
                    return None

                old_status = row["status"]
                job_uuid = row["job_id"]
                row_org_uuid = row["org_id"]

                if status is not None and notes is not None:
                    await conn.execute(
                        "UPDATE resumes SET status = $1, notes = $2, updated_at = now() WHERE id = $3",
                        status,
                        notes,
                        cand_uuid,
                    )
                    await conn.execute(
                        """
                        UPDATE evaluations SET status = $1, recruiter_notes = $2, updated_at = now()
                        WHERE resume_id = $3 AND job_id = $4
                        """,
                        status,
                        notes,
                        cand_uuid,
                        job_uuid,
                    )
                elif status is not None:
                    await conn.execute(
                        "UPDATE resumes SET status = $1, updated_at = now() WHERE id = $2",
                        status,
                        cand_uuid,
                    )
                    await conn.execute(
                        "UPDATE evaluations SET status = $1, updated_at = now() WHERE resume_id = $2 AND job_id = $3",
                        status,
                        cand_uuid,
                        job_uuid,
                    )
                elif notes is not None:
                    await conn.execute(
                        "UPDATE resumes SET notes = $1, updated_at = now() WHERE id = $2",
                        notes,
                        cand_uuid,
                    )
                    await conn.execute(
                        "UPDATE evaluations SET recruiter_notes = $1, updated_at = now() WHERE resume_id = $2 AND job_id = $3",
                        notes,
                        cand_uuid,
                        job_uuid,
                    )

                if status is not None and status != old_status:
                    await conn.execute(
                        """
                        INSERT INTO stage_history (id, resume_id, job_id, org_id, from_stage, to_stage)
                        VALUES ($1, $2, $3, $4, $5, $6)
                        """,
                        uuid.uuid4(),
                        cand_uuid,
                        job_uuid,
                        row_org_uuid,
                        old_status,
                        status,
                    )

        return await self.get_candidate(str(cand_uuid), org_id=org_id)

    async def update_candidate_name(
        self, candidate_id: str, name: str, org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return None
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return None

        clean_name = name.strip()
        if not clean_name:
            return await self.get_candidate(str(cand_uuid), org_id=org_id)

        pool = await get_pool()
        async with pool.acquire() as conn:
            if org_uuid is not None:
                await conn.execute(
                    "UPDATE resumes SET name = $1, updated_at = now() WHERE id = $2 AND org_id = $3",
                    clean_name,
                    cand_uuid,
                    org_uuid,
                )
            else:
                await conn.execute(
                    "UPDATE resumes SET name = $1, updated_at = now() WHERE id = $2",
                    clean_name,
                    cand_uuid,
                )
        return await self.get_candidate(str(cand_uuid), org_id=org_id)

    async def update_candidate_github_data(
        self, candidate_id: str, data: Dict[str, Any], org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return None
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return None

        payload_json = json.dumps(data)
        pool = await get_pool()
        async with pool.acquire() as conn:
            if org_uuid is not None:
                await conn.execute(
                    "UPDATE resumes SET github_data = $1::jsonb, updated_at = now() WHERE id = $2 AND org_id = $3",
                    payload_json,
                    cand_uuid,
                    org_uuid,
                )
            else:
                await conn.execute(
                    "UPDATE resumes SET github_data = $1::jsonb, updated_at = now() WHERE id = $2",
                    payload_json,
                    cand_uuid,
                )
        return await self.get_candidate(str(cand_uuid), org_id=org_id)

    async def delete_candidate(
        self, candidate_id_or_filename: str, org_id: str
    ) -> Optional[Dict[str, Any]]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None or not candidate_id_or_filename:
            return None

        cand_uuid = _parse_uuid(candidate_id_or_filename)
        pool = await get_pool()
        async with pool.acquire() as conn:
            if cand_uuid is not None:
                row = await conn.fetchrow(
                    """
                    DELETE FROM resumes
                    WHERE id = $1 AND org_id = $2
                    RETURNING id, file_url, filename
                    """,
                    cand_uuid,
                    org_uuid,
                )
            else:
                row = await conn.fetchrow(
                    """
                    DELETE FROM resumes
                    WHERE id = (
                        SELECT id FROM resumes
                        WHERE filename = $1 AND org_id = $2
                        LIMIT 1
                    )
                    RETURNING id, file_url, filename
                    """,
                    candidate_id_or_filename,
                    org_uuid,
                )
            if not row:
                return None
            return _row_to_dict(row)

    async def create_or_get_share_token(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> Dict[str, Any]:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            raise ValueError(f"Candidate {candidate_id} not found.")
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                raise ValueError(f"Candidate {candidate_id} not found.")

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                if org_uuid is not None:
                    row = await conn.fetchrow(
                        "SELECT id, job_id, share_token, share_enabled FROM resumes WHERE id = $1 AND org_id = $2",
                        cand_uuid,
                        org_uuid,
                    )
                else:
                    row = await conn.fetchrow(
                        "SELECT id, job_id, share_token, share_enabled FROM resumes WHERE id = $1",
                        cand_uuid,
                    )
                if not row:
                    raise ValueError(f"Candidate {candidate_id} not found.")

                token = row["share_token"]
                if not token or not row["share_enabled"]:
                    token = secrets.token_urlsafe(18)
                    await conn.execute(
                        "UPDATE resumes SET share_token = $1, share_enabled = true, updated_at = now() WHERE id = $2",
                        token,
                        cand_uuid,
                    )
                    await conn.execute(
                        """
                        UPDATE evaluations SET share_token = $1, share_enabled = true, updated_at = now()
                        WHERE resume_id = $2 AND job_id = $3
                        """,
                        token,
                        cand_uuid,
                        row["job_id"],
                    )
                return {
                    "candidate_id": str(cand_uuid),
                    "share_token": token,
                    "share_url": f"/?share={token}",
                    "share_enabled": True,
                }

    async def disable_share_token(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> bool:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return False
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return False

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                if org_uuid is not None:
                    res = await conn.execute(
                        "UPDATE resumes SET share_enabled = false, updated_at = now() WHERE id = $1 AND org_id = $2",
                        cand_uuid,
                        org_uuid,
                    )
                else:
                    res = await conn.execute(
                        "UPDATE resumes SET share_enabled = false, updated_at = now() WHERE id = $1",
                        cand_uuid,
                    )
                if res == "UPDATE 0":
                    return False
                await conn.execute(
                    "UPDATE evaluations SET share_enabled = false, updated_at = now() WHERE resume_id = $1",
                    cand_uuid,
                )
                return True

    async def get_candidate_by_share_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None

        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id, job_id, share_enabled FROM resumes WHERE share_token = $1",
                token,
            )
            if not row or not row["share_enabled"]:
                ev_row = await conn.fetchrow(
                    "SELECT resume_id AS id, job_id, share_enabled FROM evaluations WHERE share_token = $1",
                    token,
                )
                if not ev_row or not ev_row["share_enabled"]:
                    return None
                row = ev_row

            job_title = await conn.fetchval(
                "SELECT title FROM jobs WHERE id = $1",
                row["job_id"],
            ) or "Job Position"
            cand_id_str = str(row["id"])

        cand = await self.get_candidate(cand_id_str)
        if not cand:
            return None
        return _build_public_share_payload(cand, job_title)

    async def create_hiring_packet(
        self,
        job_id: str,
        org_id: str,
        candidate_ids: List[str],
        packet_json: Dict[str, Any],
        token: str,
        expires_at: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        job_uuid = _parse_uuid(job_id)
        org_uuid = _parse_uuid(org_id)
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO hiring_packets (job_id, org_id, candidate_ids, packet_json, share_token, expires_at)
                VALUES ($1, $2, $3::jsonb, $4::jsonb, $5, $6)
                RETURNING *
                """,
                job_uuid,
                org_uuid,
                json.dumps(candidate_ids),
                json.dumps(packet_json),
                token,
                expires_at,
            )
        return _row_to_dict(row)

    async def get_hiring_packet_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT * FROM hiring_packets
                WHERE share_token = $1
                  AND (expires_at IS NULL OR expires_at > now())
                """,
                token,
            )
        if not row:
            return None
        data = _row_to_dict(row)
        if isinstance(data.get("packet_json"), str):
            data["packet_json"] = json.loads(data["packet_json"])
        if isinstance(data.get("candidate_ids"), str):
            data["candidate_ids"] = json.loads(data["candidate_ids"])
        return data

    async def get_job_analytics(
        self, job_id: str, org_id: Optional[str] = None
    ) -> Dict[str, Any]:
        job = await self.get_job(job_id, org_id=org_id)
        if not job:
            return {"error": f"Job {job_id} not found."}
        job_uuid = uuid.UUID(job["id"])

        pool = await get_pool()
        async with pool.acquire() as conn:
            cand_rows = await conn.fetch("SELECT * FROM resumes WHERE job_id = $1", job_uuid)
            hist_rows = await conn.fetch(
                "SELECT * FROM stage_history WHERE job_id = $1 ORDER BY changed_at ASC",
                job_uuid,
            )
        candidates = [_row_to_dict(r) for r in cand_rows]
        events = [_row_to_dict(r) for r in hist_rows]
        return _compute_job_analytics(job["id"], job["title"], candidates, events)

    async def save_candidate_scores(
        self,
        candidate_id: str,
        fit_score: int,
        summary: str,
        gaps: str,
        must_haves_met: int,
        must_haves_total: int,
        nice_to_haves_met: int,
        nice_to_haves_total: int,
        evidence_json: Optional[List[Dict[str, Any]]] = None,
        interview_questions: Optional[List[str]] = None,
        risk_flags: Optional[List[Dict[str, Any]]] = None,
        scores_list: Optional[List[Dict[str, Any]]] = None,
        org_id: Optional[str] = None,
    ) -> None:
        cand_uuid = _parse_uuid(candidate_id)
        if cand_uuid is None:
            return
        org_uuid: Optional[uuid.UUID] = None
        if org_id is not None:
            org_uuid = _parse_uuid(org_id)
            if org_uuid is None:
                return

        evidence = evidence_json if evidence_json is not None else (scores_list or [])
        normalized_evidence = [
            {
                "requirement_id": str(item.get("requirement_id", "")),
                "verdict": item.get("verdict", "missing"),
                "evidence_quote": item.get("evidence_quote", ""),
                "page_number": item.get("page_number", 1),
                "confidence": item.get("confidence", "high"),
                "reasoning": item.get("reasoning", ""),
                **({"requirement_text": item["requirement_text"]} if "requirement_text" in item else {}),
                **({"category": item["category"]} if "category" in item else {}),
            }
            for item in evidence
        ]

        iq = list(interview_questions or [])
        rf = list(risk_flags or [])

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                if org_uuid is not None:
                    res_row = await conn.fetchrow(
                        """
                        SELECT id, job_id, org_id, status, notes, share_token, share_enabled
                        FROM resumes WHERE id = $1 AND org_id = $2
                        """,
                        cand_uuid,
                        org_uuid,
                    )
                else:
                    res_row = await conn.fetchrow(
                        """
                        SELECT id, job_id, org_id, status, notes, share_token, share_enabled
                        FROM resumes WHERE id = $1
                        """,
                        cand_uuid,
                    )
                if not res_row:
                    return

                await conn.execute(
                    """
                    UPDATE resumes SET
                        fit_score = $1,
                        summary = $2,
                        gaps = $3,
                        must_haves_met = $4,
                        must_haves_total = $5,
                        nice_to_haves_met = $6,
                        nice_to_haves_total = $7,
                        interview_questions = $8,
                        risk_flags = $9,
                        updated_at = now()
                    WHERE id = $10
                    """,
                    int(fit_score),
                    summary,
                    gaps,
                    int(must_haves_met),
                    int(must_haves_total),
                    int(nice_to_haves_met),
                    int(nice_to_haves_total),
                    iq,
                    rf,
                    cand_uuid,
                )

                await conn.execute(
                    """
                    INSERT INTO evaluations (
                        id, resume_id, job_id, org_id, fit_score, summary, gaps,
                        evidence_json, risk_flags_json, interview_questions,
                        recruiter_notes, share_token, share_enabled, status
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6, $7,
                        $8, $9, $10,
                        $11, $12, $13, $14
                    )
                    ON CONFLICT (resume_id, job_id) DO UPDATE SET
                        fit_score = EXCLUDED.fit_score,
                        summary = EXCLUDED.summary,
                        gaps = EXCLUDED.gaps,
                        evidence_json = EXCLUDED.evidence_json,
                        risk_flags_json = EXCLUDED.risk_flags_json,
                        interview_questions = EXCLUDED.interview_questions,
                        recruiter_notes = EXCLUDED.recruiter_notes,
                        share_token = COALESCE(evaluations.share_token, EXCLUDED.share_token),
                        share_enabled = EXCLUDED.share_enabled,
                        status = EXCLUDED.status,
                        updated_at = now()
                    """,
                    uuid.uuid4(),
                    cand_uuid,
                    res_row["job_id"],
                    res_row["org_id"],
                    int(fit_score),
                    summary,
                    gaps,
                    normalized_evidence,
                    rf,
                    iq,
                    res_row["notes"] or "",
                    res_row["share_token"],
                    bool(res_row["share_enabled"]),
                    res_row["status"] or "new",
                )

    async def get_comparison_matrix(
        self,
        job_id: str,
        candidate_ids: List[str],
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        job = await self.get_job(job_id, org_id=org_id)
        if not job:
            return {"error": "Job not found"}
        candidates = []
        for c_id in candidate_ids:
            cand = await self.get_candidate(c_id, org_id=org_id)
            if cand:
                candidates.append(cand)
        return _build_comparison_matrix(job, candidates)

    async def reset_org_data(self, org_id: str) -> List[str]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return []

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                rows = await conn.fetch(
                    "SELECT file_url FROM resumes WHERE org_id = $1 AND file_url IS NOT NULL AND file_url <> ''",
                    org_uuid,
                )
                file_urls = [r["file_url"] for r in rows]

                await conn.execute("DELETE FROM hiring_packets WHERE org_id = $1", org_uuid)
                await conn.execute("DELETE FROM stage_history WHERE org_id = $1", org_uuid)
                await conn.execute("DELETE FROM evaluations WHERE org_id = $1", org_uuid)
                await conn.execute(
                    "DELETE FROM resume_chunks WHERE resume_id IN (SELECT id FROM resumes WHERE org_id = $1)",
                    org_uuid,
                )
                await conn.execute("DELETE FROM resumes WHERE org_id = $1", org_uuid)
                await conn.execute(
                    "DELETE FROM job_criteria WHERE job_id IN (SELECT id FROM jobs WHERE org_id = $1)",
                    org_uuid,
                )
                await conn.execute("DELETE FROM jobs WHERE org_id = $1", org_uuid)
                return file_urls

    async def job_feed_exists(self, content_hash: str) -> bool:
        pool = await get_pool()
        async with pool.acquire() as conn:
            val = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM job_feed WHERE content_hash = $1)",
                content_hash,
            )
            return bool(val)

    async def insert_job_feed(
        self,
        job: Any,
        content_hash: str,
        criteria: List[Dict[str, Any]],
        embedding: Optional[List[float]],
    ) -> Dict[str, Any]:
        fields = _extract_raw_job(job)
        posted_at_raw = fields["posted_at"]
        posted_at_dt: Optional[datetime] = None
        if isinstance(posted_at_raw, datetime):
            posted_at_dt = posted_at_raw if posted_at_raw.tzinfo else posted_at_raw.replace(tzinfo=timezone.utc)
        elif isinstance(posted_at_raw, str) and posted_at_raw.strip():
            posted_at_dt = _parse_dt(posted_at_raw)

        emb_str = json.dumps(embedding) if embedding is not None else None
        criteria_list = list(criteria or [])

        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO job_feed (
                    source, external_id, content_hash, title, company, location,
                    is_remote, apply_url, jd_text, embedding, criteria_json, posted_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::vector, $11::jsonb, $12)
                ON CONFLICT (content_hash) DO UPDATE
                    SET title = EXCLUDED.title
                RETURNING id, source, external_id, content_hash, title, company, location,
                          is_remote, apply_url, jd_text, criteria_json, posted_at, ingested_at
                """,
                fields["source"],
                fields["external_id"],
                content_hash,
                fields["title"],
                fields["company"],
                fields["location"],
                fields["is_remote"],
                fields["apply_url"],
                fields["jd_text"],
                emb_str,
                criteria_list,
                posted_at_dt,
            )
            data = _row_to_dict(row)
            data["criteria_json"] = _parse_json_list(data.get("criteria_json"))
            return data

    async def get_job_feed(self, job_feed_id: str) -> Optional[Dict[str, Any]]:
        jf_uuid = _parse_uuid(job_feed_id)
        if jf_uuid is None:
            return None
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, source, external_id, content_hash, title, company, location,
                       is_remote, apply_url, jd_text, criteria_json, posted_at, ingested_at
                FROM job_feed
                WHERE id = $1
                """,
                jf_uuid,
            )
            if not row:
                return None
            data = _row_to_dict(row)
            data["criteria_json"] = _parse_json_list(data.get("criteria_json"))
            return data

    async def list_job_feed(
        self,
        keywords: Optional[str] = None,
        location: Optional[str] = None,
        is_remote: Optional[bool] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        conditions: List[str] = []
        params: List[Any] = []

        if keywords and keywords.strip():
            params.append(f"%{keywords.strip()}%")
            idx = len(params)
            conditions.append(f"(title ILIKE ${idx} OR company ILIKE ${idx} OR jd_text ILIKE ${idx})")

        if location and location.strip():
            params.append(f"%{location.strip()}%")
            idx = len(params)
            conditions.append(f"location ILIKE ${idx}")

        if is_remote is not None:
            params.append(bool(is_remote))
            idx = len(params)
            conditions.append(f"is_remote = ${idx}")

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        limit_idx = len(params) + 1
        offset_idx = len(params) + 2

        pool = await get_pool()
        async with pool.acquire() as conn:
            total = await conn.fetchval(
                f"SELECT COUNT(*) FROM job_feed {where_clause}",
                *params,
            )
            rows = await conn.fetch(
                f"""
                SELECT id, source, external_id, content_hash, title, company, location,
                       is_remote, apply_url, jd_text, criteria_json, posted_at, ingested_at
                FROM job_feed
                {where_clause}
                ORDER BY posted_at DESC NULLS LAST, ingested_at DESC
                LIMIT ${limit_idx} OFFSET ${offset_idx}
                """,
                *params,
                max(0, limit),
                max(0, offset),
            )
            items = []
            for r in rows:
                item = _row_to_dict(r)
                item["criteria_json"] = _parse_json_list(item.get("criteria_json"))
                items.append(item)
            return {
                "items": items,
                "total": int(total or 0),
                "limit": limit,
                "offset": offset,
            }

    async def create_or_update_alert(
        self,
        user_id: str,
        resume_id: str,
        keywords: List[str],
        locations: List[str],
        min_score_threshold: int = 68,
        is_active: bool = True,
    ) -> Dict[str, Any]:
        user_uuid = _parse_uuid(user_id)
        resume_uuid = _parse_uuid(resume_id)
        if user_uuid is None or resume_uuid is None:
            raise ValueError("user_id and resume_id must be valid UUIDs")

        pool = await get_pool()
        async with pool.acquire() as conn:
            existing = await conn.fetchrow(
                "SELECT id FROM job_alerts WHERE user_id = $1 AND resume_id = $2 LIMIT 1",
                user_uuid,
                resume_uuid,
            )
            if existing:
                row = await conn.fetchrow(
                    """
                    UPDATE job_alerts
                    SET keywords = $2, locations = $3, min_score_threshold = $4, is_active = $5
                    WHERE id = $1
                    RETURNING id, user_id, resume_id, keywords, locations, min_score_threshold, is_active, created_at
                    """,
                    existing["id"],
                    list(keywords or []),
                    list(locations or []),
                    int(min_score_threshold),
                    bool(is_active),
                )
            else:
                row = await conn.fetchrow(
                    """
                    INSERT INTO job_alerts (user_id, resume_id, keywords, locations, min_score_threshold, is_active)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    RETURNING id, user_id, resume_id, keywords, locations, min_score_threshold, is_active, created_at
                    """,
                    user_uuid,
                    resume_uuid,
                    list(keywords or []),
                    list(locations or []),
                    int(min_score_threshold),
                    bool(is_active),
                )
            return _row_to_dict(row)

    async def list_alerts_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        user_uuid = _parse_uuid(user_id)
        if user_uuid is None:
            return []
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, user_id, resume_id, keywords, locations, min_score_threshold, is_active, created_at
                FROM job_alerts
                WHERE user_id = $1
                ORDER BY created_at DESC
                """,
                user_uuid,
            )
            return [_row_to_dict(r) for r in rows]

    async def list_active_alerts(self) -> List[Dict[str, Any]]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, user_id, resume_id, keywords, locations, min_score_threshold, is_active, created_at
                FROM job_alerts
                WHERE is_active = true
                ORDER BY created_at DESC
                """
            )
            return [_row_to_dict(r) for r in rows]

    async def create_temp_job_from_feed(
        self,
        jf: Dict[str, Any],
        user_id: str,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        user_uuid = _parse_uuid(user_id)
        if user_uuid is None:
            raise ValueError("user_id must be a valid UUID")

        resolved_org_uuid = _parse_uuid(org_id) if org_id is not None else None
        if resolved_org_uuid is None:
            pool = await get_pool()
            async with pool.acquire() as conn:
                resolved_org_uuid = await conn.fetchval(
                    "SELECT org_id FROM org_members WHERE user_id = $1 LIMIT 1",
                    user_uuid,
                )
        if resolved_org_uuid is None:
            raise ValueError("org_id could not be resolved for user_id")

        job_id = str(uuid.uuid4())
        await self.create_job(
            job_id=job_id,
            title=str(jf.get("title") or "Matched Job"),
            description=str(jf.get("jd_text") or ""),
            org_id=str(resolved_org_uuid),
            owner_id=str(user_uuid),
            workspace_type="candidate",
        )
        criteria = _parse_json_list(jf.get("criteria_json"))
        if criteria:
            await self.set_requirements(job_id, criteria, org_id=str(resolved_org_uuid))

        job = await self.get_job(job_id, org_id=str(resolved_org_uuid))
        assert job is not None
        return job

    async def save_job_match(
        self,
        alert_id: str,
        resume_id: str,
        job_feed_id: str,
        scored: Dict[str, Any],
    ) -> Dict[str, Any]:
        alert_uuid = _parse_uuid(alert_id)
        resume_uuid = _parse_uuid(resume_id)
        jf_uuid = _parse_uuid(job_feed_id)
        if alert_uuid is None or resume_uuid is None or jf_uuid is None:
            raise ValueError("alert_id, resume_id, and job_feed_id must be valid UUIDs")

        fit_score = int(scored.get("fit_score") or 0)
        summary = str(scored.get("summary") or "")
        gaps_json = _normalize_gaps_json(scored)
        status = str(scored.get("status") or "matched")

        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO job_matches (alert_id, resume_id, job_feed_id, fit_score, summary, gaps_json, status)
                VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7)
                ON CONFLICT (alert_id, resume_id, job_feed_id) DO UPDATE
                    SET fit_score = EXCLUDED.fit_score,
                        summary = EXCLUDED.summary,
                        gaps_json = EXCLUDED.gaps_json,
                        status = EXCLUDED.status
                RETURNING id, alert_id, resume_id, job_feed_id, fit_score, summary, gaps_json, status, created_at
                """,
                alert_uuid,
                resume_uuid,
                jf_uuid,
                fit_score,
                summary,
                gaps_json,
                status,
            )
            data = _row_to_dict(row)
            data["gaps_json"] = _parse_json_list(data.get("gaps_json"))
            return data

    async def list_matches_for_alert(
        self,
        alert_id: str,
        user_id: str,
    ) -> List[Dict[str, Any]]:
        alert_uuid = _parse_uuid(alert_id)
        user_uuid = _parse_uuid(user_id)
        if alert_uuid is None or user_uuid is None:
            return []

        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT m.id, m.alert_id, m.resume_id, m.job_feed_id, m.fit_score,
                       m.summary, m.gaps_json, m.status, m.created_at,
                       jf.title AS job_title, jf.company, jf.location, jf.is_remote,
                       jf.apply_url, jf.source, jf.posted_at
                FROM job_matches m
                JOIN job_alerts a ON a.id = m.alert_id
                LEFT JOIN job_feed jf ON jf.id = m.job_feed_id
                WHERE m.alert_id = $1 AND a.user_id = $2
                ORDER BY m.fit_score DESC, m.created_at DESC
                """,
                alert_uuid,
                user_uuid,
            )
            results = []
            for r in rows:
                item = _row_to_dict(r)
                item["gaps_json"] = _parse_json_list(item.get("gaps_json"))
                results.append(item)
            return results

    async def list_problems(self) -> List[Dict[str, Any]]:
        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id, title, difficulty, description, starter_code,
                       sample_tests, hidden_tests, tags, created_at
                FROM coding_problems
                ORDER BY created_at ASC
                """
            )
            return [_row_to_dict(r) for r in rows]

    async def get_problem(self, problem_id: str) -> Optional[Dict[str, Any]]:
        p_uuid = _parse_uuid(problem_id)
        if p_uuid is None:
            return None
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, title, difficulty, description, starter_code,
                       sample_tests, hidden_tests, tags, created_at
                FROM coding_problems
                WHERE id = $1
                """,
                p_uuid,
            )
            return _row_to_dict(row) if row else None

    async def save_problem(self, problem: Dict[str, Any]) -> Dict[str, Any]:
        pool = await get_pool()
        pid = _parse_uuid(problem.get("id")) or uuid.uuid4()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO coding_problems
                    (id, title, difficulty, description, starter_code,
                     sample_tests, hidden_tests, tags)
                VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7::jsonb, $8)
                ON CONFLICT (id) DO NOTHING
                """,
                pid,
                problem.get("title", ""),
                problem.get("difficulty", "easy"),
                problem.get("description", ""),
                json.dumps(problem.get("starter_code", {})),
                json.dumps(problem.get("sample_tests", [])),
                json.dumps(problem.get("hidden_tests", [])),
                problem.get("tags", []),
            )
        return {**problem, "id": str(pid)}

    async def save_submission(self, data: Dict[str, Any]) -> Dict[str, Any]:
        sub_id = _parse_uuid(data.get("id")) or uuid.uuid4()
        session_uuid = _parse_uuid(data.get("session_id"))
        problem_uuid = _parse_uuid(data.get("problem_id"))
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO code_submissions (
                    id, session_id, problem_id, language, source_code,
                    tests_passed, tests_total, runtime_ms, ai_feedback
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                RETURNING id, session_id, problem_id, language, source_code,
                          tests_passed, tests_total, runtime_ms, ai_feedback, created_at
                """,
                sub_id,
                session_uuid,
                problem_uuid,
                str(data.get("language") or "python"),
                str(data.get("source_code") or ""),
                int(data.get("tests_passed") or 0),
                int(data.get("tests_total") or 0),
                data.get("runtime_ms"),
                data.get("ai_feedback"),
            )
            return _row_to_dict(row)

    async def get_latest_submission(self, session_id: str) -> Optional[Dict[str, Any]]:
        session_uuid = _parse_uuid(session_id)
        if session_uuid is None:
            return None
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, session_id, problem_id, language, source_code,
                       tests_passed, tests_total, runtime_ms, ai_feedback, created_at
                FROM code_submissions
                WHERE session_id = $1
                ORDER BY created_at DESC
                LIMIT 1
                """,
                session_uuid,
            )
            return _row_to_dict(row) if row else None

    async def create_interview_session(self, data: Dict[str, Any]) -> Dict[str, Any]:
        sess_id = _parse_uuid(data.get("id")) or uuid.uuid4()
        user_uuid = _parse_uuid(data.get("user_id"))
        job_uuid = _parse_uuid(data.get("job_id"))
        resume_uuid = _parse_uuid(data.get("resume_id"))
        problem_uuid = _parse_uuid(data.get("problem_id"))
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO interview_sessions (
                    id, user_id, job_id, resume_id, problem_id, room_name, status
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                RETURNING id, user_id, job_id, resume_id, problem_id, room_name,
                          status, final_scorecard_json, created_at, ended_at
                """,
                sess_id,
                user_uuid,
                job_uuid,
                resume_uuid,
                problem_uuid,
                str(data.get("room_name") or ""),
                str(data.get("status") or "pending"),
            )
            return _row_to_dict(row)

    async def get_interview_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        sess_uuid = _parse_uuid(session_id)
        if sess_uuid is None:
            return None
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT id, user_id, job_id, resume_id, problem_id, room_name,
                       status, final_scorecard_json, created_at, ended_at
                FROM interview_sessions
                WHERE id = $1
                """,
                sess_uuid,
            )
            return _row_to_dict(row) if row else None

    async def end_interview_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        sess_uuid = _parse_uuid(session_id)
        if sess_uuid is None:
            return None
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE interview_sessions
                SET status = 'ended', ended_at = NOW()
                WHERE id = $1
                RETURNING id, user_id, job_id, resume_id, problem_id, room_name,
                          status, final_scorecard_json, created_at, ended_at
                """,
                sess_uuid,
            )
            return _row_to_dict(row) if row else None

    async def save_scorecard(
        self,
        session_id: str,
        scorecard: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        sess_uuid = _parse_uuid(session_id)
        if sess_uuid is None:
            return None
        pool = await get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE interview_sessions
                SET final_scorecard_json = $2::jsonb
                WHERE id = $1
                RETURNING id, user_id, job_id, resume_id, problem_id, room_name,
                          status, final_scorecard_json, created_at, ended_at
                """,
                sess_uuid,
                json.dumps(scorecard),
            )
            return _row_to_dict(row) if row else None

    async def update_interview_transcript(self, session_id: str, transcript: list) -> None:
        s_uuid = _parse_uuid(session_id)
        if s_uuid is None:
            return
        pool = await get_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE interview_sessions SET transcript_json = $1::jsonb WHERE id = $2",
                json.dumps(transcript),
                s_uuid,
            )


# ─────────────────────────────────────────────────────────────────────────────
# Facade & Singleton
# ─────────────────────────────────────────────────────────────────────────────


class AsyncTalentScanDB:
    """Facade selecting between PostgresDBBackend and InMemoryDBBackend."""

    def __init__(self) -> None:
        self._memory_backend = InMemoryDBBackend()
        self._postgres_backend = PostgresDBBackend()
        self._forced_backend: Optional[DBBackend] = None

    def set_backend(self, backend: DBBackend) -> None:
        self._forced_backend = backend

    def use_memory_backend(self) -> InMemoryDBBackend:
        self._forced_backend = self._memory_backend
        return self._memory_backend

    def use_postgres_backend(self) -> PostgresDBBackend:
        self._forced_backend = self._postgres_backend
        return self._postgres_backend

    def clear_backend_override(self) -> None:
        self._forced_backend = None

    def reset(self) -> None:
        self._memory_backend.reset()

    def _get_backend(self) -> DBBackend:
        if self._forced_backend is not None:
            return self._forced_backend
        if settings.use_local_doubles:
            return self._memory_backend
        if settings.is_cloud_db_configured:
            return self._postgres_backend
        if settings.app_env.strip().lower() == "production":
            raise RuntimeError(
                "Cloud PostgreSQL (DATABASE_URL) is required when APP_ENV=production."
            )
        return self._memory_backend

    async def ensure_user_and_org(
        self,
        supabase_auth_id: str,
        email: str = "",
        full_name: Optional[str] = None,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await self._get_backend().ensure_user_and_org(
            supabase_auth_id=supabase_auth_id,
            email=email,
            full_name=full_name,
            org_id=org_id,
        )

    async def create_job(
        self,
        job_id: str,
        title: str,
        description: str,
        org_id: str,
        owner_id: Optional[str] = None,
        workspace_type: str = "recruiter",
    ) -> Dict[str, Any]:
        return await self._get_backend().create_job(
            job_id=job_id,
            title=title,
            description=description,
            org_id=org_id,
            owner_id=owner_id,
            workspace_type=workspace_type,
        )

    async def get_job(self, job_id: str, org_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        return await self._get_backend().get_job(job_id, org_id=org_id)

    async def list_jobs(self, org_id: str) -> List[Dict[str, Any]]:
        return await self._get_backend().list_jobs(org_id)

    async def update_job(
        self,
        job_id: str,
        org_id: str,
        title: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        return await self._get_backend().update_job(
            job_id=job_id,
            org_id=org_id,
            title=title,
            description=description,
        )

    async def delete_job(self, job_id: str, org_id: str) -> bool:
        return await self._get_backend().delete_job(job_id, org_id)

    async def set_requirements(
        self,
        job_id: str,
        requirements: List[Dict[str, Any]],
        org_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        return await self._get_backend().set_requirements(job_id, requirements, org_id=org_id)

    async def add_candidate(self, candidate_data: Dict[str, Any]) -> Dict[str, Any]:
        return await self._get_backend().add_candidate(candidate_data)

    async def get_candidate(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        return await self._get_backend().get_candidate(candidate_id, org_id=org_id)

    async def list_candidates_for_job(
        self,
        job_id: str,
        org_id: Optional[str] = None,
        status: Optional[str] = None,
        min_score: Optional[int] = None,
        search: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        return await self._get_backend().list_candidates_for_job(
            job_id=job_id,
            org_id=org_id,
            status=status,
            min_score=min_score,
            search=search,
        )

    async def list_candidates_for_org(
        self, org_id: str, job_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        return await self._get_backend().list_candidates_for_org(org_id, job_id=job_id)

    async def update_candidate_status_notes(
        self,
        candidate_id: str,
        org_id: Optional[str] = None,
        status: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        return await self._get_backend().update_candidate_status_notes(
            candidate_id=candidate_id,
            org_id=org_id,
            status=status,
            notes=notes,
        )

    async def update_candidate_name(
        self, candidate_id: str, name: str, org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        return await self._get_backend().update_candidate_name(candidate_id, name, org_id=org_id)

    async def update_candidate_github_data(
        self, candidate_id: str, data: Dict[str, Any], org_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        return await self._get_backend().update_candidate_github_data(
            candidate_id, data, org_id=org_id
        )

    async def delete_candidate(
        self, candidate_id_or_filename: str, org_id: str
    ) -> Optional[Dict[str, Any]]:
        return await self._get_backend().delete_candidate(candidate_id_or_filename, org_id)

    async def create_or_get_share_token(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> Dict[str, Any]:
        return await self._get_backend().create_or_get_share_token(candidate_id, org_id=org_id)

    async def create_hiring_packet(
        self,
        job_id: str,
        org_id: str,
        candidate_ids: List[str],
        packet_json: Dict[str, Any],
        token: str,
        expires_at: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        return await self._get_backend().create_hiring_packet(
            job_id=job_id,
            org_id=org_id,
            candidate_ids=candidate_ids,
            packet_json=packet_json,
            token=token,
            expires_at=expires_at,
        )

    async def get_hiring_packet_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        return await self._get_backend().get_hiring_packet_by_token(token)

    async def disable_share_token(
        self, candidate_id: str, org_id: Optional[str] = None
    ) -> bool:
        return await self._get_backend().disable_share_token(candidate_id, org_id=org_id)

    async def get_candidate_by_share_token(self, token: str) -> Optional[Dict[str, Any]]:
        return await self._get_backend().get_candidate_by_share_token(token)

    async def get_job_analytics(
        self, job_id: str, org_id: Optional[str] = None
    ) -> Dict[str, Any]:
        return await self._get_backend().get_job_analytics(job_id, org_id=org_id)

    async def save_candidate_scores(
        self,
        candidate_id: str,
        fit_score: int,
        summary: str,
        gaps: str,
        must_haves_met: int,
        must_haves_total: int,
        nice_to_haves_met: int,
        nice_to_haves_total: int,
        evidence_json: Optional[List[Dict[str, Any]]] = None,
        interview_questions: Optional[List[str]] = None,
        risk_flags: Optional[List[Dict[str, Any]]] = None,
        scores_list: Optional[List[Dict[str, Any]]] = None,
        org_id: Optional[str] = None,
    ) -> None:
        return await self._get_backend().save_candidate_scores(
            candidate_id=candidate_id,
            fit_score=fit_score,
            summary=summary,
            gaps=gaps,
            must_haves_met=must_haves_met,
            must_haves_total=must_haves_total,
            nice_to_haves_met=nice_to_haves_met,
            nice_to_haves_total=nice_to_haves_total,
            evidence_json=evidence_json,
            interview_questions=interview_questions,
            risk_flags=risk_flags,
            scores_list=scores_list,
            org_id=org_id,
        )

    async def get_comparison_matrix(
        self,
        job_id: str,
        candidate_ids: List[str],
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await self._get_backend().get_comparison_matrix(
            job_id=job_id,
            candidate_ids=candidate_ids,
            org_id=org_id,
        )

    async def reset_org_data(self, org_id: str) -> List[str]:
        return await self._get_backend().reset_org_data(org_id)

    async def job_feed_exists(self, content_hash: str) -> bool:
        return await self._get_backend().job_feed_exists(content_hash)

    async def insert_job_feed(
        self,
        job: Any,
        content_hash: str,
        criteria: List[Dict[str, Any]],
        embedding: Optional[List[float]],
    ) -> Dict[str, Any]:
        return await self._get_backend().insert_job_feed(
            job=job,
            content_hash=content_hash,
            criteria=criteria,
            embedding=embedding,
        )

    async def get_job_feed(self, job_feed_id: str) -> Optional[Dict[str, Any]]:
        return await self._get_backend().get_job_feed(job_feed_id)

    async def list_job_feed(
        self,
        keywords: Optional[str] = None,
        location: Optional[str] = None,
        is_remote: Optional[bool] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        return await self._get_backend().list_job_feed(
            keywords=keywords,
            location=location,
            is_remote=is_remote,
            limit=limit,
            offset=offset,
        )

    async def create_or_update_alert(
        self,
        user_id: str,
        resume_id: str,
        keywords: List[str],
        locations: List[str],
        min_score_threshold: int = 68,
        is_active: bool = True,
    ) -> Dict[str, Any]:
        return await self._get_backend().create_or_update_alert(
            user_id=user_id,
            resume_id=resume_id,
            keywords=keywords,
            locations=locations,
            min_score_threshold=min_score_threshold,
            is_active=is_active,
        )

    async def list_alerts_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        return await self._get_backend().list_alerts_for_user(user_id)

    async def list_active_alerts(self) -> List[Dict[str, Any]]:
        return await self._get_backend().list_active_alerts()

    async def create_temp_job_from_feed(
        self,
        jf: Dict[str, Any],
        user_id: str,
        org_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await self._get_backend().create_temp_job_from_feed(
            jf=jf,
            user_id=user_id,
            org_id=org_id,
        )

    async def save_job_match(
        self,
        alert_id: str,
        resume_id: str,
        job_feed_id: str,
        scored: Dict[str, Any],
    ) -> Dict[str, Any]:
        return await self._get_backend().save_job_match(
            alert_id=alert_id,
            resume_id=resume_id,
            job_feed_id=job_feed_id,
            scored=scored,
        )

    async def list_matches_for_alert(
        self,
        alert_id: str,
        user_id: str,
    ) -> List[Dict[str, Any]]:
        return await self._get_backend().list_matches_for_alert(
            alert_id=alert_id,
            user_id=user_id,
        )

    async def list_problems(self) -> List[Dict[str, Any]]:
        return await self._get_backend().list_problems()

    async def get_problem(self, problem_id: str) -> Optional[Dict[str, Any]]:
        return await self._get_backend().get_problem(problem_id=problem_id)

    async def save_problem(self, problem: Dict[str, Any]) -> Dict[str, Any]:
        return await self._get_backend().save_problem(problem=problem)

    async def save_submission(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return await self._get_backend().save_submission(data=data)

    async def get_latest_submission(self, session_id: str) -> Optional[Dict[str, Any]]:
        return await self._get_backend().get_latest_submission(session_id=session_id)

    async def create_interview_session(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return await self._get_backend().create_interview_session(data=data)

    async def get_interview_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        return await self._get_backend().get_interview_session(session_id=session_id)

    async def end_interview_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        return await self._get_backend().end_interview_session(session_id=session_id)

    async def save_scorecard(
        self,
        session_id: str,
        scorecard: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        return await self._get_backend().save_scorecard(
            session_id=session_id,
            scorecard=scorecard,
        )

    async def update_interview_transcript(self, session_id: str, transcript: list) -> None:
        await self._get_backend().update_interview_transcript(
            session_id=session_id,
            transcript=transcript,
        )


db = AsyncTalentScanDB()
