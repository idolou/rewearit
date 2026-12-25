# ReWearIt Data Pipeline (`rewearit-data-pipeline`)

Apache Spark (PySpark) streaming & batch analytics engine and DuckDB Parquet lakehouse query layer for the ReWearIt marketplace:

1. **Clickstream & Trending Items Stream (`streaming-trending`)**:
   - Consumes `rewearit.telemetry.events` from Kafka with a **15-minute sliding window**, **5-minute slide**, and **10-minute late-data watermark**.
   - Dual sinks:
     - **Hot sink**: updates Redis sorted set `trending_items` (consumed by `rewearit-gateway` `/api/v1/trending`).
     - **Cold lakehouse sink**: appends raw telemetry events to partitioned Parquet (`year/month/day`).
2. **Bot & Fraud Detection Stream (`streaming-fraud`)**:
   - Aggregates per-IP / session activity in 1-minute windows.
   - Flags IPs exceeding `120 views/min` or `5 failed orders/min`, writes `security:blacklist:ip:<ip>` to Redis for immediate gateway rejection, and emits `SecurityAlertPayload` to `rewearit.security.alerts`.
3. **Daily Brand Depreciation Batch (`batch-depreciation`)**:
   - Computes **Resale Retention Percentage (RRP)** and **Sales Velocity Score** per `(brand, category, condition_grade)` from `fact_marketplace_sales` Parquet partitions.
   - Writes Parquet analytics output and publishes `PricingMetricsBatchPayload` messages to `rewearit.analytics.pricing_metrics`.
4. **DuckDB Lakehouse Analytics (`lakehouse-summary`)**:
   - Fast SQL queries directly over partitioned Parquet lakehouse files.

## Running Locally

```bash
cd services/data-pipeline
uv sync --all-extras
uv run pytest -v
uv run ruff check
uv run mypy app
```
