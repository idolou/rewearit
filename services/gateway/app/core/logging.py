"""Structured logging setup for ReWearIt API Gateway."""
import logging
import sys

from app.core.config import settings

logger = logging.getLogger(settings.SERVICE_NAME)


def setup_logging() -> None:
    """Configure root and service logger formatting."""
    level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )
    logger.setLevel(level)
