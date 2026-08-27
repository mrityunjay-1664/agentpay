"""Configuration management for AgentPay."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # App
    app_name: str = "AgentPay"
    app_version: str = "0.1.0"
    debug: bool = False
    environment: Literal["development", "staging", "production"] = "development"

    # Server
    host: str = "0.0.0.0"
    port: int = 8000
    reload: bool = True

    # Database (PostgreSQL)
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/agentpay"
    database_echo: bool = False
    database_pool_size: int = 10
    database_max_overflow: int = 20
    database_pool_timeout: float = 30.0

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_max_connections: int = 20
    redis_socket_timeout: float = 5.0
    redis_socket_connect_timeout: float = 5.0

    # Session
    session_ttl_seconds: int = 3600  # 1 hour
    session_key_prefix: str = "agentpay:session:"

    # Cache
    cache_ttl_seconds: int = 300  # 5 minutes
    cache_key_prefix: str = "agentpay:cache:"

    # Razorpay
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""
    razorpay_base_url: str = "https://api.razorpay.com/v1"
    razorpay_timeout: float = 30.0
    # Sandbox settings
    razorpay_sandbox: bool = True
    razorpay_sandbox_key_id: str = ""
    razorpay_sandbox_key_secret: str = ""
    razorpay_sandbox_webhook_secret: str = ""

    # Scraper
    scraper_headless: bool = True
    scraper_timeout: float = 30.0
    scraper_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
    scraper_rate_limit_rpm: int = 30  # requests per minute per domain
    scraper_max_retries: int = 3
    scraper_retry_base_delay: float = 1.0
    scraper_stealth_mode: bool = False  # Enable stealth mode for anti-bot
    scraper_proxy: str | None = None  # Optional proxy URL

    # Selector Registry
    selector_registry_path: str = "selectors"

    # Merchant APIs (generic config, specific per adapter)
    merchant_api_timeout: float = 15.0
    merchant_api_max_retries: int = 3

    # LangGraph
    langgraph_checkpointer_ttl_seconds: int = 86400  # 24 hours

    # Logging
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "json"

    # Feature Flags
    mock_mode: bool = False
    enable_playwright: bool = True
    enable_merchant_apis: bool = True
    enable_razorpay: bool = True

    # Security
    api_key_header: str = "X-API-Key"
    api_keys: str = ""  # Comma-separated list of API keys
    allowed_origins: list[str] = Field(default_factory=lambda: ["*"])

    # JWT
    jwt_secret_key: str = "dev-secret-change-in-production"
    jwt_private_key: str = ""
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 15
    jwt_refresh_token_expire_days: int = 7

    # Testing
    is_testing: bool = False

    @property
    def selector_registry_dir(self) -> Path:
        """Get selector registry directory as Path."""
        return Path(self.selector_registry_path)

    @property
    def is_development(self) -> bool:
        return self.environment == "development"

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def is_testing_mode(self) -> bool:
        return self.is_testing or self.environment == "testing"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


# Export for convenience
settings = get_settings()