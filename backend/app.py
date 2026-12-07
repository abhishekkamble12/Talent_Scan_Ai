import csv
import io
import logging
import re
import sys
import time
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

# Ensure PROJECT_ROOT is on sys.path so both `uvicorn backend.app:app`
# and `python backend/app.py` resolve `backend.*` imports identically.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.aiops_metrics import metrics_store
from backend.candidate_extractor import extract_profile_from_pages
from backend.core.config import settings
from backend.core.dependencies import require_org_member, require_recruiter
from backend.core.security import UserClaims, get_current_user, get_current_user_optional
from backend.core.supabase_client import close_pool
from backend.feedback_reranker import apply_smart_rerank
from backend.job_service import create_job_with_requirements
from backend.rag_pipeline import index_resume_pages
from backend.schemas import (
    AuthMeResponse,
    BulletRewriteRequest,
    BulletRewriteResponse,
    CandidateStatusUpdate,
    CompareRequest,
    JobCreate,
    JobUpdate,
    RequirementsUpdate,
)
from backend.scoring_service import score_candidate_against_job
from backend.api import coding, feed, interviews, packets, screening_sse
from backend.services import (
    bullet_rewriter,
    github_verify,
    outreach_generator,
    pdf_sanitizer,
    storage_service,
    vector_service,
)
from backend.services.db_service import db
from backend.upskilling_service import generate_candidate_upskilling_plan
from backend.utils import get_api_key, query_rag, stream_rag

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


async def _seed_problems_if_empty() -> None:
    """Load problems_seed.json into the DB if the problem bank is empty. Idempotent."""
    import json as _json
    from pathlib import Path as _Path

    seed_path = _Path(__file__).resolve().parent / "data" / "problems_seed.json"
    if not seed_path.exists():
        return

    existing = await db.list_problems()
    if existing:
        return

    with open(seed_path, "r", encoding="utf-8") as f:
        problems = _json.load(f)

    for problem in problems:
        try:
            await db.save_problem(problem)
        except Exception as exc:
            logging.warning(f"[Startup] Could not seed problem '{problem.get('title')}': {exc}")

    logging.info(f"[Startup] Seeded {len(problems)} coding problems.")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        await _seed_problems_if_empty()
    except Exception as exc:
        logging.warning(f"[Startup] Problem seed skipped: {exc}")
    yield
    await close_pool()


app = FastAPI(
    title="TalentScan AI API",
    description="Multi-tenant AI candidate screening, auditable scoring, pgvector RAG, and AIOps observability API",
    version="3.0.0",
    lifespan=lifespan,
)
app.include_router(screening_sse.router)
app.include_router(packets.router)
app.include_router(feed.router)
app.include_router(coding.router)
app.include_router(interviews.router)

# ── Environment-Driven CORS ──
allowed_origins = settings.cors_origins or [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://localhost:5000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── In-Memory Rate Limiting for Prediction Endpoints ──
_RATE_LIMIT_BUCKET: Dict[str, List[float]] = defaultdict(list)

# Paths covered by the sliding-window rate limiter
_RATE_LIMIT_PATHS = (
    "/api/predict",
    "/api/evaluations",
    "/api/interviews",
    "/api/code/run",
)


def reset_rate_limits() -> None:
    """Clears the in-memory rate limit bucket (used between tests)."""
    _RATE_LIMIT_BUCKET.clear()


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any) -> None:
        super().__init__(app)
        self.requests = _RATE_LIMIT_BUCKET

    def reset(self) -> None:
        self.requests.clear()

    async def dispatch(self, request: Request, call_next):
        if any(request.url.path.startswith(p) for p in _RATE_LIMIT_PATHS):
            limit = max(1, int(settings.rate_limit_per_minute))
            client_ip = request.client.host if request.client else "unknown"
            now = time.time()
            window_start = now - 60
            self.requests[client_ip] = [ts for ts in self.requests[client_ip] if ts > window_start]
            if len(self.requests[client_ip]) >= limit:
                return JSONResponse(
                    status_code=429,
                    content={"error": f"Rate limit exceeded ({limit} requests/min). Please try again shortly."},
                )
            self.requests[client_ip].append(now)
        return await call_next(request)


app.add_middleware(RateLimitMiddleware)

SAMPLE_PDFS_DIR = PROJECT_ROOT / "bot" / "data" / "pdfs"
ALLOWED_EXTENSIONS = {"pdf"}

DEFAULT_SAMPLE_JD = """Full Stack Software Engineer (React & Python)

About the Role:
We need a Full Stack Engineer to build and maintain user-facing web applications. You will work across the React client and Python backend, shipping production features alongside our product and data teams.

Key Responsibilities:
- Build accessible, high-performance web interfaces with React, TypeScript, and TailwindCSS.
- Build and maintain REST APIs with Python (FastAPI, Flask, or Django).
- Manage relational and vector databases (PostgreSQL, pgvector).
- Integrate LLM workflows, Retrieval-Augmented Generation (RAG) pipelines, and document search.
- Write unit and integration tests for critical user flows and API endpoints.

Qualifications:
- 2+ years of full-stack software development experience.
- Hands-on experience with JavaScript/TypeScript, React, and semantic HTML/CSS.
- Experience building APIs and database schemas in Python.
- Practical experience with Git, Docker, and CI/CD pipelines (AWS or GCP).
- Experience working with external APIs and asynchronous tasks.
"""


class PredictRequest(BaseModel):
    question: str = ""
    job_description: Optional[str] = ""
    candidate_filter: Optional[str] = None
    job_id: Optional[str] = None


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def sanitize_filename(filename: str) -> str:
    base = Path(filename).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    return cleaned or "resume.pdf"


def _format_parsed_pages(pages: List[str]) -> str:
    return "\n\n".join(f"[Page {idx + 1}]\n{text}" for idx, text in enumerate(pages))


