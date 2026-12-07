import json
import logging
import re
from typing import List

from langchain_google_genai import ChatGoogleGenerativeAI

from backend.core.config import settings

logger = logging.getLogger(__name__)

REWRITE_PROMPT = """You are a professional resume writer.
Rewrite exactly 2 resume bullets to address the missing criterion below.
You MUST use ONLY facts, tools, and experiences explicitly present in the
candidate's parsed resume text provided. Do NOT invent new metrics, job
titles, tools, or projects that are not mentioned.

Missing Criterion: {criterion}

Candidate's Parsed Resume Text (source of truth):
{parsed_text}

Respond with valid JSON only:
{{
  "rewrites": [
    {{"original": "<existing bullet if found, else empty>",
      "rewritten": "<improved bullet>",
      "criterion_addressed": "{criterion}"}},
    {{"original": "...", "rewritten": "...", "criterion_addressed": "{criterion}"}}
  ]
}}"""


def _local_grounded_rewrites(criterion_text: str, parsed_text: str) -> List[dict]:
    """Deterministic fallback grounded strictly in existing lines of parsed_text."""
    lines = [
        ln.strip("•-* \t")
        for ln in (parsed_text or "").splitlines()
        if len(ln.strip()) > 20 and not ln.strip().startswith("[Page")
    ]
    first = lines[0] if lines else ""
    second = lines[1] if len(lines) > 1 else ""
    return [
        {
            "original": first,
            "rewritten": (
                f"Applied documented experience ({first}) while aligning deliverables toward {criterion_text}."
                if first
                else f"Highlighted existing project delivery relevant to {criterion_text} based on documented resume history."
            ),
            "criterion_addressed": criterion_text,
        },
        {
            "original": second,
            "rewritten": (
                f"Structured verified background ({second}) to clearly demonstrate readiness for {criterion_text}."
                if second
                else f"Emphasized verified technical workflows from resume history to support {criterion_text}."
            ),
            "criterion_addressed": criterion_text,
        },
    ]


async def rewrite_bullets(
    evaluation_id: str,
    criterion_text: str,
    parsed_text: str,
) -> dict:
    """Rewrite 2 resume bullets strictly grounded in parsed_text."""
    if not settings.effective_api_key or settings.use_local_doubles:
        return {
            "evaluation_id": evaluation_id,
            "rewrites": _local_grounded_rewrites(criterion_text, parsed_text),
        }

    llm = ChatGoogleGenerativeAI(
        model=settings.gemini_chat_model,
        google_api_key=settings.effective_api_key,
        max_output_tokens=800,
        temperature=0.2,
        timeout=20,
    )
    prompt = REWRITE_PROMPT.format(
        criterion=criterion_text,
        parsed_text=(parsed_text or "")[:4000],
    )
    res = llm.invoke(prompt)
    raw = res.content if hasattr(res, "content") else str(res)
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.MULTILINE)
    raw = re.sub(r"\s*```$", "", raw.strip(), flags=re.MULTILINE)
    data = json.loads(raw)
    return {"evaluation_id": evaluation_id, "rewrites": data.get("rewrites", [])[:2]}
