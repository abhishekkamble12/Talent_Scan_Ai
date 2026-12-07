"""
pgvector Resume Chunk Store & Embedding Service
===============================================
Replaces ChromaDB with tenant-isolated PostgreSQL pgvector storage
(`resume_chunks`) and provides an in-memory vector double for local/CI tests.
"""

import asyncio
import hashlib
import json
import logging
import math
import re
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from backend.core.config import settings
from backend.core.supabase_client import get_pool
from backend.services.db_service import db

EMBEDDING_DIM = 768


@dataclass
class ChunkResult:
    chunk_text: str
    page_number: int
    resume_id: str
    filename: str
    distance: float


def _parse_uuid(value: Optional[Any]) -> Optional[uuid.UUID]:
    if isinstance(value, uuid.UUID):
        return value
    if not value or not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value.strip())
    except (ValueError, AttributeError, TypeError):
        return None


def _deterministic_hash_embedding(text: str, dim: int = EMBEDDING_DIM) -> List[float]:
    """
    Produces a deterministic, L2-normalized 768-dim vector for offline tests.
    Uses token + character-ngram hashing so semantically overlapping texts
    yield smaller cosine distances.
    """
    vec = [0.0] * dim
    tokens = re.findall(r"[a-z0-9+#.-]+", (text or "").lower())
    if not tokens:
        tokens = [(text or "empty").lower()]

    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        # Use 4 independent projections per token
        for offset in range(0, 16, 4):
            idx = int.from_bytes(digest[offset : offset + 4], "big") % dim
            sign = 1.0 if (digest[offset + 16] & 1) == 0 else -1.0
            vec[idx] += sign

    # Also mix full-text digest so distinct empty/short strings remain separated
    full_digest = hashlib.sha256((text or "").encode("utf-8")).digest()
    for i in range(0, 32, 2):
        idx = int.from_bytes(full_digest[i : i + 2], "big") % dim
        vec[idx] += 0.25

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    else:
        vec[0] = 1.0
    return vec


