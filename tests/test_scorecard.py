import asyncio
import uuid

from backend.services.db_service import db
from backend.services.scorecard_service import generate_interview_scorecard


def _seed_session() -> str:
    session_id = str(uuid.uuid4())

    async def _create():
        await db.create_interview_session(
            {
                "id": session_id,
                "problem_id": "prob-two-sum",
                "candidate_id": "cand-1",
                "room_name": f"interview-{session_id}",
                "status": "ended",
            }
        )

    asyncio.run(_create())
    return session_id


def test_scorecard_has_all_five_dimensions():
    session_id = _seed_session()
    scorecard = asyncio.run(generate_interview_scorecard(session_id))

    for key in (
        "problem_solving",
        "code_quality",
        "edge_case_handling",
        "communication",
        "overall",
    ):
        assert key in scorecard
        assert isinstance(scorecard[key], (int, float))
        assert 0 <= scorecard[key] <= 100


def test_scorecard_weak_topics_is_list():
    session_id = _seed_session()
    scorecard = asyncio.run(generate_interview_scorecard(session_id))

    assert "weak_topics" in scorecard
    assert isinstance(scorecard["weak_topics"], list)


def test_scorecard_saved_to_session():
    session_id = _seed_session()
    scorecard = asyncio.run(generate_interview_scorecard(session_id))
    session = asyncio.run(db.get_interview_session(session_id))

    assert session is not None
    assert session["final_scorecard_json"] == scorecard
    assert session["final_scorecard_json"]["session_id"] == session_id
