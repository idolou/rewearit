# Multi-stage Docker build with OpenJDK 17 + Python 3.12 for PySpark & DuckDB workloads
FROM ghcr.io/astral-sh/uv:latest AS uv_bin
FROM python:3.12-slim AS builder

WORKDIR /build
COPY --from=uv_bin /uv /uvx /bin/
COPY pyproject.toml uv.lock* README.md ./

ENV UV_COMPILE_BYTECODE=1
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT="/opt/venv"
RUN uv sync --frozen --no-dev || uv sync --no-dev

FROM python:3.12-slim AS runner

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    openjdk-17-jre-headless \
    procps \
    && rm -rf /var/lib/apt/lists/*

ENV JAVA_HOME="/usr/lib/jvm/java-17-openjdk-amd64"
ENV PYSPARK_PYTHON="/opt/venv/bin/python"
ENV PYSPARK_DRIVER_PYTHON="/opt/venv/bin/python"

RUN addgroup --system --gid 1001 appgroup && \
    adduser --system --uid 1001 --gid 1001 appuser

COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY . .

RUN chown -R appuser:appgroup /app

USER appuser

CMD ["python", "-m", "app.main", "batch-depreciation"]
