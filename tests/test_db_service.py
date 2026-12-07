"""
Async Database Service Tests (Task 1.3)
=======================================
Verifies job/criteria mapping, org_id scoping, cross-tenant isolation,
evaluation evidence/citation preservation, public share sanitization, and
graceful handling of malformed/non-UUID IDs.
"""

from __future__ import annotations

import asyncio
import uuid

from backend.services.db_service import db


def test_create_and_get_job(org_a_id: str):
    """create_job + set_requirements maps job_criteria into job['requirements'] with weights."""
    async def _run():
        job_id = str(uuid.uuid4())
        created = await db.create_job(
            job_id=job_id,
            title="Staff Python Engineer",
            description="Build async FastAPI and PostgreSQL platforms.",
            org_id=org_a_id,
        )
        assert created["id"] == job_id
        assert created["org_id"] == org_a_id
        assert created["requirements"] == []

        req_must_id = str(uuid.uuid4())
        req_nice_id = str(uuid.uuid4())
        saved = await db.set_requirements(
            job_id,
            [
                {"id": req_must_id, "text": "5+ years Python & FastAPI", "category": "must_have", "sort_order": 0},
                {"id": req_nice_id, "text": "pgvector search tuning", "category": "nice_to_have", "sort_order": 1},
            ],
            org_id=org_a_id,
        )
        assert len(saved) == 2
        assert saved[0]["weight"] == 0.75
        assert saved[1]["weight"] == 0.25

        fetched = await db.get_job(job_id, org_id=org_a_id)
        assert fetched is not None
        assert fetched["title"] == "Staff Python Engineer"
        assert [r["id"] for r in fetched["requirements"]] == [req_must_id, req_nice_id]
        assert fetched["requirements"][0]["text"] == "5+ years Python & FastAPI"
        assert fetched["requirements"][1]["category"] == "nice_to_have"

    asyncio.run(_run())


def test_add_candidate_has_org_id(org_a_id: str):
    """add_candidate persists org_id, file_url, parsed_text, and initial stage_history."""
    async def _run():
        job_id = str(uuid.uuid4())
        await db.create_job(job_id, "Backend Role", "Python + SQL", org_id=org_a_id)

        cand_id = str(uuid.uuid4())
        cand = await db.add_candidate(
            {
                "id": cand_id,
                "job_id": job_id,
                "org_id": org_a_id,
                "filename": "alice_cv.pdf",
                "file_url": f"{org_a_id}/obj/alice_cv.pdf",
                "parsed_text": "[Page 1]\nAlice Smith\nPython & PostgreSQL",
                "name": "Alice Smith",
                "skills": "Python, PostgreSQL",
                "years_exp": 6.0,
            }
        )
        assert cand["id"] == cand_id
        assert cand["org_id"] == org_a_id
        assert cand["file_url"] == f"{org_a_id}/obj/alice_cv.pdf"
        assert "[Page 1]" in cand["parsed_text"]

    asyncio.run(_run())


def test_list_candidates_scoped_to_org(org_a_id: str, org_b_id: str):
    """list_candidates_for_job and list_candidates_for_org only return the caller org's data."""
    async def _run():
        job_a = str(uuid.uuid4())
        job_b = str(uuid.uuid4())
        await db.create_job(job_a, "Org A Job", "Python", org_id=org_a_id)
        await db.create_job(job_b, "Org B Job", "Go", org_id=org_b_id)

        c_a = str(uuid.uuid4())
        c_b = str(uuid.uuid4())
        await db.add_candidate(
            {
                "id": c_a,
                "job_id": job_a,
                "org_id": org_a_id,
                "filename": "org_a_cand.pdf",
                "name": "Org A Candidate",
                "skills": "Python, FastAPI",
                "years_exp": 4.0,
                "status": "shortlisted",
                "fit_score": 88,
            }
        )
        await db.add_candidate(
            {
                "id": c_b,
                "job_id": job_b,
                "org_id": org_b_id,
                "filename": "org_b_cand.pdf",
                "name": "Org B Candidate",
                "skills": "Go, Kubernetes",
                "years_exp": 5.0,
                "status": "shortlisted",
                "fit_score": 91,
            }
        )

        job_a_cands = await db.list_candidates_for_job(job_a, org_id=org_a_id)
        assert [c["id"] for c in job_a_cands] == [c_a]

        org_a_pool = await db.list_candidates_for_org(org_a_id)
        assert [c["id"] for c in org_a_pool] == [c_a]
        # Verify CandidatePool.jsx compatibility aliases
        assert org_a_pool[0]["candidate_name"] == "Org A Candidate"
        assert org_a_pool[0]["top_skills"] == "Python, FastAPI"
        assert org_a_pool[0]["estimated_years_exp"] == 4.0

        org_b_pool = await db.list_candidates_for_org(org_b_id)
        assert [c["id"] for c in org_b_pool] == [c_b]

    asyncio.run(_run())


