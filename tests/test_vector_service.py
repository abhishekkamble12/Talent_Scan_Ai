"""
pgvector Service & RAG Pipeline Isolation Tests (Task 1.6)
===========================================================
Verifies 1-indexed page_number storage, atomic upsert transactions,
ChunkResult similarity search, org_id isolation, candidate name + page
citation enrichment, and /api/predict + /api/predict/stream contracts.
"""

from __future__ import annotations

import asyncio
import io
import json
import uuid

import pymupdf

from backend import rag_pipeline, utils
from backend.services import vector_service
from backend.services.db_service import db


def _make_multipage_pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((72, 72), text)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_upsert_stores_correct_page_numbers(org_a_id: str):
    """upsert_resume_chunks stores 1-indexed page_number values and handles malformed IDs/failures."""
    async def _run():
        job_id = str(uuid.uuid4())
        await db.create_job(job_id, "Backend Engineer", "Python + pgvector", org_id=org_a_id)
        resume_id = str(uuid.uuid4())
        await db.add_candidate(
            {
                "id": resume_id,
                "job_id": job_id,
                "org_id": org_a_id,
                "filename": "multi_page_cv.pdf",
                "name": "Elena Rostova",
            }
        )

        # Malformed UUID returns 0 cleanly
        assert await vector_service.upsert_resume_chunks("bad-uuid", [{"page_number": 1, "chunk_text": "hi"}]) == 0

        chunks = [
            {"page_number": 1, "chunk_text": "Summary: Senior Python and FastAPI developer."},
            {"page_number": 2, "chunk_text": "Experience: Built pgvector semantic search and Docker pipelines."},
            {"page_number": 3, "chunk_text": "Education: M.S. Computer Science, Stanford University."},
        ]
        inserted = await vector_service.upsert_resume_chunks(resume_id, chunks, org_id=org_a_id)
        assert inserted == 3

        results = await vector_service.similarity_search("pgvector semantic search", org_id=org_a_id, limit=10)
        assert len(results) == 3
        pages_found = {r.page_number for r in results}
        assert pages_found == {1, 2, 3}
        page2_hit = next(r for r in results if "pgvector" in r.chunk_text)
        assert page2_hit.page_number == 2

        # If embedding fails before write transaction, existing chunks remain intact
        class FailingEmbedder:
            def embed_documents(self, texts):
                raise RuntimeError("Embedding API unavailable")

            def embed_query(self, text):
                raise RuntimeError("Embedding API unavailable")

        vector_service.set_embedder(FailingEmbedder())
        try:
            try:
                await vector_service.upsert_resume_chunks(
                    resume_id,
                    [{"page_number": 1, "chunk_text": "Replacement"}],
                    org_id=org_a_id,
                )
                assert False, "Expected FailingEmbedder to raise"
            except RuntimeError:
                pass
        finally:
            vector_service.reset_embedder()

        assert await vector_service.count_chunks(org_a_id) == 3

    asyncio.run(_run())


def test_similarity_search_returns_chunk_results(org_a_id: str):
    """similarity_search returns ChunkResult objects ranked by cosine relevance."""
    async def _run():
        job_id = str(uuid.uuid4())
        await db.create_job(job_id, "Platform Engineer", "Kubernetes", org_id=org_a_id)
        r1 = str(uuid.uuid4())
        r2 = str(uuid.uuid4())
        await db.add_candidate({"id": r1, "job_id": job_id, "org_id": org_a_id, "filename": "k8s.pdf", "name": "K8s Pro"})
        await db.add_candidate({"id": r2, "job_id": job_id, "org_id": org_a_id, "filename": "design.pdf", "name": "UI Designer"})

        await rag_pipeline.index_resume_pages(
            resume_id=r1,
            filename="k8s.pdf",
            pages=["Expert in Kubernetes, Helm, Docker, and Terraform clusters."],
            org_id=org_a_id,
        )
        await rag_pipeline.index_resume_pages(
            resume_id=r2,
            filename="design.pdf",
            pages=["Visual brand designer skilled in Figma and typography."],
            org_id=org_a_id,
        )

        hits = await vector_service.similarity_search("Kubernetes Helm Docker", org_id=org_a_id, limit=5)
        assert len(hits) == 2
        assert isinstance(hits[0], vector_service.ChunkResult)
        assert hits[0].resume_id == r1
        assert hits[0].filename == "k8s.pdf"
        assert hits[0].page_number == 1
        assert hits[0].distance <= hits[1].distance

    asyncio.run(_run())


def test_search_scoped_to_org(org_a_id: str):
    """count_chunks and similarity_search return chunks for the target org_id and handle invalid org_id."""
    async def _run():
        assert await vector_service.count_chunks("not-a-uuid") == 0
        assert await vector_service.similarity_search("python", org_id="not-a-uuid") == []

        job_id = str(uuid.uuid4())
        await db.create_job(job_id, "Python Dev", "FastAPI", org_id=org_a_id)
        cand_id = str(uuid.uuid4())
        await db.add_candidate({"id": cand_id, "job_id": job_id, "org_id": org_a_id, "filename": "dev.pdf", "name": "Dev One"})

        await rag_pipeline.index_resume_pages(
            resume_id=cand_id,
            filename="dev.pdf",
            pages=["Page one Python", "Page two FastAPI"],
            org_id=org_a_id,
        )
        assert await vector_service.count_chunks(org_a_id) == 2
        hits = await vector_service.similarity_search("FastAPI", org_id=org_a_id, limit=10)
        assert len(hits) == 2

    asyncio.run(_run())