def _has_pdf_magic_bytes(content: bytes) -> bool:
    return bool(content) and content.lstrip().startswith(b"%PDF-")


# ─────────────────────────────────────────────────────────────
# Public Health, Status & Auth Info Endpoints
# ─────────────────────────────────────────────────────────────


@app.get("/api/health")
def health_check():
    return {"status": "healthy", "service": "talentscan-ai-api", "version": "3.0.0"}


@app.get("/api/status")
async def get_status(current_user: Optional[UserClaims] = Depends(get_current_user_optional)):
    """Returns operational status; tenant-scoped counts are returned only when authenticated."""
    api_key = get_api_key()
    has_api_key = bool(api_key and "your_gemini_api_key_here" not in api_key.lower())

    if not current_user or not current_user.org_id:
        return {
            "status": "online",
            "authenticated": False,
            "candidates_indexed": 0,
            "vector_chunks_indexed": 0,
            "resumes_count": 0,
            "resumes": [],
            "has_job_description": False,
            "job_description_snippet": "",
            "job_description_full": "",
            "api_key_configured": has_api_key,
            "jobs_count": 0,
            "active_job": None,
        }

    jobs = await db.list_jobs(org_id=current_user.org_id)
    candidates = await db.list_candidates_for_org(current_user.org_id)
    chunks_count = await vector_service.count_chunks(current_user.org_id)
    active_job = jobs[0] if jobs else None
    jd_content = active_job.get("description", "") if active_job else ""

    return {
        "status": "online",
        "authenticated": True,
        "candidates_indexed": len(candidates),
        "vector_chunks_indexed": chunks_count,
        "resumes_count": len(candidates),
        "resumes": [c.get("filename", "") for c in candidates],
        "has_job_description": len(jobs) > 0,
        "job_description_snippet": (jd_content[:300] + "...") if len(jd_content) > 300 else jd_content,
        "job_description_full": jd_content,
        "api_key_configured": has_api_key,
        "jobs_count": len(jobs),
        "active_job": active_job,
    }


@app.get("/api/auth/me", response_model=AuthMeResponse)
async def auth_me(current_user: UserClaims = Depends(get_current_user)):
    """Returns authenticated user claims and resolved Postgres user/organization context."""
    return current_user.model_dump()


# ─────────────────────────────────────────────────────────────
# 1. Job Management & Requirements Endpoints
# ─────────────────────────────────────────────────────────────


@app.post("/api/jobs")
async def create_job(
    payload: JobCreate,
    current_user: UserClaims = Depends(get_current_user),
):
    """Creates a new Job Workspace and extracts editable requirement chips."""
    try:
        desc = payload.description.strip()
        if not desc:
            return JSONResponse(status_code=400, content={"error": "Job description is required."})

        job = await create_job_with_requirements(
            description=desc,
            title=payload.title,
            org_id=current_user.org_id,
            owner_id=current_user.db_user_id,
            workspace_type=payload.workspace_type,
        )

        if payload.requirements is not None:
            reqs_dicts = [
                r.model_dump() if hasattr(r, "model_dump") else r.dict()
                for r in payload.requirements
            ]
            job["requirements"] = await db.set_requirements(
                job["id"],
                reqs_dicts,
                org_id=current_user.org_id,
            )

        return job
    except Exception as e:
        logging.error(f"Error creating job: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": f"Failed to create job: {str(e)}"})


