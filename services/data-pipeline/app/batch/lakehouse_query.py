"""DuckDB analytical query layer over partitioned Parquet lakehouse tables."""
from pathlib import Path

import duckdb


def query_top_brands_by_retention(metrics_parquet_dir: str | Path, limit: int = 10) -> list[dict[str, object]]:
    """Query top resale value retention brands from Parquet metrics using DuckDB."""
    glob_path = str(Path(metrics_parquet_dir) / "*.parquet")
    with duckdb.connect(database=":memory:") as conn:
        rows = conn.execute(
            """
            SELECT
                brand,
                ROUND(AVG(resale_retention_percentage), 2) AS avg_retention_pct,
                ROUND(AVG(sales_velocity_score), 2) AS avg_velocity_score,
                CAST(SUM(sample_size) AS INTEGER) AS total_sales
            FROM read_parquet(?)
            GROUP BY brand
            ORDER BY avg_retention_pct DESC, total_sales DESC
            LIMIT ?
            """,
            [glob_path, limit],
        ).fetchall()

    return [
        {
            "brand": str(r[0]),
            "avg_retention_pct": float(r[1]),
            "avg_velocity_score": float(r[2]),
            "total_sales": int(r[3]),
        }
        for r in rows
    ]


def query_category_performance(sales_parquet_dir: str | Path) -> list[dict[str, object]]:
    """Aggregate GMV, average sale price, and average days-to-sell per category via DuckDB."""
    glob_path = str(Path(sales_parquet_dir) / "**" / "*.parquet")
    with duckdb.connect(database=":memory:") as conn:
        rows = conn.execute(
            """
            SELECT
                category,
                COUNT(*) AS order_count,
                ROUND(SUM(final_sale_price), 2) AS total_gmv,
                ROUND(AVG(final_sale_price), 2) AS avg_sale_price,
                ROUND(AVG(days_to_sell), 2) AS avg_days_to_sell
            FROM read_parquet(?, hive_partitioning=true)
            GROUP BY category
            ORDER BY total_gmv DESC
            """,
            [glob_path],
        ).fetchall()

    return [
        {
            "category": str(r[0]),
            "order_count": int(r[1]),
            "total_gmv": float(r[2]),
            "avg_sale_price": float(r[3]),
            "avg_days_to_sell": float(r[4]),
        }
        for r in rows
    ]
