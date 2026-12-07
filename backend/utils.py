"""
Async RAG Retrieval, Prompt Assembly & Streaming Utilities
==========================================================
Queries tenant-isolated pgvector resume chunks, enriches context with real
candidate names from PostgreSQL, and runs non-blocking Gemini inference.
"""

import asyncio
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncGenerator, Dict, List, Optional, Tuple

try:
    from langchain_core.prompts import ChatPromptTemplate
except ImportError:  # pragma: no cover
    from langchain.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI

from backend.aiops_evaluator import evaluate_async
from backend.aiops_metrics import QueryMetrics, metrics_store
from backend.core.config import settings
from backend.services import vector_service
from backend.services.db_service import db


def get_api_key() -> str:
    return settings.effective_api_key


def estimate_tokens(text: str) -> int:
    """Approximate token count (~4 characters per token for English)."""
    return max(1, len(text) // 4) if text else 0


PROMPT_TEMPLATE = """
You are an expert HR Technical Recruiter and Talent Screener assistant.
Your task is to analyze candidate resumes in relation to the Job Description, and answer questions with high precision and actionable insights.

---
### JOB DESCRIPTION:
{job_description}

---
### CANDIDATE RESUMES CONTEXT:
{context}

---
### QUESTION / SCREENING REQUEST:
{question}

---
### INSTRUCTIONS:
- Base your answers directly on the candidate resumes provided in the context.
- ALWAYS identify and refer to candidates by their REAL full human name (e.g. **Aaryan Palve**, **Piyush Choudhari**, **Rushikesh Kulkarni**), NOT as "Candidate Resume_1.pdf", "Candidate 1", or by their filename.
- Highlight specific strengths, matched skills, gaps, or flags where relevant.
- Format your response clearly using markdown headings, bullet points, and bold candidate names.
- Keep your analysis concise, structured, and actionable (around 200-350 words).
- If no candidates match a specific criterion, state that objectively.
"""


def _chat_model_candidates() -> List[str]:
    return list(
        dict.fromkeys(
            ([settings.gemini_chat_model] if settings.gemini_chat_model else [])
            + [
                "gemini-1.5-flash",
                "gemini-2.0-flash",
                "gemini-1.5-flash-8b",
                "gemini-flash-latest",
            ]
        )
    )


async def prepare_rag_context(
    job_description: str,
    question: str,
    org_id: str = "",
    job_id: Optional[str] = None,
    candidate_filter: Optional[str] = None,
    database_path: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str], QueryMetrics, float, str, Optional[str]]:
    """
    Async RAG preparation: tenant-scoped pgvector retrieval, candidate filtering,
    per-source diversity capping, candidate name enrichment, and prompt assembly.
    Returns: (context_text, prompt, metrics, e2e_start, api_key, error_message)
    """
    query_id = str(uuid.uuid4())[:8]
    metrics = QueryMetrics(
        query_id=query_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        question=(question or "")[:300],
    )
    e2e_start = time.perf_counter()

    raw_api_key = get_api_key()
    has_real_key = bool(raw_api_key and "your_gemini_api_key_here" not in raw_api_key.lower())
    if not has_real_key and not settings.use_local_doubles:
        metrics.status = "error"
        metrics.error_message = "Gemini API key missing"
        metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
        metrics_store.log_query(metrics)
        return (
            None,
            None,
            metrics,
            e2e_start,
            "",
            "⚠️ **Gemini API Key Missing:** Please set your `GOOGLE_API_KEY` in the `.env` file at the root of the project to enable AI responses.\n\n"
            "You can obtain a free API key at [Google AI Studio](https://aistudio.google.com/).",
        )

    effective_key = raw_api_key if has_real_key else "local-double-key"

    try:
        # ── 1. Tenant Chunk Count Check ──
        embed_start = time.perf_counter()
        total_docs = await vector_service.count_chunks(org_id)
        metrics.embedding_latency_ms = round((time.perf_counter() - embed_start) * 1000, 2)

        if total_docs == 0:
            metrics.status = "error"
            metrics.error_message = "Vector database contains zero indexed chunks"
            metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
            metrics_store.log_query(metrics)
            return (
                None,
                None,
                metrics,
                e2e_start,
                effective_key,
                "⚠️ **Resume database is empty.** Please upload candidate resumes in PDF format before querying.",
            )

        # ── 2. Vector Retrieval (Tenant-Scoped pgvector) ──
        retrieval_start = time.perf_counter()
        filter_term = candidate_filter.strip() if candidate_filter else ""
        search_query = f"{filter_term} {question} {(job_description or '')[:400]}".strip()
        fetch_k = min(total_docs, 24)
        target_k = min(total_docs, 10)

        raw_results = await vector_service.similarity_search(
            search_query,
            org_id=org_id,
            limit=fetch_k,
        )
        metrics.retrieval_latency_ms = round((time.perf_counter() - retrieval_start) * 1000, 2)

        if not raw_results:
            metrics.status = "error"
            metrics.error_message = "No matching chunks found"
            metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
            metrics_store.log_query(metrics)
            return (
                None,
                None,
                metrics,
                e2e_start,
                effective_key,
                "No matching resume information could be retrieved for this query.",
            )

        # Filter and prioritize chunks per candidate source
        q_lower = question.lower()
        target_lower = filter_term.lower()
        per_source_counts: Dict[str, int] = {}
        results: List[vector_service.ChunkResult] = []
        overflow: List[vector_service.ChunkResult] = []

        for chunk in raw_results:
            src_name = Path(chunk.filename or "unknown").name
            is_target = bool(target_lower and (target_lower in src_name.lower()))
            cap = 6 if is_target else (4 if src_name.lower() in q_lower else 2)
            count = per_source_counts.get(src_name, 0)
            if is_target:
                results.insert(0, chunk)
                per_source_counts[src_name] = count + 1
            elif count < cap:
                results.append(chunk)
                per_source_counts[src_name] = count + 1
            else:
                overflow.append(chunk)
            if len(results) >= target_k:
                break

        if len(results) < target_k and overflow:
            results.extend(overflow[: target_k - len(results)])

        # Lookup candidate real names from PostgreSQL / db_service
        filename_to_cand: Dict[str, Dict[str, object]] = {}
        try:
            rows = await db.list_candidates_for_org(org_id, job_id=job_id)
            for r in rows:
                fname = r.get("filename")
                cname = r.get("name") or r.get("candidate_name")
                if fname and cname:
                    filename_to_cand[fname.lower()] = {
                        "filename": fname,
                        "name": cname,
                        "fit_score": r.get("fit_score", 0),
                    }
        except Exception as db_err:
            logging.warning(f"Could not load candidate names for RAG context: {db_err}")

        # Compute retrieval quality metrics & assemble context with page citations
        scores = [max(0.0, 1.0 - float(r.distance)) for r in results]
        unique_files = set()
        context_blocks = []
        for r in results:
            src_name = Path(r.filename or "unknown").name
            if r.filename:
                unique_files.add(src_name)

            c_info = filename_to_cand.get(src_name.lower())
            if (
                c_info
                and c_info.get("name")
                and str(c_info["name"]).lower() not in ("candidate", "candidat", "resume")
            ):
                cand_header = f"[Candidate Name: {c_info['name']} (File: {src_name}, Page {r.page_number})]"
            else:
                cand_header = f"[Candidate File: {src_name}, Page {r.page_number}]"
            context_blocks.append(f"{cand_header}\n{r.chunk_text}")

        metrics.chunks_retrieved = len(results)
        metrics.avg_similarity_score = round(sum(scores) / len(scores), 4)
        metrics.min_similarity_score = round(min(scores), 4)
        metrics.max_similarity_score = round(max(scores), 4)
        metrics.unique_sources = len(unique_files)

        context_text = "\n\n---\n\n".join(context_blocks)
        metrics.context_length_chars = len(context_text)

        # ── 3. Prompt Assembly ──
        prompt_template = ChatPromptTemplate.from_template(PROMPT_TEMPLATE)
        final_question = question
        if filter_term:
            final_question = f"[Focus Candidate: {filter_term}]\n{question}"

        prompt = prompt_template.format(
            job_description=job_description if (job_description or "").strip() else "General Technical Screening",
            context=context_text,
            question=final_question,
        )
        metrics.estimated_input_tokens = estimate_tokens(prompt)

        return context_text, prompt, metrics, e2e_start, effective_key, None

    except Exception as e:
        metrics.status = "error"
        metrics.error_message = str(e)[:250]
        metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
        metrics_store.log_query(metrics)
        logging.error(f"Error in prepare_rag_context: {e}", exc_info=True)
        return None, None, metrics, e2e_start, effective_key, f"❌ **An error occurred while preparing context:** {str(e)}"


