"""Async Kafka producer publishing valuation_computed and price_drop_alert events."""
import json
import uuid
from datetime import UTC, datetime

from aiokafka import AIOKafkaProducer

from app.core.config import settings
from app.core.logging import logger
from app.models.pricing import PriceDropAlertResponse, ValuationResponse


class PricingEventProducer:
    """Publishes pricing domain events to rewearit.pricing.events."""

    def __init__(self) -> None:
        self._producer: AIOKafkaProducer | None = None

    async def start(self) -> None:
        if self._producer is not None:
            return
        try:
            producer = AIOKafkaProducer(
                bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                value_serializer=lambda v: json.dumps(v).encode("utf-8"),
                key_serializer=lambda k: k.encode("utf-8") if k else None,
            )
            await producer.start()
            self._producer = producer
            logger.info(f"Started pricing Kafka producer for {settings.KAFKA_PRICING_EVENTS_TOPIC}")
        except Exception as exc:
            logger.warning(f"Pricing Kafka producer unavailable on startup ({exc}); continuing without Kafka.")
            self._producer = None

    async def stop(self) -> None:
        if self._producer is not None:
            try:
                await self._producer.stop()
            finally:
                self._producer = None

    async def emit_valuation_computed(self, valuation: ValuationResponse) -> None:
        if self._producer is None:
            return
        now_iso = datetime.now(UTC).isoformat()
        payload = {
            "header": {
                "event_id": str(uuid.uuid4()),
                "event_type": "pricing.valuation_computed",
                "timestamp": now_iso,
                "producer_service": settings.SERVICE_NAME,
                "schema_version": 1,
            },
            "item_id": valuation.item_id or "",
            "brand": valuation.brand,
            "category": valuation.category,
            "condition_grade": valuation.condition_grade.value,
            "valuation_low": {"currency": valuation.currency, "units": valuation.valuation_low, "nanos": 0},
            "valuation_target": {"currency": valuation.currency, "units": valuation.valuation_target, "nanos": 0},
            "valuation_high": {"currency": valuation.currency, "units": valuation.valuation_high, "nanos": 0},
            "confidence_score": valuation.confidence_score,
        }
        try:
            await self._producer.send(
                settings.KAFKA_PRICING_EVENTS_TOPIC,
                value=payload,
                key=valuation.item_id or f"{valuation.brand}:{valuation.category}",
            )
        except Exception as exc:
            logger.debug(f"Failed to emit valuation_computed event ({exc}).")

    async def emit_price_drop_alert(self, alert: PriceDropAlertResponse) -> None:
        if self._producer is None or not alert.alert_triggered:
            return
        now_iso = datetime.now(UTC).isoformat()
        payload = {
            "header": {
                "event_id": str(uuid.uuid4()),
                "event_type": "pricing.price_drop_alert",
                "timestamp": now_iso,
                "producer_service": settings.SERVICE_NAME,
                "schema_version": 1,
            },
            "item_id": alert.item_id,
            "previous_price": {"currency": alert.currency, "units": alert.previous_price_units or 0, "nanos": 0},
            "new_price": {"currency": alert.currency, "units": alert.new_price_units, "nanos": 0},
            "drop_percentage": alert.drop_percentage,
            "detected_at": now_iso,
        }
        try:
            await self._producer.send(
                settings.KAFKA_PRICING_EVENTS_TOPIC,
                value=payload,
                key=alert.item_id,
            )
        except Exception as exc:
            logger.debug(f"Failed to emit price_drop_alert event ({exc}).")


pricing_producer = PricingEventProducer()
