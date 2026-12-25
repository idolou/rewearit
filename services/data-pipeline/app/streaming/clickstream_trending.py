"""Real-time clickstream trending items aggregation (15m window, 5m slide, 10m watermark)."""
from typing import Any

import redis
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from app.core.config import settings
from app.core.logging import logger
from app.schemas import TELEMETRY_EVENT_SCHEMA


def compute_trending_windows(telemetry_df: DataFrame) -> DataFrame:
    """Apply 10m watermark and 15m/5m sliding window aggregation on VIEW interactions."""
    return (
        telemetry_df.filter(
            (F.col("interaction_type") == "VIEW")
            & F.col("target_item_id").isNotNull()
            & (F.length(F.col("target_item_id")) > 0)
        )
        .withWatermark("timestamp", "10 minutes")
        .groupBy(
            F.window("timestamp", "15 minutes", "5 minutes").alias("time_window"),
            F.col("target_item_id"),
        )
        .agg(F.count("*").alias("recent_view_count"))
    )


def enrich_cold_lakehouse_frame(telemetry_df: DataFrame) -> DataFrame:
    """Add date partition columns for raw Parquet lakehouse archiving."""
    return (
        telemetry_df.withColumn("year", F.year("timestamp"))
        .withColumn("month", F.month("timestamp"))
        .withColumn("day", F.dayofmonth("timestamp"))
    )


def write_trending_batch_to_redis(
    batch_df: DataFrame,
    batch_id: int,
    *,
    redis_client: Any | None = None,
    redis_key: str | None = None,
) -> int:
    """Sink aggregated view counts from a micro-batch into the Redis trending_items sorted set."""
    rows = (
        batch_df.groupBy("target_item_id")
        .agg(F.max("recent_view_count").alias("score"))
        .collect()
    )
    if not rows:
        return 0

    client = redis_client or redis.from_url(settings.REDIS_URL, decode_responses=True)
    key = redis_key or settings.TRENDING_REDIS_KEY
    mapping = {str(row["target_item_id"]): float(row["score"]) for row in rows}
    client.zadd(key, mapping)
    logger.info(f"Batch {batch_id}: wrote {len(mapping)} trending items to Redis key '{key}'.")
    return len(mapping)


def run_trending_stream(spark: SparkSession) -> None:
    """Start dual-sink Structured Streaming job consuming rewearit.telemetry.events from Kafka."""
    raw_kafka = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", settings.KAFKA_BOOTSTRAP_SERVERS)
        .option("subscribe", settings.KAFKA_TELEMETRY_TOPIC)
        .option("startingOffsets", "latest")
        .load()
    )

    parsed = (
        raw_kafka.select(F.from_json(F.col("value").cast("string"), TELEMETRY_EVENT_SCHEMA).alias("data"))
        .select("data.*")
        .filter(F.col("timestamp").isNotNull())
    )

    # Sink 1: Hot Redis sorted set
    windowed = compute_trending_windows(parsed)

    def _sink_hot_batch(df: DataFrame, bid: int) -> None:
        write_trending_batch_to_redis(df, bid)

    hot_query = (
        windowed.writeStream.outputMode("update")
        .option("checkpointLocation", f"{settings.CHECKPOINT_BASE_PATH}/trending_hot")
        .foreachBatch(_sink_hot_batch)
        .start()
    )

    # Sink 2: Cold partitioned Parquet lakehouse
    cold_df = enrich_cold_lakehouse_frame(parsed)
    cold_query = (
        cold_df.writeStream.format("parquet")
        .outputMode("append")
        .partitionBy("year", "month", "day")
        .option("path", f"{settings.LAKEHOUSE_BASE_PATH}/telemetry_raw")
        .option("checkpointLocation", f"{settings.CHECKPOINT_BASE_PATH}/telemetry_cold")
        .start()
    )

    logger.info("Started trending clickstream dual-sink streaming queries.")
    hot_query.awaitTermination()
    cold_query.awaitTermination()
