import asyncio
import uuid

from backend.services.db_service import db
from backend.services.job_ingestor import RawJob, compute_content_hash
from tests.conftest import USER_A_ID


def test_feed_jobs_list_and_filters(client):
    async def _seed():
        await db.insert_job_feed(
            RawJob(
                source="jsearch",
                external_id="j1",
                title="Python Backend Engineer",
                company="CloudScale",
                location="Bengaluru, India",
                is_remote=True,
                apply_url="https://example.com/j1",
                jd_text="Python FastAPI PostgreSQL",
                posted_at="2026-12-01T10:00:00Z",
            ),
            compute_content_hash("CloudScale", "Python Backend Engineer", "Bengaluru, India"),
            criteria=[],
            embedding=None,
        )
        await db.insert_job_feed(
            RawJob(
                source="jsearch",
                external_id="j2",
                title="Java Platform Engineer",
                company="FinCorp",
                location="Mumbai, India",
                is_remote=False,
                apply_url="https://example.com/j2",
                jd_text="Java Spring Boot Kafka",
                posted_at="2026-12-01T09:00:00Z",
            ),
            compute_content_hash("FinCorp", "Java Platform Engineer", "Mumbai, India"),
            criteria=[],
            embedding=None,
        )

    asyncio.run(_seed())

    all_res = client.get("/api/feed/jobs")
    assert all_res.status_code == 200
    assert all_res.json()["total"] == 2

    kw_res = client.get("/api/feed/jobs?keywords=Python")
    assert kw_res.status_code == 200
    assert kw_res.json()["total"] == 1
    assert kw_res.json()["items"][0]["title"] == "Python Backend Engineer"

    remote_res = client.get("/api/feed/jobs?is_remote=true")
    assert remote_res.status_code == 200
    assert remote_res.json()["total"] == 1

    loc_res = client.get("/api/feed/jobs?location=Mumbai")
    assert loc_res.status_code == 200
    assert loc_res.json()["total"] == 1
    assert loc_res.json()["items"][0]["company"] == "FinCorp"


def test_feed_endpoints_require_auth(client):
    assert client.get("/api/feed/alerts").status_code == 401
    assert (
        client.post(
            "/api/feed/alerts",
            json={"resume_id": str(uuid.uuid4()), "keywords": ["python"], "locations": ["India"]},
        ).status_code
        == 401
    )
    assert client.get(f"/api/feed/matches/{uuid.uuid4()}").status_code == 401


def test_feed_alerts_create_and_list(client, auth_headers_org_a):
    resume_id = str(uuid.uuid4())
    create_res = client.post(
        "/api/feed/alerts",
        json={
            "resume_id": resume_id,
            "keywords": ["python", "fastapi"],
            "locations": ["India", "Remote"],
            "min_score_threshold": 72,
            "is_active": True,
        },
        headers=auth_headers_org_a,
    )
    assert create_res.status_code == 200
    created = create_res.json()
    assert created["resume_id"] == resume_id
    assert created["keywords"] == ["python", "fastapi"]
    assert created["min_score_threshold"] == 72

    list_res = client.get("/api/feed/alerts", headers=auth_headers_org_a)
    assert list_res.status_code == 200
    body = list_res.json()
    assert body["total"] == 1
    assert body["alerts"][0]["id"] == created["id"]


def test_feed_matches_for_alert(client, auth_headers_org_a):
    resume_id = str(uuid.uuid4())

    async def _seed():
        alert = await db.create_or_update_alert(
            user_id=USER_A_ID,
            resume_id=resume_id,
            keywords=["python"],
            locations=["India"],
            min_score_threshold=68,
        )
        jf = await db.insert_job_feed(
            RawJob(
                source="jsearch",
                external_id="j-match-1",
                title="Senior Python Developer",
                company="MatchCorp",
                location="Bengaluru, India",
                is_remote=True,
                apply_url="https://example.com/match-1",
                jd_text="Python FastAPI PostgreSQL",
                posted_at="2026-12-01T11:00:00Z",
            ),
            compute_content_hash("MatchCorp", "Senior Python Developer", "Bengaluru, India"),
            criteria=[],
            embedding=None,
        )
        await db.save_job_match(
            alert["id"],
            resume_id,
            jf["id"],
            {"fit_score": 85, "summary": "Great fit", "gaps": "None"},
        )
        return alert["id"]

    alert_id = asyncio.run(_seed())
    res = client.get(f"/api/feed/matches/{alert_id}", headers=auth_headers_org_a)
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    assert body["matches"][0]["fit_score"] == 85
    assert body["matches"][0]["status"] == "matched"
    assert body["matches"][0]["job_title"] == "Senior Python Developer"