async def query_rag(
    job_description: str,
    question: str,
    org_id: str = "",
    job_id: Optional[str] = None,
    candidate_filter: Optional[str] = None,
    database_path: Optional[str] = None,
) -> str:
    """
    Queries the RAG pipeline using pgvector context and Gemini Flash,
    instrumented with AIOps metrics collection and async auto-eval.
    """
    context_text, prompt, metrics, e2e_start, api_key, error_msg = await prepare_rag_context(
        job_description=job_description,
        question=question,
        org_id=org_id,
        job_id=job_id,
        candidate_filter=candidate_filter,
        database_path=database_path,
    )
    if error_msg:
        return error_msg

    try:
        llm_start = time.perf_counter()
        candidate_models = _chat_model_candidates()
        response = None
        last_error = None
        fallback_count = 0
        model_used = ""

        for m_name in candidate_models:
            try:
                model = ChatGoogleGenerativeAI(
                    model=m_name,
                    google_api_key=api_key,
                    max_output_tokens=1024,
                    max_retries=2,
                    timeout=25,
                )
                response = await asyncio.to_thread(model.invoke, prompt)
                model_used = m_name
                break
            except Exception as model_err:
                last_error = model_err
                fallback_count += 1
                logging.warning(f"[AIOps] Model {m_name} failed: {model_err}, trying fallback...")
                if "503" in str(model_err) or "UNAVAILABLE" in str(model_err):
                    await asyncio.sleep(1.0)

        metrics.llm_latency_ms = round((time.perf_counter() - llm_start) * 1000, 2)
        metrics.model_used = model_used
        metrics.model_fallback_count = fallback_count

        if response is None:
            metrics.status = "error"
            metrics.error_message = str(last_error)[:200]
            metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
            metrics_store.log_query(metrics)
            raise last_error  # type: ignore[misc]

        raw_content = response.content if hasattr(response, "content") else str(response)
        if isinstance(raw_content, list):
            parts = []
            for item in raw_content:
                if isinstance(item, dict) and "text" in item:
                    parts.append(item["text"])
                elif isinstance(item, str):
                    parts.append(item)
                elif hasattr(item, "text"):
                    parts.append(item.text)
                else:
                    parts.append(str(item))
            answer_text = "\n".join(parts).strip()
        else:
            answer_text = str(raw_content).strip()

        metrics.response_length_chars = len(answer_text)
        metrics.estimated_output_tokens = estimate_tokens(answer_text)
        metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
        metrics.status = "success"
        metrics.estimated_cost_usd = round(
            (metrics.estimated_input_tokens * 0.000000075)
            + (metrics.estimated_output_tokens * 0.0000003),
            6,
        )

        metrics_store.log_query(metrics)

        eval_key = get_api_key()
        if eval_key and not settings.use_local_doubles:
            evaluate_async(
                query_id=metrics.query_id,
                question=question,
                context=context_text or "",
                answer=answer_text,
                api_key=eval_key,
                callback=lambda qid, scores: metrics_store.update_evaluation(qid, scores),
            )

        return answer_text

    except Exception as e:
        metrics.status = "error"
        metrics.error_message = str(e)[:250]
        metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
        metrics_store.log_query(metrics)
        logging.error(f"Error in query_rag: {e}", exc_info=True)
        err_str = str(e)
        if "503" in err_str or "UNAVAILABLE" in err_str:
            return (
                "⚠️ **Gemini API is temporarily overloaded (`503 UNAVAILABLE`).** "
                "All fallback models are currently experiencing high demand. Please retry in a few seconds."
            )
        return f"❌ **An error occurred while analyzing resumes:** {err_str}"


