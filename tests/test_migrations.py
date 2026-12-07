"""
PostgreSQL Schema, pgvector & RLS Migration Tests (Task 1.2)
============================================================
Validates existence, structural SQL integrity, pgvector HNSW indexes,
unique constraints, and non-buggy RLS policies across all 4 migration files.
"""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = PROJECT_ROOT / "backend" / "migrations"

EXPECTED_FILES = [
    "001_initial_schema.sql",
    "002_rls_policies.sql",
    "003_job_feed.sql",
    "004_interview_tables.sql",
]


def _strip_sql_comments(sql: str) -> str:
    without_line_comments = re.sub(r"--[^\n]*", "", sql)
    return re.sub(r"/\*.*?\*/", "", without_line_comments, flags=re.DOTALL)


def _check_balanced_parens_and_quotes(sql: str, filename: str) -> None:
    cleaned = _strip_sql_comments(sql)
    depth = 0
    in_single_quote = False
    i = 0
    n = len(cleaned)
    while i < n:
        ch = cleaned[i]
        if ch == "'":
            if in_single_quote and i + 1 < n and cleaned[i + 1] == "'":
                i += 2
                continue
            in_single_quote = not in_single_quote
        elif not in_single_quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                assert depth >= 0, f"Unmatched ')' in {filename}"
        i += 1
    assert not in_single_quote, f"Unclosed single quote in {filename}"
    assert depth == 0, f"Unbalanced parentheses (depth={depth}) in {filename}"


def test_all_migration_files_exist_and_valid_syntax():
    """All 4 SQL migration files exist, are non-empty, and pass structural syntax checks."""
    for fname in EXPECTED_FILES:
        fpath = MIGRATIONS_DIR / fname
        assert fpath.is_file(), f"Missing migration file: {fpath}"
        sql = fpath.read_text(encoding="utf-8")
        assert sql.strip(), f"Migration file is empty: {fname}"
        _check_balanced_parens_and_quotes(sql, fname)
        assert _strip_sql_comments(sql).strip().endswith(";"), (
            f"Migration {fname} should end with a semicolon"
        )


def test_initial_schema_tables_vectors_and_constraints():
    """001_initial_schema.sql defines core tables, vector(768), HNSW index, and unique constraint."""
    sql = (MIGRATIONS_DIR / "001_initial_schema.sql").read_text(encoding="utf-8")
    lower = sql.lower()

    expected_tables = [
        "users",
        "organizations",
        "org_members",
        "jobs",
        "job_criteria",
        "resumes",
        "resume_chunks",
        "evaluations",
        "stage_history",
        "hiring_packets",
    ]
    for tbl in expected_tables:
        assert re.search(rf"create\s+table\s+if\s+not\s+exists\s+{tbl}\s*\(", lower), (
            f"Missing CREATE TABLE IF NOT EXISTS {tbl} in 001_initial_schema.sql"
        )

    assert "vector(768)" in lower
    assert "using hnsw (embedding vector_cosine_ops)" in lower
    assert "ivfflat" not in lower, "ivfflat must not be used on empty tables"
    assert "constraint uq_evaluations_resume_job unique (resume_id, job_id)" in lower
    assert re.search(r"stage_history\s*\(.*?org_id\s+uuid\s+references\s+organizations\(id\)", lower, re.DOTALL)
    assert re.search(r"hiring_packets\s*\(.*?org_id\s+uuid\s+references\s+organizations\(id\)", lower, re.DOTALL)


def test_rls_policies_no_users_org_id_bug_and_full_coverage():
    """002_rls_policies.sql avoids users.org_id, casts auth.uid()::text, and covers all core tables."""
    sql = (MIGRATIONS_DIR / "002_rls_policies.sql").read_text(encoding="utf-8")
    lower = sql.lower()

    # Regression check for Discrepancy D4: never query org_id from users table
    assert not re.search(r"select\s+org_id\s+from\s+users\b", lower), (
        "Buggy `SELECT org_id FROM users` found in 002_rls_policies.sql"
    )
    assert "users.org_id" not in lower
    assert "auth.uid()::text" in lower
    assert not re.search(r"=\s*auth\.uid\(\)(?!::text)", lower), (
        "auth.uid() must be cast to ::text when comparing against supabase_auth_id"
    )

    rls_tables = [
        "users",
        "organizations",
        "org_members",
        "resumes",
        "evaluations",
        "resume_chunks",
        "jobs",
        "job_criteria",
        "stage_history",
        "hiring_packets",
    ]
    for tbl in rls_tables:
        assert re.search(rf"alter\s+table\s+{tbl}\s+enable\s+row\s+level\s+security", lower), (
            f"Missing ENABLE ROW LEVEL SECURITY on {tbl}"
        )
        assert re.search(rf"create\s+policy\s+\w+\s+on\s+{tbl}\b", lower), (
            f"Missing CREATE POLICY on {tbl}"
        )


def test_job_feed_and_interview_migrations():
    """003_job_feed.sql and 004_interview_tables.sql define tables, HNSW index, and RLS."""
    sql_003 = (MIGRATIONS_DIR / "003_job_feed.sql").read_text(encoding="utf-8").lower()
    for tbl in ("job_feed", "job_alerts"):
        assert re.search(rf"create\s+table\s+if\s+not\s+exists\s+{tbl}\s*\(", sql_003)
        assert re.search(rf"alter\s+table\s+{tbl}\s+enable\s+row\s+level\s+security", sql_003)
        assert re.search(rf"create\s+policy\s+\w+\s+on\s+{tbl}\b", sql_003)
    assert "vector(768)" in sql_003
    assert "using hnsw (embedding vector_cosine_ops)" in sql_003
    assert "ivfflat" not in sql_003

    sql_004 = (MIGRATIONS_DIR / "004_interview_tables.sql").read_text(encoding="utf-8").lower()
    for tbl in ("coding_problems", "interview_sessions", "coding_submissions"):
        assert re.search(rf"create\s+table\s+if\s+not\s+exists\s+{tbl}\s*\(", sql_004)
    for rls_tbl in ("interview_sessions", "coding_submissions"):
        assert re.search(rf"alter\s+table\s+{rls_tbl}\s+enable\s+row\s+level\s+security", sql_004)
        assert re.search(rf"create\s+policy\s+\w+\s+on\s+{rls_tbl}\b", sql_004)
