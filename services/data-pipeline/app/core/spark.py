"""SparkSession factory for ReWearIt streaming and batch analytics."""
from pyspark.sql import SparkSession

from app.core.config import settings


def create_spark_session(
    app_name: str | None = None,
    master: str | None = None,
    include_kafka_package: bool = False,
) -> SparkSession:
    """Create and configure a SparkSession for local or cluster execution."""
    builder = (
        SparkSession.builder.appName(app_name or settings.SPARK_APP_NAME)
        .master(master or settings.SPARK_MASTER)
        .config("spark.sql.shuffle.partitions", str(settings.SPARK_SHUFFLE_PARTITIONS))
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.enabled", "false")
    )
    if include_kafka_package:
        builder = builder.config(
            "spark.jars.packages",
            "org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.3",
        )
    return builder.getOrCreate()
