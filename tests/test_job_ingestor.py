import asyncio

from backend.services.db_service import db
from backend.services.job_ingestor import RawJob, compute_content_hash
from backend.workers import ingest_tasks


def test_content_hash_deterministic():
    h1 = compute_content_hash("Acme Corp", "Software Engineer", "Bangalore, India")
    h2 = compute_content_hash("  acme  corp ", "SOFTWARE engineer", "bangalore,  india ")
    h3 = compute_content_hash("Other Corp", "Software Engineer", "Bangalore, India")

    assert len(h1) == 32
    assert h1 == h2
    assert h1 != h3


def test_duplicate_hash_skipped(monkeypatch):
    dup_job_1 = RawJob(
        source="jsearch",
        external_id="ext-1",
        title="Backend Developer",
        company="TechCorp",
        location="Remote",
        is_remote=True,
        apply_url="https://example.com/apply/1",
        jd_text="Looking for a Python and FastAPI backend developer.",
        posted_at="2026-12-01T10:00:00Z",
    )
    dup_job_2 = RawJob(
        source="jsearch",
        external_id="ext-2",
        title="  backend developer ",
        company="TECHCORP",
        location="remote",
        is_remote=True,
        apply_url="https://example.com/apply/2",
        jd_text="Looking for a Python and FastAPI backend developer.",
        posted_at="2026-12-01T10:05:00Z",
    )

    async def fake_fetch(keywords: str, location: str, num_pages: int = 1):
        return [dup_job_1, dup_job_2]

    monkeypatch.setattr(ingest_tasks, "fetch_jsearch_jobs", fake_fetch)

    inserted_first = asyncio.run(ingest_tasks.ingest_single_query("backend", "remote", num_pages=1))
    inserted_second = asyncio.run(ingest_tasks.ingest_single_query("backend", "remote", num_pages=1))
    feed = asyncio.run(db.list_job_feed(limit=20, offset=0))

    assert inserted_first == 1
    assert inserted_second == 0
    assert feed["total"] == 1
    assert len(feed["items"]) == 1


def test_jd_criteria_stored_in_feed(monkeypatch):
    job = RawJob(
        source="jsearch",
        external_id="ext-3",
        title="Senior Data Engineer",
        company="DataWorks",
        location="Bengaluru, India",
        is_remote=False,
        apply_url="https://example.com/apply/3",
        jd_text=(
            "We are hiring a Senior Data Engineer with strong Python, PostgreSQL, "
            "Docker, and distributed systems experience."
        ),
        posted_at="2026-12-01T12:00:00Z",
    )

    async def fake_fetch(keywords: str, location: str, num_pages: int = 1):
        return [job]

    monkeypatch.setattr(ingest_tasks, "fetch_jsearch_jobs", fake_fetch)

    inserted = asyncio.run(ingest_tasks.ingest_single_query("data engineer", "India", num_pages=1))
    assert inserted == 1

    feed = asyncio.run(db.list_job_feed(limit=20, offset=0))
    assert feed["total"] == 1
    item = feed["items"][0]
    assert isinstance(item["criteria_json"], list)
    assert len(item["criteria_json"]) > 0
    assert isinstance(item["embedding"], list)
    assert len(item["embedding"]) > 0
