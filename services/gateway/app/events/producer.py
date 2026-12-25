"""Non-blocking Kafka producer emitting clickstream UserInteractionEvent telemetry."""
import json
import uuid
from datetime import UTC, datetime

from aiokafka import AIOKafkaProducer

from app.core.config import settings
from app.core.logging import logger


class TelemetryProducer:
    """Publishes gateway user interaction telemetry to Kafka without blocking client requests."""

    def __init__(self) -> None:
        self._producer: AIOKafkaProducer | None = None
        self._started = False

    async def start(self) -> None:
        if not settings.TELEMETRY_ENABLED or self._started:
            return
        try:
            producer = AIOKafkaProducer(
                bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                value_serializer=lambda v: json.dumps(v).encode("utf-8"),
                key_serializer=lambda k: k.encode("utf-8") if k else None,
            )
            await producer.start()
            self._producer = producer
            self._started = True
            logger.info(
                f"Started telemetry producer for topic {settings.KAFKA_TELEMETRY_TOPIC} "
                f"on {settings.KAFKA_BOOTSTRAP_SERVERS}"
            )
        except Exception as exc:
            logger.warning(f"Telemetry Kafka producer unavailable on startup ({exc}); continuing without Kafka.")
            self._producer = None
            self._started = False

    async def stop(self) -> None:
        if self._producer is not None:
            try:
                await self._producer.stop()
            finally:
                self._producer = None
                self._started = False

    def build_interaction_event(
        self,
        *,
        interaction_type: str,
        session_id: str,
        client_ip: str,
        user_agent: str,
        correlation_id: str,
        user_id: str = "",
        target_item_id: str = "",
        search_query: str = "",
        status_code: int = 200,
    ) -> dict[str, object]:
        """Build a schema-aligned UserInteractionEvent payload."""
        now_iso = datetime.now(UTC).isoformat()
        return {
            "header": {
                "event_id": str(uuid.uuid4()),
                "event_type": f"telemetry.{interaction_type.lower()}",
                "timestamp": now_iso,
                "correlation_id": correlation_id,
                "producer_service": settings.SERVICE_NAME,
                "schema_version": 1,
            },
            "timestamp": now_iso,
            "session_id": session_id,
            "user_id": user_id,
            "interaction_type": interaction_type,
            "target_item_id": target_item_id,
            "search_query": search_query,
            "client_ip": client_ip,
            "user_agent": user_agent,
            "status_code": status_code,
        }

    async def emit_interaction(
        self,
        *,
        interaction_type: str,
        session_id: str,
        client_ip: str,
        user_agent: str,
        correlation_id: str,
        user_id: str = "",
        target_item_id: str = "",
        search_query: str = "",
        status_code: int = 200,
    ) -> None:
        """Best-effort async emission to Kafka."""
        if not settings.TELEMETRY_ENABLED or self._producer is None:
            return
        payload = self.build_interaction_event(
            interaction_type=interaction_type,
            session_id=session_id,
            client_ip=client_ip,
            user_agent=user_agent,
            correlation_id=correlation_id,
            user_id=user_id,
            target_item_id=target_item_id,
            search_query=search_query,
            status_code=status_code,
        )
        partition_key = target_item_id or user_id or client_ip
        try:
            await self._producer.send(
                settings.KAFKA_TELEMETRY_TOPIC,
                value=payload,
                key=partition_key,
            )
        except Exception as exc:
            logger.debug(f"Failed to emit telemetry event ({exc}); ignoring.")


telemetry_producer = TelemetryProducer()
