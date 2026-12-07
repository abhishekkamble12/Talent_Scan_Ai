"""
Async Demo Seeder for TalentScan AI (Cloud Services / pgvector)
================================================================
Populates sample candidate resumes and standard Job Description using the
Phase 1 async service layer (`db`, `storage_service`, `pdf_sanitizer`,
`index_resume_pages`, `create_job_with_requirements`, `score_candidate_against_job`)
with cloud storage and pgvector.

Usage:
    python seed_demo_data.py
"""

import asyncio
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.candidate_extractor import extract_profile_from_pages
from backend.core.config import settings
from backend.core.supabase_client import close_pool
from backend.job_service import create_job_with_requirements
from backend.rag_pipeline import index_resume_pages
from backend.scoring_service import score_candidate_against_job
from backend.services import pdf_sanitizer, storage_service
from backend.services.db_service import db

SAMPLE_PDFS_DIR = PROJECT_ROOT / "bot" / "data" / "pdfs"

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

SAMPLE_NAMES = {
    "Resume_1.pdf": "Aaryan Palve",
    "Resume_5.pdf": "Nidhish Wakodikar",
    "Resume_6.pdf": "Piyush Choudhari",
    "Resume_8.pdf": "Rushikesh Kulkarni",
    "Resume_9.pdf": "Yash Mhaskar",
    "Resume_10.pdf": "Uday Bhole",
}


async def main() -> None:
    print("=" * 60)
    print("      TALENTSCAN AI - INSTANT DEMO SEEDER")
    print("=" * 60)

    if not SAMPLE_PDFS_DIR.exists():
        print(f"[ERROR] Sample PDFs directory not found at: {SAMPLE_PDFS_DIR}")
        return

    sample_files = sorted(
        f.name for f in SAMPLE_PDFS_DIR.iterdir() if f.is_file() and f.suffix.lower() == ".pdf"
    )
    if not sample_files:
        print("[ERROR] No sample PDF files found in bot/data/pdfs/")
        return

    print(f"[1/5] Found {len(sample_files)} sample candidate resumes in bot/data/pdfs/.")

    print("[2/5] Provisioning demo workspace & organization...")
    demo_ctx = await db.ensure_user_and_org(
        supabase_auth_id="demo-seeder",
        email="demo@talentscan.ai",
        full_name="Demo Recruiter",
    )
    org_id = demo_ctx["org_id"]
    owner_id = demo_ctx["user_id"]

    print("[3/5] Initializing Job Workspace & Requirement Chips...")
    existing_jobs = await db.list_jobs(org_id=org_id)
    sample_job = next(
        (j for j in existing_jobs if "Full Stack Software Engineer" in j.get("title", "")),
        None,
    )
    if not sample_job:
        sample_job = await create_job_with_requirements(
            description=DEFAULT_SAMPLE_JD,
            title="Full Stack Software Engineer (React & Python)",
            org_id=org_id,
            owner_id=owner_id,
        )
    job_id = sample_job["id"]

    print("[4/5] Uploading PDFs to storage, registering candidates, and scoring...")
    existing_cands = await db.list_candidates_for_job(job_id, org_id=org_id)
    existing_by_filename = {c.get("filename"): c for c in existing_cands if c.get("filename")}

    api_key = settings.effective_api_key
    has_api_key = bool(api_key and "your_gemini_api_key_here" not in api_key.lower())

    for fname in sample_files:
        src = SAMPLE_PDFS_DIR / fname
        pdf_bytes = src.read_bytes()
        try:
            pages = pdf_sanitizer.extract_and_sanitize_pdf_bytes(pdf_bytes)
            profile = extract_profile_from_pages(fname, pages)
        except Exception:
            pages = [""]
            profile = {
                "candidate_name": SAMPLE_NAMES.get(fname, fname),
                "top_skills": "Python, React, FastAPI",
                "estimated_years_exp": 3.0,
                "education": "B.S. Computer Science",
                "summary": "",
            }

        cand_name = SAMPLE_NAMES.get(fname) or profile.get("candidate_name") or fname
        existing_cand = existing_by_filename.get(fname)

        if existing_cand:
            cand_id = existing_cand["id"]
            await db.update_candidate_name(cand_id, cand_name, org_id=org_id)
        else:
            storage_path = await storage_service.upload_pdf(pdf_bytes, org_id, fname)
            parsed_text = "\n\n".join(f"[Page {idx + 1}]\n{text}" for idx, text in enumerate(pages))
            cand_id = str(uuid.uuid4())
            await db.add_candidate(
                {
                    "id": cand_id,
                    "job_id": job_id,
                    "org_id": org_id,
                    "owner_id": owner_id,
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

        await score_candidate_against_job(cand_id, job_id, org_id=org_id)

        if has_api_key or settings.use_local_doubles:
            try:
                await index_resume_pages(
                    resume_id=cand_id,
                    filename=fname,
                    pages=pages,
                    org_id=org_id,
                )
            except Exception as vec_err:
                print(f"  -> Vector indexing notice for {fname}: {vec_err}")

    candidates = await db.list_candidates_for_job(job_id, org_id=org_id)
    for idx, c in enumerate(candidates):
        if idx in (0, 1):
            await db.update_candidate_status_notes(
                c["id"],
                org_id=org_id,
                status="shortlisted",
                notes="Top tier match on Must-Haves.",
            )
        elif idx in (2, 3):
            await db.update_candidate_status_notes(
                c["id"],
                org_id=org_id,
                status="maybe",
                notes="Strong foundations, review gaps in interview.",
            )

    if has_api_key or settings.use_local_doubles:
        print("[5/5] Indexed resume chunks into pgvector store.")
    else:
        print("[5/5] Skipped remote vector embedding (No API key set).")

    candidates = await db.list_candidates_for_job(job_id, org_id=org_id)
    print("\n" + "=" * 60)
    print("SUCCESS: 1-Click Demo data is fully prepared and pre-screened!")
    print(f"Job: {sample_job['title']}")
    print(f"Candidates Indexed: {len(candidates)}")
    for c in candidates:
        print(
            f" • {c.get('name')}: Fit {c.get('fit_score')}% | "
            f"Must-Haves: {c.get('must_haves_met')}/{c.get('must_haves_total')} | "
            f"Status: {c.get('status', 'new').upper()}"
        )
    print("=" * 60)
    print("\nLaunch the application with: .\\start_project.bat\n")
    await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
