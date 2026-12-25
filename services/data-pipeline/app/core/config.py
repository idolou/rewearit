"""Configuration settings for ReWearIt Data Pipeline."""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    SERVICE_NAME: str = "rewearit-data-pipeline"
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"

    # Spark Runtime
    SPARK_MASTER: str = "local[*]"
    SPARK_APP_NAME: str = "rewearit-data-pipeline"
    SPARK_SHUFFLE_PARTITIONS: int = 4

    # Kafka / Redpanda
    KAFKA_BOOTSTRAP_SERVERS: str = "localhost:9092"
    KAFKA_TELEMETRY_TOPIC: str = "rewearit.telemetry.events"
    KAFKA_ORDERS_TOPIC: str = "rewearit.orders.events"
    KAFKA_SECURITY_ALERTS_TOPIC: str = "rewearit.security.alerts"
    KAFKA_PRICING_METRICS_TOPIC: str = "rewearit.analytics.pricing_metrics"

    # Redis (Hot Trending & Security Blacklist)
    REDIS_URL: str = "redis://localhost:6379/0"
    TRENDING_REDIS_KEY: str = "trending_items"
    BLACKLIST_KEY_PREFIX: str = "security:blacklist:ip:"
    BLACKLIST_TTL_SECONDS: int = 3600

    # Lakehouse Storage (Local path or s3a://rewearit-lakehouse)
    LAKEHOUSE_BASE_PATH: str = "/tmp/rewearit-lakehouse"
    CHECKPOINT_BASE_PATH: str = "/tmp/rewearit-checkpoints"

    # Fraud Thresholds (per 1-minute window)
    FRAUD_MAX_VIEWS_PER_MINUTE: int = 120
    FRAUD_MAX_FAILED_ORDERS_PER_MINUTE: int = 5


settings = Settings()
