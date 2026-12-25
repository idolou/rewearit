"""Local-mode PySpark and DuckDB tests for ReWearIt streaming and batch transformations."""
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pyspark.sql import SparkSession

from app.batch.depreciation_batch import (
    compute_brand_depreciation_metrics,
    format_pricing_metrics_events,
    run_depreciation_batch,
)
from app.batch.lakehouse_query import query_category_performance, query_top_brands_by_retention
from app.core.spark import create_spark_session
from app.schemas import FACT_MARKETPLACE_SALES_SCHEMA, TELEMETRY_EVENT_SCHEMA
from app.streaming.clickstream_trending import compute_trending_windows, write_trending_batch_to_redis
from app.streaming.fraud_detector import apply_fraud_mitigations, detect_fraud_windows


class FakeRedis:
    """Lightweight in-memory Redis double verifying sorted sets and TTL blacklists."""

    def __init__(self) -> None:
        self.zsets: dict[str, dict[str, float]] = {}
        self.keys: dict[str, tuple[int, str]] = {}

    def zadd(self, key: str, mapping: dict[str, float]) -> int:
        self.zsets.setdefault(key, {}).update(mapping)
        return len(mapping)

    def setex(self, key: str, ttl: int, value: str) -> bool:
        self.keys[key] = (ttl, value)
        return True


@pytest.fixture(scope="module")
def spark() -> Generator[SparkSession, None, None]:
    session = create_spark_session(app_name="rewearit-data-pipeline-tests", master="local[2]")
    yield session
    session.stop()


def test_trending_sliding_window_and_redis_sink(spark: SparkSession) -> None:
    base_ts = datetime(2026, 12, 25, 10, 2, 0, tzinfo=UTC)
    rows = [
        ("e1", base_ts, "s1", "u1", "VIEW", "item-jacket-1", "", "198.51.100.1", "Mozilla", 200),
        ("e2", base_ts, "s2", "u2", "VIEW", "item-jacket-1", "", "198.51.100.2", "Mozilla", 200),
        ("e3", base_ts, "s3", "u3", "VIEW", "item-jacket-1", "", "198.51.100.3", "Mozilla", 200),
        ("e4", base_ts, "s4", "u4", "VIEW", "item-boots-2", "", "198.51.100.4", "Mozilla", 200),
        ("e5", base_ts, "s5", "u5", "SEARCH", "", "denim", "198.51.100.5", "Mozilla", 200),
    ]
    df = spark.createDataFrame(rows, schema=TELEMETRY_EVENT_SCHEMA)
    windowed = compute_trending_windows(df)

    fake_redis = FakeRedis()
    written = write_trending_batch_to_redis(windowed, batch_id=1, redis_client=fake_redis, redis_key="trending_items")

    assert written == 2
    assert fake_redis.zsets["trending_items"]["item-jacket-1"] == 3.0
    assert fake_redis.zsets["trending_items"]["item-boots-2"] == 1.0


def test_fraud_detector_flags_scraping_and_payment_brute_force(spark: SparkSession) -> None:
    ts = datetime(2026, 12, 25, 11, 0, 15, tzinfo=UTC)
    # 5 views from scraper IP (threshold overridden to 3 for fast unit test)
    scraper_rows = [
        (f"v{i}", ts, "bot-sess", "", "VIEW", f"item-{i}", "", "203.0.113.55", "Bot/1.0", 200)
        for i in range(5)
    ]
    # 4 failed order attempts from brute-force IP (threshold overridden to 2)
    brute_rows = [
        (f"o{i}", ts, "bad-sess", "u-bad", "ORDER_ATTEMPT", "", "", "203.0.113.77", "curl", 402)
        for i in range(4)
    ]
    # Normal user traffic
    normal_rows = [
        ("n1", ts, "ok-sess", "u-ok", "VIEW", "item-1", "", "198.51.100.9", "Safari", 200),
    ]

    df = spark.createDataFrame(scraper_rows + brute_rows + normal_rows, schema=TELEMETRY_EVENT_SCHEMA)
    alerts = detect_fraud_windows(df, max_views_per_minute=3, max_failed_orders_per_minute=2)

    fake_redis = FakeRedis()
    payloads = apply_fraud_mitigations(alerts, batch_id=7, redis_client=fake_redis)

    by_ip = {str(p["client_ip"]): p for p in payloads}
    assert set(by_ip.keys()) == {"203.0.113.55", "203.0.113.77"}
    assert by_ip["203.0.113.55"]["alert_type"] == "HIGH_FREQUENCY_VIEWS"
    assert by_ip["203.0.113.77"]["alert_type"] == "PAYMENT_BRUTE_FORCE"
    assert "security:blacklist:ip:203.0.113.55" in fake_redis.keys
    assert "security:blacklist:ip:203.0.113.77" in fake_redis.keys


def test_brand_depreciation_batch_and_duckdb_lakehouse_queries(spark: SparkSession, tmp_path: Path) -> None:
    sales_rows = [
        ("ord-1", "i-1", "Outerwear", "Patagonia", "EXCELLENT", 200.0, 160.0, 160.0, 4, 4.9, 2026, 11),
        ("ord-2", "i-2", "Outerwear", "Patagonia", "EXCELLENT", 200.0, 150.0, 140.0, 6, 4.8, 2026, 11),
        ("ord-3", "i-3", "Tops", "Zara", "GOOD", 60.0, 28.0, 24.0, 19, 4.5, 2026, 12),
    ]
    sales_df = spark.createDataFrame(sales_rows, schema=FACT_MARKETPLACE_SALES_SCHEMA)

    # Write partitioned Parquet lakehouse table
    sales_dir = tmp_path / "fact_marketplace_sales"
    sales_df.write.mode("overwrite").partitionBy("sale_year", "sale_month").parquet(str(sales_dir))

    # Execute full batch job
    metrics_dir = tmp_path / "brand_depreciation_metrics"
    payloads = run_depreciation_batch(spark, input_path=str(sales_dir), output_path=str(metrics_dir))
    assert len(payloads) == 2

    # Verify Patagonia RRP = (160 + 140) / (200 + 200) * 100 = 75.0%
    metrics_df = compute_brand_depreciation_metrics(sales_df)
    formatted = format_pricing_metrics_events(metrics_df)
    patagonia = next(p for p in formatted if p["brand"] == "Patagonia")
    zara = next(p for p in formatted if p["brand"] == "Zara")

    assert patagonia["resale_retention_percentage"] == 75.0
    assert patagonia["sample_size"] == 2
    assert zara["resale_retention_percentage"] == 40.0

    # Verify DuckDB SQL analytical queries over the Parquet lakehouse
    top_brands = query_top_brands_by_retention(metrics_dir, limit=5)
    assert top_brands[0]["brand"] == "Patagonia"
    assert top_brands[0]["avg_retention_pct"] == 75.0

    categories = query_category_performance(sales_dir)
    assert categories[0]["category"] == "Outerwear"
    assert categories[0]["total_gmv"] == 300.0
    assert categories[0]["order_count"] == 2
