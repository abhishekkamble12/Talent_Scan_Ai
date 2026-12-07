import asyncio
import uuid

from backend.services import job_matcher
from backend.services.db_service import db
from backend.services.job_ingestor import RawJob, compute_content_hash


def _make_raw_job(idx: int, title: str = "Python Engineer") -> RawJob:
    return RawJob(
        source="jsearch",
        external_id=f"job-{idx}",
        title=f"{title} {idx}",
        company=f"Company {idx}",
        location="Remote",
        is_remote=True,
        apply_url=f"https://example.com/jobs/{idx}",
        jd_text="We need Python, FastAPI, and PostgreSQL skills.",
        posted_at="2026-12-01T10:00:00Z",
    )


def test_stage1_distance_threshold():
    async def _run():
        close_job = await db.insert_job_feed(
            _make_raw_job(1, "Close Match"),
            compute_content_hash("Company 1", "Close Match 1", "Remote"),
            criteria=[{"id": "req-1", "text": "Python", "category": "must_have", "weight": 3}],
            embedding=[1.0, 0.0, 0.0],
        )
        far_job = await db.insert_job_feed(
            _make_raw_job(2, "Far Match"),
            compute_content_hash("Company 2", "Far Match 2", "Remote"),
            criteria=[{"id": "req-1", "text": "Java", "category": "must_have", "weight": 3}],
            embedding=[0.0, 1.0, 0.0],
        )
        matched_ids = await job_matcher.stage1_vector_prefilter([1.0, 0.0, 0.0], limit=50)
        return close_job["id"], far_job["id"], matched_ids

    close_id, far_id, matched_ids = asyncio.run(_run())
    assert close_id in matched_ids
    assert far_id not in matched_ids


def test_stage2_runs_max_10(monkeypatch):
    user_id = str(uuid.uuid4())
    org_id = str(uuid.uuid4())
    job_id = str(uuid.uuid4())

    async def _seed():
        await db.create_job(
            job_id=job_id,
            title="Seed Resume Workspace",
            description="Python",
            org_id=org_id,
            owner_id=user_id,
        )
        cand = await db.add_candidate(
            {
                "job_id": job_id,
                "org_id": org_id,
                "name": "Alice",
                "filename": "alice.pdf",
                "parsed_text": "Experienced Python FastAPI PostgreSQL backend engineer.",
            }
        )
        alert = await db.create_or_update_alert(
            user_id=user_id,
            resume_id=cand["id"],
            keywords=["python"],
            locations=["remote"],
            min_score_threshold=68,
        )
        return cand, alert

    cand, alert = asyncio.run(_seed())
    fake_ids = [str(uuid.uuid4()) for _ in range(15)]

    async def fake_prefilter(resume_embedding, limit: int = 50):
        return fake_ids

    call_count = 0

    async def fake_score(resume_id: str, job_feed_id: str, alert_dict: dict):
        nonlocal call_count
        call_count += 1
        return {"id": str(uuid.uuid4()), "job_feed_id": job_feed_id, "fit_score": 82, "status": "matched"}

    monkeypatch.setattr(job_matcher, "stage1_vector_prefilter", fake_prefilter)
    monkeypatch.setattr(job_matcher, "score_feed_job_against_resume", fake_score)

    matches = asyncio.run(job_matcher.run_matching_for_alert({**alert, "org_id": org_id}))
    assert call_count == 10
    assert len(matches) == 10


def test_low_score_match_not_saved(monkeypatch):
    user_id = str(uuid.uuid4())
    org_id = str(uuid.uuid4())
    job_id = str(uuid.uuid4())

    async def _seed():
        await db.create_job(
            job_id=job_id,
            title="Seed Workspace",
            description="Python",
            org_id=org_id,
            owner_id=user_id,
        )
        cand = await db.add_candidate(
            {
                "job_id": job_id,
                "org_id": org_id,
                "name": "Bob",
                "filename": "bob.pdf",
                "parsed_text": "Junior frontend developer.",
            }
        )
        jf = await db.insert_job_feed(
            _make_raw_job(3, "Staff Rust Engineer"),
            compute_content_hash("Company 3", "Staff Rust Engineer 3", "Remote"),
            criteria=[{"id": "req-1", "text": "Rust", "category": "must_have", "weight": 3}],
            embedding=[0.5, 0.5, 0.0],
        )
        alert = await db.create_or_update_alert(
            user_id=user_id,
            resume_id=cand["id"],
            keywords=["rust"],
            locations=["remote"],
            min_score_threshold=70,
        )
        return cand, jf, alert

    cand, jf, alert = asyncio.run(_seed())

    async def fake_score_candidate(resume_id: str, temp_job_id: str, org_id: str = None):
        return {
            "fit_score": 40,
            "summary": "Low alignment",
            "gaps": "Missing Rust experience",
        }

    monkeypatch.setattr(job_matcher, "score_candidate_against_job", fake_score_candidate)

    result = asyncio.run(
        job_matcher.score_feed_job_against_resume(cand["id"], jf["id"], {**alert, "org_id": org_id})
    )
    saved = asyncio.run(db.list_matches_for_alert(alert["id"], user_id))

    assert result is None
    assert saved == []


def test_matched_status_set_on_evaluation(monkeypatch):
    user_id = str(uuid.uuid4())
    org_id = str(uuid.uuid4())
    job_id = str(uuid.uuid4())

    async def _seed():
        await db.create_job(
            job_id=job_id,
            title="Seed Workspace",
            description="Python",
            org_id=org_id,
            owner_id=user_id,
        )
        cand = await db.add_candidate(
            {
                "job_id": job_id,
                "org_id": org_id,
                "name": "Carol",
                "filename": "carol.pdf",
                "parsed_text": "Senior Python FastAPI PostgreSQL engineer.",
            }
        )
        jf = await db.insert_job_feed(
            _make_raw_job(4, "Senior Python Engineer"),
            compute_content_hash("Company 4", "Senior Python Engineer 4", "Remote"),
            criteria=[{"id": "req-1", "text": "Python", "category": "must_have", "weight": 3}],
            embedding=[1.0, 0.0, 0.0],
        )
        alert = await db.create_or_update_alert(
            user_id=user_id,
            resume_id=cand["id"],
            keywords=["python"],
            locations=["remote"],
            min_score_threshold=68,
        )
        return cand, jf, alert

    cand, jf, alert = asyncio.run(_seed())

    async def fake_score_candidate(resume_id: str, temp_job_id: str, org_id: str = None):
        return {
            "fit_score": 88,
            "summary": "Strong Python FastAPI match",
            "gaps": "None",
        }

    monkeypatch.setattr(job_matcher, "score_candidate_against_job", fake_score_candidate)

    match = asyncio.run(
        job_matcher.score_feed_job_against_resume(cand["id"], jf["id"], {**alert, "org_id": org_id})
    )
    saved = asyncio.run(db.list_matches_for_alert(alert["id"], user_id))

    assert match is not None
    assert match["status"] == "matched"
    assert match["fit_score"] == 88
    assert len(saved) == 1
    assert saved[0]["status"] == "matched"
