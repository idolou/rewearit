"""CLI entrypoint for ReWearIt PySpark & DuckDB Data Pipeline jobs."""
import argparse
import json

from app.batch.depreciation_batch import run_depreciation_batch
from app.batch.lakehouse_query import query_top_brands_by_retention
from app.core.config import settings
from app.core.logging import setup_logging
from app.core.spark import create_spark_session
from app.streaming.clickstream_trending import run_trending_stream
from app.streaming.fraud_detector import run_fraud_stream


def main() -> None:
    setup_logging()
    parser = argparse.ArgumentParser(description="ReWearIt PySpark & DuckDB Data Pipeline")
    parser.add_argument(
        "job",
        choices=["streaming-trending", "streaming-fraud", "batch-depreciation", "lakehouse-summary"],
        help="Pipeline workload to execute",
    )
    parser.add_argument("--input-path", default=None, help="Override input Parquet/JSON path for batch job")
    parser.add_argument("--output-path", default=None, help="Override output Parquet path for batch job")
    parser.add_argument("--publish-kafka", action="store_true", help="Publish batch metrics to Kafka")
    args = parser.parse_args()

    if args.job == "lakehouse-summary":
        metrics_dir = args.input_path or f"{settings.LAKEHOUSE_BASE_PATH}/brand_depreciation_metrics"
        summary = query_top_brands_by_retention(metrics_dir)
        print(json.dumps(summary, indent=2))
        return

    include_kafka = args.job in {"streaming-trending", "streaming-fraud"} or args.publish_kafka
    spark = create_spark_session(app_name=f"rewearit-{args.job}", include_kafka_package=include_kafka)
    try:
        if args.job == "streaming-trending":
            run_trending_stream(spark)
        elif args.job == "streaming-fraud":
            run_fraud_stream(spark)
        elif args.job == "batch-depreciation":
            payloads = run_depreciation_batch(
                spark,
                input_path=args.input_path,
                output_path=args.output_path,
                publish_to_kafka=args.publish_kafka,
            )
            print(f"Computed {len(payloads)} brand depreciation metric groups.")
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
