from pathlib import Path
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

INVALID_GEMINI_SUFFIXES = frozenset(
    {
        "3.8-flash",
        "3.5-flash-lite",
        "3.5-flash",
    }
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Environment & Test Doubles
    app_env: str = "development"  # "development" | "test" | "production"
    use_local_doubles: bool = False

    # Gemini
    google_api_key: str = ""
    gemini_api_key: str = ""
    gemini_embedding_model: str = "models/gemini-embedding-001"
    gemini_chat_model: str = "gemini-1.5-flash"
    gemini_eval_model: str = "gemini-1.5-flash-8b"

    # Supabase
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_service_role_key: str = ""
    supabase_jwt_secret: str = ""
    supabase_storage_bucket: str = "resumes-pdf"

    # Database
    database_url: str = ""

    # Redis / Celery
    redis_url: str = "redis://localhost:6379/0"

    # App
    allowed_origins: str = "http://localhost:5173"
    app_access_token: str = ""
    max_upload_size_bytes: int = 15 * 1024 * 1024
    rate_limit_per_minute: int = 120
    port: int = 5000

    # Local/Observability Paths
    aiops_db_path: str = str(PROJECT_ROOT / "aiops_metrics.db")
    talentscan_db_path: str = str(PROJECT_ROOT / "talentscan.db")

    # GitHub (Phase 2)
    github_pat: str = ""

    # LiveKit (Phase 4)
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""

    # Code runner (Phase 4)
    piston_api_url: str = "https://emkc.org/api/v2/piston"

    # JSearch (Phase 3)
    jsearch_api_key: str = ""

    @field_validator("gemini_chat_model", "gemini_eval_model")
    @classmethod
    def validate_gemini_model(cls, value: str) -> str:
        cleaned = (value or "").strip()
        lowered = cleaned.lower()
        if lowered.startswith("gemini-") and lowered[len("gemini-"):] in INVALID_GEMINI_SUFFIXES:
            raise ValueError(
                f"Invalid Gemini model identifier '{cleaned}'. "
                "Use a valid model such as 'gemini-1.5-flash', 'gemini-1.5-flash-8b', or 'gemini-2.0-flash'."
            )
        return cleaned

    @property
    def effective_api_key(self) -> str:
        return (self.google_api_key or self.gemini_api_key).strip()

    @property
    def cors_origins(self) -> List[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]

    @property
    def asyncpg_dsn(self) -> str:
        dsn = self.database_url.strip()
        if dsn.startswith("postgresql+asyncpg://"):
            return "postgresql://" + dsn[len("postgresql+asyncpg://"):]
        return dsn

    @property
    def is_cloud_db_configured(self) -> bool:
        return bool(self.database_url.strip())

    @property
    def is_supabase_configured(self) -> bool:
        return bool(self.supabase_url.strip() and self.supabase_service_role_key.strip())


settings = Settings()
