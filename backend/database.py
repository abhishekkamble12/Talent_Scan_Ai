"""
Deprecated TalentScan Database Module (Compatibility Shim)
==========================================================
SQLite storage has been replaced by the async PostgreSQL + pgvector layer in
`backend.services.db_service`. This shim preserves backwards-compatible module
imports (`db`, `AsyncTalentScanDB`) while delegating all operations to
`backend.services.db_service`.
"""

import warnings

from backend.services.db_service import AsyncTalentScanDB, db

TalentScanDB = AsyncTalentScanDB

warnings.warn(
    "backend.database is deprecated; import `db` and `AsyncTalentScanDB` from "
    "`backend.services.db_service` instead.",
    DeprecationWarning,
    stacklevel=2,
)

__all__ = ["AsyncTalentScanDB", "TalentScanDB", "db"]
