from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.api import interviews


def test_create_session_returns_user_token(client, auth_headers_org_a):
    problems_res = client.get("/api/problems", headers=auth_headers_org_a)
    assert problems_res.status_code == 200
    problems = problems_res.json()["problems"]
    assert len(problems) >= 1
    problem_id = problems[0]["id"]

    res = client.post(
        "/api/interviews",
        json={"problem_id": problem_id},
        headers=auth_headers_org_a,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["session_id"]
    assert body["room_name"] == f"interview-{body['session_id']}"
    assert isinstance(body["token"], str) and len(body["token"].split(".")) == 3
    assert body["session"]["problem_id"] == problem_id


def test_end_session_dispatches_scorecard_task(client, auth_headers_org_a, monkeypatch):
    create_res = client.post(
        "/api/interviews",
        json={"problem_id": "00000000-0000-0000-0000-000000000001"},
        headers=auth_headers_org_a,
    )
    assert create_res.status_code == 200
    session_id = create_res.json()["session_id"]

    mock_delay = MagicMock(return_value=SimpleNamespace(id="scorecard-task-1"))
    monkeypatch.setattr(interviews.generate_scorecard_task, "delay", mock_delay)

    end_res = client.post(f"/api/interviews/{session_id}/end", headers=auth_headers_org_a)
    assert end_res.status_code == 200
    body = end_res.json()
    assert body["status"] == "ended"
    assert body["session_id"] == session_id
    assert body["session"]["status"] == "ended"
    mock_delay.assert_called_once_with(session_id)
