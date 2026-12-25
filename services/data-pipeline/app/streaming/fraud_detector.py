"""Real-time bot scraping and payment brute-force anomaly detector."""
import json
import uuid
from datetime import UTC, datetime
from typing import Any

import redis
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from app.core.config import settings
from app.core.logging import logger
from app.schemas import TELEMETRY_EVENT_SCHEMA


def detect_fraud_windows(
    telemetry_df: DataFrame,
    *,
    max_views_per_minute: int | None = None,
    max_failed_orders_per_minute: int | None = None,
) -> DataFrame:
    """Detect abusive IPs exceeding view or failed-order thresholds within 1-minute windows."""
    view_limit = (
        max_views_per_minute if max_views_per_minute is not None else settings.FRAUD_MAX_VIEWS_PER_MINUTE
    )
    order_limit = (
        max_failed_orders_per_minute
        if max_failed_orders_per_minute is not None
        else settings.FRAUD_MAX_FAILED_ORDERS_PER_MINUTE
    )

    aggregated = (
        telemetry_df.withWatermark("timestamp", "2 minutes")
        .groupBy(
            F.window("timestamp", "1 minute").alias("time_window"),
            F.col("client_ip"),
        )
        .agg(
            F.sum(F.when(F.col("interaction_type") == "VIEW", 1).otherwise(0)).alias("view_count"),
            F.sum(
                F.when(
                    (F.col("interaction_type") == "ORDER_ATTEMPT") & (F.col("status_code") >= 400),
                    1,
                ).otherwise(0)
            ).alias("failed_order_count"),
            F.first("user_id", ignorenulls=True).alias("user_id"),
            F.first("session_id", ignorenulls=True).alias("session_id"),
        )
    )

    return (
        aggregated.filter(
            (F.col("view_count") > view_limit) | (F.col("failed_order_count") > order_limit)
        )
        .withColumn(
            "alert_type",
            F.when(F.col("failed_order_count") > order_limit, F.lit("PAYMENT_BRUTE_FORCE")).otherwise(
                F.lit("HIGH_FREQUENCY_VIEWS")
            ),
        )
        .withColumn(
            "request_count",
            F.when(F.col("failed_order_count") > order_limit, F.col("failed_order_count")).otherwise(
                F.col("view_count")
            ),
        )
        .withColumn(
            "mitigation_action",
            F.when(F.col("failed_order_count") > order_limit, F.lit("BLOCK_TEMPORARY")).otherwise(
                F.lit("RATE_LIMIT_STRICT")
            ),
        )
    )


def apply_fraud_mitigations(
    alerts_df: DataFrame,
    batch_id: int,
    *,
    redis_client: Any | None = None,
) -> list[dict[str, object]]:
    """Blacklist offending IPs in Redis for gateway enforcement and format SecurityAlertPayload dicts."""
    rows = alerts_df.collect()
    if not rows:
        return []

    client = redis_client or redis.from_url(settings.REDIS_URL, decode_responses=True)
    emitted_alerts: list[dict[str, object]] = []
    now_iso = datetime.now(UTC).isoformat()

    for row in rows:
        ip = str(row["client_ip"])
        alert_type = str(row["alert_type"])
        mitigation = str(row["mitigation_action"])
        req_count = int(row["request_count"])

        # Add IP to Redis blacklist read by rewearit-gateway
        client.setex(f"{settings.BLACKLIST_KEY_PREFIX}{ip}", settings.BLACKLIST_TTL_SECONDS, alert_type)

        emitted_alerts.append(
            {
                "header": {
                    "event_id": str(uuid.uuid4()),
                    "event_type": "security.alert",
                    "timestamp": now_iso,
                    "producer_service": settings.SERVICE_NAME,
                    "schema_version": 1,
                },
                "alert_id": str(uuid.uuid4()),
                "alert_type": alert_type,
                "client_ip": ip,
                "user_id": str(row["user_id"] or ""),
                "session_id": str(row["session_id"] or ""),
                "request_count": req_count,
                "mitigation_action": mitigation,
                "detected_at": now_iso,
            }
        )

    logger.warning(f"Batch {batch_id}: flagged {len(emitted_alerts)} suspicious IPs and updated Redis blacklist.")
    return emitted_alerts


def run_fraud_stream(spark: SparkSession) -> None:
    """Start Structured Streaming fraud detector writing to Redis blacklist and Kafka security alerts."""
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

    alerts = detect_fraud_windows(parsed)

    def _sink_batch(batch_df: DataFrame, batch_id: int) -> None:
        payloads = apply_fraud_mitigations(batch_df, batch_id)
        if not payloads:
            return
        rows = [(str(p["client_ip"]), json.dumps(p)) for p in payloads]
        out_df = spark.createDataFrame(rows, ["key", "value"])
        (
            out_df.write.format("kafka")
            .option("kafka.bootstrap.servers", settings.KAFKA_BOOTSTRAP_SERVERS)
            .option("topic", settings.KAFKA_SECURITY_ALERTS_TOPIC)
            .save()
        )

    query = (
        alerts.writeStream.outputMode("update")
        .option("checkpointLocation", f"{settings.CHECKPOINT_BASE_PATH}/fraud_detector")
        .foreachBatch(_sink_batch)
        .start()
    )
    logger.info("Started real-time fraud detection streaming query.")
    query.awaitTermination()
