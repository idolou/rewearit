"""Unit tests for gateway sliding-window rate limiter and IP blacklist."""
import pytest

from app.core.rate_limit import EdgeSecurityStore


@pytest.mark.asyncio
async def test_memory_rate_limiter_enforces_quota() -> None:
    store = EdgeSecurityStore(redis_client=None)
    r1 = await store.check_rate_limit("ip:10.0.0.1", limit=2, window_seconds=60)
    r2 = await store.check_rate_limit("ip:10.0.0.1", limit=2, window_seconds=60)
    r3 = await store.check_rate_limit("ip:10.0.0.1", limit=2, window_seconds=60)

    assert r1.allowed is True
    assert r1.remaining == 1
    assert r2.allowed is True
    assert r2.remaining == 0
    assert r3.allowed is False
    assert r3.remaining == 0
    assert r3.reset_after_seconds >= 1


@pytest.mark.asyncio
async def test_ip_blacklist_blocks_flagged_client() -> None:
    store = EdgeSecurityStore(redis_client=None)
    assert await store.is_ip_blacklisted("198.51.100.42") is False
    store._memory_blacklist.add("198.51.100.42")
    assert await store.is_ip_blacklisted("198.51.100.42") is True