def test_cross_tenant_isolation(org_a_id: str, org_b_id: str):
    """Org B cannot read, modify, or delete Org A's jobs or candidates."""
    async def _run():
        job_a = str(uuid.uuid4())
        await db.create_job(job_a, "Confidential Role", "Top secret JD", org_id=org_a_id)
        cand_a = str(uuid.uuid4())
        await db.add_candidate(
            {
                "id": cand_a,
                "job_id": job_a,
                "org_id": org_a_id,
                "filename": "secret.pdf",
                "name": "Secret Candidate",
            }
        )

        assert await db.get_job(job_a, org_id=org_b_id) is None
        assert await db.update_job(job_a, org_id=org_b_id, title="Hijacked") is None
        assert await db.delete_job(job_a, org_id=org_b_id) is False
        assert await db.set_requirements(job_a, [{"text": "Hacked"}], org_id=org_b_id) == []
        assert await db.get_candidate(cand_a, org_id=org_b_id) is None
        assert await db.list_candidates_for_job(job_a, org_id=org_b_id) == []
        assert await db.update_candidate_status_notes(cand_a, org_id=org_b_id, status="rejected") is None
        assert await db.delete_candidate(cand_a, org_id=org_b_id) is None
        assert "error" in await db.get_job_analytics(job_a, org_id=org_b_id)
        assert "error" in await db.get_comparison_matrix(job_a, [cand_a], org_id=org_b_id)

        # Org A records remain completely untouched
        still_there = await db.get_job(job_a, org_id=org_a_id)
        assert still_there is not None and still_there["title"] == "Confidential Role"
        assert await db.get_candidate(cand_a, org_id=org_a_id) is not None

    asyncio.run(_run())


def test_save_candidate_scores_preserves_citations(org_a_id: str):
    """save_candidate_scores preserves evidence_quote, page_number, and breakdown across upserts."""
    async def _run():
        job_id = str(uuid.uuid4())
        await db.create_job(job_id, "ML Engineer", "PyTorch + pgvector", org_id=org_a_id)
        req_id = str(uuid.uuid4())
        await db.set_requirements(
            job_id,
            [{"id": req_id, "text": "PyTorch model deployment", "category": "must_have", "sort_order": 0}],
            org_id=org_a_id,
        )

        cand_id = str(uuid.uuid4())
        await db.add_candidate(
            {
                "id": cand_id,
                "job_id": job_id,
                "org_id": org_a_id,
                "filename": "ml_cand.pdf",
                "name": "Maya Lin",
            }
        )

        evidence = [
            {
                "requirement_id": req_id,
                "verdict": "met",
                "evidence_quote": "Deployed PyTorch inference pipelines serving 2k QPS.",
                "page_number": 2,
                "confidence": "high",
                "reasoning": "Direct production PyTorch deployment cited on page 2.",
            }
        ]
        await db.save_candidate_scores(
            candidate_id=cand_id,
            fit_score=92,
            summary="Strong PyTorch deployment experience.",
            gaps="None",
            must_haves_met=1,
            must_haves_total=1,
            nice_to_haves_met=0,
            nice_to_haves_total=0,
            evidence_json=evidence,
            interview_questions=["How did you benchmark PyTorch latency?"],
            risk_flags=[{"type": "tenure", "description": "Short contract in 2023", "severity": "low"}],
            org_id=org_a_id,
        )

        cand = await db.get_candidate(cand_id, org_id=org_a_id)
        assert cand is not None
        assert cand["fit_score"] == 92
        assert len(cand["requirements"]) == 1
        req_score = cand["requirements"][0]
        assert req_score["requirement_id"] == req_id
        assert req_score["requirement_text"] == "PyTorch model deployment"
        assert req_score["evidence_quote"] == "Deployed PyTorch inference pipelines serving 2k QPS."
        assert req_score["page_number"] == 2
        assert req_score["verdict"] == "met"
        assert cand["interview_questions"] == ["How did you benchmark PyTorch latency?"]

        listed = await db.list_candidates_for_job(job_id, org_id=org_a_id)
        assert len(listed) == 1
        assert listed[0]["score_breakdown"][0]["verdict"] == "met"
        assert listed[0]["score_breakdown"][0]["text"] == "PyTorch model deployment"

        # Re-scoring upserts cleanly without duplicating evaluation rows
        await db.save_candidate_scores(
            candidate_id=cand_id,
            fit_score=95,
            summary="Updated score.",
            gaps="",
            must_haves_met=1,
            must_haves_total=1,
            nice_to_haves_met=0,
            nice_to_haves_total=0,
            evidence_json=evidence,
            org_id=org_a_id,
        )
        refreshed = await db.get_candidate(cand_id, org_id=org_a_id)
        assert refreshed is not None and refreshed["fit_score"] == 95

    asyncio.run(_run())


