from dataclasses import dataclass
import time
from typing import Dict, Optional

import httpx

from backend.core.config import settings

LANGUAGE_MAP: Dict[str, Dict[str, str]] = {
    "python": {"language": "python", "version": "3.10.0", "filename": "main.py"},
    "javascript": {"language": "javascript", "version": "18.15.0", "filename": "main.js"},
    "java": {"language": "java", "version": "15.0.2", "filename": "Main.java"},
    "cpp": {"language": "c++", "version": "10.2.0", "filename": "main.cpp"},
}


@dataclass
class ExecutionResult:
    stdout: str
    stderr: str
    exit_code: int
    runtime_ms: int
    timed_out: bool
    compile_error: Optional[str] = None


async def execute_code(
    language: str,
    source_code: str,
    stdin: str = "",
    timeout_ms: int = 3000,
) -> ExecutionResult:
    """Execute source code via the configured Piston API endpoint."""
    lang_key = (language or "").strip().lower()
    if lang_key not in LANGUAGE_MAP:
        raise ValueError(f"Unsupported language: {language}")

    lang_cfg = LANGUAGE_MAP[lang_key]
    url = f"{settings.piston_api_url.rstrip('/')}/execute"
    payload = {
        "language": lang_cfg["language"],
        "version": lang_cfg["version"],
        "files": [{"name": lang_cfg["filename"], "content": source_code}],
        "stdin": stdin,
        "run_timeout": timeout_ms,
    }

    start = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=max(timeout_ms / 1000.0 + 2.0, 5.0)) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
    except httpx.TimeoutException:
        return ExecutionResult(
            stdout="",
            stderr="Execution timed out",
            exit_code=124,
            runtime_ms=timeout_ms,
            timed_out=True,
        )

    elapsed_ms = int((time.monotonic() - start) * 1000)

    compile_block = data.get("compile") or {}
    compile_code = compile_block.get("code", 0)
    if compile_code not in (0, None):
        compile_err = compile_block.get("stderr") or compile_block.get("output") or "Compilation failed"
        return ExecutionResult(
            stdout=compile_block.get("stdout", ""),
            stderr=compile_err,
            exit_code=int(compile_code),
            runtime_ms=elapsed_ms,
            timed_out=False,
            compile_error=compile_err,
        )

    run_block = data.get("run") or {}
    return ExecutionResult(
        stdout=run_block.get("stdout", ""),
        stderr=run_block.get("stderr", ""),
        exit_code=int(run_block.get("code", 0) or 0),
        runtime_ms=elapsed_ms,
        timed_out=run_block.get("signal") == "SIGKILL",
    )
