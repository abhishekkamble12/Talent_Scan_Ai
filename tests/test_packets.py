import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from backend.services.db_service import db
from tests.conftest import ORG_A_ID


def _seed_job_and_candidates(count: int = 4):
    async def _seed():
        job_id = str(uuid.uuid4())
        await db.create_job(
            job_id=job_id,
            title="Staff Backend Engineer",
            description="Python FastAPI PostgreSQL",
            org_id=ORG_A_ID,
        )
        candidate_ids = []
        for i in range(count):
            cand = await db.add_candidate(
                {
                    "job_id": job_id,
                    "org_id": ORG_A_ID,
                    "filename": f"shortlist_{i}.pdf",
                    "name": f"Candidate {i}",
                    "fit_score": 90 - i * 5,
                    "summary": f"Strong backend engineer #{i}",
                    "notes": f"SECRET INTERNAL RECRUITER NOTE {i}: salary ask $200k",
                    "skills": ["Python", "FastAPI"],
                    "years_exp": 6,
                    "education": "B.S. Computer Science",
                }
            )
            candidate_ids.append(cand["id"])
        return job_id, candidate_ids

    return asyncio.run(_seed())


def test_packet_strips_recruiter_notes(client, auth_headers_org_a):
    job_id, candidate_ids = _seed_job_and_candidates(2)

    res = client.post(
        "/api/packets",
        json={"job_id": job_id, "candidate_ids": candidate_ids},
        headers=auth_headers_org_a,
    )
    assert res.status_code == 200
    token = res.json()["share_token"]

    pub = client.get(f"/api/packets/{token}")
    assert pub.status_code == 200
    candidates = pub.json()["packet_json"]["candidates"]
    assert len(candidates) == 2
    for cand in candidates:
        assert "notes" not in cand
        assert "SECRET INTERNAL" not in str(cand)


def test_packet_max_3_candidates(client, auth_headers_org_a):
    job_id, candidate_ids = _seed_job_and_candidates(5)

    res = client.post(
        "/api/packets",
        json={"job_id": job_id, "candidate_ids": candidate_ids},
        headers=auth_headers_org_a,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["candidate_count"] == 3

    pub = client.get(f"/api/packets/{body['share_token']}")
    assert pub.status_code == 200
    assert len(pub.json()["packet_json"]["candidates"]) == 3


def test_expired_token_returns_404(client):
    async def _seed_expired():
        job_id = str(uuid.uuid4())
        await db.create_job(
            job_id=job_id,
            title="Expired Role",
            description="Python",
            org_id=ORG_A_ID,
        )
        await db.create_hiring_packet(
            job_id=job_id,
            org_id=ORG_A_ID,
            candidate_ids=[],
            packet_json={"job_id": job_id, "job_title": "Expired Role", "candidates": []},
            token="expired-token-123",
            expires_at=datetime.now(timezone.utc) - timedelta(days=1),
        )

    asyncio.run(_seed_expired())

    res = client.get("/api/packets/expired-token-123")
    assert res.status_code == 404


def test_public_access_no_auth(client, auth_headers_org_a):
    job_id, candidate_ids = _seed_job_and_candidates(1)

    res = client.post(
        "/api/packets",
        json={"job_id": job_id, "candidate_ids": candidate_ids},
        headers=auth_headers_org_a,
    )
    assert res.status_code == 200
    token = res.json()["share_token"]

    # Fetch without Authorization header
    pub = client.get(f"/api/packets/{token}")
    assert pub.status_code == 200
    assert pub.json()["packet_json"]["job_title"] == "Staff Backend Engineer"
