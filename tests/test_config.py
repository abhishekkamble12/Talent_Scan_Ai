"""
Configuration & Model Validation Tests (Task 1.1)
=================================================
Validates Settings defaults, env/.env overrides, derived properties,
invalid Gemini model rejection, and zero legacy os.getenv/gemini-3.* leakage.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.core.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"

ENV_VARS_TO_CLEAR = [
    "APP_ENV",
    "USE_LOCAL_DOUBLES",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "GEMINI_EMBEDDING_MODEL",
    "GEMINI_CHAT_MODEL",
    "GEMINI_EVAL_MODEL",
    "SUPABASE_URL",
    "SUPABASE_ANON_KEY",
    "SUPABASE_SERVICE_ROLE_KEY",
    "SUPABASE_JWT_SECRET",
    "SUPABASE_STORAGE_BUCKET",
    "DATABASE_URL",
    "REDIS_URL",
    "ALLOWED_ORIGINS",
    "MAX_UPLOAD_SIZE_BYTES",
    "RATE_LIMIT_PER_MINUTE",
    "PORT",
]


def _clear_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(var, raising=False)


def test_settings_defaults_and_types(monkeypatch: pytest.MonkeyPatch):
    """Settings(_env_file=None) loads expected defaults and types without .env."""
    _clear_settings_env(monkeypatch)
    cfg = Settings(_env_file=None)

    assert isinstance(cfg.app_env, str) and cfg.app_env == "development"
    assert isinstance(cfg.use_local_doubles, bool) and cfg.use_local_doubles is False
    assert cfg.gemini_chat_model == "gemini-1.5-flash"
    assert cfg.gemini_eval_model == "gemini-1.5-flash-8b"
    assert cfg.gemini_embedding_model == "models/gemini-embedding-001"
    assert cfg.supabase_storage_bucket == "resumes-pdf"
    assert isinstance(cfg.max_upload_size_bytes, int) and cfg.max_upload_size_bytes == 15 * 1024 * 1024
    assert isinstance(cfg.rate_limit_per_minute, int) and cfg.rate_limit_per_minute == 120
    assert isinstance(cfg.port, int) and cfg.port == 5000
    assert cfg.is_cloud_db_configured is False
    assert cfg.is_supabase_configured is False


def test_settings_env_and_dotenv_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Settings picks up both .env files and environment variable overrides."""
    _clear_settings_env(monkeypatch)
    dotenv_path = tmp_path / ".env"
    dotenv_path.write_text(
        "\n".join(
            [
                "APP_ENV=production",
                "USE_LOCAL_DOUBLES=true",
                "GEMINI_CHAT_MODEL=gemini-2.0-flash",
                "GEMINI_EVAL_MODEL=gemini-1.5-flash",
                "PORT=8080",
                "ALLOWED_ORIGINS=https://app.talentscan.ai, https://staging.talentscan.ai",
                "DATABASE_URL=postgresql+asyncpg://user:pass@db.example.com:5432/postgres",
            ]
        ),
        encoding="utf-8",
    )

    cfg = Settings(_env_file=str(dotenv_path))
    assert cfg.app_env == "production"
    assert cfg.use_local_doubles is True
    assert cfg.gemini_chat_model == "gemini-2.0-flash"
    assert cfg.gemini_eval_model == "gemini-1.5-flash"
    assert cfg.port == 8080
    assert cfg.is_cloud_db_configured is True

    # Environment variable overrides .env
    monkeypatch.setenv("PORT", "9090")
    monkeypatch.setenv("GEMINI_CHAT_MODEL", "gemini-1.5-flash")
    cfg_override = Settings(_env_file=str(dotenv_path))
    assert cfg_override.port == 9090
    assert cfg_override.gemini_chat_model == "gemini-1.5-flash"


def test_effective_api_key_priority(monkeypatch: pytest.MonkeyPatch):
    """effective_api_key prefers GOOGLE_API_KEY and falls back to GEMINI_API_KEY."""
    _clear_settings_env(monkeypatch)

    cfg_none = Settings(_env_file=None)
    assert cfg_none.effective_api_key == ""

    cfg_gemini_only = Settings(_env_file=None, gemini_api_key="  gem-key-123  ")
    assert cfg_gemini_only.effective_api_key == "gem-key-123"

    cfg_both = Settings(
        _env_file=None,
        google_api_key="  goog-key-456 ",
        gemini_api_key="gem-key-123",
    )
    assert cfg_both.effective_api_key == "goog-key-456"


def test_cors_origins_parsing(monkeypatch: pytest.MonkeyPatch):
    """cors_origins splits comma-separated origins and trims whitespace."""
    _clear_settings_env(monkeypatch)
    cfg = Settings(
        _env_file=None,
        allowed_origins=" http://localhost:5173 , https://talentscan.ai , , http://127.0.0.1:3000 ",
    )
    assert cfg.cors_origins == [
        "http://localhost:5173",
        "https://talentscan.ai",
        "http://127.0.0.1:3000",
    ]


def test_asyncpg_dsn_normalization(monkeypatch: pytest.MonkeyPatch):
    """asyncpg_dsn converts postgresql+asyncpg:// to postgresql:// while preserving valid DSNs."""
    _clear_settings_env(monkeypatch)

    cfg_sqla = Settings(
        _env_file=None,
        database_url="postgresql+asyncpg://postgres:secret@db.supabase.co:5432/postgres",
    )
    assert cfg_sqla.asyncpg_dsn == "postgresql://postgres:secret@db.supabase.co:5432/postgres"

    cfg_pg = Settings(
        _env_file=None,
        database_url="postgresql://postgres:secret@localhost:5432/talentscan",
    )
    assert cfg_pg.asyncpg_dsn == "postgresql://postgres:secret@localhost:5432/talentscan"

    cfg_short = Settings(
        _env_file=None,
        database_url="postgres://postgres:secret@localhost:5432/talentscan",
    )
    assert cfg_short.asyncpg_dsn == "postgres://postgres:secret@localhost:5432/talentscan"


@pytest.mark.parametrize(
    "bad_model",
    [
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "GEMINI-3.8-FLASH",
    ],
)
def test_invalid_gemini_models_rejected(monkeypatch: pytest.MonkeyPatch, bad_model: str):
    """Invalid gemini-3.* identifiers raise ValidationError for chat and eval models."""
    _clear_settings_env(monkeypatch)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, gemini_chat_model=bad_model)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, gemini_eval_model=bad_model)


def test_codebase_scan_no_invalid_gemini_models_or_scattered_getenv():
    """Backend source contains zero invalid gemini-3.* strings and zero os.getenv/load_dotenv."""
    invalid_models = ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash")
    forbidden_env_patterns = (
        re.compile(r"\bos\.getenv\s*\("),
        re.compile(r"\bos\.environ\b"),
        re.compile(r"\bload_dotenv\s*\("),
    )

    py_files = sorted(BACKEND_DIR.rglob("*.py"))
    assert py_files, "Expected backend Python files to scan"

    for py_file in py_files:
        content = py_file.read_text(encoding="utf-8")
        rel = py_file.relative_to(PROJECT_ROOT)
        for bad_model in invalid_models:
            assert bad_model not in content, f"Forbidden model '{bad_model}' found in {rel}"
        for pattern in forbidden_env_patterns:
            assert not pattern.search(content), f"Scattered env call ({pattern.pattern}) found in {rel}"