def _cosine_distance(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 1.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 1.0
    cos_sim = max(-1.0, min(1.0, dot / (na * nb)))
    return float(1.0 - cos_sim)


_custom_embedder: Any = None
_cloud_embedder: Any = None


def set_embedder(embedder: Any) -> None:
    """Injects a custom embedder (object with embed_query/embed_documents or callable) for tests."""
    global _custom_embedder
    _custom_embedder = embedder


def reset_embedder() -> None:
    global _custom_embedder, _cloud_embedder
    _custom_embedder = None
    _cloud_embedder = None


def _should_use_local_embedder() -> bool:
    api_key = settings.effective_api_key
    return bool(
        settings.use_local_doubles
        or not api_key
        or "your_gemini_api_key_here" in api_key.lower()
    )


def _get_embedder() -> Any:
    global _cloud_embedder
    if _custom_embedder is not None:
        return _custom_embedder
    if _should_use_local_embedder():
        return None
    if _cloud_embedder is None:
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        _cloud_embedder = GoogleGenerativeAIEmbeddings(
            model=settings.gemini_embedding_model,
            google_api_key=settings.effective_api_key,
        )
    return _cloud_embedder


async def embed_text(text: str) -> List[float]:
    """Computes a 768-dim embedding vector for a single string without blocking the event loop."""
    embedder = _get_embedder()
    if embedder is None:
        return _deterministic_hash_embedding(text)

    if hasattr(embedder, "aembed_query"):
        vec = await embedder.aembed_query(text)
    elif hasattr(embedder, "embed_query"):
        vec = await asyncio.to_thread(embedder.embed_query, text)
    elif callable(embedder):
        res = embedder(text)
        vec = await res if asyncio.iscoroutine(res) else res
    else:
        raise TypeError("Injected embedder must implement embed_query(), aembed_query(), or be callable.")

    return [float(x) for x in vec]


async def embed_batch(texts: List[str]) -> List[List[float]]:
    """Computes embeddings for a batch of texts before opening a DB write transaction."""
    if not texts:
        return []
    embedder = _get_embedder()
    if embedder is None:
        return [_deterministic_hash_embedding(t) for t in texts]

    if hasattr(embedder, "aembed_documents"):
        vecs = await embedder.aembed_documents(texts)
        return [[float(x) for x in v] for v in vecs]
    if hasattr(embedder, "embed_documents"):
        vecs = await asyncio.to_thread(embedder.embed_documents, texts)
        return [[float(x) for x in v] for v in vecs]

    return [await embed_text(t) for t in texts]


class VectorBackend(ABC):
    @abstractmethod
    async def upsert_resume_chunks(
        self,
        resume_id: str,
        chunks: List[Dict[str, Any]],
        org_id: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> int:
        ...

    @abstractmethod
    async def similarity_search(
        self,
        query_text: str,
        org_id: str,
        limit: int = 24,
    ) -> List[ChunkResult]:
        ...

    @abstractmethod
    async def count_chunks(self, org_id: str) -> int:
        ...

    @abstractmethod
    async def delete_resume_chunks(self, resume_id: str) -> int:
        ...


class InMemoryVectorBackend(VectorBackend):
    """In-memory pgvector double with strict org_id isolation and atomic replacement."""

    def __init__(self) -> None:
        self._chunks_by_resume: Dict[str, List[Dict[str, Any]]] = {}

    async def upsert_resume_chunks(
        self,
        resume_id: str,
        chunks: List[Dict[str, Any]],
        org_id: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> int:
        resume_uuid = _parse_uuid(resume_id)
        if resume_uuid is None:
            return 0
        rid = str(resume_uuid)

        resolved_org = str(_parse_uuid(org_id)) if _parse_uuid(org_id) else (org_id or "")
        resolved_filename = filename or ""

        if not resolved_org or not resolved_filename:
            try:
                cand = await db.get_candidate(rid)
                if cand:
                    if not resolved_org:
                        resolved_org = str(cand.get("org_id") or "")
                    if not resolved_filename:
                        resolved_filename = str(cand.get("filename") or "")
            except Exception as exc:
                logging.debug(f"[VectorService] Could not resolve candidate metadata for {rid}: {exc}")

        if not resolved_filename:
            resolved_filename = "resume.pdf"

        texts = [c.get("chunk_text", "") for c in chunks]
        embeddings = await embed_batch(texts)

        new_rows: List[Dict[str, Any]] = []
        for c, emb in zip(chunks, embeddings):
            c_org = c.get("org_id") or resolved_org
            c_fname = c.get("filename") or resolved_filename
            new_rows.append(
                {
                    "id": str(uuid.uuid4()),
                    "resume_id": rid,
                    "org_id": str(c_org) if c_org else "",
                    "filename": c_fname,
                    "page_number": int(c.get("page_number", 1)),
                    "chunk_text": c.get("chunk_text", ""),
                    "embedding": emb,
                }
            )

        # Atomic replacement after all embeddings succeeded
        self._chunks_by_resume[rid] = new_rows
        return len(new_rows)

    async def similarity_search(
        self,
        query_text: str,
        org_id: str,
        limit: int = 24,
    ) -> List[ChunkResult]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return []
        target_org = str(org_uuid)

        q_emb = await embed_text(query_text)
        scored: List[ChunkResult] = []
        for rows in self._chunks_by_resume.values():
            for row in rows:
                if row.get("org_id") != target_org:
                    continue
                dist = _cosine_distance(q_emb, row["embedding"])
                scored.append(
                    ChunkResult(
                        chunk_text=row["chunk_text"],
                        page_number=int(row["page_number"]),
                        resume_id=row["resume_id"],
                        filename=row["filename"],
                        distance=dist,
                    )
                )

        scored.sort(key=lambda item: (item.distance, item.page_number))
        return scored[: max(0, int(limit))]

    async def count_chunks(self, org_id: str) -> int:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return 0
        target_org = str(org_uuid)
        return sum(
            1
            for rows in self._chunks_by_resume.values()
            for row in rows
            if row.get("org_id") == target_org
        )

    async def delete_resume_chunks(self, resume_id: str) -> int:
        resume_uuid = _parse_uuid(resume_id)
        if resume_uuid is None:
            return 0
        removed = self._chunks_by_resume.pop(str(resume_uuid), [])
        return len(removed)

    def clear(self) -> None:
        self._chunks_by_resume.clear()


class PostgresVectorBackend(VectorBackend):
    """Production pgvector backend using asyncpg transactions."""

    async def upsert_resume_chunks(
        self,
        resume_id: str,
        chunks: List[Dict[str, Any]],
        org_id: Optional[str] = None,
        filename: Optional[str] = None,
    ) -> int:
        resume_uuid = _parse_uuid(resume_id)
        if resume_uuid is None:
            return 0

        # Compute ALL embeddings BEFORE opening the DB transaction so embedding
        # failures never wipe existing chunks.
        texts = [c.get("chunk_text", "") for c in chunks]
        embeddings = await embed_batch(texts)

        rows = [
            (
                uuid.uuid4(),
                resume_uuid,
                int(c.get("page_number", 1)),
                c.get("chunk_text", ""),
                json.dumps([float(x) for x in emb]),
            )
            for c, emb in zip(chunks, embeddings)
        ]

        pool = await get_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "DELETE FROM resume_chunks WHERE resume_id = $1",
                    resume_uuid,
                )
                if rows:
                    await conn.executemany(
                        """
                        INSERT INTO resume_chunks (id, resume_id, page_number, chunk_text, embedding)
                        VALUES ($1, $2, $3, $4, $5::vector)
                        """,
                        rows,
                    )
        return len(rows)

    async def similarity_search(
        self,
        query_text: str,
        org_id: str,
        limit: int = 24,
    ) -> List[ChunkResult]:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return []

        q_emb = await embed_text(query_text)
        q_vec = json.dumps([float(x) for x in q_emb])

        pool = await get_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT rc.chunk_text,
                       rc.page_number,
                       rc.resume_id::text AS resume_id,
                       r.filename,
                       rc.embedding <=> $1::vector AS distance
                FROM resume_chunks rc
                JOIN resumes r ON rc.resume_id = r.id
                WHERE r.org_id = $2
                ORDER BY distance ASC
                LIMIT $3
                """,
                q_vec,
                org_uuid,
                int(limit),
            )
        return [
            ChunkResult(
                chunk_text=r["chunk_text"],
                page_number=int(r["page_number"]),
                resume_id=str(r["resume_id"]),
                filename=r["filename"],
                distance=float(r["distance"]),
            )
            for r in rows
        ]

    async def count_chunks(self, org_id: str) -> int:
        org_uuid = _parse_uuid(org_id)
        if org_uuid is None:
            return 0
        pool = await get_pool()
        async with pool.acquire() as conn:
            count = await conn.fetchval(
                """
                SELECT COUNT(*)
                FROM resume_chunks rc
                JOIN resumes r ON rc.resume_id = r.id
                WHERE r.org_id = $1
                """,
                org_uuid,
            )
        return int(count or 0)

    async def delete_resume_chunks(self, resume_id: str) -> int:
        resume_uuid = _parse_uuid(resume_id)
        if resume_uuid is None:
            return 0
        pool = await get_pool()
        async with pool.acquire() as conn:
            status = await conn.execute(
                "DELETE FROM resume_chunks WHERE resume_id = $1",
                resume_uuid,
            )
        try:
            return int(str(status).split()[-1])
        except (ValueError, IndexError):
            return 0


_custom_backend: Optional[VectorBackend] = None
_memory_backend: Optional[InMemoryVectorBackend] = None
_postgres_backend: Optional[PostgresVectorBackend] = None


def get_vector_backend() -> VectorBackend:
    global _memory_backend, _postgres_backend
    if _custom_backend is not None:
        return _custom_backend

    if settings.use_local_doubles or not settings.is_cloud_db_configured:
        if settings.app_env == "production" and not settings.use_local_doubles:
            raise RuntimeError(
                "PostgreSQL/pgvector is not configured in production environment. "
                "Set DATABASE_URL."
            )
        if _memory_backend is None:
            _memory_backend = InMemoryVectorBackend()
        return _memory_backend

    if _postgres_backend is None:
        _postgres_backend = PostgresVectorBackend()
    return _postgres_backend


def set_vector_backend(backend: VectorBackend) -> None:
    global _custom_backend
    _custom_backend = backend


def use_memory_vector_backend() -> InMemoryVectorBackend:
    global _custom_backend, _memory_backend
    _memory_backend = InMemoryVectorBackend()
    _custom_backend = _memory_backend
    return _memory_backend


def reset_vector_backend() -> None:
    global _custom_backend, _memory_backend, _postgres_backend
    _custom_backend = None
    _memory_backend = None
    _postgres_backend = None
    reset_embedder()


async def upsert_resume_chunks(
    resume_id: str,
    chunks: List[Dict[str, Any]],
    org_id: Optional[str] = None,
    filename: Optional[str] = None,
) -> int:
    backend = get_vector_backend()
    return await backend.upsert_resume_chunks(
        resume_id=resume_id,
        chunks=chunks,
        org_id=org_id,
        filename=filename,
    )


async def similarity_search(
    query_text: str,
    org_id: str,
    limit: int = 24,
) -> List[ChunkResult]:
    backend = get_vector_backend()
    return await backend.similarity_search(
        query_text=query_text,
        org_id=org_id,
        limit=limit,
    )


async def count_chunks(org_id: str) -> int:
    backend = get_vector_backend()
    return await backend.count_chunks(org_id=org_id)


async def delete_resume_chunks(resume_id: str) -> int:
    backend = get_vector_backend()
    return await backend.delete_resume_chunks(resume_id=resume_id)
