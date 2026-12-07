"""
JWT Authentication & Multi-Tenant Authorization Tests (Task 1.4)
================================================================
Verifies 401 enforcement on missing/expired/tampered JWTs, UserClaims +
auto-provisioning, cross-organization isolation across all job/candidate/RAG
endpoints, AIOps auth protection, and public share exemption.
"""

from __future__ import annotations

import asyncio
import io
import uuid

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from backend.core.security import get_current_user
from tests.conftest import ORG_A_ID, ORG_B_ID, make_test_jwt


def test_no_token_returns_401(client):
    """Protected routes reject unauthenticated requests with 401."""
    protected_calls = [
        ("GET", "/api/auth/me"),
        ("GET", "/api/jobs"),
        ("POST", "/api/jobs"),
        ("GET", "/api/candidates"),
        ("POST", "/api/predict"),
        ("POST", "/api/predict/stream"),
        ("POST", "/api/load-sample"),
        ("POST", "/api/reset"),
        ("GET", "/api/aiops/dashboard"),
    ]
    for method, path in protected_calls:
        res = client.request(method, path)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code} instead of 401"


def test_expired_jwt_returns_401(client):
    """Expired HS256 JWTs are rejected with 401."""
    expired_token = make_test_jwt(
        user_id="expired-user",
        org_id=ORG_A_ID,
        exp_offset=-120,
    )
    res = client.get("/api/jobs", headers={"Authorization": f"Bearer {expired_token}"})
    assert res.status_code == 401


def test_invalid_signature_returns_401(client):
    """Tokens signed with wrong secrets, wrong audience, or malformed strings return 401."""
    bad_sig_token = make_test_jwt(
        user_id="attacker",
        org_id=ORG_A_ID,
        secret="wrong-secret-key-0000000000000000",
    )
    assert client.get("/api/jobs", headers={"Authorization": f"Bearer {bad_sig_token}"}).status_code == 401

    wrong_aud_token = make_test_jwt(
        user_id="attacker",
        org_id=ORG_A_ID,
        aud="anon",
    )
    assert client.get("/api/jobs", headers={"Authorization": f"Bearer {wrong_aud_token}"}).status_code == 401

    assert client.get("/api/jobs", headers={"Authorization": "Bearer not.a.jwt"}).status_code == 401


def test_valid_jwt_extracts_user_claims():
    """get_current_user extracts claims and auto-provisions user + personal org when org_id is absent."""
    async def _run():
        token = make_test_jwt(
            user_id="fresh-oauth-sub-123",
            org_id=None,
            email="new.recruiter@acme.test",
            role="recruiter",
        )
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        claims = await get_current_user(creds)
        assert claims.user_id == "fresh-oauth-sub-123"
        assert claims.email == "new.recruiter@acme.test"
        assert claims.role == "recruiter"
        assert claims.db_user_id is not None
        assert claims.org_id is not None
        uuid.UUID(claims.db_user_id)
        uuid.UUID(claims.org_id)

        # Repeated calls resolve to the exact same provisioned user & org
        claims_again = await get_current_user(creds)
        assert claims_again.db_user_id == claims.db_user_id
        assert claims_again.org_id == claims.org_id

        # Missing creds raises 401
        try:
            await get_current_user(None)
            assert False, "Expected HTTPException(401)"
        except HTTPException as exc:
            assert exc.status_code == 401

    asyncio.run(_run())


def test_auth_me_endpoint(client, auth_headers_org_a, org_a_id: str):
    """GET /api/auth/me returns authenticated UserClaims with resolved org_id."""
    res = client.get("/api/auth/me", headers=auth_headers_org_a)
    assert res.status_code == 200
    data = res.json()
    assert data["org_id"] == org_a_id
    assert data["email"] == "recruiter-a@org-a.test"
    assert data["role"] == "recruiter"
    assert data["db_user_id"]


