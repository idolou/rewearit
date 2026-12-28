"""Configuration settings for rewearit-pricing-service."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    SERVICE_NAME: str = "rewearit-pricing-service"
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"

    REST_HOST: str = "0.0.0.0"  # nosec B104 - container network bind address
    REST_PORT: int = 8004

    # Private Pricing PostgreSQL database
    DATABASE_URL: str = "postgresql+asyncpg://pricing_user:pricing_password@localhost:5434/pricing_db"
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    # Redis caching & Kafka dedupe
    REDIS_URL: str = "redis://localhost:6379/0"
    CACHE_TTL_SECONDS: int = 3600

    # Kafka Messaging
    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"
    KAFKA_ANALYTICS_METRICS_TOPIC: str = "rewearit.analytics.pricing_metrics"
    KAFKA_PRICING_EVENTS_TOPIC: str = "rewearit.pricing.events"
    CONSUMER_GROUP_PRICING: str = "cg-pricing-service"

    # Valuation & Price Drop Alerting
    PRICE_DROP_ALERT_THRESHOLD_PCT: float = 15.0


settings = Settings()
