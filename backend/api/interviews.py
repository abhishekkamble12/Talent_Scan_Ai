import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.core.config import settings
from backend.core.dependencies import get_current_user
from backend.core.security import UserClaims
from backend.services.db_service import db
from backend.services.livekit_service import create_room, generate_token
from backend.workers.scorecard_tasks import generate_scorecard_task

router = APIRouter(tags=["interviews"])


class InterviewCreateRequest(BaseModel):
    problem_id: str
    resume_id: Optional[str] = None      # column name matches interview_sessions schema
    job_id: Optional[str] = None


@router.post("/api/interviews")
async def create_interview(
    req: InterviewCreateRequest,
    user: UserClaims = Depends(get_current_user),
) -> Dict[str, Any]:
    """Create an interview session, provision a LiveKit room, and return a join token."""
    session_id = str(uuid.uuid4())
    room_name = await create_room(session_id)
    token = generate_token(room_name, participant_identity=user.user_id, is_agent=False)

    session = await db.create_interview_session(
        {
            "id": session_id,
            "problem_id": req.problem_id,
            "resume_id": req.resume_id,
            "user_id": user.user_id,
            "job_id": req.job_id,
            "room_name": room_name,
            "status": "active",
        }
    )
    return {
        "session": session,
        "session_id": session_id,
        "room_name": room_name,
        "token": token,
        "livekit_url": settings.livekit_url,
    }


@router.post("/api/interviews/{session_id}/end")
async def end_interview(
    session_id: str,
    user: UserClaims = Depends(get_current_user),
) -> Dict[str, Any]:
    """End an interview session and dispatch async scorecard generation."""
    session = await db.end_interview_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found")

    generate_scorecard_task.delay(session_id)
    return {"status": "ended", "session_id": session_id, "session": session}


@router.get("/api/interviews/{session_id}")
async def get_interview(
    session_id: str,
    user: UserClaims = Depends(get_current_user),
) -> Dict[str, Any]:
    """Fetch an interview session by ID."""
    session = await db.get_interview_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return session
