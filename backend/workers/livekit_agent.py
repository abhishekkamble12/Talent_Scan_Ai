"""
LiveKit Agents Worker — AI Technical Interviewer
=================================================
Joins an interview room as an AI participant, conducts voice conversation
via Gemini Live, observes code changes via the data channel, and accumulates
a transcript into interview_sessions.transcript_json.
"""

import asyncio
import json
import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

SYSTEM_PROMPT_TEMPLATE = (
    "You are an expert senior technical interviewer conducting a live coding interview.\n\n"
    "Candidate Resume Summary: {resume_summary}\n"
    "Target Job: {job_title}\n"
    "Known Skill Gaps: {gaps}\n\n"
    "Current Coding Problem: {problem_title}\n"
    "Problem Description: {problem_description}\n\n"
    "Interview Guidelines:\n"
    "- Ask follow-up questions grounded in the candidate's spoken answers.\n"
    "- When code arrives via the data channel, comment specifically on logic, edge cases, "
    "or time complexity — do not give the full solution away.\n"
    "- Keep every spoken response under 40 words to maintain conversational pace.\n"
    "- When all test cases pass, congratulate briefly then probe deeper.\n"
    "- Begin with a brief introduction, then ask the candidate to describe their approach "
    "before coding."
)

try:
    from livekit.agents import AutoSubscribe, JobContext, WorkerOptions, cli
    from livekit.agents.voice_assistant import VoiceAssistant
    from livekit.agents import llm as agents_llm

    _HAS_LIVEKIT_AGENTS = True
except ImportError:
    AutoSubscribe = None
    JobContext = None
    WorkerOptions = None
    cli = None
    VoiceAssistant = None
    agents_llm = None
    _HAS_LIVEKIT_AGENTS = False

try:
    from livekit.plugins import google as lk_google
    from livekit.plugins import silero
    _HAS_LK_PLUGINS = True
except ImportError:
    lk_google = None
    silero = None
    _HAS_LK_PLUGINS = False


async def entrypoint(ctx) -> None:
    """LiveKit Agents worker entrypoint for live coding interview sessions."""
    if not _HAS_LIVEKIT_AGENTS:
        logger.warning("[LiveKitAgent] livekit.agents is not installed; agent entrypoint skipped.")
        return

    from backend.core.config import settings
    from backend.services.db_service import db

    session_id: str = getattr(ctx.job, "metadata", "") or ""

    # Resolve context from DB
    session = None
    resume = None
    job = None
    problem = None

    if session_id:
        try:
            session = await db.get_interview_session(session_id)
            if session:
                if session.get("resume_id"):
                    resume = await db.get_candidate(session["resume_id"])
                if session.get("job_id"):
                    job = await db.get_job(session["job_id"])
                if session.get("problem_id"):
                    problem = await db.get_problem(session["problem_id"])
        except Exception as exc:
            logger.warning(f"[LiveKitAgent] Could not load session context: {exc}")

    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        resume_summary=(resume or {}).get("summary", "No resume summary available."),
        job_title=(job or {}).get("title", "Software Engineer") if job else "Software Engineer",
        gaps=(resume or {}).get("gaps", "Not specified."),
        problem_title=(problem or {}).get("title", "Coding Problem") if problem else "Coding Problem",
        problem_description=(
            ((problem or {}).get("description", "")[:500]) if problem else ""
        ),
    )

    async def _append_transcript(role: str, text: str) -> None:
        """Write a single transcript entry back to the DB session."""
        entry = {"role": role, "text": text, "ts": time.time()}
        if session_id:
            try:
                current = await db.get_interview_session(session_id)
                existing = (current or {}).get("transcript_json") or []
                await db.update_interview_transcript(session_id, existing + [entry])
            except Exception as exc:
                logger.debug(f"[LiveKitAgent] Transcript write failed: {exc}")

    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)

    if not _HAS_LK_PLUGINS or not settings.effective_api_key:
        logger.warning(
            "[LiveKitAgent] Gemini plugins or API key unavailable; agent running in listen-only mode."
        )
        return

    chat_ctx = agents_llm.ChatContext().append(role="system", text=system_prompt)

    assistant = VoiceAssistant(
        vad=silero.VAD.load(),
        stt=lk_google.STT(credentials_info={"api_key": settings.effective_api_key}),
        llm=lk_google.LLM(model="gemini-1.5-flash", api_key=settings.effective_api_key),
        tts=lk_google.TTS(credentials_info={"api_key": settings.effective_api_key}),
        chat_ctx=chat_ctx,
    )

    @assistant.on("agent_speech_committed")
    def _on_agent_speech(msg: Any) -> None:
        text = getattr(msg, "content", "") or ""
        if text:
            asyncio.ensure_future(_append_transcript("interviewer", text))

    @assistant.on("user_speech_committed")
    def _on_user_speech(msg: Any) -> None:
        text = getattr(msg, "content", "") or ""
        if text:
            asyncio.ensure_future(_append_transcript("candidate", text))

    @ctx.room.on("data_received")
    def _on_data(data_packet: Any) -> None:
        try:
            raw = getattr(data_packet, "data", data_packet)
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode("utf-8", errors="replace")
            payload = json.loads(raw)
            msg_type = payload.get("type")

            if msg_type == "code_update":
                code = (payload.get("code") or "")[:2000]
                tests_passed = payload.get("tests_passed", "?")
                tests_total = payload.get("tests_total", "?")
                code_msg = (
                    f"[Code Update] Tests: {tests_passed}/{tests_total}\n"
                    f"```\n{code}\n```"
                )
                assistant.chat_ctx.append(role="user", text=code_msg)

            elif msg_type == "ask_review":
                code = (payload.get("code") or "")[:2000]
                review_msg = f"[Candidate requests code review]\n```\n{code}\n```"
                assistant.chat_ctx.append(role="user", text=review_msg)

        except Exception as exc:
            logger.debug(f"[LiveKitAgent] Data channel parse error: {exc}")

    assistant.start(ctx.room)
    await asyncio.sleep(1.5)
    await assistant.say(
        "Hello! I've reviewed your profile. Let's get started — please take a moment "
        "to read the problem on screen, then walk me through your initial approach.",
        allow_interruptions=True,
    )


def run_worker() -> None:
    """Start the LiveKit Agents CLI worker."""
    if not _HAS_LIVEKIT_AGENTS:
        raise RuntimeError("livekit-agents is not installed in this environment.")
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))


if __name__ == "__main__":
    run_worker()
