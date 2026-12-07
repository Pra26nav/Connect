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
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_bucket: str = "connect-uploads"

    meilisearch_url: str = "http://localhost:7700"
    meilisearch_master_key: str = "connect_dev_meili_key"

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
