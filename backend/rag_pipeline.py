"""
RAG Ingestion & Chunking Pipeline (pgvector)
============================================
Splits sanitized resume pages into 1-indexed page-aware chunks using a
pure-Python recursive splitter and upserts embeddings into pgvector via
`backend.services.vector_service`.
"""

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.aiops_metrics import metrics_store
from backend.services import pdf_sanitizer, vector_service


def _split_text_recursive(
    text: str,
    chunk_size: int = 800,
    chunk_overlap: int = 80,
) -> List[str]:
    """Pure-Python recursive text splitter preserving semantic boundaries."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunk_size = max(1, int(chunk_size))
    chunk_overlap = max(0, min(int(chunk_overlap), chunk_size - 1))
    separators = ["\n\n", "\n", ". ", " ", ""]

    def _split_segment(segment: str, sep_idx: int) -> List[str]:
        if len(segment) <= chunk_size:
            return [segment]
        if sep_idx >= len(separators) - 1:
            step = max(1, chunk_size - chunk_overlap)
            return [
                segment[i : i + chunk_size].strip()
                for i in range(0, len(segment), step)
                if segment[i : i + chunk_size].strip()
            ]

        sep = separators[sep_idx]
        raw_parts = segment.split(sep) if sep else list(segment)
        # Re-split any oversized piece using the next finer separator
        parts: List[str] = []
        for p in raw_parts:
            if not p:
                continue
            if len(p) > chunk_size:
                parts.extend(_split_segment(p, sep_idx + 1))
            else:
                parts.append(p)

        merged: List[str] = []
        current = ""
        for p in parts:
            joiner = sep if current and sep and len(p) <= chunk_size else ""
            candidate = f"{current}{joiner}{p}" if current else p
            if len(candidate) <= chunk_size:
                current = candidate
            else:
                if current.strip():
                    merged.append(current.strip())
                if chunk_overlap > 0 and current:
                    tail = current[-chunk_overlap:]
                    overlap_joiner = sep if sep and not tail.endswith(sep) else ""
                    with_overlap = f"{tail}{overlap_joiner}{p}".strip()
                    current = with_overlap if len(with_overlap) <= chunk_size else p
                else:
                    current = p
        if current.strip():
            merged.append(current.strip())
        return merged

    return _split_segment(cleaned, 0)


def chunk_pages(
    pages: List[str],
    chunk_size: int = 800,
    chunk_overlap: int = 80,
) -> List[Dict[str, Any]]:
    """
    Splits per-page resume text into chunks while preserving exact 1-indexed `page_number`.
    """
    chunks: List[Dict[str, Any]] = []
    for idx, page_text in enumerate(pages):
        page_number = idx + 1
        for chunk_text in _split_text_recursive(
            page_text,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        ):
            chunks.append(
                {
                    "page_number": page_number,
                    "chunk_text": chunk_text,
                }
            )
    return chunks


async def index_resume_pages(
    resume_id: str,
    filename: str,
    pages: List[str],
    org_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Sanitizes pages, splits them into 1-indexed chunks, upserts embeddings into
    pgvector, and records pipeline metrics.
    """
    start_time = time.perf_counter()
    try:
        clean_pages = pdf_sanitizer.sanitize_pages(pages)
        page_chunks = chunk_pages(clean_pages)
        if not page_chunks:
            elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
            metrics_store.log_pipeline_run(
                docs_loaded=len(clean_pages),
                chunks_created=0,
                chunks_added=0,
                latency_ms=elapsed_ms,
                status="empty",
            )
            return {
                "status": "empty",
                "documents_loaded": len(clean_pages),
                "chunks_created": 0,
                "new_chunks_added": 0,
                "total_chunks": 0,
                "pipeline_latency_ms": elapsed_ms,
            }

        added = await vector_service.upsert_resume_chunks(
            resume_id=resume_id,
            chunks=page_chunks,
            org_id=org_id,
            filename=filename,
        )
        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
        metrics_store.log_pipeline_run(
            docs_loaded=len(clean_pages),
            chunks_created=len(page_chunks),
            chunks_added=added,
            latency_ms=elapsed_ms,
            status="success",
        )
        return {
            "status": "success",
            "documents_loaded": len(clean_pages),
            "chunks_created": len(page_chunks),
            "new_chunks_added": added,
            "total_chunks": added,
            "pipeline_latency_ms": elapsed_ms,
        }
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
        metrics_store.log_pipeline_run(
            docs_loaded=0,
            chunks_created=0,
            chunks_added=0,
            latency_ms=elapsed_ms,
            status="error",
            error=str(exc)[:250],
        )
        raise


class RAGPipeline:
    """Async RAG ingestion pipeline delegating to pgvector via `index_resume_pages`."""

    def __init__(
        self,
        data_path: str = "",
        database_path: str = "",
        document_type: str = "pdf",
    ) -> None:
        self.data_path = str(Path(data_path).resolve()) if data_path else ""
        self.database_path = database_path
        self.document_type = document_type

    async def run_pipeline(
        self,
        resumes_data: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Indexes a list of in-memory resume payloads:
            [{"resume_id": str, "filename": str, "pages": List[str], "org_id": Optional[str]}]
        """
        start_time = time.perf_counter()
        items = list(resumes_data or [])

        if not items and self.data_path and Path(self.data_path).exists():
            for pfile in Path(self.data_path).glob("*.pdf"):
                if not pfile.is_file():
                    continue
                try:
                    pages = pdf_sanitizer.extract_and_sanitize_pdf_bytes(pfile.read_bytes())
                    items.append(
                        {
                            "resume_id": "",
                            "filename": pfile.name,
                            "pages": pages,
                            "org_id": None,
                        }
                    )
                except Exception as exc:
                    logging.warning(f"[RAGPipeline] Skipping {pfile.name}: {exc}")

        if not items:
            elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
            metrics_store.log_pipeline_run(0, 0, 0, elapsed_ms, status="empty")
            return {
                "status": "empty",
                "message": "No documents found to process.",
                "documents_loaded": 0,
                "chunks_created": 0,
                "new_chunks_added": 0,
                "total_chunks": 0,
                "pipeline_latency_ms": elapsed_ms,
            }

        docs_loaded = 0
        chunks_created = 0
        chunks_added = 0
        for item in items:
            rid = item.get("resume_id") or ""
            fname = item.get("filename") or "resume.pdf"
            pages = item.get("pages") or []
            org_id = item.get("org_id")
            if not rid or not pages:
                continue
            res = await index_resume_pages(
                resume_id=rid,
                filename=fname,
                pages=pages,
                org_id=org_id,
            )
            docs_loaded += res.get("documents_loaded", 0)
            chunks_created += res.get("chunks_created", 0)
            chunks_added += res.get("new_chunks_added", 0)

        elapsed_ms = round((time.perf_counter() - start_time) * 1000, 2)
        return {
            "status": "success" if chunks_added > 0 else "empty",
            "documents_loaded": docs_loaded,
            "chunks_created": chunks_created,
            "new_chunks_added": chunks_added,
            "total_chunks": chunks_added,
            "pipeline_latency_ms": elapsed_ms,
        }
