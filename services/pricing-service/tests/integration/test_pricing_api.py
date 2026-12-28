"""Integration tests for pricing-service REST endpoints and Kafka metrics consumer."""
from collections.abc import AsyncGenerator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.core.database import get_session
from app.events import consumer as consumer_mod
from app.main import app
from app.services.cache import pricing_cache


@pytest.fixture
async def api_client(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[httpx.AsyncClient, None]:
    pricing_cache.redis = None
    pricing_cache._memory_curves.clear()
    pricing_cache._memory_seen_events.clear()

    test_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with test_engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    session_maker = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)

    async def override_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_maker() as session:
            yield session

    monkeypatch.setattr(consumer_mod, "async_session_maker", session_maker)
    app.dependency_overrides[get_session] = override_session

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    app.dependency_overrides.clear()
    await test_engine.dispose()


@pytest.mark.asyncio
async def test_health_and_full_valuation_and_curve_lifecycle(api_client: httpx.AsyncClient) -> None:
    health = await api_client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["service"] == "rewearit-pricing-service"

    # 1. Baseline valuation before any analytics curves exist
    baseline = await api_client.post(
        "/api/v1/pricing/valuate",
        json={"brand": "Levi's", "category": "Outerwear", "condition_grade": "EXCELLENT", "original_msrp": 150},
    )
    assert baseline.status_code == 200
    assert baseline.json()["source"] == "heuristic_baseline"

    # 2. Ingest analytics curve via REST
    ingest = await api_client.post(
        "/api/v1/pricing/metrics",
        json={
            "batch_id": "b-001",
            "brand": "Levi's",
            "category": "Outerwear",
            "condition_grade": "EXCELLENT",
            "resale_retention_percentage": 78.0,
            "sales_velocity_score": 25.0,
            "sample_size": 30,
        },
    )
    assert ingest.status_code == 201

    # 3. Valuation now uses the live analytics curve
    dynamic = await api_client.post(
        "/api/v1/pricing/valuate",
        json={"brand": "Levi's", "category": "Outerwear", "condition_grade": "EXCELLENT", "original_msrp": 150},
    )
    assert dynamic.status_code == 200
    body = dynamic.json()
    assert body["source"] == "analytics_curve"
    assert body["resale_retention_percentage"] == 78.0

    # 4. List curves filtered by brand
    curves = await api_client.get("/api/v1/pricing/curves?brand=Levi's")
    assert curves.status_code == 200
    assert len(curves.json()) == 1


@pytest.mark.asyncio
async def test_kafka_metrics_consumer_and_price_drop_endpoint(api_client: httpx.AsyncClient) -> None:
    # Simulate consuming a PricingMetricsBatchPayload from data-pipeline
    msg = {
        "header": {"event_id": "evt-pricing-99"},
        "batch_id": "batch-99",
        "brand": "Patagonia",
        "category": "Outerwear",
        "condition_grade": "CONDITION_GRADE_VERY_GOOD",
        "resale_retention_percentage": 72.5,
        "sales_velocity_score": 30.0,
        "sample_size": 18,
    }
    assert await consumer_mod.process_metrics_message(msg) is True
    # Duplicate Kafka delivery is ignored idempotently
    assert await consumer_mod.process_metrics_message(msg) is False

    # Verify curve is served via API
    curves = await api_client.get("/api/v1/pricing/curves?brand=Patagonia")
    assert curves.status_code == 200
    assert curves.json()[0]["resale_retention_percentage"] == 72.5

    # Price drop check: $120 -> $90 (25% drop triggers alert)
    p1 = await api_client.post("/api/v1/pricing/price-check", json={"item_id": "g-1", "new_price_units": 120})
    assert p1.status_code == 200
    assert p1.json()["alert_triggered"] is False

    p2 = await api_client.post("/api/v1/pricing/price-check", json={"item_id": "g-1", "new_price_units": 90})
    assert p2.status_code == 200
    assert p2.json()["alert_triggered"] is True
    assert p2.json()["drop_percentage"] == 25.0
