"""
Cloud Object Storage Service (Supabase Storage + In-Memory Test Double)
=======================================================================
Replaces local disk persistence with org-scoped cloud storage
and an in-memory backend for offline unit/integration testing.
"""

import asyncio
import logging
import re
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Dict, Optional

from backend.core.config import settings
from backend.core.supabase_client import get_supabase


def _sanitize_filename(filename: str) -> str:
    base = Path(filename or "resume.pdf").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    cleaned = re.sub(r"\.{2,}", ".", cleaned).strip("._")
    return cleaned or "resume.pdf"


def _sanitize_org_segment(org_id: str) -> str:
    raw = (org_id or "").strip()
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", raw)
    return cleaned or "default-org"


class StorageBackend(ABC):
    @abstractmethod
    async def upload_pdf(self, file_bytes: bytes, org_id: str, original_filename: str) -> str:
        ...

    @abstractmethod
    async def get_presigned_url(self, storage_path: str, expires_in: int = 3600) -> str:
        ...

    @abstractmethod
    async def download_pdf(self, storage_path: str) -> bytes:
        ...

    @abstractmethod
    async def delete_pdf(self, storage_path: str) -> None:
        ...


class InMemoryStorageBackend(StorageBackend):
    """In-memory object store enforcing bucket paths for deterministic tests."""

    def __init__(self) -> None:
        self._objects: Dict[str, bytes] = {}

    async def upload_pdf(self, file_bytes: bytes, org_id: str, original_filename: str) -> str:
        safe_name = _sanitize_filename(original_filename)
        org_segment = _sanitize_org_segment(org_id)
        storage_path = f"{org_segment}/{uuid.uuid4()}/{safe_name}"
        self._objects[storage_path] = bytes(file_bytes)
        return storage_path

    async def get_presigned_url(self, storage_path: str, expires_in: int = 3600) -> str:
        if storage_path not in self._objects:
            raise FileNotFoundError(f"Storage object not found: {storage_path}")
        return (
            f"https://local-storage.supabase.test/storage/v1/object/sign/"
            f"{settings.supabase_storage_bucket}/{storage_path}?expires_in={expires_in}"
        )

    async def download_pdf(self, storage_path: str) -> bytes:
        if storage_path not in self._objects:
            raise FileNotFoundError(f"Storage object not found: {storage_path}")
        return self._objects[storage_path]

    async def delete_pdf(self, storage_path: str) -> None:
        self._objects.pop(storage_path, None)

    def clear(self) -> None:
        self._objects.clear()


class SupabaseStorageBackend(StorageBackend):
    """Production storage backend backed by Supabase Storage."""

    async def upload_pdf(self, file_bytes: bytes, org_id: str, original_filename: str) -> str:
        safe_name = _sanitize_filename(original_filename)
        org_segment = _sanitize_org_segment(org_id)
        storage_path = f"{org_segment}/{uuid.uuid4()}/{safe_name}"
        sb = get_supabase()

        def _upload():
            return sb.storage.from_(settings.supabase_storage_bucket).upload(
                storage_path,
                file_bytes,
                {"content-type": "application/pdf", "upsert": "false"},
            )

        await asyncio.to_thread(_upload)
        return storage_path

    async def get_presigned_url(self, storage_path: str, expires_in: int = 3600) -> str:
        sb = get_supabase()

        def _sign():
            return sb.storage.from_(settings.supabase_storage_bucket).create_signed_url(
                storage_path,
                expires_in,
            )

        result = await asyncio.to_thread(_sign)
        if isinstance(result, dict):
            url = result.get("signedURL") or result.get("signedUrl") or result.get("signed_url") or ""
        else:
            url = getattr(result, "signedURL", "") or getattr(result, "signed_url", "")
        if not url:
            raise RuntimeError(f"Supabase Storage returned no signed URL for '{storage_path}'")
        return url

    async def download_pdf(self, storage_path: str) -> bytes:
        sb = get_supabase()

        def _download():
            return sb.storage.from_(settings.supabase_storage_bucket).download(storage_path)

        data = await asyncio.to_thread(_download)
        return bytes(data)

    async def delete_pdf(self, storage_path: str) -> None:
        sb = get_supabase()

        def _remove():
            return sb.storage.from_(settings.supabase_storage_bucket).remove([storage_path])

        await asyncio.to_thread(_remove)


_custom_backend: Optional[StorageBackend] = None
_memory_backend: Optional[InMemoryStorageBackend] = None
_supabase_backend: Optional[SupabaseStorageBackend] = None


def get_storage_backend() -> StorageBackend:
    global _memory_backend, _supabase_backend
    if _custom_backend is not None:
        return _custom_backend

    if settings.use_local_doubles or not settings.is_supabase_configured:
        if settings.app_env == "production" and not settings.use_local_doubles:
            raise RuntimeError(
                "Supabase Storage is not configured in production environment. "
                "Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY."
            )
        if _memory_backend is None:
            _memory_backend = InMemoryStorageBackend()
        return _memory_backend

    if _supabase_backend is None:
        _supabase_backend = SupabaseStorageBackend()
    return _supabase_backend


def set_storage_backend(backend: StorageBackend) -> None:
    global _custom_backend
    _custom_backend = backend


def use_memory_storage() -> InMemoryStorageBackend:
    global _custom_backend, _memory_backend
    _memory_backend = InMemoryStorageBackend()
    _custom_backend = _memory_backend
    return _memory_backend


def reset_storage_backend() -> None:
    global _custom_backend, _memory_backend, _supabase_backend
    _custom_backend = None
    _memory_backend = None
    _supabase_backend = None


async def upload_pdf(file_bytes: bytes, org_id: str, original_filename: str) -> str:
    """Uploads PDF bytes to storage and returns `{org_id}/{uuid4}/{safe_filename}`."""
    backend = get_storage_backend()
    return await backend.upload_pdf(file_bytes, _sanitize_org_segment(org_id), original_filename)


async def get_presigned_url(storage_path: str, expires_in: int = 3600) -> str:
    """Returns a time-limited HTTPS signed URL for downloading a stored PDF."""
    backend = get_storage_backend()
    return await backend.get_presigned_url(storage_path, expires_in=expires_in)


async def download_pdf(storage_path: str) -> bytes:
    """Downloads raw PDF bytes for a stored object path."""
    backend = get_storage_backend()
    return await backend.download_pdf(storage_path)


async def delete_pdf(storage_path: str) -> None:
    """Deletes a stored PDF object (logs warning if already absent)."""
    if not storage_path:
        return
    backend = get_storage_backend()
    try:
        await backend.delete_pdf(storage_path)
    except Exception as exc:
        logging.warning(f"[StorageService] Failed deleting '{storage_path}': {exc}")
