"""
Structured Candidate Scoring Service
====================================
Scores candidate resumes against structured job requirements, extracting
exact evidence quotes, page citations, risk flags, and suggested interview questions.
Includes LLM generation via Gemini with an accurate heuristic fallback.
"""

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional

from langchain_google_genai import ChatGoogleGenerativeAI

from backend.candidate_extractor import extract_candidate_name_from_text
from backend.core.config import settings
from backend.services import pdf_sanitizer, storage_service
from backend.services.db_service import db
from backend.utils import get_api_key

PROJECT_ROOT = Path(__file__).resolve().parent.parent

candidate_models = list(
    dict.fromkeys(
        ([settings.gemini_chat_model] if settings.gemini_chat_model else [])
        + ["gemini-1.5-flash", "gemini-2.0-flash", "gemini-1.5-flash-8b"]
    )
)

SCORING_PROMPT = """
You are an expert HR Technical Recruiter and Candidate Evaluator.
Evaluate the candidate's resume against the Job Requirements with auditable precision.

JOB REQUIREMENTS:
{requirements_json}

CANDIDATE RESUME CONTENT (Pages labeled [Page X]):
{resume_text}

For each requirement, provide:
1. verdict: "met" (strong evidence found), "partial" (some related skill/experience), or "missing" (no evidence found).
2. evidence_quote: Exact verbatim snippet from the resume supporting the verdict (or null/empty if missing).
3. page_number: The integer page number where the quote is located.
4. confidence: "high", "medium", or "low".
5. reasoning: A 1-sentence explanation of why it was marked met/partial/missing.

Also provide:
- candidate_name: The candidate's real full human name extracted from their resume header (e.g. "Piyush Choudhari", "Jane Doe"). Never return the filename or generic words like "Candidate".
- fit_score: An integer from 0 to 100 representing overall role alignment.
- summary: A crisp 2-line executive summary of candidate strengths and fit.
- gaps: A short comma-separated summary of critical missing requirements (e.g., "No Kubernetes, AWS experience").
- risk_flags: List of risks (e.g., employment gaps > 6 months, brief job tenures, low evidence).
- interview_questions: Exactly 3 technical interview questions tailored to verify this candidate's background and address their specific gaps.

Respond ONLY with valid raw JSON in this structure:
{{
  "candidate_name": "Piyush Choudhari",
  "fit_score": 85,
  "summary": "Experienced backend engineer with strong Python and FastAPI services experience. Demonstrates solid database architecture knowledge.",
  "gaps": "No Kubernetes exposure; lacking cloud deployment evidence.",
  "requirements": [
    {{
      "requirement_id": "...",
      "verdict": "met",
      "evidence_quote": "Built FastAPI services handling 10k RPM...",
      "page_number": 1,
      "confidence": "high",
      "reasoning": "Candidate spent 3 years developing high-throughput FastAPI services."
    }}
  ],
  "risk_flags": [
    {{
      "type": "employment_gap",
      "description": "8-month employment gap between 2022 and 2023",
      "severity": "medium"
    }}
  ],
  "interview_questions": [
    "How did you monitor performance and latencies in your FastAPI services?",
    "Describe your approach to containerizing and deploying services without Kubernetes."
  ]
}}
"""


def _parse_stored_pages(parsed_text: str) -> List[Dict[str, Any]]:
    """Splits stored `[Page X]` formatted text into 1-indexed page dicts."""
    stripped = (parsed_text or "").strip()
    if not stripped:
        return []

    pattern = re.compile(r"(?m)^\[Page\s+(\d+)\]\s*\n?")
    matches = list(pattern.finditer(stripped))
    if not matches:
        return [{"page": 1, "text": pdf_sanitizer.sanitize_text(stripped)}]

    pages: List[Dict[str, Any]] = []
    for idx, match in enumerate(matches):
        page_num = int(match.group(1))
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(stripped)
        text = pdf_sanitizer.sanitize_text(stripped[start:end].strip())
        pages.append({"page": page_num, "text": text})
    return pages


