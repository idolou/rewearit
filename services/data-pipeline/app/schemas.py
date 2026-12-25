"""Canonical PySpark schemas aligned with contracts/events.proto and lakehouse fact tables."""
from pyspark.sql.types import (
    DoubleType,
    IntegerType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

TELEMETRY_EVENT_SCHEMA = StructType(
    [
        StructField("event_id", StringType(), True),
        StructField("timestamp", TimestampType(), False),
        StructField("session_id", StringType(), True),
        StructField("user_id", StringType(), True),
        StructField("interaction_type", StringType(), False),
        StructField("target_item_id", StringType(), True),
        StructField("search_query", StringType(), True),
        StructField("client_ip", StringType(), False),
        StructField("user_agent", StringType(), True),
        StructField("status_code", IntegerType(), True),
    ]
)

FACT_MARKETPLACE_SALES_SCHEMA = StructType(
    [
        StructField("order_id", StringType(), False),
        StructField("item_id", StringType(), False),
        StructField("category", StringType(), False),
        StructField("brand", StringType(), False),
        StructField("condition_grade", StringType(), False),
        StructField("original_msrp", DoubleType(), False),
        StructField("original_list_price", DoubleType(), False),
        StructField("final_sale_price", DoubleType(), False),
        StructField("days_to_sell", IntegerType(), False),
        StructField("seller_rating", DoubleType(), True),
        StructField("sale_year", IntegerType(), False),
        StructField("sale_month", IntegerType(), False),
    ]
)