def test_cross_org_job_access_blocked(client, auth_headers_org_a, auth_headers_org_b):
    """Org B cannot read, edit, upload to, screen, compare, export, or delete Org A's job."""
    create_res = client.post(
        "/api/jobs",
        headers=auth_headers_org_a,
        json={"title": "Org A Private Job", "description": "Must have Python and FastAPI."},
    )
    assert create_res.status_code == 200
    job_id = create_res.json()["id"]

    # Org B lists jobs -> empty
    list_b = client.get("/api/jobs", headers=auth_headers_org_b)
    assert list_b.status_code == 200
    assert all(j["id"] != job_id for j in list_b.json()["jobs"])

    # Org B direct job operations -> 404
    assert client.get(f"/api/jobs/{job_id}", headers=auth_headers_org_b).status_code in (403, 404)
    assert (
        client.patch(f"/api/jobs/{job_id}", headers=auth_headers_org_b, json={"title": "Pwned"}).status_code
        in (403, 404)
    )
    assert (
        client.patch(
            f"/api/jobs/{job_id}/requirements",
            headers=auth_headers_org_b,
            json={"requirements": [{"text": "Hack", "category": "must_have", "sort_order": 0}]},
        ).status_code
        in (403, 404)
    )
    assert client.delete(f"/api/jobs/{job_id}", headers=auth_headers_org_b).status_code in (403, 404)
    assert client.get(f"/api/jobs/{job_id}/candidates", headers=auth_headers_org_b).status_code in (403, 404)
    assert client.get(f"/api/jobs/{job_id}/analytics", headers=auth_headers_org_b).status_code in (403, 404)
    assert client.get(f"/api/jobs/{job_id}/export", headers=auth_headers_org_b).status_code in (403, 404)
    assert (
        client.post(
            f"/api/jobs/{job_id}/compare",
            headers=auth_headers_org_b,
            json={"candidate_ids": [str(uuid.uuid4())]},
        ).status_code
        in (403, 404)
    )
    assert client.post(f"/api/jobs/{job_id}/screen", headers=auth_headers_org_b).status_code in (403, 404)

    pdf_bytes = b"%PDF-1.4\n%%EOF"
    up_b = client.post(
        f"/api/jobs/{job_id}/candidates",
        headers=auth_headers_org_b,
        files=[("resumes", ("intruder.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
    )
    assert up_b.status_code in (403, 404)

    # Org A still owns the intact job
    assert client.get(f"/api/jobs/{job_id}", headers=auth_headers_org_a).status_code == 200


def test_cross_org_candidate_and_predict_blocked(client, auth_headers_org_a, auth_headers_org_b):
    """Org B is blocked from reading/modifying Org A candidates or querying Org A job_id in RAG."""
    job_res = client.post(
        "/api/jobs",
        headers=auth_headers_org_a,
        json={"title": "Security Role", "description": "Must have Kubernetes and Python."},
    )
    job_id = job_res.json()["id"]

    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"
    up_res = client.post(
        f"/api/jobs/{job_id}/candidates",
        headers=auth_headers_org_a,
        files=[("resumes", ("org_a_resume.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
    )
    assert up_res.status_code == 200
    cand_id = up_res.json()["uploaded"][0]["id"]

    # Org B candidate pool does not contain Org A's candidate
    pool_b = client.get("/api/candidates", headers=auth_headers_org_b)
    assert pool_b.status_code == 200
    assert pool_b.json()["total"] == 0

    # Org B candidate endpoints return 404/403
    assert client.get(f"/api/candidates/{cand_id}", headers=auth_headers_org_b).status_code in (403, 404)
    assert client.get(f"/api/candidates/{cand_id}/pdf-url", headers=auth_headers_org_b).status_code in (403, 404)
    assert (
        client.patch(
            f"/api/candidates/{cand_id}",
            headers=auth_headers_org_b,
            json={"status": "rejected"},
        ).status_code
        in (403, 404)
    )
    assert client.delete(f"/api/candidates/{cand_id}", headers=auth_headers_org_b).status_code in (403, 404)
    assert client.post(f"/api/candidates/{cand_id}/share", headers=auth_headers_org_b).status_code in (403, 404)
    assert client.delete(f"/api/candidates/{cand_id}/share", headers=auth_headers_org_b).status_code in (403, 404)
    assert client.get(f"/api/candidates/{cand_id}/upskilling", headers=auth_headers_org_b).status_code in (403, 404)

    # Org B RAG predict referencing Org A's job_id is blocked
    pred_b = client.post(
        "/api/predict",
        headers=auth_headers_org_b,
        json={"question": "Summarize candidates", "job_id": job_id},
    )
    assert pred_b.status_code in (403, 404)

    stream_b = client.post(
        "/api/predict/stream",
        headers=auth_headers_org_b,
        json={"question": "Summarize candidates", "job_id": job_id},
    )
    assert stream_b.status_code in (403, 404)


def test_aiops_requires_auth(client, auth_headers_org_a):
    """All /api/aiops/* routes require authentication."""
    endpoints = [
        "/api/aiops/dashboard",
        "/api/aiops/queries",
        "/api/aiops/latency",
        "/api/aiops/evaluations",
    ]
    for path in endpoints:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=auth_headers_org_a).status_code == 200


def test_public_share_requires_no_auth(client, auth_headers_org_a):
    """GET /api/public/share/{token} works without auth and omits private recruiter notes."""
    job = client.post(
        "/api/jobs",
        headers=auth_headers_org_a,
        json={"title": "Public Share Role", "description": "Must have Python."},
    ).json()

    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"
    up = client.post(
        f"/api/jobs/{job['id']}/candidates",
        headers=auth_headers_org_a,
        files=[("resumes", ("public_cand.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
    ).json()
    cand_id = up["uploaded"][0]["id"]

    client.patch(
        f"/api/candidates/{cand_id}",
        headers=auth_headers_org_a,
        json={"status": "shortlisted", "notes": "INTERNAL ONLY: Offer $150k"},
    )
    token = client.post(f"/api/candidates/{cand_id}/share", headers=auth_headers_org_a).json()["share_token"]

    # Unauthenticated request succeeds and strips notes
    public_res = client.get(f"/api/public/share/{token}")
    assert public_res.status_code == 200
    card = public_res.json()
    assert card["is_public_share"] is True
    assert "notes" not in card
    assert "INTERNAL ONLY" not in str(card)