async def stream_rag(
    job_description: str,
    question: str,
    org_id: str = "",
    job_id: Optional[str] = None,
    candidate_filter: Optional[str] = None,
    database_path: Optional[str] = None,
) -> AsyncGenerator[str, None]:
    """
    Async generator that streams LLM tokens over Server-Sent Events (SSE)
    without blocking the FastAPI event loop.
    Yields format: 'data: {...}\\n\\n'
    """
    context_text, prompt, metrics, e2e_start, api_key, error_msg = await prepare_rag_context(
        job_description=job_description,
        question=question,
        org_id=org_id,
        job_id=job_id,
        candidate_filter=candidate_filter,
        database_path=database_path,
    )
    if error_msg:
        yield f"data: {json.dumps({'error': error_msg})}\n\n"
        return

    llm_start = time.perf_counter()
    candidate_models = _chat_model_candidates()

    full_answer_parts: List[str] = []
    streaming_succeeded = False
    model_used = ""
    fallback_count = 0
    last_error: Optional[Exception] = None

    loop = asyncio.get_running_loop()

    for m_name in candidate_models:
        try:
            model = ChatGoogleGenerativeAI(
                model=m_name,
                google_api_key=api_key,
                max_output_tokens=1024,
                max_retries=2,
                timeout=25,
            )

            queue: asyncio.Queue = asyncio.Queue()

            def _stream_worker(active_model=model) -> None:
                try:
                    for chunk in active_model.stream(prompt):
                        loop.call_soon_threadsafe(queue.put_nowait, ("chunk", chunk))
                    loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
                except Exception as exc:
                    loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))

            worker = threading.Thread(target=_stream_worker, daemon=True)
            worker.start()

            while True:
                kind, payload = await queue.get()
                if kind == "done":
                    break
                if kind == "error":
                    raise payload

                raw_chunk = payload.content if hasattr(payload, "content") else str(payload)
                if isinstance(raw_chunk, list):
                    chunk_text = "".join(
                        item.get("text", "") if isinstance(item, dict) else str(item)
                        for item in raw_chunk
                    )
                else:
                    chunk_text = str(raw_chunk)

                if chunk_text:
                    full_answer_parts.append(chunk_text)
                    yield f"data: {json.dumps({'token': chunk_text})}\n\n"

            streaming_succeeded = True
            model_used = m_name
            break
        except Exception as model_err:
            last_error = model_err
            fallback_count += 1
            logging.warning(f"[AIOps] Stream fallback from {m_name}: {model_err}")
            if "503" in str(model_err) or "UNAVAILABLE" in str(model_err):
                await asyncio.sleep(1.0)

    metrics.llm_latency_ms = round((time.perf_counter() - llm_start) * 1000, 2)
    metrics.model_used = model_used
    metrics.model_fallback_count = fallback_count

    if not streaming_succeeded:
        err_msg = str(last_error)
        metrics.status = "error"
        metrics.error_message = err_msg[:200]
        metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
        metrics_store.log_query(metrics)
        yield f"data: {json.dumps({'error': f'Streaming failed: {err_msg}'})}\n\n"
        return

    full_answer = "".join(full_answer_parts).strip()
    metrics.response_length_chars = len(full_answer)
    metrics.estimated_output_tokens = estimate_tokens(full_answer)
    metrics.total_e2e_latency_ms = round((time.perf_counter() - e2e_start) * 1000, 2)
    metrics.status = "success"
    metrics.estimated_cost_usd = round(
        (metrics.estimated_input_tokens * 0.000000075)
        + (metrics.estimated_output_tokens * 0.0000003),
        6,
    )

    metrics_store.log_query(metrics)

    eval_key = get_api_key()
    if eval_key and not settings.use_local_doubles:
        evaluate_async(
            query_id=metrics.query_id,
            question=question,
            context=context_text or "",
            answer=full_answer,
            api_key=eval_key,
            callback=lambda qid, scores: metrics_store.update_evaluation(qid, scores),
        )

    yield f"data: {json.dumps({'done': True, 'query_id': metrics.query_id, 'answer': full_answer})}\n\n"
