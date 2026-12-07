from dataclasses import asdict
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.core.dependencies import get_current_user
from backend.core.security import UserClaims
from backend.services.code_runner import execute_code
from backend.services.db_service import db

router = APIRouter(tags=["coding"])


class CodeRunRequest(BaseModel):
    language: str
    source_code: str
    stdin: str = ""
    timeout_ms: int = 3000


class CodeSubmitRequest(BaseModel):
    problem_id: str
    language: str
    source_code: str
    session_id: Optional[str] = None


@router.post("/api/code/run")
async def run_code(
    req: CodeRunRequest,
    user: UserClaims = Depends(get_current_user),
) -> Dict[str, Any]:
    """Run arbitrary code against Piston without persisting a submission."""
    try:
        result = await execute_code(
            language=req.language,
            source_code=req.source_code,
            stdin=req.stdin,
            timeout_ms=req.timeout_ms,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return asdict(result)


@router.post("/api/code/submit")
async def submit_code(
    req: CodeSubmitRequest,
    user: UserClaims = Depends(get_current_user),
) -> Dict[str, Any]:
    """Evaluate a solution against a problem's test cases and save the submission."""
    problem = await db.get_problem(req.problem_id)
    if not problem:
        raise HTTPException(status_code=404, detail="Problem not found")

    test_cases: List[Dict[str, Any]] = problem.get("test_cases") or []
    results: List[Dict[str, Any]] = []
    passed_count = 0

    for tc in test_cases:
        stdin = tc.get("input", "")
        expected = str(tc.get("expected_output", "")).strip()
        try:
            exec_res = await execute_code(
                language=req.language,
                source_code=req.source_code,
                stdin=stdin,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        actual = exec_res.stdout.strip()
        passed = (exec_res.exit_code == 0) and (not exec_res.timed_out) and (actual == expected)
        if passed:
            passed_count += 1
        results.append(
            {
                "input": stdin,
                "expected": expected,
                "actual": actual,
                "passed": passed,
                "stderr": exec_res.stderr,
                "runtime_ms": exec_res.runtime_ms,
                "timed_out": exec_res.timed_out,
                "compile_error": exec_res.compile_error,
            }
        )

    total = len(test_cases)
    all_passed = passed_count == total if total > 0 else True
    submission_payload = {
        "problem_id": req.problem_id,
        "user_id": user.user_id,
        "session_id": req.session_id,
        "language": req.language,
        "source_code": req.source_code,
        "passed": passed_count,
        "total": total,
        "all_passed": all_passed,
        "results": results,
    }
    saved = await db.save_submission(submission_payload)
    return {
        "submission": saved,
        "passed": passed_count,
        "total": total,
        "all_passed": all_passed,
        "results": results,
    }


@router.get("/api/problems")
async def list_problems(
    difficulty: Optional[str] = Query(default=None),
    user: UserClaims = Depends(get_current_user),
) -> Dict[str, Any]:
    """List coding problems, optionally filtered by difficulty."""
    problems = await db.list_problems()
    if difficulty:
        problems = [p for p in problems if p.get("difficulty") == difficulty]
    return {"problems": problems}


@router.get("/api/problems/{problem_id}")
async def get_problem(
    problem_id: str,
    user: UserClaims = Depends(get_current_user),
) -> Dict[str, Any]:
    """Fetch a single coding problem by ID."""
    problem = await db.get_problem(problem_id)
    if not problem:
        raise HTTPException(status_code=404, detail="Problem not found")
    return problem
