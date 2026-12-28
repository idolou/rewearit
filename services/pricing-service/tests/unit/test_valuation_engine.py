"""Unit tests for dynamic valuation engine, analytics curve overrides, and Redis dedupe."""
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.models.pricing import (
    ConditionGrade,
    MetricsIngestRequest,
    PriceCheckRequest,
    ValuationRequest,
)
from app.services.cache import PricingCache
from app.services.valuation_engine import PricingEngine


@pytest.fixture
async def db_session() -> AsyncSession:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_heuristic_baseline_valuation_respects_condition_order(db_session: AsyncSession) -> None:
    cache = PricingCache(redis_client=None)
    engine = PricingEngine(cache=cache)

    nwt = await engine.valuate(
        db_session,
        ValuationRequest(
            brand="Patagonia",
            category="Outerwear",
            condition_grade=ConditionGrade.NEW_WITH_TAGS,
            original_msrp=200,
        ),
    )
    fair = await engine.valuate(
        db_session,
        ValuationRequest(
            brand="Patagonia",
            category="Outerwear",
            condition_grade=ConditionGrade.FAIR,
            original_msrp=200,
        ),
    )

    assert nwt.source == "heuristic_baseline"
    assert nwt.valuation_low < nwt.valuation_target < nwt.valuation_high
    assert nwt.valuation_target > fair.valuation_target


@pytest.mark.asyncio
async def test_analytics_curve_overrides_heuristic_and_boosts_confidence(db_session: AsyncSession) -> None:
    cache = PricingCache(redis_client=None)
    engine = PricingEngine(cache=cache)

    await engine.upsert_market_curve(
        db_session,
        MetricsIngestRequest(
            batch_id="batch-1",
            brand="Acne Studios",
            category="Outerwear",
            condition_grade=ConditionGrade.EXCELLENT,
            resale_retention_percentage=85.0,
            sales_velocity_score=35.0,
            sample_size=40,
        ),
    )

    val = await engine.valuate(
        db_session,
        ValuationRequest(
            item_id="item-123",
            brand="Acne Studios",
            category="Outerwear",
            condition_grade=ConditionGrade.EXCELLENT,
            original_msrp=400,
        ),
    )

    assert val.source == "analytics_curve"
    assert val.resale_retention_percentage == 85.0
    assert val.confidence_score > 0.85
    assert val.valuation_target >= 340


@pytest.mark.asyncio
async def test_price_drop_alert_triggers_at_15_percent_or_more(db_session: AsyncSession) -> None:
    cache = PricingCache(redis_client=None)
    engine = PricingEngine(cache=cache)

    first = await engine.record_price_and_check_drop(
        db_session, PriceCheckRequest(item_id="item-abc", new_price_units=100)
    )
    assert first.alert_triggered is False
    assert first.previous_price_units is None

    small_drop = await engine.record_price_and_check_drop(
        db_session, PriceCheckRequest(item_id="item-abc", new_price_units=90)
    )
    assert small_drop.alert_triggered is False
    assert small_drop.drop_percentage == 10.0

    big_drop = await engine.record_price_and_check_drop(
        db_session, PriceCheckRequest(item_id="item-abc", new_price_units=72)
    )
    assert big_drop.alert_triggered is True
    assert big_drop.drop_percentage == 20.0


@pytest.mark.asyncio
async def test_cache_event_deduplication_is_idempotent() -> None:
    cache = PricingCache(redis_client=None)
    assert await cache.mark_event_processed("evt-1") is True
    assert await cache.mark_event_processed("evt-1") is False
    assert await cache.mark_event_processed("evt-2") is True


@pytest.mark.asyncio
async def test_upsert_curve_updates_existing_and_producer_emits_events(db_session: AsyncSession) -> None:
    from unittest.mock import AsyncMock

    from app.events.producer import PricingEventProducer

    cache = PricingCache(redis_client=None)
    engine = PricingEngine(cache=cache)

    assert engine.estimate_baseline_msrp("Patagonia", "Outerwear") > engine.estimate_baseline_msrp("Zara", "Tops")

    # Insert then update existing curve
    c1 = await engine.upsert_market_curve(
        db_session,
        MetricsIngestRequest(
            brand="Nike",
            category="Footwear",
            condition_grade=ConditionGrade.GOOD,
            resale_retention_percentage=52.0,
            sales_velocity_score=18.0,
            sample_size=5,
        ),
    )
    c2 = await engine.upsert_market_curve(
        db_session,
        MetricsIngestRequest(
            brand="Nike",
            category="Footwear",
            condition_grade=ConditionGrade.GOOD,
            resale_retention_percentage=58.0,
            sales_velocity_score=22.0,
            sample_size=12,
        ),
    )
    assert c1.id == c2.id
    assert c2.resale_retention_percentage == 58.0

    # Verify Kafka producer emits both valuation_computed and price_drop_alert payloads
    sent: list[tuple[str, dict[str, object]]] = []

    async def fake_send(topic: str, value: dict[str, object], key: str | None = None) -> None:
        sent.append((topic, value))

    producer = PricingEventProducer()
    mock_kafka = AsyncMock()
    mock_kafka.send = fake_send
    producer._producer = mock_kafka

    val = await engine.valuate(
        db_session,
        ValuationRequest(
            item_id="item-99",
            brand="Nike",
            category="Footwear",
            condition_grade=ConditionGrade.GOOD,
        ),
    )
    await producer.emit_valuation_computed(val)

    await engine.record_price_and_check_drop(db_session, PriceCheckRequest(item_id="item-99", new_price_units=100))
    alert = await engine.record_price_and_check_drop(
        db_session, PriceCheckRequest(item_id="item-99", new_price_units=75)
    )
    await producer.emit_price_drop_alert(alert)

    assert len(sent) == 2
    assert sent[0][1]["header"]["event_type"] == "pricing.valuation_computed"  # type: ignore[index]
    assert sent[1][1]["header"]["event_type"] == "pricing.price_drop_alert"  # type: ignore[index]
