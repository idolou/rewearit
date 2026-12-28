"""Redis valuation curve cache and idempotent Kafka event deduplication."""
import json
from typing import Any

import redis.asyncio as aioredis

from app.core.config import settings
from app.core.logging import logger


class PricingCache:
    """Caches hot brand/category/condition valuation curves and Kafka event IDs in Redis."""

    def __init__(self, redis_client: aioredis.Redis | None = None) -> None:
        self.redis: aioredis.Redis | None = redis_client
        self._memory_curves: dict[str, dict[str, Any]] = {}
        self._memory_seen_events: set[str] = set()

    async def connect(self) -> None:
        if self.redis is not None:
            return
        try:
            client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
            await client.ping()
            self.redis = client
            logger.info(f"Connected pricing cache to Redis at {settings.REDIS_URL}")
        except Exception as exc:
            logger.warning(f"Redis unavailable on startup ({exc}); using in-memory curve cache fallback.")
            self.redis = None

    async def close(self) -> None:
        if self.redis is not None:
            await self.redis.aclose()
            self.redis = None

    async def ping(self) -> bool:
        if self.redis is None:
            return False
        try:
            return bool(await self.redis.ping())
        except Exception:
            return False

    @staticmethod
    def _curve_key(brand: str, category: str, condition_grade: str) -> str:
        return f"pricing:curve:{brand.strip().lower()}:{category.strip().lower()}:{condition_grade.strip().upper()}"

    async def get_curve(self, brand: str, category: str, condition_grade: str) -> dict[str, Any] | None:
        key = self._curve_key(brand, category, condition_grade)
        if self.redis is not None:
            try:
                raw = await self.redis.get(key)
                if raw:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        return parsed
            except Exception as exc:
                logger.warning(f"Redis curve read failed ({exc}); checking memory fallback.")
        return self._memory_curves.get(key)

    async def set_curve(
        self,
        brand: str,
        category: str,
        condition_grade: str,
        curve_data: dict[str, Any],
    ) -> None:
        key = self._curve_key(brand, category, condition_grade)
        self._memory_curves[key] = curve_data
        if self.redis is not None:
            try:
                await self.redis.setex(key, settings.CACHE_TTL_SECONDS, json.dumps(curve_data))
            except Exception as exc:
                logger.warning(f"Redis curve write failed ({exc}); kept in local memory cache.")

    async def mark_event_processed(self, event_id: str) -> bool:
        """Return True if event_id is newly marked; False if it was already processed."""
        if not event_id:
            return True
        if self.redis is not None:
            try:
                added = await self.redis.set(f"pricing:seen:{event_id}", "1", ex=86400 * 7, nx=True)
                return bool(added)
            except Exception as exc:
                logger.warning(f"Redis dedupe failed ({exc}); using local memory set.")
        if event_id in self._memory_seen_events:
            return False
        self._memory_seen_events.add(event_id)
        return True


pricing_cache = PricingCache()