def test_public_share_strips_notes(org_a_id: str):
    """get_candidate_by_share_token omits private recruiter notes and honors revocation."""
    async def _run():
        job_id = str(uuid.uuid4())
        await db.create_job(job_id, "Data Engineer", "SQL + Airflow", org_id=org_a_id)
        cand_id = str(uuid.uuid4())
        await db.add_candidate(
            {
                "id": cand_id,
                "job_id": job_id,
                "org_id": org_a_id,
                "filename": "data_cand.pdf",
                "name": "Priya Nair",
                "notes": "PRIVATE: Comp expectation $165k; check references.",
            }
        )

        share = await db.create_or_get_share_token(cand_id, org_id=org_a_id)
        token = share["share_token"]
        assert share["share_enabled"] is True

        public_card = await db.get_candidate_by_share_token(token)
        assert public_card is not None
        assert public_card["is_public_share"] is True
        assert public_card["job_title"] == "Data Engineer"
        assert "notes" not in public_card
        assert "recruiter_notes" not in public_card
        assert "PRIVATE" not in str(public_card)

        assert await db.disable_share_token(cand_id, org_id=org_a_id) is True
        assert await db.get_candidate_by_share_token(token) is None

    asyncio.run(_run())


def test_non_uuid_inputs_handled_cleanly(org_a_id: str):
    """Malformed/non-UUID identifiers never raise ValueError and fail cleanly."""
    async def _run():
        bad_id = "not-a-valid-uuid"
        assert await db.get_job(bad_id, org_id=org_a_id) is None
        assert await db.get_job(str(uuid.uuid4()), org_id=bad_id) is None
        assert await db.update_job(bad_id, org_id=org_a_id, title="X") is None
        assert await db.delete_job(bad_id, org_id=org_a_id) is False
        assert await db.set_requirements(bad_id, [{"text": "Python"}], org_id=org_a_id) == []
        assert await db.get_candidate(bad_id, org_id=org_a_id) is None
        assert await db.list_candidates_for_job(bad_id, org_id=org_a_id) == []
        assert await db.list_candidates_for_org(bad_id) == []
        assert await db.update_candidate_status_notes(bad_id, org_id=org_a_id, status="maybe") is None
        assert await db.update_candidate_name(bad_id, "Test", org_id=org_a_id) is None
        assert await db.delete_candidate(bad_id, org_id=org_a_id) is None
        assert await db.disable_share_token(bad_id, org_id=org_a_id) is False
        assert "error" in await db.get_job_analytics(bad_id, org_id=org_a_id)
        assert "error" in await db.get_comparison_matrix(bad_id, [bad_id], org_id=org_a_id)
        assert await db.reset_org_data(bad_id) == []

    asyncio.run(_run())


def test_invalid_candidate_status_rejected(client, auth_headers_org_a, org_a_id: str):
    """Invalid status values are rejected at both DB layer (ValueError) and PATCH endpoint (422)."""
    import pytest

    async def _run():
        job_id = str(uuid.uuid4())
        await db.create_job(job_id, "Backend Role", "Python + SQL", org_id=org_a_id)
        cand_id = str(uuid.uuid4())
        await db.add_candidate(
            {
                "id": cand_id,
                "job_id": job_id,
                "org_id": org_a_id,
                "filename": "status_check.pdf",
                "name": "Status Check",
            }
        )
        with pytest.raises(ValueError, match="Invalid candidate status"):
            await db.update_candidate_status_notes(
                cand_id,
                org_id=org_a_id,
                status="bogus_invalid_stage",
            )
        return cand_id

    cand_id = asyncio.run(_run())
    res = client.patch(
        f"/api/candidates/{cand_id}",
        headers=auth_headers_org_a,
        json={"status": "bogus_invalid_stage"},
    )
    assert res.status_code == 422

