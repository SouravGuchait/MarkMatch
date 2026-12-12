"""Application settings. Secrets are read from outside the repository."""

from decimal import Decimal
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path.home() / ".config" / "env_vars" / "mark_match" / ".env"


class Settings(BaseSettings):
    """Process configuration. Constructing this does not open a database or broker."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = ""
    async_database_url: str = ""
    migrator_database_url: str = ""
    loader_database_url: str = ""
    redis_url: str = ""
    cors_origins: str = ""
    amqp_url: str = ""
    jwt_secret: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    embed_model: str = ""
    embed_dim: int = 1536
    embed_batch: int = 16
    embed_concurrency: int = 3
    llm_rl_capacity: int = 10
    llm_rl_refill_per_sec: int = 2
    inv_token_budget: int = 40000
    mcp_url: str = "http://127.0.0.1:8001"
    senior_gate_usd: Decimal = Decimal("25000")
    pinecone_api_key: str = ""
    pinecone_index: str = ""
    pinecone_cloud: str = ""
    pinecone_region: str = ""
    pinecone_namespace: str = "policies-v1"
    market_data_mode: str = "synthetic_fixture"
    generator_seed: int = 20260101
    massive_api_key: str = ""
    massive_base_url: str = ""
