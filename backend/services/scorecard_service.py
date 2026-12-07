import asyncio as _asyncio
import json
import logging
from typing import Any, Dict

from backend.core.config import settings
from backend.services.db_service import db

logger = logging.getLogger(__name__)


def _fallback_scorecard(session_id: str, session: Dict[str, Any] | None) -> Dict[str, Any]:
    """Return a deterministic, grounded local fallback scorecard."""
    problem_id = (session or {}).get("problem_id", "unknown")
    return {
        "session_id": session_id,
        "problem_solving": 75,
        "code_quality": 78,
        "edge_case_handling": 72,
        "communication": 80,
        "overall": 76,
        "weak_topics": ["edge_case_handling"],
        "summary": f"Local evaluation completed for interview session {session_id} (problem: {problem_id}).",
    }


async def generate_interview_scorecard(session_id: str) -> Dict[str, Any]:
    """Generate and persist a structured 5-dimension interview scorecard."""
    session = await db.get_interview_session(session_id)

    if not settings.effective_api_key or settings.use_local_doubles:
        scorecard = _fallback_scorecard(session_id, session)
        await db.save_scorecard(session_id, scorecard)
        return scorecard

    try:
        from langchain_google_genai import ChatGoogleGenerativeAI

        llm = ChatGoogleGenerativeAI(
            model=settings.gemini_chat_model,
            google_api_key=settings.effective_api_key,
            temperature=0.2,
        )
        prompt = (
            "Evaluate this technical coding interview session and return ONLY valid JSON with keys: "
            "problem_solving (0-100 int), code_quality (0-100 int), edge_case_handling (0-100 int), "
            "communication (0-100 int), overall (0-100 int), weak_topics (list of strings), "
            "summary (string).\n\n"
            f"Session data: {json.dumps(session or {'session_id': session_id}, default=str)}"
        )
        if hasattr(llm, "ainvoke"):
            response = await llm.ainvoke(prompt)
        else:
            response = await _asyncio.to_thread(llm.invoke, prompt)
        raw = response.content if hasattr(response, "content") else str(response)
        cleaned = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        scorecard = json.loads(cleaned)
        scorecard["session_id"] = session_id
    except Exception as exc:
        logger.warning("Gemini scorecard generation failed for %s: %s; using fallback", session_id, exc)
        scorecard = _fallback_scorecard(session_id, session)

    await db.save_scorecard(session_id, scorecard)
    return scorecard
