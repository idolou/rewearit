"""Redis-backed sliding-window rate limiter and IP blacklist enforcement."""
import time
from collections import defaultdict, deque
from dataclasses import dataclass

import redis.asyncio as aioredis

from app.core.config import settings
from app.core.logging import logger

BLACKLIST_PREFIX = "security:blacklist:ip:"
RATE_LIMIT_PREFIX = "gateway:rl:"


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_after_seconds: int


class EdgeSecurityStore:
    """Manages Redis rate limiting, IP blacklists, and trending item queries with graceful fallback."""

    def __init__(self, redis_client: aioredis.Redis | None = None) -> None:
        self.redis: aioredis.Redis | None = redis_client
        self._memory_windows: dict[str, deque[float]] = defaultdict(deque)
        self._memory_blacklist: set[str] = set()

    async def connect(self) -> None:
        if self.redis is not None:
            return
        try:
            client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
            await client.ping()
            self.redis = client
            logger.info(f"Connected gateway security store to Redis at {settings.REDIS_URL}")
        except Exception as exc:
            logger.warning(f"Redis unavailable on startup ({exc}); using in-memory rate limit fallback.")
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

    async def is_ip_blacklisted(self, client_ip: str) -> bool:
        """Check whether an IP was flagged by the streaming fraud detector."""
        if client_ip in self._memory_blacklist:
            return True
        if self.redis is None:
            return False
        try:
            return bool(await self.redis.exists(f"{BLACKLIST_PREFIX}{client_ip}"))
        except Exception as exc:
            logger.warning(f"Redis blacklist lookup failed ({exc}); failing open.")
            return False

    async def check_rate_limit(
        self,
        subject_key: str,
        limit: int | None = None,
        window_seconds: int | None = None,
    ) -> RateLimitResult:
        """Apply a sliding-window rate limit for a client IP or authenticated user."""
        max_requests = limit if limit is not None else settings.RATE_LIMIT_REQUESTS
        window = window_seconds if window_seconds is not None else settings.RATE_LIMIT_WINDOW_SECONDS

        if self.redis is not None:
            try:
                return await self._check_redis_window(subject_key, max_requests, window)
            except Exception as exc:
                logger.warning(f"Redis rate-limit error ({exc}); falling back to local memory window.")

        return self._check_memory_window(subject_key, max_requests, window)

    async def _check_redis_window(self, subject_key: str, limit: int, window: int) -> RateLimitResult:
        assert self.redis is not None
        now = time.time()
        window_start = now - window
        redis_key = f"{RATE_LIMIT_PREFIX}{subject_key}"
        member = f"{now:.6f}"

        pipe = self.redis.pipeline(transaction=True)
        pipe.zremrangebyscore(redis_key, 0, window_start)
        pipe.zcard(redis_key)
        _, current_count = await pipe.execute()

        if int(current_count) >= limit:
            oldest = await self.redis.zrange(redis_key, 0, 0, withscores=True)
            oldest_score = float(oldest[0][1]) if oldest and isinstance(oldest[0], (tuple, list)) else now
            reset_after = max(1, int(window - (now - oldest_score))) if oldest else window
            return RateLimitResult(
                allowed=False,
                limit=limit,
                remaining=0,
                reset_after_seconds=reset_after,
            )

        pipe = self.redis.pipeline(transaction=True)
        pipe.zadd(redis_key, {member: now})
        pipe.expire(redis_key, window)
        await pipe.execute()

        remaining = max(0, limit - int(current_count) - 1)
        return RateLimitResult(
            allowed=True,
            limit=limit,
            remaining=remaining,
            reset_after_seconds=window,
        )

    def _check_memory_window(self, subject_key: str, limit: int, window: int) -> RateLimitResult:
        now = time.monotonic()
        cutoff = now - window
        entries = self._memory_windows[subject_key]
        while entries and entries[0] <= cutoff:
            entries.popleft()

        if len(entries) >= limit:
            reset_after = max(1, int(window - (now - entries[0])))
            return RateLimitResult(
                allowed=False,
                limit=limit,
                remaining=0,
                reset_after_seconds=reset_after,
            )

        entries.append(now)
        return RateLimitResult(
            allowed=True,
            limit=limit,
            remaining=max(0, limit - len(entries)),
            reset_after_seconds=window,
        )

    async def get_trending_items(self, limit: int = 10) -> list[dict[str, object]]:
        """Read rolling top-viewed items populated by rewearit-data-pipeline."""
        if self.redis is None:
            return []
        try:
            rows = await self.redis.zrevrange(
                "trending_items", 0, max(0, limit - 1), withscores=True
            )
            results: list[dict[str, object]] = []
            for entry in rows:
                if isinstance(entry, (tuple, list)) and len(entry) >= 2:
                    results.append({"item_id": str(entry[0]), "score": float(entry[1])})
            return results
        except Exception as exc:
            logger.warning(f"Failed to read trending_items from Redis ({exc}).")
            return []


security_store = EdgeSecurityStore()
