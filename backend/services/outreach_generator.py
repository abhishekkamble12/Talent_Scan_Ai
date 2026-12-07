import logging

from langchain_google_genai import ChatGoogleGenerativeAI

from backend.core.config import settings

logger = logging.getLogger(__name__)

OUTREACH_PROMPT = """Write a 90–110 word LinkedIn connection request or cold email
for a job seeker applying to the role below.
Reference ONLY the highest-scoring matching project or skill from the evidence
citations provided. Do not fabricate achievements not present in the evidence.

Target Role: {job_title}
Candidate Name: {candidate_name}
Top Evidence Citation: {top_evidence}

Output only the message text, no subject line, no preamble."""


def _local_outreach_draft(candidate_name: str, job_title: str, top_evidence: str) -> str:
    """Deterministic ~95-word outreach draft grounded in top_evidence."""
    role = job_title or "this role"
    return (
        f"Hi there, I noticed your team is hiring for {role} and wanted to connect directly. "
        f"In my recent work, I demonstrated hands-on experience directly aligned with your core requirements, "
        f"specifically: {top_evidence}. I have focused on building reliable, maintainable systems and collaborating "
        f"closely with cross-functional teams to ship measurable improvements on schedule. I would welcome the "
        f"opportunity to share how my background translates to {role} and learn more about your team's current "
        f"priorities. Thank you for your time and consideration — {candidate_name}."
    )


async def generate_outreach_draft(evaluation: dict, job_title: str) -> str:
    """Generate a grounded 90-110 word outreach message from top met evidence."""
    evidence = evaluation.get("requirements", [])
    met = [e for e in evidence if e.get("verdict") == "met" and e.get("evidence_quote")]
    top = met[0]["evidence_quote"] if met else "my relevant technical background"
    candidate_name = evaluation.get("name", "Candidate")

    if not settings.effective_api_key or settings.use_local_doubles:
        return _local_outreach_draft(candidate_name, job_title, top[:300])

    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_chat_model,
        google_api_key=settings.effective_api_key,
        max_output_tokens=300,
        temperature=0.4,
        timeout=15,
    )
    prompt = OUTREACH_PROMPT.format(
        job_title=job_title,
        candidate_name=candidate_name,
        top_evidence=top[:300],
    )
    res = llm.invoke(prompt)
    return res.content if hasattr(res, "content") else str(res)