def test_cross_org_search_isolation(org_a_id: str, org_b_id: str):
    """Chunks indexed in Org A are completely invisible to Org B vector queries."""
    async def _run():
        job_a = str(uuid.uuid4())
        await db.create_job(job_a, "Org A Job", "Rust", org_id=org_a_id)
        cand_a = str(uuid.uuid4())
        await db.add_candidate({"id": cand_a, "job_id": job_a, "org_id": org_a_id, "filename": "rust.pdf", "name": "Rust Expert"})

        await rag_pipeline.index_resume_pages(
            resume_id=cand_a,
            filename="rust.pdf",
            pages=["Systems programmer with 8 years of Rust and WebAssembly."],
            org_id=org_a_id,
        )

        assert await vector_service.count_chunks(org_a_id) == 1
        assert await vector_service.count_chunks(org_b_id) == 0
        assert await vector_service.similarity_search("Rust WebAssembly", org_id=org_b_id, limit=10) == []

    asyncio.run(_run())


def test_rag_query_and_stream_preserve_citations_and_names(org_a_id: str):
    """query_rag and stream_rag enrich prompts with real candidate names and 1-indexed page citations."""
    async def _run():
        job_id = str(uuid.uuid4())
        await db.create_job(job_id, "Backend Lead", "Python, pgvector, AWS", org_id=org_a_id)
        cand_id = str(uuid.uuid4())
        await db.add_candidate(
            {
                "id": cand_id,
                "job_id": job_id,
                "org_id": org_a_id,
                "filename": "resume_p2.pdf",
                "name": "Aaryan Palve",
            }
        )
        await rag_pipeline.index_resume_pages(
            resume_id=cand_id,
            filename="resume_p2.pdf",
            pages=[
                "Aaryan Palve\nBackend Engineer",
                "Built pgvector search engine and FastAPI microservices on AWS.",
            ],
            org_id=org_a_id,
        )

        context_text, prompt, metrics, _, _, err = await utils.prepare_rag_context(
            job_description="Python and pgvector",
            question="Who has pgvector experience?",
            org_id=org_a_id,
            job_id=job_id,
        )
        assert err is None
        assert context_text is not None and prompt is not None
        assert "Aaryan Palve" in context_text
        assert "Page 2" in context_text
        assert metrics.chunks_retrieved == 2

        answer = await utils.query_rag(
            job_description="Python and pgvector",
            question="Who has pgvector experience?",
            org_id=org_a_id,
            job_id=job_id,
        )
        assert "Aaryan Palve" in answer
        assert "Page" in answer

        frames = []
        async for chunk in utils.stream_rag(
            job_description="Python and pgvector",
            question="Who has pgvector experience?",
            org_id=org_a_id,
            job_id=job_id,
        ):
            frames.append(chunk)

        assert any('"token"' in f for f in frames)
        assert frames[-1].startswith("data: ")
        done_payload = json.loads(frames[-1][len("data: "):].strip())
        assert done_payload["done"] is True
        assert "Aaryan Palve" in done_payload["answer"]
        assert done_payload["query_id"]

    asyncio.run(_run())


def test_predict_and_stream_endpoints_preserve_contracts(client, auth_headers_org_a):
    """/api/predict and /api/predict/stream preserve JSON and SSE response contracts."""
    job = client.post(
        "/api/jobs",
        headers=auth_headers_org_a,
        json={"title": "Full Stack Engineer", "description": "Must have React, Python, and pgvector."},
    ).json()
    job_id = job["id"]

    pdf_bytes = _make_multipage_pdf(
        [
            "Piyush Choudhari\nSenior Software Engineer",
            "Architected React dashboards and FastAPI pgvector RAG search.",
        ]
    )
    up_res = client.post(
        f"/api/jobs/{job_id}/candidates",
        headers=auth_headers_org_a,
        files=[("resumes", ("piyush_cv.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
    )
    assert up_res.status_code == 200, up_res.text

    pred_res = client.post(
        "/api/predict",
        headers=auth_headers_org_a,
        json={"question": "Who built pgvector RAG search?", "job_id": job_id},
    )
    assert pred_res.status_code == 200, pred_res.text
    pred_data = pred_res.json()
    assert isinstance(pred_data["answer"], str) and len(pred_data["answer"]) > 0
    assert "Piyush Choudhari" in pred_data["answer"]

    stream_res = client.post(
        "/api/predict/stream",
        headers=auth_headers_org_a,
        json={"question": "Who built pgvector RAG search?", "job_id": job_id},
    )
    assert stream_res.status_code == 200
    assert "text/event-stream" in stream_res.headers.get("content-type", "")

    data_lines = [line for line in stream_res.text.splitlines() if line.startswith("data: ")]
    assert len(data_lines) >= 2
    parsed_frames = [json.loads(line[len("data: "):]) for line in data_lines]
    assert any("token" in frame for frame in parsed_frames[:-1])
    assert parsed_frames[-1]["done"] is True
    assert "Piyush Choudhari" in parsed_frames[-1]["answer"]
