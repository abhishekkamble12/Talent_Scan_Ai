import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.api import screening_sse
from backend.workers import screening_tasks
from tests.conftest import ORG_A_ID


class FakePubSub:
    def __init__(self, messages):
        self._messages = messages

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def subscribe(self, channel: str):
        self.channel = channel

    async def listen(self):
        for msg in self._messages:
            yield msg


class FakeAsyncRedis:
    def __init__(self, messages):
        self._messages = messages

    def pubsub(self):
        return FakePubSub(self._messages)

    async def get(self, key: str):
        """Return None so the early-completion guard never short-circuits."""
        return None

    async def aclose(self):
        return None


class FakeSyncRedis:
    def __init__(self):
        self.published = []
        self.counters = {}

    def publish(self, channel: str, data: str):
        self.published.append((channel, json.loads(data)))

    def incr(self, key: str):
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def expire(self, key: str, ttl: int):
        return True

    def delete(self, key: str):
        self.counters.pop(key, None)


def test_screening_task_dispatched(client, auth_headers_org_a, monkeypatch):
    create_res = client.post(
        "/api/jobs",
        json={"title": "Backend Engineer", "description": "Python FastAPI PostgreSQL"},
        headers=auth_headers_org_a,
    )
    assert create_res.status_code in (200, 201)
    job_id = create_res.json()["id"]

    mock_delay = MagicMock(return_value=SimpleNamespace(id="celery-task-123"))
    monkeypatch.setattr(screening_sse.screen_all_candidates_task, "delay", mock_delay)

    res = client.post(f"/api/jobs/{job_id}/screen", headers=auth_headers_org_a)
    assert res.status_code == 200
    body = res.json()
    assert body["task_id"] == "celery-task-123"
    assert body["job_id"] == job_id
    mock_delay.assert_called_once_with(job_id, org_id=ORG_A_ID)


def test_sse_receives_progress_events(client, auth_headers_org_a, org_a_id, monkeypatch):
    import asyncio, uuid
    from backend.services.db_service import db

    create_res = client.post(
        "/api/jobs",
        json={"title": "ML Engineer", "description": "Python PyTorch"},
        headers=auth_headers_org_a,
    )
    job_id = create_res.json()["id"]

    # Add a candidate so total > 0 and the pub/sub path is exercised
    asyncio.run(db.add_candidate({
        "id": str(uuid.uuid4()),
        "job_id": job_id,
        "org_id": org_a_id,
        "filename": "alice.pdf",
        "name": "Alice",
        "status": "new",
    }))

    messages = [
        {
            "type": "message",
            "data": json.dumps(
                {
                    "candidate_id": "cand-1",
                    "candidate_name": "Alice",
                    "fit_score": 88,
                    "current": 1,
                    "total": 1,
                    "progress_percent": 100,
                    "done": False,
                }
            ).encode("utf-8"),
        },
        {
            "type": "message",
            "data": json.dumps({"done": True, "total": 1}).encode("utf-8"),
        },
    ]
    monkeypatch.setattr(
        screening_sse.aioredis,
        "from_url",
        lambda url: FakeAsyncRedis(messages),
    )

    with client.stream("GET", f"/api/jobs/{job_id}/screen/stream", headers=auth_headers_org_a) as resp:
        assert resp.status_code == 200
        events = []
        for line in resp.iter_lines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))

    assert len(events) == 2
    assert events[0]["candidate_name"] == "Alice"
    assert events[0]["progress_percent"] == 100
    assert events[1]["done"] is True


def test_all_candidates_receive_sse_event(monkeypatch):
    from backend.services.db_service import db

    async def _seed():
        import uuid

        job_id = str(uuid.uuid4())
        await db.create_job(
            job_id=job_id,
            title="Platform Engineer",
            description="Python Redis Docker",
            org_id=ORG_A_ID,
        )
        await db.set_requirements(
            job_id,
            [{"id": "req-1", "text": "Python", "category": "must_have", "weight": 3}],
            org_id=ORG_A_ID,
        )

        candidate_ids = []
        for i in range(5):
            cand = await db.add_candidate(
                {
                    "job_id": job_id,
                    "org_id": ORG_A_ID,
                    "filename": f"cand_{i}.pdf",
                    "name": f"Candidate {i}",
                    "parsed_text": "[Page 1]\nPython developer with Redis and Docker.",
                }
            )
            candidate_ids.append(cand["id"])
        return job_id, candidate_ids

    job_id, candidate_ids = asyncio.run(_seed())

    fake_redis = FakeSyncRedis()
    monkeypatch.setattr(screening_tasks, "_get_redis_client", lambda: fake_redis)

    async def fake_score(candidate_id: str, jid: str, org_id=None):
        return {
            "id": candidate_id,
            "name": f"Name-{candidate_id[:4]}",
            "fit_score": 85,
            "must_haves_met": 1,
            "must_haves_total": 1,
            "gaps": "",
        }

    monkeypatch.setattr(screening_tasks, "score_candidate_against_job", fake_score)

    dispatched = []

    def fake_delay(cid, jid, total, idx, org_id=None):
        dispatched.append((cid, jid, total, idx, org_id))
        screening_tasks.screen_candidate_task.run(cid, jid, total, idx, org_id=org_id)

    monkeypatch.setattr(screening_tasks.screen_candidate_task, "delay", fake_delay)

    result = screening_tasks.screen_all_candidates_task.run(job_id, org_id=ORG_A_ID)
    assert result["total"] == 5
    assert len(dispatched) == 5

    progress_events = [evt for _, evt in fake_redis.published if not evt.get("done")]
    done_events = [evt for _, evt in fake_redis.published if evt.get("done")]
    assert len(progress_events) == 5
    assert {evt["candidate_id"] for evt in progress_events} == set(candidate_ids)
    assert len(done_events) == 1
    assert done_events[0]["total"] == 5
