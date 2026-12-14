"""Application settings, read from environment variables (see .env.example)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# The project-root .env (ai-refund-desk/.env), found regardless of the working directory.
# A .env in the working directory, if any, takes precedence. Real env vars beat both.
_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(_ROOT_ENV, ".env"), extra="ignore")

    # Database. Docker uses PostgreSQL; local dev and tests fall back to SQLite.
    database_url: str = "sqlite:///./refund_desk.db"

    # AI provider: "anthropic" uses Claude; "mock" uses a deterministic offline
    # stand-in so the app runs end to end without an API key.
    # "auto" picks anthropic when ANTHROPIC_API_KEY is set, otherwise mock.
    llm_provider: str = "auto"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5-5"
    llm_timeout_seconds: float = 60.0

    # Simple shared-secret auth for the support dashboard.
    admin_token: str = "admin-demo-token"

    # CORS origins for the frontend dev server (comma separated).
    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    # Seed the mock CRM on startup if the database is empty.
    seed_on_startup: bool = True

    # Input limits (defence in depth against oversized / abusive payloads).
    max_message_chars: int = 2000

    @property
    def resolved_provider(self) -> str:
        if self.llm_provider == "auto":
            return "anthropic" if self.anthropic_api_key else "mock"
        return self.llm_provider


@lru_cache
def get_settings() -> Settings:
    return Settings()
