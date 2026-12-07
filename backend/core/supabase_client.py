"""
Supabase & AsyncPG Client Manager
=================================
Manages singleton Supabase SDK client and asyncpg connection pool with
JSON/JSONB codec registration and safe optional-package handling.
"""

import json
import logging
from typing import Any, Optional

from backend.core.config import settings

try:
    from supabase import Client, create_client  # type: ignore
except ImportError:  # pragma: no cover - optional in offline unit tests
    Client = Any  # type: ignore
    create_client = None  # type: ignore

try:
    import asyncpg  # type: ignore
except ImportError:  # pragma: no cover - optional in offline unit tests
    asyncpg = None  # type: ignore

logger = logging.getLogger(__name__)

_supabase: Optional[Any] = None
_pool: Optional[Any] = None


async def _init_pg_connection(conn: Any) -> None:
    """Register JSON and JSONB codecs so Python dicts/lists serialize cleanly."""
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )
    await conn.set_type_codec(
        "json",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


def get_supabase() -> Any:
    """Return singleton Supabase client, raising RuntimeError if misconfigured."""
    global _supabase
    if create_client is None:
        raise RuntimeError(
            "The 'supabase' package is not installed. Install requirements.txt to use Supabase Storage/Auth."
        )
    if not settings.is_supabase_configured:
        raise RuntimeError(
            "Supabase is not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY in your environment."
        )
    if _supabase is None:
        _supabase = create_client(
            settings.supabase_url.strip(),
            settings.supabase_service_role_key.strip(),
        )
    return _supabase


async def get_pool() -> Any:
    """Return singleton asyncpg connection pool configured with JSON/JSONB codecs."""
    global _pool
    if asyncpg is None:
        raise RuntimeError(
            "The 'asyncpg' package is not installed. Install requirements.txt to connect to PostgreSQL."
        )
    dsn = settings.asyncpg_dsn
    if not dsn:
        raise RuntimeError(
            "PostgreSQL is not configured. Set DATABASE_URL in your environment."
        )
    if _pool is None:
        _pool = await asyncpg.create_pool(
            dsn=dsn,
            min_size=2,
            max_size=10,
            command_timeout=30,
            init=_init_pg_connection,
        )
    return _pool


async def close_pool() -> None:
    """Close the asyncpg pool if initialized."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def reset_clients() -> None:
    """Reset cached client references (for testing/teardown)."""
    global _supabase, _pool
    _supabase = None
    _pool = None
