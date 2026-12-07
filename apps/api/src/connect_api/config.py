from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    mongodb_uri: str = "mongodb://localhost:27017/connect?replicaSet=rs0&directConnection=true"
    mongodb_db: str = "connect"

    redis_url: str = "redis://localhost:6379/0"

    minio_endpoint: str = "http://localhost:9000"
    minio_public_endpoint: str | None = None
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket: str = "connect-uploads"
    minio_region: str = "us-east-1"
    upload_max_bytes: int = 25 * 1024 * 1024
    upload_presign_ttl_seconds: int = 300

    # Rate limiting (token bucket)
    rate_limit_capacity: int = 60
    rate_limit_refill_per_second: float = 1.0

    # AI Summarization & RAG (FAISS)
    ai_api_key: str | None = None
    ai_base_url: str = "https://api.openai.com/v1"
    ai_embedding_model: str = "text-embedding-3-small"
    ai_chat_model: str = "gpt-4o-mini"
    ai_embedding_dim: int = 256
    faiss_index_dir: str = ".data/faiss"

    meilisearch_url: str = "http://localhost:7700"
    meilisearch_master_key: str = "connect_dev_meili_key"

    # Bot / Slash commands
    giphy_api_key: str | None = None

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Auth & JWT
    jwt_secret_key: str = "dev-insecure-jwt-secret-change-in-production"
    jwt_algorithm: str = "HS256"
    jwt_access_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 604800

    # Multi-tenant resolution
    tenant_base_domains: str = "yourapp.com"
    tenant_slug_cache_ttl_seconds: int = 60

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def tenant_base_domain_tuple(self) -> tuple[str, ...]:
        return tuple(d.strip().lower() for d in self.tenant_base_domains.split(",") if d.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
