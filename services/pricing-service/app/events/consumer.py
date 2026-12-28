"""Idempotent Kafka consumer ingesting PricingMetricsBatchPayload from data-pipeline."""
import asyncio
import json
from typing import Any

from aiokafka import AIOKafkaConsumer

from app.core.config import settings
from app.core.database import async_session_maker
from app.core.logging import logger
from app.models.pricing import ConditionGrade, MetricsIngestRequest
from app.services.cache import pricing_cache
from app.services.valuation_engine import pricing_engine


async def process_metrics_message(payload: dict[str, Any]) -> bool:
    """Idempotently ingest a single PricingMetricsBatchPayload dictionary."""
    header = payload.get("header")
    event_id = str(header.get("event_id", "")) if isinstance(header, dict) else ""
    if event_id and not await pricing_cache.mark_event_processed(event_id):
        logger.debug(f"Duplicate pricing metrics event {event_id}; skipping.")
        return False

    raw_grade = str(payload.get("condition_grade", "GOOD")).upper().removeprefix("CONDITION_GRADE_")
    try:
        grade = ConditionGrade(raw_grade)
    except ValueError:
        grade = ConditionGrade.GOOD

    req = MetricsIngestRequest(
        batch_id=str(payload.get("batch_id", "")),
        brand=str(payload["brand"]),
        category=str(payload["category"]),
        condition_grade=grade,
        resale_retention_percentage=float(payload["resale_retention_percentage"]),
        sales_velocity_score=float(payload.get("sales_velocity_score", 10.0)),
        sample_size=int(payload.get("sample_size", 1)),
    )
    async with async_session_maker() as session:
        await pricing_engine.upsert_market_curve(session, req)
    return True


class PricingMetricsConsumer:
    """Background Kafka consumer for rewearit.analytics.pricing_metrics."""

    def __init__(self) -> None:
        self._consumer: AIOKafkaConsumer | None = None
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            return
        try:
            consumer = AIOKafkaConsumer(
                settings.KAFKA_ANALYTICS_METRICS_TOPIC,
                bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                group_id=settings.CONSUMER_GROUP_PRICING,
                auto_offset_reset="earliest",
                enable_auto_commit=True,
            )
            await consumer.start()
            self._consumer = consumer
            self._running = True
            self._task = asyncio.create_task(self._consume_loop())
            logger.info(f"Started pricing consumer on topic {settings.KAFKA_ANALYTICS_METRICS_TOPIC}")
        except Exception as exc:
            logger.warning(f"Pricing Kafka consumer unavailable on startup ({exc}); continuing without consumer.")
            self._consumer = None
            self._running = False

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._consumer is not None:
            try:
                await self._consumer.stop()
            finally:
                self._consumer = None

    async def _consume_loop(self) -> None:
        assert self._consumer is not None
        try:
            async for msg in self._consumer:
                try:
                    raw = msg.value.decode("utf-8") if isinstance(msg.value, (bytes, bytearray)) else str(msg.value)
                    payload = json.loads(raw)
                    if isinstance(payload, dict):
                        await process_metrics_message(payload)
                except Exception as exc:
                    logger.warning(f"Failed to process pricing metrics message ({exc}); continuing.")
        except asyncio.CancelledError:
            return


pricing_consumer = PricingMetricsConsumer()
