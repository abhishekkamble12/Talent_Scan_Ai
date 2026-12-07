"""
Cloud Storage Service & No-Local-Disk Tests (Task 1.5)
======================================================
Verifies storage_service upload path format, HTTPS signed URLs,
download/delete round-trip, and zero local writes to uploads/pdfs/.
"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest

from backend.services import storage_service

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_upload_returns_storage_path(org_a_id: str):
    """upload_pdf stores bytes and returns `{org_id}/{uuid}/{safe_filename}`."""
    payload = b"%PDF-1.4\n%test resume bytes\n%%EOF"
    path = asyncio.run(storage_service.upload_pdf(payload, org_a_id, "../my resume (1).pdf"))

    parts = path.split("/")
    assert len(parts) == 3
    assert parts[0] == org_a_id
    assert len(parts[1]) == 36  # UUID4 segment
    assert ".." not in parts[2]
    assert parts[2].endswith(".pdf")


def test_presigned_url_has_https(org_a_id: str):
    """get_presigned_url returns an HTTPS URL and rejects missing keys."""
    payload = b"%PDF-1.4\n%presign\n%%EOF"
    path = asyncio.run(storage_service.upload_pdf(payload, org_a_id, "cv.pdf"))

    url = asyncio.run(storage_service.get_presigned_url(path, expires_in=900))
    assert url.startswith("https://")
    assert path in url
    assert "expires_in=900" in url

    with pytest.raises(FileNotFoundError):
        asyncio.run(storage_service.get_presigned_url(f"{org_a_id}/missing/file.pdf"))


def test_download_and_delete_round_trip(org_a_id: str):
    """download_pdf returns exact uploaded bytes and delete_pdf removes the object."""
    payload = b"%PDF-1.4\n%roundtrip-content\n%%EOF"
    path = asyncio.run(storage_service.upload_pdf(payload, org_a_id, "roundtrip.pdf"))

    downloaded = asyncio.run(storage_service.download_pdf(path))
    assert downloaded == payload

    asyncio.run(storage_service.delete_pdf(path))
    with pytest.raises(FileNotFoundError):
        asyncio.run(storage_service.download_pdf(path))


def test_upload_endpoint_uses_storage_not_local_disk(client, auth_headers_org_a, org_a_id: str):
    """Upload endpoints store PDFs in storage_service and never write to uploads/pdfs/."""
    uploads_pdfs_dir = PROJECT_ROOT / "uploads" / "pdfs"
    uploads_jd_dir = PROJECT_ROOT / "uploads" / "jd"
    before_pdfs = set(uploads_pdfs_dir.glob("*")) if uploads_pdfs_dir.exists() else set()
    before_jd = set(uploads_jd_dir.glob("*")) if uploads_jd_dir.exists() else set()

    job_res = client.post(
        "/api/jobs",
        headers=auth_headers_org_a,
        json={"title": "Storage Test Role", "description": "Must have Python and FastAPI."},
    )
    assert job_res.status_code == 200
    job_id = job_res.json()["id"]

    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"
    up_res = client.post(
        f"/api/jobs/{job_id}/candidates",
        headers=auth_headers_org_a,
        files=[("resumes", ("cloud_only.pdf", io.BytesIO(pdf_bytes), "application/pdf"))],
    )
    assert up_res.status_code == 200, up_res.text
    uploaded = up_res.json()["uploaded"]
    assert len(uploaded) == 1
    cand = uploaded[0]
    storage_path = cand["file_url"]
    assert storage_path and storage_path.startswith(f"{org_a_id}/")

    # Verify stored bytes in storage_service
    assert asyncio.run(storage_service.download_pdf(storage_path)) == pdf_bytes

    # Verify signed URL endpoint
    url_res = client.get(f"/api/candidates/{cand['id']}/pdf-url", headers=auth_headers_org_a)
    assert url_res.status_code == 200
    assert url_res.json()["url"].startswith("https://")

    # Verify delete removes from storage_service
    del_res = client.delete(f"/api/candidates/{cand['id']}", headers=auth_headers_org_a)
    assert del_res.status_code == 200
    with pytest.raises(FileNotFoundError):
        asyncio.run(storage_service.download_pdf(storage_path))

    # Confirm zero local files created in uploads/pdfs/ or uploads/jd/
    after_pdfs = set(uploads_pdfs_dir.glob("*")) if uploads_pdfs_dir.exists() else set()
    after_jd = set(uploads_jd_dir.glob("*")) if uploads_jd_dir.exists() else set()
    assert after_pdfs == before_pdfs
    assert after_jd == before_jd


def test_upload_sanitizes_org_and_filename_traversal():
    """upload_pdf neutralizes path traversal in both org_id and original_filename."""
    payload = b"%PDF-1.4\n%traversal\n%%EOF"

    async def _run():
        p1 = await storage_service.upload_pdf(payload, "../../other-org", "../../evil..pdf")
        assert ".." not in p1
        assert "/" in p1
        parts1 = p1.split("/")
        assert len(parts1) == 3
        assert parts1[0] == "other-org"
        assert parts1[2] == "evil.pdf"

        p2 = await storage_service.upload_pdf(payload, "../..", "..\\..\\evil.pdf")
        assert ".." not in p2 and "\\" not in p2
        parts2 = p2.split("/")
        assert parts2[0] == "default-org"
        assert parts2[2].endswith("evil.pdf")

        p3 = await storage_service.upload_pdf(payload, "org_123", "..")
        assert ".." not in p3
        assert p3.endswith("/resume.pdf")

    asyncio.run(_run())

