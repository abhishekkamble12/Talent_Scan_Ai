"""
Async Database Dependency
=========================
FastAPI dependency yielding an acquired asyncpg connection from the pool.
"""

from typing import AsyncGenerator, Any

from backend.core.supabase_client import get_pool


async def get_db() -> AsyncGenerator[Any, None]:
    """Acquire an asyncpg connection for the duration of a request."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        yield conn
