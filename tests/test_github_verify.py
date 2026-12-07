import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx

from backend.services import github_verify


def test_valid_url_extracts_username():
    assert asyncio.run(github_verify.extract_github_username("https://github.com/octocat")) == "octocat"
    assert asyncio.run(github_verify.extract_github_username("github.com/torvalds/linux")) == "torvalds"


def test_invalid_url_returns_none():
    assert asyncio.run(github_verify.extract_github_username("")) is None
    assert asyncio.run(github_verify.extract_github_username("https://linkedin.com/in/octocat")) is None
    assert asyncio.run(github_verify.verify_github_profile("https://example.com/no-github")) is None


def test_404_github_user_returns_none(monkeypatch):
    mock_resp = MagicMock()
    mock_resp.status_code = 404

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False
    mock_client.get.return_value = mock_resp

    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kwargs: mock_client)

    result = asyncio.run(github_verify.verify_github_profile("https://github.com/nonexistent-user-xyz"))
    assert result is None


def test_github_verify_endpoint_attaches_metadata(client, auth_headers_org_a, monkeypatch):
    from backend.services.db_service import db

    async def _seed():
        import uuid

        job_id = str(uuid.uuid4())
        await db.create_job(
            job_id=job_id,
            title="Full Stack Engineer",
            description="Python React",
            org_id="11111111-1111-4111-8111-111111111111",
        )
        cand = await db.add_candidate(
            {
                "job_id": job_id,
                "org_id": "11111111-1111-4111-8111-111111111111",
                "filename": "dev.pdf",
                "name": "Octo Dev",
                "parsed_text": "[Page 1]\nGitHub: https://github.com/octocat",
            }
        )
        return cand["id"]

    cand_id = asyncio.run(_seed())

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = [
        {"language": "Python", "stargazers_count": 12, "pushed_at": "2026-10-01T12:00:00Z"},
        {"language": "TypeScript", "stargazers_count": 8, "pushed_at": "2026-11-15T12:00:00Z"},
        {"language": "Python", "stargazers_count": 5, "pushed_at": "2026-09-01T12:00:00Z"},
    ]

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False
    mock_client.get.return_value = mock_resp

    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kwargs: mock_client)

    res = client.get(f"/api/candidates/{cand_id}/github-verify", headers=auth_headers_org_a)
    assert res.status_code == 200
    data = res.json()
    assert data["verified"] is True
    assert data["username"] == "octocat"
    assert data["repo_count"] == 3
    assert data["top_languages"] == ["Python", "TypeScript"]
    assert data["last_commit_date"] == "2026-11-15"
    assert data["stars_total"] == 25
