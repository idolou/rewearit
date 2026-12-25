"""Daily PySpark batch job calculating Brand Depreciation Index (RRP) & Sales Velocity."""
import json
import uuid
from datetime import UTC, datetime

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from app.core.config import settings
from app.core.logging import logger
from app.schemas import FACT_MARKETPLACE_SALES_SCHEMA


def compute_brand_depreciation_metrics(sales_df: DataFrame) -> DataFrame:
    """Calculate Resale Retention Percentage (RRP) and sales velocity per (brand, category, condition_grade).

    Formula from architecture spec:
      RRP = (SUM(final_sale_price) / SUM(original_msrp)) * 100
      sales_velocity_score = 100.0 / (1.0 + AVG(days_to_sell))  (higher = faster sell-through)
    """
    valid_sales = sales_df.filter((F.col("original_msrp") > 0) & (F.col("final_sale_price") >= 0))
    return (
        valid_sales.groupBy("brand", "category", "condition_grade")
        .agg(
            F.sum("final_sale_price").alias("total_sale_price"),
            F.sum("original_msrp").alias("total_msrp"),
            F.avg("days_to_sell").alias("avg_days_to_sell"),
            F.count("*").alias("sample_size"),
        )
        .withColumn(
            "resale_retention_percentage",
            F.round((F.col("total_sale_price") / F.col("total_msrp")) * F.lit(100.0), 2),
        )
        .withColumn(
            "sales_velocity_score",
            F.round(F.lit(100.0) / (F.lit(1.0) + F.col("avg_days_to_sell")), 2),
        )
        .select(
            "brand",
            "category",
            "condition_grade",
            "resale_retention_percentage",
            "sales_velocity_score",
            F.col("sample_size").cast("int").alias("sample_size"),
        )
        .orderBy(F.desc("resale_retention_percentage"), F.desc("sample_size"))
    )


def format_pricing_metrics_events(metrics_df: DataFrame) -> list[dict[str, object]]:
    """Serialize batch depreciation metrics into PricingMetricsBatchPayload dicts."""
    batch_id = str(uuid.uuid4())
    now_iso = datetime.now(UTC).isoformat()
    payloads: list[dict[str, object]] = []

    for row in metrics_df.collect():
        payloads.append(
            {
                "header": {
                    "event_id": str(uuid.uuid4()),
                    "event_type": "analytics.pricing_metrics",
                    "timestamp": now_iso,
                    "producer_service": settings.SERVICE_NAME,
                    "schema_version": 1,
                },
                "batch_id": batch_id,
                "brand": str(row["brand"]),
                "category": str(row["category"]),
                "condition_grade": str(row["condition_grade"]),
                "resale_retention_percentage": float(row["resale_retention_percentage"]),
                "sales_velocity_score": float(row["sales_velocity_score"]),
                "sample_size": int(row["sample_size"]),
                "calculated_at": now_iso,
            }
        )
    return payloads


def run_depreciation_batch(
    spark: SparkSession,
    *,
    input_path: str | None = None,
    output_path: str | None = None,
    publish_to_kafka: bool = False,
) -> list[dict[str, object]]:
    """Execute the daily depreciation batch job from Parquet/JSON fact tables."""
    src = input_path or f"{settings.LAKEHOUSE_BASE_PATH}/fact_marketplace_sales"
    dst = output_path or f"{settings.LAKEHOUSE_BASE_PATH}/brand_depreciation_metrics"

    if src.endswith(".json"):
        sales_df = spark.read.schema(FACT_MARKETPLACE_SALES_SCHEMA).option("multiline", "true").json(src)
    else:
        sales_df = spark.read.parquet(src)

    metrics_df = compute_brand_depreciation_metrics(sales_df)
    metrics_df.write.mode("overwrite").parquet(dst)
    logger.info(f"Wrote brand depreciation Parquet metrics to {dst}")

    payloads = format_pricing_metrics_events(metrics_df)
    if publish_to_kafka and payloads:
        rows = [(f"{p['brand']}:{p['category']}", json.dumps(p)) for p in payloads]
        out_df = spark.createDataFrame(rows, ["key", "value"])
        (
            out_df.write.format("kafka")
            .option("kafka.bootstrap.servers", settings.KAFKA_BOOTSTRAP_SERVERS)
            .option("topic", settings.KAFKA_PRICING_METRICS_TOPIC)
            .save()
        )
        logger.info(
            f"Published {len(payloads)} pricing metrics records to Kafka topic "
            f"{settings.KAFKA_PRICING_METRICS_TOPIC}"
        )

    return payloads
