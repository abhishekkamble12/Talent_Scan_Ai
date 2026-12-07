"""
Shared Pytest Fixtures & Offline Test Isolation (R3)
====================================================
Resets in-memory DB, storage, pgvector, rate-limits, metrics DB, and
deterministically stubs ChatGoogleGenerativeAI so tests never send live
Gemini API requests or write to local uploads/pdfs/ or chroma/ directories.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import aiops_evaluator, job_service, scoring_service, utils
from backend.aiops_metrics import metrics_store
from backend.app import app, reset_rate_limits
from backend.core import security, supabase_client
from backend.core.security import reset_user_cache
from backend.core.config import settings
from backend.services import storage_service, vector_service
from backend.services.db_service import db

TEST_JWT_SECRET = "test-secret-key-for-hs256-jwt-tests-32b"
ORG_A_ID = "11111111-1111-4111-8111-111111111111"
ORG_B_ID = "22222222-2222-4222-8222-222222222222"
USER_A_ID = "auth-user-org-a"
USER_B_ID = "auth-user-org-b"


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_test_jwt(
    user_id: str = USER_A_ID,
    org_id: Optional[str] = ORG_A_ID,
    email: str = "recruiter@org-a.test",
    role: str = "recruiter",
    exp_offset: int = 3600,
    secret: str = TEST_JWT_SECRET,
    aud: str = "authenticated",
) -> str:
    """Mints an HS256 JWT matching Supabase Auth claims verified by get_current_user."""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    app_metadata: Dict[str, Any] = {"role": role}
    if org_id is not None:
        app_metadata["org_id"] = org_id

    payload: Dict[str, Any] = {
        "sub": user_id,
        "aud": aud,
        "iat": now,
        "exp": now + exp_offset,
        "email": email,
        "app_metadata": app_metadata,
        "user_metadata": {"full_name": email.split("@")[0].replace(".", " ").title()},
    }

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def _build_scoring_json(prompt: str) -> str:
    """Produces deterministic JSON matching SCORING_PROMPT from parsed prompt context."""
    req_match = re.search(
        r"JOB REQUIREMENTS:\s*(\[.*?\])\s*CANDIDATE RESUME CONTENT",
        prompt,
        flags=re.DOTALL,
    )
    reqs: List[Dict[str, Any]] = []
    if req_match:
        try:
            reqs = json.loads(req_match.group(1))
        except Exception:
            reqs = []

    res_match = re.search(
        r"CANDIDATE RESUME CONTENT \(Pages labeled \[Page X\]\):\s*(.*?)\s*For each requirement, provide:",
        prompt,
        flags=re.DOTALL,
    )
    resume_text = res_match.group(1).strip() if res_match else ""

    # Split resume into 1-indexed pages
    page_blocks: List[tuple[int, str]] = []
    page_pattern = re.compile(r"\[Page\s+(\d+)\]\s*\n?")
    matches = list(page_pattern.finditer(resume_text))
    if matches:
        for idx, m in enumerate(matches):
            pnum = int(m.group(1))
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(resume_text)
            page_blocks.append((pnum, resume_text[start:end].strip()))
    else:
        page_blocks.append((1, resume_text))

    scored_reqs: List[Dict[str, Any]] = []
    met_count = 0
    gaps: List[str] = []

    for req in reqs:
        req_id = req.get("requirement_id", "")
        req_text = req.get("text", "")
        terms = [
            w for w in re.findall(r"\b[A-Za-z0-9+#.-]{2,}\b", req_text)
            if w.lower() not in scoring_service.STOP_WORDS and len(w) > 2
        ]
        if not terms:
            terms = [w for w in re.findall(r"\b[A-Za-z0-9+#.-]{2,}\b", req_text) if len(w) > 2]

        matched_page = 1
        matched_quote = ""
        matched_terms = 0
        for pnum, ptext in page_blocks:
            for term in terms:
                m = re.search(rf"(?:^|[^\w]){re.escape(term)}(?:[^\w]|$)", ptext, re.IGNORECASE)
                if m:
                    matched_terms += 1
                    if not matched_quote:
                        start = max(0, m.start() - 25)
                        end = min(len(ptext), m.end() + 45)
                        matched_quote = ptext[start:end].strip()
                        matched_page = pnum

        if matched_terms > 0:
            verdict = "met"
            met_count += 1
            reasoning = f"Resume demonstrates alignment with {req_text}."
        else:
            verdict = "missing"
            gaps.append(req_text)
            reasoning = f"No direct evidence found for {req_text}."

        scored_reqs.append(
            {
                "requirement_id": req_id,
                "verdict": verdict,
                "evidence_quote": matched_quote,
                "page_number": matched_page,
                "confidence": "high" if matched_terms > 0 else "medium",
                "reasoning": reasoning,
            }
        )

    total = max(1, len(reqs))
    fit_score = max(25, min(95, int(round((met_count / total) * 80 + 15))))
    return json.dumps(
        {
            "fit_score": fit_score,
            "summary": f"Matched {met_count}/{len(reqs)} evaluated job requirements.",
            "gaps": "; ".join(gaps[:3]) if gaps else "None",
            "requirements": scored_reqs,
            "risk_flags": [],
            "interview_questions": [
                "Walk us through your most impactful recent engineering project.",
                "How do you approach automated testing and production reliability?",
                "Which areas of this role's stack would you like to deepen first?",
            ],
        }
    )


def _build_rag_answer(prompt: str) -> str:
    """Produces a deterministic grounded RAG answer citing candidate names and pages."""
    ctx_match = re.search(
        r"CANDIDATE RESUMES CONTEXT:\s*(.*?)\s*---\s*### QUESTION",
        prompt,
        flags=re.DOTALL,
    )
    context = ctx_match.group(1) if ctx_match else ""
    headers = re.findall(r"\[Candidate (?:Name|File): ([^\]]+)\]", context)
    if headers:
        citations = ", ".join(headers[:3])
        return f"Based on the indexed resumes ({citations}), the candidate matches the requested engineering skills."
    return "Based on the indexed candidate resumes, relevant technical experience was found."


class StubChatGoogleGenerativeAI:
    """Offline deterministic stub replacing ChatGoogleGenerativeAI across tests."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.model = kwargs.get("model", "gemini-1.5-flash")

    def invoke(self, prompt: str) -> SimpleNamespace:
        text = str(prompt)
        if "Analyze the following Job Description" in text:
            jd_match = re.search(
                r"Job Description:\s*(.*?)\s*Respond ONLY",
                text,
                flags=re.DOTALL,
            )
            jd_text = jd_match.group(1).strip() if jd_match else text
            title, reqs = job_service.fallback_extract_requirements(jd_text)
            return SimpleNamespace(content=json.dumps({"title": title, "requirements": reqs}))

        if "JOB REQUIREMENTS:" in text and "CANDIDATE RESUME CONTENT" in text:
            return SimpleNamespace(content=_build_scoring_json(text))

        if "## Retrieved Context (from resumes vector DB)" in text:
            return SimpleNamespace(
                content=json.dumps(
                    {
                        "answer_relevance": 5,
                        "groundedness": 5,
                        "coherence": 5,
                        "completeness": 5,
                        "hallucination_risk": 5,
                        "eval_reasoning": "Deterministic offline evaluation.",
                    }
                )
            )

        return SimpleNamespace(content=_build_rag_answer(text))

    def stream(self, prompt: str) -> Iterator[SimpleNamespace]:
        answer = _build_rag_answer(str(prompt))
        midpoint = max(1, len(answer) // 2)
        yield SimpleNamespace(content=answer[:midpoint])
        yield SimpleNamespace(content=answer[midpoint:])


@pytest.fixture(autouse=True)
def isolated_test_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Automatically isolates every test from cloud APIs, DBs, storage, and local disk."""
    orig_use_local = settings.use_local_doubles
    orig_app_env = settings.app_env
    orig_jwt_secret = settings.supabase_jwt_secret
    orig_metrics_db = metrics_store.db_path

    settings.use_local_doubles = True
    settings.app_env = "test"
    settings.supabase_jwt_secret = TEST_JWT_SECRET

    supabase_client.reset_clients()
    security.reset_jwks_cache()
    reset_user_cache()
    db.use_memory_backend()
    db.reset()
    storage_service.reset_storage_backend()
    storage_service.use_memory_storage()
    vector_service.reset_vector_backend()
    vector_service.use_memory_vector_backend()
    vector_service.reset_embedder()
    reset_rate_limits()
    scoring_service._GEMINI_QUOTA_EXHAUSTED = False

    metrics_store.db_path = str(tmp_path / "aiops_metrics_test.db")
    metrics_store._init_db()

    # Deterministically stub ChatGoogleGenerativeAI across all backend callers
    monkeypatch.setattr(utils, "ChatGoogleGenerativeAI", StubChatGoogleGenerativeAI)
    monkeypatch.setattr(scoring_service, "ChatGoogleGenerativeAI", StubChatGoogleGenerativeAI)
    monkeypatch.setattr(job_service, "ChatGoogleGenerativeAI", StubChatGoogleGenerativeAI)
    monkeypatch.setattr(aiops_evaluator, "ChatGoogleGenerativeAI", StubChatGoogleGenerativeAI)

    yield

    db.reset()
    storage_service.reset_storage_backend()
    vector_service.reset_vector_backend()
    vector_service.reset_embedder()
    security.reset_jwks_cache()
    reset_user_cache()
    supabase_client.reset_clients()
    reset_rate_limits()
    scoring_service._GEMINI_QUOTA_EXHAUSTED = False

    settings.use_local_doubles = orig_use_local
    settings.app_env = orig_app_env
    settings.supabase_jwt_secret = orig_jwt_secret
    metrics_store.db_path = orig_metrics_db


@pytest.fixture
def org_a_id() -> str:
    return ORG_A_ID


@pytest.fixture
def org_b_id() -> str:
    return ORG_B_ID


@pytest.fixture
def auth_headers_org_a() -> Dict[str, str]:
    token = make_test_jwt(
        user_id=USER_A_ID,
        org_id=ORG_A_ID,
        email="recruiter-a@org-a.test",
        role="recruiter",
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def auth_headers_org_b() -> Dict[str, str]:
    token = make_test_jwt(
        user_id=USER_B_ID,
        org_id=ORG_B_ID,
        email="recruiter-b@org-b.test",
        role="recruiter",
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
