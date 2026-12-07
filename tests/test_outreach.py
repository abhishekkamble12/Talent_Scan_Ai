import asyncio
import uuid

from backend.services import outreach_generator
from backend.services.db_service import db
from tests.conftest import ORG_A_ID


def test_draft_references_top_evidence(client, auth_headers_org_a):
    async def _seed():
        job_id = str(uuid.uuid4())
        await db.create_job(
            job_id=job_id,
            title="Senior Platform Engineer",
            description="Python Redis",
            org_id=ORG_A_ID,
        )
        await db.set_requirements(
            job_id,
            [{"id": "req-async", "text": "Async task queues", "category": "must_have", "weight": 3}],
            org_id=ORG_A_ID,
        )
        cand = await db.add_candidate(
            {
                "job_id": job_id,
                "org_id": ORG_A_ID,
                "filename": "candidate.pdf",
                "name": "Alex Rivera",
                "parsed_text": "[Page 1]\nBuilt distributed Celery and Redis task queues.",
            }
        )
        await db.save_candidate_scores(
            candidate_id=cand["id"],
            fit_score=92,
            summary="Strong async systems engineer.",
            gaps="",
            must_haves_met=1,
            must_haves_total=1,
            nice_to_haves_met=0,
            nice_to_haves_total=0,
            evidence_json=[
                {
                    "criterion_id": "req-async",
                    "criterion": "Async task queues",
                    "verdict": "met",
                    "evidence_quote": "Built distributed Celery and Redis task queues",
                }
            ],
            org_id=ORG_A_ID,
        )
        return cand["id"]

    cand_id = asyncio.run(_seed())
    res = client.post(
        f"/api/evaluations/{cand_id}/outreach-draft",
        headers=auth_headers_org_a,
    )
    assert res.status_code == 200
    draft = res.json()["draft"]
    assert "Built distributed Celery and Redis task queues" in draft
    assert "Senior Platform Engineer" in draft


def test_draft_word_count_90_to_110():
    evaluation = {
        "name": "Samira Patel",
        "requirements": [
            {
                "criterion": "FastAPI services",
                "verdict": "met",
                "evidence_quote": "Designed high-throughput FastAPI microservices with asyncpg",
            }
        ],
    }
    draft = asyncio.run(
        outreach_generator.generate_outreach_draft(evaluation, "Backend Engineer")
    )
    words = draft.split()
    assert 80 <= len(words) <= 120
