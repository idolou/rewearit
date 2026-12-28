"""REST endpoints for dynamic garment valuation, market curves, and price-drop alerts."""
from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from prometheus_client import Counter
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.events.producer import pricing_producer
from app.models.pricing import (
    MarketCurve,
    MetricsIngestRequest,
    PriceCheckRequest,
    PriceDropAlertResponse,
    ValuationRequest,
    ValuationResponse,
)
from app.services.valuation_engine import pricing_engine

router = APIRouter(prefix="/pricing", tags=["Pricing"])
VALUATIONS_COUNTER = Counter(
    "rewearit_pricing_valuations_total",
    "Total garment fair-market valuations served",
    ["source"],
)
PRICE_DROP_ALERTS_COUNTER = Counter(
    "rewearit_price_drop_alerts_total",
    "Total garment price-drop alerts triggered",
)


@router.post("/valuate", response_model=ValuationResponse, status_code=status.HTTP_200_OK)
async def valuate_garment(
    req: ValuationRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> ValuationResponse:
    """Compute fair-market secondhand valuation using live analytics curves or baseline heuristics."""
    valuation = await pricing_engine.valuate(session, req)
    VALUATIONS_COUNTER.labels(source=valuation.source).inc()
    background_tasks.add_task(pricing_producer.emit_valuation_computed, valuation)
    return valuation


@router.get("/curves", response_model=list[MarketCurve], status_code=status.HTTP_200_OK)
async def list_market_curves(
    brand: str | None = Query(default=None),
    category: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
) -> list[MarketCurve]:
    """List persisted brand/category/condition resale retention curves."""
    return await pricing_engine.list_curves(session, brand=brand, category=category, limit=limit)


@router.post("/metrics", response_model=MarketCurve, status_code=status.HTTP_201_CREATED)
async def ingest_pricing_metrics(
    req: MetricsIngestRequest,
    session: AsyncSession = Depends(get_session),
) -> MarketCurve:
    """Ingest or refresh a brand/category/condition depreciation curve."""
    return await pricing_engine.upsert_market_curve(session, req)


@router.post("/price-check", response_model=PriceDropAlertResponse, status_code=status.HTTP_200_OK)
async def check_price_drop(
    req: PriceCheckRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> PriceDropAlertResponse:
    """Record a garment price update and emit a price_drop_alert event when drop exceeds threshold."""
    alert = await pricing_engine.record_price_and_check_drop(session, req)
    if alert.alert_triggered:
        PRICE_DROP_ALERTS_COUNTER.inc()
        background_tasks.add_task(pricing_producer.emit_price_drop_alert, alert)
    return alert