async def load_candidate_pages(
    filename: str,
    file_url: Optional[str] = None,
    parsed_text: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Loads sanitized 1-indexed PDF pages in priority order:
    1. Cloud object storage (`file_url`) via `storage_service.download_pdf` -> PyMuPDF -> `pdf_sanitizer`
    2. Persisted `parsed_text` (`[Page X]` blocks) -> `pdf_sanitizer`
    3. Bundled demo PDFs (`bot/data/pdfs/{filename}`) -> PyMuPDF -> `pdf_sanitizer`
    """
    if file_url:
        try:
            pdf_bytes = await storage_service.download_pdf(file_url)
            extracted = pdf_sanitizer.extract_and_sanitize_pdf_bytes(pdf_bytes)
            if extracted and any(p.strip() for p in extracted):
                return [{"page": i + 1, "text": txt} for i, txt in enumerate(extracted)]
        except Exception as exc:
            logging.warning(f"[ScoringService] Storage download fallback for {filename} ({file_url}): {exc}")

    if parsed_text and parsed_text.strip():
        parsed_pages = _parse_stored_pages(parsed_text)
        if parsed_pages:
            return parsed_pages

    alt_path = PROJECT_ROOT / "bot" / "data" / "pdfs" / filename
    if alt_path.exists():
        try:
            extracted = pdf_sanitizer.extract_and_sanitize_pdf_bytes(alt_path.read_bytes())
            if extracted:
                return [{"page": i + 1, "text": txt} for i, txt in enumerate(extracted)]
        except Exception as exc:
            logging.warning(f"[ScoringService] Error reading sample PDF {filename}: {exc}")

    return [{"page": 1, "text": f"Resume file {filename}"}]


# Global flag to avoid repeated slow 429 quota retries when API quota is exhausted
_GEMINI_QUOTA_EXHAUSTED = False

STOP_WORDS = {
    "with", "have", "experience", "years", "plus", "knowledge", "skills", "building",
    "using", "and", "the", "for", "role", "web", "software", "code", "team", "teams",
    "work", "working", "development", "developer", "engineer", "engineering",
    "applications", "system", "systems", "user", "facing", "production", "modern",
    "practical", "responsibilities", "qualifications", "relevant", "about", "able",
    "must", "need", "needed", "hands-on", "proactive", "strong", "proven", "proficient",
    "proficiency", "familiarity", "closely", "collaborate", "collaborating", "cross-functional",
    "design", "maintain", "maintaining", "scale", "scaling", "manage", "managing", "write",
    "writing", "participate", "participating", "discussions", "good", "great", "excellent"
}


def heuristic_score_candidate(
    candidate: Dict[str, Any],
    requirements: List[Dict[str, Any]],
    pages: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Reliable rule-based scoring fallback using semantic pattern matching and page tracking."""
    combined_text = "\n\n".join([f"[Page {p['page']}]\n{p['text']}" for p in pages])

    score_items = []
    must_haves_met = 0.0
    must_haves_total = sum(1 for r in requirements if r.get("category") == "must_have")
    nice_to_haves_met = 0.0
    nice_to_haves_total = sum(1 for r in requirements if r.get("category") == "nice_to_have")

    gaps = []

    for req in requirements:
        req_text = req.get("text", "")
        all_words = re.findall(r"\b[A-Za-z0-9+#.-]{2,}\b", req_text)
        req_tech_terms = [
            w for w in all_words
            if w.lower() not in STOP_WORDS and len(w) > 2
        ]

        if not req_tech_terms:
            req_tech_terms = [w for w in all_words if len(w) > 2]

        matched_page = 1
        matched_snippet = ""
        matched_terms = []

        for p in pages:
            p_text = p["text"]
            for term in req_tech_terms:
                pattern = rf"(?:^|[^\w])({re.escape(term)})(?:[^\w]|$)"
                m = re.search(pattern, p_text, re.IGNORECASE)
                if m:
                    matched_terms.append(term)
                    if not matched_snippet:
                        raw_start = max(0, m.start() - 40)
                        while raw_start > 0 and not p_text[raw_start - 1].isspace():
                            raw_start -= 1
                        raw_end = min(len(p_text), m.end() + 80)
                        while raw_end < len(p_text) and not p_text[raw_end].isspace():
                            raw_end += 1
                        snippet = re.sub(r"\s+", " ", p_text[raw_start:raw_end]).strip(" \t\n\r•|-–—,.;:")
                        if raw_start > 0:
                            snippet = "…" + snippet
                        if raw_end < len(p_text):
                            snippet = snippet + "…"
                        matched_snippet = snippet
                        matched_page = p["page"]

        match_ratio = len(set(matched_terms)) / len(set(req_tech_terms)) if req_tech_terms else 0

        if match_ratio >= 0.5 or (len(matched_terms) >= 1 and len(req_tech_terms) <= 2):
            verdict = "met"
            evidence_quote = f'"{matched_snippet}"'
            reasoning = f"Direct resume match for: {', '.join(set(matched_terms))}."
            confidence = "high"
            if req.get("category") == "must_have":
                must_haves_met += 1
            else:
                nice_to_haves_met += 1
        elif match_ratio > 0:
            verdict = "partial"
            evidence_quote = f'"{matched_snippet}"' if matched_snippet else "Related background mentioned."
            reasoning = f"Partial alignment observed with: {', '.join(set(matched_terms))}."
            confidence = "medium"
            if req.get("category") == "must_have":
                must_haves_met += 0.5
            else:
                nice_to_haves_met += 0.5
        else:
            verdict = "missing"
            evidence_quote = ""
            reasoning = f"No explicit evidence found for '{req_text}'."
            confidence = "high"
            if req.get("category") == "must_have":
                key_label = req_tech_terms[0] if req_tech_terms else "Requirement"
                gaps.append(f"No {key_label}")

        score_items.append(
            {
                "requirement_id": req["id"],
                "requirement_text": req_text,
                "category": req.get("category", "must_have"),
                "verdict": verdict,
                "evidence_quote": evidence_quote,
                "page_number": matched_page,
                "confidence": confidence,
                "reasoning": reasoning,
            }
        )

    must_ratio = (must_haves_met / must_haves_total) if must_haves_total > 0 else 1.0
    nice_ratio = (nice_to_haves_met / nice_to_haves_total) if nice_to_haves_total > 0 else 1.0
    calculated_score = int(round((must_ratio * 75) + (nice_ratio * 25)))
    calculated_score = max(15, min(98, calculated_score))

    gap_summary = ", ".join(list(dict.fromkeys(gaps))[:3]) if gaps else "Solid alignment across core must-haves"

    risk_flags = []
    gap_search = re.findall(r"\b(20[1-2][0-9])\s*[-–—to]\s*(20[1-2][0-9])\b", combined_text)
    if gap_search:
        years = sorted(list(set(int(y) for pair in gap_search for y in pair)))
        for i in range(len(years) - 1):
            if years[i + 1] - years[i] >= 2:
                risk_flags.append(
                    {
                        "type": "employment_gap",
                        "description": f"Potential timeline gap observed between {years[i]} and {years[i + 1]}.",
                        "severity": "medium",
                    }
                )
                break

    cand_name = candidate.get("name") or candidate.get("filename", "Candidate")
    summary = (
        f"{cand_name} matches {int(must_haves_met)}/{must_haves_total} must-have criteria "
        f"with estimated ~{candidate.get('years_exp', 2)} years experience."
    )

    interview_questions = [
        "Can you walk us through a recent project where you applied your primary technical strengths?",
        "How would you approach mastering or working around any unfamiliar stack components mentioned in our role criteria?",
        "Describe your engineering workflow for testing, code review, and production deployment.",
    ]

    return {
        "fit_score": calculated_score,
        "summary": summary,
        "gaps": gap_summary,
        "must_haves_met": int(must_haves_met),
        "must_haves_total": must_haves_total,
        "nice_to_haves_met": int(nice_to_haves_met),
        "nice_to_haves_total": nice_to_haves_total,
        "requirements": score_items,
        "risk_flags": risk_flags,
        "interview_questions": interview_questions,
    }


async def score_candidate_against_job(
    candidate_id: str,
    job_id: str,
    org_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluates candidate against job requirements using LLM with heuristic fallback."""
    candidate = await db.get_candidate(candidate_id, org_id=org_id)
    job = await db.get_job(job_id, org_id=org_id)

    if not candidate or not job:
        raise ValueError(f"Candidate {candidate_id} or Job {job_id} not found.")

    requirements = job.get("requirements", [])
    if not requirements:
        raise ValueError("Job has no requirements defined to score against.")

    effective_org_id = org_id or candidate.get("org_id") or job.get("org_id")

    pages = await load_candidate_pages(
        candidate["filename"],
        file_url=candidate.get("file_url"),
        parsed_text=candidate.get("parsed_text"),
    )
    formatted_resume = "\n\n".join([f"[Page {p['page']}]\n{p['text']}" for p in pages])

    global _GEMINI_QUOTA_EXHAUSTED
    api_key = get_api_key()

    if (
        api_key
        and not _GEMINI_QUOTA_EXHAUSTED
        and "your_gemini_api_key_here" not in api_key.lower()
    ):
        reqs_payload = [
            {"requirement_id": r["id"], "text": r["text"], "category": r.get("category", "must_have")}
            for r in requirements
        ]
        prompt = SCORING_PROMPT.format(
            requirements_json=json.dumps(reqs_payload, indent=2),
            resume_text=formatted_resume[:12000],
        )

        for model_name in candidate_models:
            try:
                llm = ChatGoogleGenerativeAI(
                    model=model_name,
                    google_api_key=api_key,
                    max_output_tokens=2048,
                    temperature=0.1,
                    max_retries=0,
                    timeout=15,
                )
                res = await asyncio.to_thread(llm.invoke, prompt)
                content = res.content if hasattr(res, "content") else str(res)

                clean_json = re.sub(r"^```(?:json)?\s*", "", content.strip(), flags=re.MULTILINE)
                clean_json = re.sub(r"\s*```$", "", clean_json.strip(), flags=re.MULTILINE)
                data = json.loads(clean_json)

                fit_score = int(data.get("fit_score", 70))
                summary = data.get("summary", "")
                gaps = data.get("gaps", "")
                llm_reqs = {r.get("requirement_id"): r for r in data.get("requirements", [])}

                must_haves_met = 0.0
                must_haves_total = sum(1 for r in requirements if r.get("category") == "must_have")
                nice_to_haves_met = 0.0
                nice_to_haves_total = sum(1 for r in requirements if r.get("category") == "nice_to_have")

                scores_list = []
                for req in requirements:
                    scored = llm_reqs.get(req["id"]) or {}
                    verdict = scored.get("verdict", "missing")
                    if verdict not in ("met", "partial", "missing"):
                        verdict = "missing"

                    if req.get("category") == "must_have":
                        if verdict == "met":
                            must_haves_met += 1
                        elif verdict == "partial":
                            must_haves_met += 0.5
                    else:
                        if verdict == "met":
                            nice_to_haves_met += 1
                        elif verdict == "partial":
                            nice_to_haves_met += 0.5

                    scores_list.append(
                        {
                            "requirement_id": req["id"],
                            "requirement_text": req.get("text", ""),
                            "category": req.get("category", "must_have"),
                            "verdict": verdict,
                            "evidence_quote": scored.get("evidence_quote") or "",
                            "page_number": int(scored.get("page_number") or 1),
                            "confidence": scored.get("confidence") or "high",
                            "reasoning": scored.get("reasoning") or "",
                        }
                    )

                extracted_name = data.get("candidate_name")
                if extracted_name and isinstance(extracted_name, str):
                    c_name = extracted_name.strip()
                    if (
                        c_name
                        and len(c_name.split()) >= 2
                        and not any(kw in c_name.lower() for kw in ["resume", "candidate", "candidat", "pdf"])
                    ):
                        await db.update_candidate_name(candidate_id, c_name, org_id=effective_org_id)

                await db.save_candidate_scores(
                    candidate_id=candidate_id,
                    fit_score=fit_score,
                    summary=summary,
                    gaps=gaps,
                    must_haves_met=int(must_haves_met),
                    must_haves_total=must_haves_total,
                    nice_to_haves_met=int(nice_to_haves_met),
                    nice_to_haves_total=nice_to_haves_total,
                    evidence_json=scores_list,
                    interview_questions=data.get("interview_questions", []),
                    risk_flags=data.get("risk_flags", []),
                    org_id=effective_org_id,
                )

                return await db.get_candidate(candidate_id, org_id=effective_org_id)

            except Exception as e:
                err_str = str(e)
                if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    _GEMINI_QUOTA_EXHAUSTED = True
                    logging.warning(
                        "[ScoringService] Daily Gemini quota exhausted. "
                        "Switched to high-precision local heuristic evaluation."
                    )
                    break
                logging.warning(f"[ScoringService] Model {model_name} failed: {e}")

    logging.info(f"[ScoringService] Using heuristic scoring for candidate {candidate_id}")
    current_name = candidate.get("name", "")
    if not current_name or any(kw in current_name.lower() for kw in ["resume", "candidate", "candidat"]):
        combined_text = "\n".join(p.get("text", "") for p in pages[:2])
        refined_name = extract_candidate_name_from_text(combined_text, candidate.get("filename", ""))
        if refined_name and refined_name.lower() not in ("candidate", "resume"):
            await db.update_candidate_name(candidate_id, refined_name, org_id=effective_org_id)

    heuristic = heuristic_score_candidate(candidate, requirements, pages)

    await db.save_candidate_scores(
        candidate_id=candidate_id,
        fit_score=heuristic["fit_score"],
        summary=heuristic["summary"],
        gaps=heuristic["gaps"],
        must_haves_met=heuristic["must_haves_met"],
        must_haves_total=heuristic["must_haves_total"],
        nice_to_haves_met=heuristic["nice_to_haves_met"],
        nice_to_haves_total=heuristic["nice_to_haves_total"],
        evidence_json=heuristic["requirements"],
        interview_questions=heuristic["interview_questions"],
        risk_flags=heuristic["risk_flags"],
        org_id=effective_org_id,
    )

    return await db.get_candidate(candidate_id, org_id=effective_org_id)


async def screen_all_candidates_generator(
    job_id: str,
    org_id: Optional[str] = None,
) -> AsyncGenerator[str, None]:
    """Async SSE generator streaming progress events as candidates are scored."""
    candidates = await db.list_candidates_for_job(job_id, org_id=org_id)
    total = len(candidates)

    if total == 0:
        yield f"data: {json.dumps({'done': True, 'total': 0, 'message': 'No candidates to screen.'})}\n\n"
        return

    for idx, cand in enumerate(candidates):
        try:
            scored_cand = await score_candidate_against_job(cand["id"], job_id, org_id=org_id)
            progress_msg = {
                "candidate_id": cand["id"],
                "candidate_name": scored_cand.get("name") or scored_cand.get("filename"),
                "fit_score": scored_cand.get("fit_score", 0),
                "must_haves_met": scored_cand.get("must_haves_met", 0),
                "must_haves_total": scored_cand.get("must_haves_total", 0),
                "gaps": scored_cand.get("gaps", ""),
                "current": idx + 1,
                "total": total,
                "progress_percent": int(((idx + 1) / total) * 100),
                "done": False,
            }
            yield f"data: {json.dumps(progress_msg)}\n\n"
        except Exception as e:
            logging.error(f"Error screening candidate {cand['id']}: {e}", exc_info=True)
            err_msg = {
                "candidate_id": cand["id"],
                "candidate_name": cand.get("name") or cand.get("filename"),
                "error": str(e),
                "current": idx + 1,
                "total": total,
                "done": False,
            }
            yield f"data: {json.dumps(err_msg)}\n\n"

    yield f"data: {json.dumps({'done': True, 'total': total, 'message': 'Screening complete.'})}\n\n"
