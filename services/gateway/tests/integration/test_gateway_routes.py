"""Integration tests for gateway proxy routing, auth header injection, rate limiting, and telemetry."""
import base64
import hashlib
import hmac
import json
import time
import uuid

import httpx
import pytest
from httpx import ASGITransport

from app.core.config import settings
from app.core.rate_limit import security_store
from app.events.producer import telemetry_producer
from app.main import app


def _make_jwt(sub: str, email: str = "user@rewearit.io", name: str = "Tester") -> str:
    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    payload = b64(
        json.dumps(
            {"sub": sub, "email": email, "name": name, "exp": int(time.time()) + 3600}
        ).encode("utf-8")
    )
    sig = b64(
        hmac.new(
            settings.JWT_SECRET.encode("utf-8"),
            f"{header}.{payload}".encode("ascii"),
            hashlib.sha256,
        ).digest()
    )
    return f"{header}.{payload}.{sig}"


@pytest.fixture(autouse=True)
def reset_security_store() -> None:
    security_store.redis = None
    security_store._memory_windows.clear()
    security_store._memory_blacklist.clear()


@pytest.mark.asyncio
async def test_health_and_trending_endpoints() -> None:
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["service"] == "rewearit-gateway"

        ready = await client.get("/ready")
        assert ready.status_code == 200

        trending = await client.get("/api/v1/trending?limit=5")
        assert trending.status_code == 200
        assert trending.json() == {"items": [], "count": 0}


@pytest.mark.asyncio
async def test_protected_order_route_rejects_unauthenticated_and_strips_spoofed_headers() -> None:
    captured_requests: list[httpx.Request] = []

    def mock_upstream(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(200, json={"ok": True, "url": str(request.url)})

    app.state.http_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_upstream))
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Unauthenticated request to protected orders route must fail at edge
        unauth = await client.get("/api/v1/orders", headers={"X-User-ID": "spoofed-id"})
        assert unauth.status_code == 401
        assert len(captured_requests) == 0

        # Authenticated request injects verified X-User-* and strips spoofed values
        uid = str(uuid.uuid4())
        token = _make_jwt(uid, email="buyer@rewearit.io", name="Alice")
        auth_resp = await client.get(
            "/api/v1/orders",
            headers={"Authorization": f"Bearer {token}", "X-User-ID": "spoofed-id"},
        )
        assert auth_resp.status_code == 200
        assert len(captured_requests) == 1
        upstream_req = captured_requests[0]
        assert str(upstream_req.url).startswith(settings.ORDER_SERVICE_URL)
        assert upstream_req.headers["x-user-id"] == uid
        assert upstream_req.headers["x-user-email"] == "buyer@rewearit.io"
        assert "x-correlation-id" in upstream_req.headers

    await app.state.http_client.aclose()


@pytest.mark.asyncio
async def test_public_catalog_view_proxies_and_emits_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    emitted: list[dict[str, object]] = []

    async def fake_emit(**kwargs: object) -> None:
        emitted.append(dict(kwargs))

    monkeypatch.setattr(telemetry_producer, "emit_interaction", fake_emit)

    def mock_upstream(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "11111111-1111-1111-1111-111111111111", "title": "Denim Jacket"})

    app.state.http_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_upstream))
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/v1/items/11111111-1111-1111-1111-111111111111")
        assert resp.status_code == 200
        assert resp.json()["title"] == "Denim Jacket"
        assert "X-RateLimit-Limit" in resp.headers

    await app.state.http_client.aclose()
    assert len(emitted) == 1
    assert emitted[0]["interaction_type"] == "VIEW"
    assert emitted[0]["target_item_id"] == "11111111-1111-1111-1111-111111111111"


@pytest.mark.asyncio
async def test_blacklisted_ip_receives_403() -> None:
    security_store._memory_blacklist.add("203.0.113.99")
    app.state.http_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/v1/items", headers={"X-Forwarded-For": "203.0.113.99"})
        assert resp.status_code == 403
    await app.state.http_client.aclose()


@pytest.mark.asyncio
async def test_rate_limit_exceeded_returns_429(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "RATE_LIMIT_REQUESTS", 2)
    app.state.http_client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/api/v1/items", headers={"X-Forwarded-For": "198.51.100.7"})).status_code == 200
        assert (await client.get("/api/v1/items", headers={"X-Forwarded-For": "198.51.100.7"})).status_code == 200
        third = await client.get("/api/v1/items", headers={"X-Forwarded-For": "198.51.100.7"})
        assert third.status_code == 429
        assert "Retry-After" in third.headers
    await app.state.http_client.aclose()


@pytest.mark.asyncio
async def test_pricing_route_forwards_to_pricing_service() -> None:
    captured_urls: list[str] = []

    def mock_upstream(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        return httpx.Response(200, json={"valuation_target": 115, "source": "analytics_curve"})

    app.state.http_client = httpx.AsyncClient(transport=httpx.MockTransport(mock_upstream))
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/pricing/valuate",
            json={"brand": "Patagonia", "category": "Outerwear", "condition_grade": "EXCELLENT"},
        )
        assert resp.status_code == 200
        assert resp.json()["valuation_target"] == 115

    await app.state.http_client.aclose()
    assert len(captured_urls) == 1
    assert captured_urls[0].startswith(settings.PRICING_SERVICE_URL)


@pytest.mark.asyncio
async def test_metrics_endpoint_and_json_trace_logging() -> None:
    import logging

    from app.core.logging import JsonTraceFormatter

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/metrics")
        assert resp.status_code == 200
        assert "rewearit_gateway_rate_limited_total" in resp.text

    formatter = JsonTraceFormatter()
    record = logging.LogRecord("rewearit-gateway", logging.INFO, __file__, 10, "edge request ok", (), None)
    parsed = json.loads(formatter.format(record))
    assert parsed["service"] == "rewearit-gateway"
    assert parsed["message"] == "edge request ok"
    assert "trace_id" in parsed
