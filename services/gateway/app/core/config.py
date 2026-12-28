"""Configuration settings for ReWearIt API Gateway."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    SERVICE_NAME: str = "rewearit-gateway"
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    PORT: int = 8000

    # Downstream Microservices
    CATALOG_SERVICE_URL: str = "http://localhost:8001"
    ORDER_SERVICE_URL: str = "http://localhost:8003"
    AI_WORKER_URL: str = "http://localhost:8002"
    PRICING_SERVICE_URL: str = "http://localhost:8004"
    UPSTREAM_TIMEOUT_SECONDS: float = 30.0

    # Auth (shared HS256 JWT secret with catalog-service & order-service)
    JWT_SECRET: str = "dev-insecure-change-in-prod-rewearit-secret"

    # Redis (Rate Limiting, IP Blacklist, Trending Items)
    REDIS_URL: str = "redis://localhost:6379/0"
    RATE_LIMIT_REQUESTS: int = 120
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    RATE_LIMIT_AUTH_REQUESTS: int = 20
    RATE_LIMIT_ENABLED: bool = True

    # Kafka Clickstream Telemetry
    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"
    KAFKA_TELEMETRY_TOPIC: str = "rewearit.telemetry.events"
    TELEMETRY_ENABLED: bool = True

    # CORS
    CORS_ORIGINS: list[str] = [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:8001",
        "http://127.0.0.1:8001",
    ]


settings = Settings()
