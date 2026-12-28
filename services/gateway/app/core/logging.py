"""Structured JSON logging with OpenTelemetry trace_id/span_id correlation for gateway."""
import json
import logging
import os
import sys
from datetime import UTC, datetime

from opentelemetry import trace

from app.core.config import settings

logger = logging.getLogger(settings.SERVICE_NAME)


class JsonTraceFormatter(logging.Formatter):
    """Formats log records as single-line JSON enriched with active OTel trace/span IDs."""

    def format(self, record: logging.LogRecord) -> str:
        span = trace.get_current_span()
        ctx = span.get_span_context() if span is not None else None
        trace_id = f"{ctx.trace_id:032x}" if ctx and ctx.is_valid else ""
        span_id = f"{ctx.span_id:016x}" if ctx and ctx.is_valid else ""

        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": settings.SERVICE_NAME,
            "logger": record.name,
            "message": record.getMessage(),
            "trace_id": trace_id,
            "span_id": span_id,
            "file": record.filename,
            "line": record.lineno,
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def setup_logging() -> None:
    """Configure root and service loggers (JSON in production or when LOG_FORMAT=json)."""
    level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    log_format = os.getenv("LOG_FORMAT", "json" if settings.ENVIRONMENT == "production" else "text").lower()

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(level)
    if log_format == "json":
        handler.setFormatter(JsonTraceFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s (%(filename)s:%(lineno)d): %(message)s")
        )

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    logger.setLevel(level)