@app.get("/api/jobs")
async def list_jobs(current_user: UserClaims = Depends(get_current_user)):
    """Lists all active job workspaces for the authenticated organization."""
    try:
        jobs = await db.list_jobs(org_id=current_user.org_id)
        return {"jobs": jobs, "total": len(jobs)}
    except Exception as e:
        logging.error(f"Error listing jobs: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str, current_user: UserClaims = Depends(get_current_user)):
    """Retrieves full details of a specific job workspace including requirements."""
    try:
        job = await db.get_job(job_id, org_id=current_user.org_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})
        return job
    except Exception as e:
        logging.error(f"Error getting job {job_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.patch("/api/jobs/{job_id}")
async def update_job(
    job_id: str,
    payload: JobUpdate,
    current_user: UserClaims = Depends(get_current_user),
):
    """Updates job title or description within the caller's organization."""
    try:
        updated = await db.update_job(
            job_id,
            org_id=current_user.org_id,
            title=payload.title,
            description=payload.description,
        )
        if not updated:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})
        return updated
    except Exception as e:
        logging.error(f"Error updating job {job_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.patch("/api/jobs/{job_id}/requirements")
async def update_requirements(
    job_id: str,
    payload: RequirementsUpdate,
    current_user: UserClaims = Depends(get_current_user),
):
    """Edits, reorders, or updates categories (must-have / nice-to-have) for job requirement chips."""
    try:
        job = await db.get_job(job_id, org_id=current_user.org_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

        reqs_dicts = [r.model_dump() if hasattr(r, "model_dump") else r.dict() for r in payload.requirements]
        updated_reqs = await db.set_requirements(job_id, reqs_dicts, org_id=current_user.org_id)
        return {"job_id": job_id, "requirements": updated_reqs}
    except Exception as e:
        logging.error(f"Error updating requirements for job {job_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str, current_user: UserClaims = Depends(get_current_user)):
    """Deletes a job and all its candidates, requirements, scores, storage PDFs, and vector chunks."""
    try:
        candidates = await db.list_candidates_for_job(job_id, org_id=current_user.org_id)
        success = await db.delete_job(job_id, org_id=current_user.org_id)
        if not success:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

        for cand in candidates:
            if cand.get("file_url"):
                await storage_service.delete_pdf(cand["file_url"])
            await vector_service.delete_resume_chunks(cand["id"])

        return {"message": f"Job {job_id} deleted successfully."}
    except Exception as e:
        logging.error(f"Error deleting job {job_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


# ─────────────────────────────────────────────────────────────
# 2. Bulk Upload & Candidate Screening Endpoints
# ─────────────────────────────────────────────────────────────


@app.post("/api/jobs/{job_id}/candidates")
async def upload_job_candidates(
    job_id: str,
    resumes: List[UploadFile] = File(...),
    source: Optional[str] = Form("direct_upload"),
    current_user: UserClaims = Depends(get_current_user),
):
    """Bulk uploads PDF resumes directly into a specific job workspace."""
    try:
        job = await db.get_job(job_id, org_id=current_user.org_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

        if not resumes:
            return JSONResponse(status_code=400, content={"error": "Please provide at least one PDF resume."})

        uploaded_records = []
        errors = []

        for file in resumes:
            if not file or not file.filename:
                continue

            if not allowed_file(file.filename):
                errors.append(f"'{file.filename}' is not a PDF file.")
                continue

            content = await file.read()
            if not _has_pdf_magic_bytes(content):
                errors.append(f"'{file.filename}' is not a valid PDF (%PDF- header missing).")
                continue

            if len(content) > settings.max_upload_size_bytes:
                errors.append(
                    f"'{file.filename}' exceeds {settings.max_upload_size_bytes // (1024 * 1024)}MB size limit."
                )
                continue

            filename = sanitize_filename(file.filename)
            try:
                pages = pdf_sanitizer.extract_and_sanitize_pdf_bytes(content)
                profile = extract_profile_from_pages(filename, pages)
            except Exception as parse_err:
                logging.warning(f"Failed extracting profile for {filename}: {parse_err}")
                pages = [""]
                profile = {
                    "filename": filename,
                    "candidate_name": Path(filename).stem.replace("_", " ").title(),
                    "top_skills": "",
                    "estimated_years_exp": 2.0,
                    "education": "PDF Document",
                    "summary": "",
                }

            storage_path = await storage_service.upload_pdf(content, current_user.org_id, filename)
            parsed_text = _format_parsed_pages(pages)
            cand_id = str(uuid.uuid4())

            new_cand = await db.add_candidate(
                {
                    "id": cand_id,
                    "job_id": job_id,
                    "org_id": current_user.org_id,
                    "owner_id": current_user.db_user_id,
                    "filename": filename,
                    "file_url": storage_path,
                    "parsed_text": parsed_text,
                    "name": profile.get("candidate_name") or filename,
                    "skills": profile.get("top_skills", ""),
                    "education": profile.get("education", ""),
                    "years_exp": profile.get("estimated_years_exp", 2.0),
                    "summary": profile.get("summary", ""),
                    "status": "new",
                    "source": source or "direct_upload",
                }
            )
            uploaded_records.append(new_cand)

            try:
                await index_resume_pages(
                    resume_id=cand_id,
                    filename=filename,
                    pages=pages,
                    org_id=current_user.org_id,
                )
            except Exception as rag_err:
                logging.warning(f"Notice during RAG indexing for {filename}: {rag_err}")

        return {
            "message": f"Successfully uploaded {len(uploaded_records)} candidate resumes.",
            "uploaded": uploaded_records,
            "errors": errors,
        }

    except Exception as e:
        logging.error(f"Error in upload_job_candidates: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": f"Bulk upload failed: {str(e)}"})


@app.get("/api/jobs/{job_id}/candidates")
async def list_job_candidates(
    job_id: str,
    status: Optional[str] = Query(None),
    min_score: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    sort: Optional[str] = Query("fit_score"),
    current_user: UserClaims = Depends(get_current_user),
):
    """
    Returns ranked candidate list with fit scores, must-haves met, and gap summaries.
    Supports ?sort=learned or ?sort=smart_rerank to apply recruiter feedback-weighted reranking.
    """
    try:
        job = await db.get_job(job_id, org_id=current_user.org_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

        candidates = await db.list_candidates_for_job(
            job_id=job_id,
            org_id=current_user.org_id,
            status=status,
            min_score=min_score,
            search=search,
        )

        smart_active = sort in ("learned", "smart_rerank")
        model_trained = False
        feedback_signal = ""

        if smart_active and candidates:
            rerank_res = apply_smart_rerank(candidates)
            candidates = rerank_res["candidates"]
            model_trained = rerank_res["model_trained"]
            feedback_signal = rerank_res["feedback_signal"]

        return {
            "candidates": candidates,
            "total": len(candidates),
            "smart_rerank_active": smart_active,
            "model_trained": model_trained,
            "feedback_signal": feedback_signal,
        }
    except Exception as e:
        logging.error(f"Error listing candidates for job {job_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


# ─────────────────────────────────────────────────────────────
# 3. Candidate Detail, Decisioning & Evidence Endpoints
# ─────────────────────────────────────────────────────────────


@app.get("/api/candidates")
async def list_org_candidates(
    job_id: Optional[str] = Query(None),
    current_user: UserClaims = Depends(get_current_user),
):
    """Lists all candidates belonging to the authenticated organization."""
    try:
        candidates = await db.list_candidates_for_org(current_user.org_id, job_id=job_id)
        return {"candidates": candidates, "total": len(candidates)}
    except Exception as e:
        logging.error(f"Error listing org candidates: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/candidates/{candidate_id}")
async def get_candidate_detail(
    candidate_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Returns candidate detail with all per-requirement evidence quotes, page citations, and interview Qs."""
    try:
        cand = await db.get_candidate(candidate_id, org_id=current_user.org_id)
        if not cand:
            return JSONResponse(status_code=404, content={"error": f"Candidate {candidate_id} not found."})

        if not cand.get("requirements") and cand.get("job_id"):
            try:
                cand = await score_candidate_against_job(
                    candidate_id,
                    cand["job_id"],
                    org_id=current_user.org_id,
                )
            except Exception as s_err:
                logging.warning(f"Could not on-the-fly score candidate {candidate_id}: {s_err}")

        return cand
    except Exception as e:
        logging.error(f"Error fetching candidate {candidate_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/candidates/{candidate_id}/pdf-url")
async def get_candidate_pdf_url(
    candidate_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Returns a short-lived signed URL for viewing/downloading a candidate's stored PDF."""
    try:
        cand = await db.get_candidate(candidate_id, org_id=current_user.org_id)
        if not cand or not cand.get("file_url"):
            return JSONResponse(status_code=404, content={"error": f"PDF not found for candidate {candidate_id}."})

        try:
            signed_url = await storage_service.get_presigned_url(cand["file_url"])
        except FileNotFoundError:
            return JSONResponse(status_code=404, content={"error": f"PDF object missing for candidate {candidate_id}."})

        return {"url": signed_url}
    except Exception as e:
        logging.error(f"Error generating PDF URL for {candidate_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.patch("/api/candidates/{candidate_id}")
async def update_candidate_decision(
    candidate_id: str,
    payload: CandidateStatusUpdate,
    current_user: UserClaims = Depends(get_current_user),
):
    """Updates candidate review status (shortlisted, rejected, maybe, new) and recruiter notes."""
    try:
        updated = await db.update_candidate_status_notes(
            candidate_id=candidate_id,
            org_id=current_user.org_id,
            status=payload.status,
            notes=payload.notes,
        )
        if not updated:
            return JSONResponse(status_code=404, content={"error": f"Candidate {candidate_id} not found."})
        return updated
    except Exception as e:
        logging.error(f"Error updating candidate {candidate_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.delete("/api/candidates/{candidate_id}")
async def delete_candidate_endpoint(
    candidate_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Deletes a candidate record, stored PDF object, and pgvector chunks within the org."""
    try:
        deleted = await db.delete_candidate(candidate_id, org_id=current_user.org_id)
        if not deleted:
            return JSONResponse(status_code=404, content={"error": f"Candidate {candidate_id} not found."})

        if deleted.get("file_url"):
            await storage_service.delete_pdf(deleted["file_url"])
        await vector_service.delete_resume_chunks(deleted["id"])

        return {"message": f"Candidate {candidate_id} deleted successfully.", "id": deleted["id"]}
    except Exception as e:
        logging.error(f"Error deleting candidate {candidate_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


# ─────────────────────────────────────────────────────────────
# 3b. Shareable Match Explanation & Upskilling Endpoints
# ─────────────────────────────────────────────────────────────


@app.post("/api/candidates/{candidate_id}/share")
async def create_share_link(
    candidate_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Generates a secure token for hiring managers to view a candidate match scorecard without login."""
    try:
        result = await db.create_or_get_share_token(candidate_id, org_id=current_user.org_id)
        return result
    except ValueError:
        return JSONResponse(status_code=404, content={"error": f"Candidate {candidate_id} not found."})
    except Exception as e:
        logging.error(f"Error generating share link for {candidate_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.delete("/api/candidates/{candidate_id}/share")
async def revoke_share_link(
    candidate_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Revokes a shareable link for a candidate."""
    try:
        cand = await db.get_candidate(candidate_id, org_id=current_user.org_id)
        if not cand:
            return JSONResponse(status_code=404, content={"error": f"Candidate {candidate_id} not found."})
        success = await db.disable_share_token(candidate_id, org_id=current_user.org_id)
        return {"revoked": success}
    except Exception as e:
        logging.error(f"Error revoking share link for {candidate_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/public/share/{token}")
async def get_public_scorecard(token: str):
    """Public read-only candidate scorecard endpoint for hiring managers (no login required, notes omitted)."""
    try:
        card = await db.get_candidate_by_share_token(token)
        if not card:
            return JSONResponse(status_code=404, content={"error": "Scorecard not found or link has expired."})
        return card
    except Exception as e:
        logging.error(f"Error loading public scorecard: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/candidates/{candidate_id}/upskilling")
async def get_candidate_upskilling(
    candidate_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Returns tailored upskilling roadmap, recommended courses, and project blueprints for candidate gaps."""
    try:
        cand = await db.get_candidate(candidate_id, org_id=current_user.org_id)
        if not cand:
            return JSONResponse(status_code=404, content={"error": f"Candidate {candidate_id} not found."})

        job_title = ""
        if cand.get("job_id"):
            job = await db.get_job(cand["job_id"], org_id=current_user.org_id)
            if job:
                job_title = job["title"]

        return generate_candidate_upskilling_plan(cand, job_title=job_title)
    except Exception as e:
        logging.error(f"Error generating upskilling plan for {candidate_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/candidates/{candidate_id}/github-verify")
async def github_verify_candidate(
    candidate_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Verify and attach public GitHub portfolio metadata for a candidate."""
    try:
        cand = await db.get_candidate(candidate_id, org_id=current_user.org_id)
        if not cand:
            return JSONResponse(status_code=404, content={"error": "Candidate not found"})

        github_source = cand.get("github_url") or cand.get("parsed_text") or ""
        result = await github_verify.verify_github_profile(github_source)
        if result:
            payload = {**result.__dict__, "verified": True}
            await db.update_candidate_github_data(
                candidate_id, payload, org_id=current_user.org_id
            )
            return payload
        return {"verified": False}
    except Exception as e:
        logging.error(f"Error verifying GitHub for {candidate_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.post("/api/evaluations/{evaluation_id}/rewrite-bullets", response_model=BulletRewriteResponse)
async def rewrite_evaluation_bullets(
    evaluation_id: str,
    payload: BulletRewriteRequest,
    current_user: UserClaims = Depends(get_current_user),
):
    """Rewrite 2 resume bullets strictly grounded in the candidate's parsed resume text."""
    cand = await db.get_candidate(evaluation_id, org_id=current_user.org_id)
    if not cand:
        return JSONResponse(status_code=404, content={"error": "Evaluation not found"})
    return await bullet_rewriter.rewrite_bullets(
        evaluation_id, payload.criterion_text, cand.get("parsed_text", "")
    )


@app.post("/api/evaluations/{evaluation_id}/outreach-draft")
async def generate_outreach(
    evaluation_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Generate a grounded 90-110 word outreach message from top matched evidence."""
    cand = await db.get_candidate(evaluation_id, org_id=current_user.org_id)
    if not cand:
        return JSONResponse(status_code=404, content={"error": "Evaluation not found"})
    job = await db.get_job(cand["job_id"], org_id=current_user.org_id) if cand.get("job_id") else None
    draft = await outreach_generator.generate_outreach_draft(cand, job["title"] if job else "")
    return {"draft": draft}


@app.post("/api/candidate-self-check")
async def candidate_self_check(
    resume: UploadFile = File(...),
    job_id: Optional[str] = Form(None),
    job_description: Optional[str] = Form(None),
    current_user: UserClaims = Depends(get_current_user),
):
    """
    Candidate-facing self-service check: uploads resume against an active job or custom JD,
    and returns fit score, evidence breakdown, and customized upskilling roadmap.
    """
    try:
        if not resume or not resume.filename:
            return JSONResponse(status_code=400, content={"error": "Please provide a resume PDF."})

        if not allowed_file(resume.filename):
            return JSONResponse(status_code=400, content={"error": "Only PDF resumes are supported."})

        content = await resume.read()
        if not _has_pdf_magic_bytes(content):
            return JSONResponse(
                status_code=400,
                content={"error": f"'{resume.filename}' is not a valid PDF (%PDF- header missing)."},
            )
        if len(content) > settings.max_upload_size_bytes:
            return JSONResponse(
                status_code=400,
                content={
                    "error": f"'{resume.filename}' exceeds {settings.max_upload_size_bytes // (1024 * 1024)}MB size limit."
                },
            )

        # Resolve job or create ad-hoc job inside the caller's organization
        target_job_id = job_id
        if not target_job_id:
            desc = (job_description or "").strip()
            if not desc:
                jobs = await db.list_jobs(org_id=current_user.org_id)
                if jobs:
                    target_job_id = jobs[0]["id"]
                else:
                    created_job = await create_job_with_requirements(
                        DEFAULT_SAMPLE_JD,
                        title="Full Stack Engineer",
                        org_id=current_user.org_id,
                        owner_id=current_user.db_user_id,
                        workspace_type="candidate",
                    )
                    target_job_id = created_job["id"]
            else:
                created_job = await create_job_with_requirements(
                    desc,
                    title="Custom Job Opportunity",
                    org_id=current_user.org_id,
                    owner_id=current_user.db_user_id,
                    workspace_type="candidate",
                )
                target_job_id = created_job["id"]

        job = await db.get_job(target_job_id, org_id=current_user.org_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": "Job not found."})

        filename = sanitize_filename(f"selfcheck_{resume.filename}")
        try:
            pages = pdf_sanitizer.extract_and_sanitize_pdf_bytes(content)
            profile = extract_profile_from_pages(filename, pages)
        except Exception:
            pages = [""]
            profile = {
                "candidate_name": Path(filename).stem.replace("selfcheck_", "").replace("_", " ").title(),
                "top_skills": "",
                "estimated_years_exp": 2.0,
                "education": "PDF Document",
                "summary": "",
            }

        storage_path = await storage_service.upload_pdf(content, current_user.org_id, filename)
        parsed_text = _format_parsed_pages(pages)
        cand_id = str(uuid.uuid4())

        await db.add_candidate(
            {
                "id": cand_id,
                "job_id": target_job_id,
                "org_id": current_user.org_id,
                "owner_id": current_user.db_user_id,
                "filename": filename,
                "file_url": storage_path,
                "parsed_text": parsed_text,
                "name": profile.get("candidate_name") or filename,
                "skills": profile.get("top_skills", ""),
                "education": profile.get("education", ""),
                "years_exp": profile.get("estimated_years_exp", 2.0),
                "summary": profile.get("summary", ""),
                "status": "new",
                "source": "candidate_self_check",
            }
        )

        try:
            await index_resume_pages(
                resume_id=cand_id,
                filename=filename,
                pages=pages,
                org_id=current_user.org_id,
            )
        except Exception as rag_err:
            logging.warning(f"Notice during self-check RAG indexing: {rag_err}")

        scored_cand = await score_candidate_against_job(
            cand_id,
            target_job_id,
            org_id=current_user.org_id,
        )
        upskilling_plan = generate_candidate_upskilling_plan(scored_cand, job_title=job["title"])

        return {
            "candidate": scored_cand,
            "job_title": job["title"],
            "upskilling_plan": upskilling_plan,
        }
    except Exception as e:
        logging.error(f"Error in candidate_self_check: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": f"Self-check failed: {str(e)}"})


# ─────────────────────────────────────────────────────────────
# 3c. Job Posting Analytics Endpoint
# ─────────────────────────────────────────────────────────────


@app.get("/api/jobs/{job_id}/analytics")
async def get_job_analytics_endpoint(
    job_id: str,
    current_user: UserClaims = Depends(get_current_user),
):
    """Returns funnel conversion, drop-off by stage, time-in-stage, and source quality metrics."""
    try:
        job = await db.get_job(job_id, org_id=current_user.org_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

        analytics = await db.get_job_analytics(job_id, org_id=current_user.org_id)
        if "error" in analytics:
            return JSONResponse(status_code=404, content=analytics)
        return analytics
    except Exception as e:
        logging.error(f"Error getting analytics for job {job_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


# ─────────────────────────────────────────────────────────────
# 4. Comparison Matrix & Export Endpoints
# ─────────────────────────────────────────────────────────────


@app.post("/api/jobs/{job_id}/compare")
async def compare_candidates(
    job_id: str,
    payload: CompareRequest,
    current_user: UserClaims = Depends(get_current_user),
):
    """Generates comparison matrix across 2-4 candidates against all job requirements."""
    try:
        job = await db.get_job(job_id, org_id=current_user.org_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

        if not payload.candidate_ids:
            return JSONResponse(status_code=400, content={"error": "Please provide candidate_ids to compare."})

        matrix = await db.get_comparison_matrix(
            job_id,
            payload.candidate_ids,
            org_id=current_user.org_id,
        )
        if "error" in matrix:
            return JSONResponse(status_code=404, content=matrix)
        return matrix
    except Exception as e:
        logging.error(f"Error comparing candidates for job {job_id}: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/jobs/{job_id}/export")
async def export_job_report(
    job_id: str,
    format: str = Query("csv"),
    current_user: UserClaims = Depends(get_current_user),
):
    """Exports candidates and scores as a downloadable CSV report."""
    try:
        job = await db.get_job(job_id, org_id=current_user.org_id)
        if not job:
            return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})

        candidates = await db.list_candidates_for_job(job_id, org_id=current_user.org_id)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "Candidate Name",
                "Fit Score",
                "Status",
                "Must-Haves Met",
                "Gaps",
                "Experience (Yrs)",
                "Education",
                "Skills",
                "Filename",
                "Notes",
            ]
        )

        for c in candidates:
            must_ratio = f"{c.get('must_haves_met', 0)}/{c.get('must_haves_total', 0)}"
            writer.writerow(
                [
                    c.get("name") or c.get("filename"),
                    c.get("fit_score", 0),
                    c.get("status", "new").upper(),
                    must_ratio,
                    c.get("gaps", ""),
                    c.get("years_exp", 0),
                    c.get("education", ""),
                    c.get("skills", ""),
                    c.get("filename", ""),
                    c.get("notes", ""),
                ]
            )

        csv_content = output.getvalue()
        output.close()

        safe_title = re.sub(r"[^A-Za-z0-9_-]", "_", job.get("title", "candidates"))
        return Response(
            content=csv_content,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="TalentScan_{safe_title}_Report.csv"'},
        )
    except Exception as e:
        logging.error(f"Error exporting report: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


# ─────────────────────────────────────────────────────────────
# 5. One-Click Demo Sample Seeder
# ─────────────────────────────────────────────────────────────


@app.post("/api/load-sample")
async def load_sample_data(current_user: UserClaims = Depends(get_current_user)):
    """Pre-loads demo candidate resumes into cloud storage & pgvector, creates a job, and auto-screens them."""
    try:
        if not SAMPLE_PDFS_DIR.exists():
            return JSONResponse(status_code=404, content={"error": "Sample resumes directory not found."})

        sample_files = sorted(f.name for f in SAMPLE_PDFS_DIR.iterdir() if f.is_file() and f.suffix.lower() == ".pdf")
        if not sample_files:
            return JSONResponse(status_code=404, content={"error": "No sample PDFs found in bot/data/pdfs."})

        SAMPLE_NAMES = {
            "Resume_1.pdf": "Aaryan Palve",
            "Resume_5.pdf": "Nidhish Wakodikar",
            "Resume_6.pdf": "Piyush Choudhari",
            "Resume_8.pdf": "Rushikesh Kulkarni",
            "Resume_9.pdf": "Yash Mhaskar",
            "Resume_10.pdf": "Uday Bhole",
        }

        existing_jobs = await db.list_jobs(org_id=current_user.org_id)
        sample_job = next(
            (j for j in existing_jobs if "Full Stack Software Engineer" in j.get("title", "")),
            None,
        )

        if not sample_job:
            sample_job = await create_job_with_requirements(
                description=DEFAULT_SAMPLE_JD,
                title="Full Stack Software Engineer (React & Python)",
                org_id=current_user.org_id,
                owner_id=current_user.db_user_id,
            )
        job_id = sample_job["id"]

        existing_cands = await db.list_candidates_for_job(job_id, org_id=current_user.org_id)
        existing_by_filename = {c.get("filename"): c for c in existing_cands if c.get("filename")}

        loaded_count = 0
        total_chunks_added = 0
        indexing_notices: List[str] = []

        for fname in sample_files:
            loaded_count += 1
            src = SAMPLE_PDFS_DIR / fname
            if fname in existing_by_filename:
                continue

            pdf_bytes = src.read_bytes()
            try:
                pages = pdf_sanitizer.extract_and_sanitize_pdf_bytes(pdf_bytes)
                profile = extract_profile_from_pages(fname, pages)
            except Exception:
                pages = [""]
                profile = {
                    "filename": fname,
                    "candidate_name": SAMPLE_NAMES.get(fname, Path(fname).stem.replace("_", " ").title()),
                    "top_skills": "Python, React, FastAPI",
                    "estimated_years_exp": 3.0,
                    "education": "B.S. Computer Science",
                    "summary": "",
                }

            storage_path = await storage_service.upload_pdf(pdf_bytes, current_user.org_id, fname)
            parsed_text = _format_parsed_pages(pages)
            cand_name = SAMPLE_NAMES.get(fname) or profile.get("candidate_name") or fname
            cand_id = str(uuid.uuid4())

            await db.add_candidate(
                {
                    "id": cand_id,
                    "job_id": job_id,
                    "org_id": current_user.org_id,
                    "owner_id": current_user.db_user_id,
                    "filename": fname,
                    "file_url": storage_path,
                    "parsed_text": parsed_text,
                    "name": cand_name,
                    "skills": profile.get("top_skills", ""),
                    "education": profile.get("education", ""),
                    "years_exp": profile.get("estimated_years_exp", 2.0),
                    "summary": profile.get("summary", ""),
                    "status": "new",
                    "source": "sample_demo",
                }
            )

            try:
                idx_stats = await index_resume_pages(
                    resume_id=cand_id,
                    filename=fname,
                    pages=pages,
                    org_id=current_user.org_id,
                )
                total_chunks_added += idx_stats.get("new_chunks_added", 0)
            except Exception as vec_err:
                logging.warning(f"Notice during pgvector indexing for {fname}: {vec_err}")
                indexing_notices.append(f"{fname}: {vec_err}")

        job_candidates = await db.list_candidates_for_job(job_id, org_id=current_user.org_id)
        for idx, cand in enumerate(job_candidates):
            try:
                await score_candidate_against_job(cand["id"], job_id, org_id=current_user.org_id)
                if idx in (0, 1) and cand.get("status") == "new":
                    await db.update_candidate_status_notes(
                        cand["id"],
                        org_id=current_user.org_id,
                        status="shortlisted",
                        notes="Top tier match on Must-Haves.",
                    )
                elif idx in (2, 3) and cand.get("status") == "new":
                    await db.update_candidate_status_notes(
                        cand["id"],
                        org_id=current_user.org_id,
                        status="maybe",
                        notes="Strong technical foundations, review gaps in phone screen.",
                    )
            except Exception as sc_err:
                logging.warning(f"Demo auto-screen notice for {cand['filename']}: {sc_err}")

        refreshed_job = await db.get_job(job_id, org_id=current_user.org_id)
        refreshed_candidates = await db.list_candidates_for_job(job_id, org_id=current_user.org_id)

        stats: Dict[str, Any] = {
            "status": "notice" if indexing_notices else "success",
            "new_chunks_added": total_chunks_added,
        }
        if indexing_notices:
            stats["message"] = "; ".join(indexing_notices)

        return {
            "message": f"Successfully loaded {loaded_count} demo resumes, created Job Workspace, and scored all candidates!",
            "resumes_loaded": sample_files,
            "job": refreshed_job,
            "candidates": refreshed_candidates,
            "pipeline_stats": stats,
        }

    except Exception as e:
        logging.error(f"Error loading sample data: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": f"Failed to load sample data: {str(e)}"})


# ─────────────────────────────────────────────────────────────
# 6. Upload, Reset & RAG Predict Endpoints
# ─────────────────────────────────────────────────────────────


@app.post("/api/upload")
async def upload_resumes(
    job_description: str = Form(""),
    resumes: List[UploadFile] = File(default=[]),
    job_id: Optional[str] = Form(None),
    current_user: UserClaims = Depends(get_current_user),
):
    """Uploads job description and PDF resumes into cloud storage and pgvector."""
    try:
        jd_text = job_description.strip()
        job: Optional[Dict[str, Any]] = None

        if job_id:
            job = await db.get_job(job_id, org_id=current_user.org_id)
            if not job:
                return JSONResponse(status_code=404, content={"error": f"Job {job_id} not found."})
            if not jd_text:
                jd_text = job.get("description", "")
        elif not jd_text:
            return JSONResponse(status_code=400, content={"error": "Job description is required."})

        # Validate all uploaded files upfront before mutating DB/storage state
        validated_files: List[Dict[str, Any]] = []
        for file in resumes:
            if not file or not file.filename:
                continue
            if not allowed_file(file.filename):
                return JSONResponse(
                    status_code=400,
                    content={"error": f"'{file.filename}' is not a valid PDF file."},
                )
            content = await file.read()
            if not _has_pdf_magic_bytes(content):
                return JSONResponse(
                    status_code=400,
                    content={"error": f"'{file.filename}' is not a valid PDF (%PDF- header missing)."},
                )
            if len(content) > settings.max_upload_size_bytes:
                return JSONResponse(
                    status_code=400,
                    content={
                        "error": f"'{file.filename}' exceeds {settings.max_upload_size_bytes // (1024 * 1024)}MB size limit."
                    },
                )
            validated_files.append({"filename": sanitize_filename(file.filename), "content": content})

        if job is None:
            jobs = await db.list_jobs(org_id=current_user.org_id)
            job = (
                jobs[0]
                if jobs
                else await create_job_with_requirements(
                    jd_text,
                    org_id=current_user.org_id,
                    owner_id=current_user.db_user_id,
                )
            )

        saved_files: List[str] = []
        total_chunks_added = 0
        total_chunks_created = 0
        docs_loaded = 0

        for item in validated_files:
            filename = item["filename"]
            content = item["content"]
            try:
                pages = pdf_sanitizer.extract_and_sanitize_pdf_bytes(content)
                prof = extract_profile_from_pages(filename, pages)
            except Exception:
                pages = [""]
                prof = {
                    "candidate_name": Path(filename).stem,
                    "top_skills": "",
                    "estimated_years_exp": 2.0,
                    "education": "",
                    "summary": "",
                }

            storage_path = await storage_service.upload_pdf(content, current_user.org_id, filename)
            parsed_text = _format_parsed_pages(pages)
            cand_id = str(uuid.uuid4())

            await db.add_candidate(
                {
                    "id": cand_id,
                    "job_id": job["id"],
                    "org_id": current_user.org_id,
                    "owner_id": current_user.db_user_id,
                    "filename": filename,
                    "file_url": storage_path,
                    "parsed_text": parsed_text,
                    "name": prof.get("candidate_name") or filename,
                    "skills": prof.get("top_skills", ""),
                    "education": prof.get("education", ""),
                    "years_exp": prof.get("estimated_years_exp", 2.0),
                    "summary": prof.get("summary", ""),
                    "status": "new",
                }
            )
            saved_files.append(filename)

            try:
                idx_stats = await index_resume_pages(
                    resume_id=cand_id,
                    filename=filename,
                    pages=pages,
                    org_id=current_user.org_id,
                )
                docs_loaded += idx_stats.get("documents_loaded", 0)
                total_chunks_created += idx_stats.get("chunks_created", 0)
                total_chunks_added += idx_stats.get("new_chunks_added", 0)
            except Exception as rag_err:
                logging.warning(f"Notice during pgvector indexing for {filename}: {rag_err}")

        pipeline_stats = {
            "status": "success" if total_chunks_added > 0 else "empty",
            "documents_loaded": docs_loaded,
            "chunks_created": total_chunks_created,
            "new_chunks_added": total_chunks_added,
            "total_chunks": total_chunks_added,
        }

        return {
            "message": f"Successfully ingested {len(saved_files)} resumes and indexed content.",
            "saved_files": saved_files,
            "pipeline_stats": pipeline_stats,
            "job": job,
        }

    except Exception as e:
        logging.error(f"Error in upload_resumes: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": f"Upload processing failed: {str(e)}"})


@app.post("/api/reset")
async def reset_uploads(current_user: UserClaims = Depends(get_current_user)):
    """Clears all jobs, candidates, evaluations, vector chunks, and stored PDFs for the caller's organization."""
    try:
        candidates = await db.list_candidates_for_org(current_user.org_id)
        for cand in candidates:
            await vector_service.delete_resume_chunks(cand["id"])

        file_urls = await db.reset_org_data(current_user.org_id)
        for url in file_urls:
            await storage_service.delete_pdf(url)

        try:
            metrics_store.clear_candidate_profiles()
        except Exception:
            pass

        return {
            "message": "All uploads, jobs, and vector databases have been reset.",
            "deleted_files": len(file_urls),
        }

    except Exception as e:
        logging.error(f"Error resetting uploads: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": f"Failed to reset uploads: {str(e)}"})


async def _resolve_rag_job_description(
    payload: PredictRequest,
    org_id: str,
) -> tuple[str, Optional[JSONResponse]]:
    """Resolves job description for RAG queries while enforcing org_id ownership on job_id."""
    job_description = (payload.job_description or "").strip()

    if payload.job_id:
        job = await db.get_job(payload.job_id, org_id=org_id)
        if not job:
            return "", JSONResponse(status_code=404, content={"error": f"Job {payload.job_id} not found."})
        if not job_description:
            job_description = job.get("description", "")

    if not job_description:
        jobs = await db.list_jobs(org_id=org_id)
        if jobs:
            job_description = jobs[0].get("description", "")

    return job_description, None


@app.post("/api/predict")
async def predict(
    payload: PredictRequest,
    current_user: UserClaims = Depends(get_current_user),
):
    """Endpoint to query the tenant-scoped pgvector RAG pipeline."""
    try:
        question = payload.question.strip()
        if not question:
            return JSONResponse(status_code=400, content={"error": "A question is required."})

        job_description, err_response = await _resolve_rag_job_description(payload, current_user.org_id)
        if err_response is not None:
            return err_response

        response = await query_rag(
            job_description=job_description,
            question=question,
            org_id=current_user.org_id,
            job_id=payload.job_id,
            candidate_filter=payload.candidate_filter,
        )

        return {"answer": response}

    except Exception as e:
        logging.error(f"Error in /api/predict: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": f"An error occurred while processing: {str(e)}"})


@app.post("/api/predict/stream")
async def predict_stream(
    payload: PredictRequest,
    current_user: UserClaims = Depends(get_current_user),
):
    """Real-time SSE streaming endpoint for tenant-scoped RAG question answering."""
    try:
        question = payload.question.strip()
        if not question:
            return JSONResponse(status_code=400, content={"error": "A question is required."})

        job_description, err_response = await _resolve_rag_job_description(payload, current_user.org_id)
        if err_response is not None:
            return err_response

        return StreamingResponse(
            stream_rag(
                job_description=job_description,
                question=question,
                org_id=current_user.org_id,
                job_id=payload.job_id,
                candidate_filter=payload.candidate_filter,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
    except Exception as e:
        logging.error(f"Error in /api/predict/stream: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": f"Streaming error: {str(e)}"})


# ─────────────────────────────────────────────────────────────
# 7. AIOps Observability, Evaluation & Metrics API
# ─────────────────────────────────────────────────────────────


@app.get("/api/aiops/dashboard")
async def aiops_dashboard(
    last_n: int = Query(default=100, ge=1),
    current_user: UserClaims = Depends(get_current_user),
):
    """Returns high-level aggregate summary of RAG performance, latency, retrieval quality, LLM evaluations, and cost metrics."""
    try:
        return metrics_store.get_summary(last_n=last_n)
    except Exception as e:
        logging.error(f"Error in /api/aiops/dashboard: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/aiops/queries")
async def aiops_recent_queries(
    limit: int = Query(default=20, ge=1),
    current_user: UserClaims = Depends(get_current_user),
):
    """Returns granular per-query metrics history."""
    try:
        queries = metrics_store.get_recent_queries(limit=limit)
        return {"queries": queries}
    except Exception as e:
        logging.error(f"Error in /api/aiops/queries: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/aiops/latency")
async def aiops_latency_timeseries(
    limit: int = Query(default=50, ge=1),
    current_user: UserClaims = Depends(get_current_user),
):
    """Returns time-series latency breakdown (Embedding, Retrieval, LLM)."""
    try:
        data = metrics_store.get_latency_timeseries(limit=limit)
        return {"timeseries": data}
    except Exception as e:
        logging.error(f"Error in /api/aiops/latency: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


@app.get("/api/aiops/evaluations")
async def aiops_evaluation_timeseries(
    limit: int = Query(default=50, ge=1),
    current_user: UserClaims = Depends(get_current_user),
):
    """Returns time-series evaluation scores across relevance, groundedness, coherence, etc."""
    try:
        data = metrics_store.get_evaluation_timeseries(limit=limit)
        return {"timeseries": data}
    except Exception as e:
        logging.error(f"Error in /api/aiops/evaluations: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"error": str(e)})


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=settings.port)
