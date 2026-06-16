"""Application settings — one object, env-driven, exhaustively mirrored in .env.example."""
import uuid
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

# Single-tenant user identity (phase-1 honesty): the whole deployment is one allocator, so
# user-scope agent-memories all live under this fixed id. The seed (``tools.seed_demo``) writes
# its demo user-scope memories here and AskService unions it into recall, so durable user-scope
# facts (e.g. the "the macro fund" alias) reach the agent across conversations. Phase-2+ replaces
# this with real auth / a resolved user identity per request — there is intentionally no per-user
# plumbing yet.
SINGLE_TENANT_USER_ID: uuid.UUID = uuid.UUID("d3e0a000-0000-4000-8000-000000000001")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: str = "dev"
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5433/docintel"
    # Procrastinate uses psycopg (sync driver string, no +asyncpg)
    queue_database_url: str = "postgresql://postgres:postgres@localhost:5433/docintel"

    openai_api_key: str = "sk-test"
    model_extract: str = "gpt-5.4"
    model_classify: str = "gpt-5.4-nano"
    model_agent: str = "gpt-5.4-mini"
    model_memo: str = "gpt-5.4"
    model_embed: str = "text-embedding-3-small"
    llm_concurrency: int = 8
    grid_votes: int = 3
    doc_budget_usd: float = 0.50

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/google/callback"
    drive_poll_seconds: int = 15

    # Market data (Memo Builder benchmarks). FRED needs a free key; Yahoo via yfinance is keyless.
    fred_api_key: str = ""
    benchmark_stale_hours: int = 24

    # 64 hex chars = 32 bytes for AES-256-GCM; default is a dev-only key.
    token_encryption_key: str = "00" * 32
    data_dir: str = "./data"
    web_origin: str = "http://localhost:3000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
