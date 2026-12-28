"""Fair-market valuation engine, curve persistence, and price-drop alert detection."""
from datetime import UTC, datetime

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from app.core.config import settings
from app.models.pricing import (
    ConditionGrade,
    MarketCurve,
    MetricsIngestRequest,
    PriceCheckRequest,
    PriceDropAlertResponse,
    PriceObservation,
    ValuationRequest,
    ValuationResponse,
)
from app.services.cache import PricingCache, pricing_cache

# Fallback baseline MSRPs (USD) by apparel category when original MSRP is omitted
CATEGORY_BASELINE_MSRP: dict[str, int] = {
    "outerwear": 180,
    "footwear": 145,
    "dresses": 130,
    "bottoms": 110,
    "tops": 75,
    "accessories": 85,
}

# Brand tier multipliers applied to baseline MSRP
BRAND_MSRP_MULTIPLIERS: dict[str, float] = {
    "acne studios": 2.2,
    "patagonia": 1.45,
    "the north face": 1.35,
    "dr. martens": 1.4,
    "carhartt": 1.2,
    "ralph lauren": 1.25,
    "levi's": 1.15,
    "nike": 1.15,
    "cos": 1.2,
    "zara": 0.7,
    "h&m": 0.55,
}

# Baseline Resale Retention Percentage (RRP %) by condition when no analytics curve exists
CONDITION_BASELINE_RRP: dict[ConditionGrade, float] = {
    ConditionGrade.NEW_WITH_TAGS: 80.0,
    ConditionGrade.EXCELLENT: 66.0,
    ConditionGrade.VERY_GOOD: 54.0,
    ConditionGrade.GOOD: 42.0,
    ConditionGrade.FAIR: 28.0,
}


class PricingEngine:
    """Computes dynamic secondhand garment valuations and detects significant price drops."""

    def __init__(self, cache: PricingCache | None = None) -> None:
        self.cache = cache or pricing_cache

    def estimate_baseline_msrp(self, brand: str, category: str) -> int:
        base = CATEGORY_BASELINE_MSRP.get(category.strip().lower(), 100)
        mult = BRAND_MSRP_MULTIPLIERS.get(brand.strip().lower(), 1.0)
        return max(25, int(round(base * mult)))

    async def upsert_market_curve(
        self,
        session: AsyncSession,
        payload: MetricsIngestRequest,
    ) -> MarketCurve:
        """Persist or update a brand/category/condition RRP curve from data-pipeline and warm cache."""
        brand_norm = payload.brand.strip()
        cat_norm = payload.category.strip()

        stmt = select(MarketCurve).where(
            func.lower(col(MarketCurve.brand)) == brand_norm.lower(),
            func.lower(col(MarketCurve.category)) == cat_norm.lower(),
            col(MarketCurve.condition_grade) == payload.condition_grade,
        )
        result = await session.execute(stmt)
        existing = result.scalar_one_or_none()

        now = datetime.now(UTC)
        if existing is not None:
            existing.resale_retention_percentage = payload.resale_retention_percentage
            existing.sales_velocity_score = payload.sales_velocity_score
            existing.sample_size = payload.sample_size
            existing.updated_at = now
            curve = existing
        else:
            curve = MarketCurve(
                brand=brand_norm,
                category=cat_norm,
                condition_grade=payload.condition_grade,
                resale_retention_percentage=payload.resale_retention_percentage,
                sales_velocity_score=payload.sales_velocity_score,
                sample_size=payload.sample_size,
                updated_at=now,
            )
            session.add(curve)

        await session.commit()
        await session.refresh(curve)

        await self.cache.set_curve(
            brand_norm,
            cat_norm,
            payload.condition_grade.value,
            {
                "resale_retention_percentage": curve.resale_retention_percentage,
                "sales_velocity_score": curve.sales_velocity_score,
                "sample_size": curve.sample_size,
            },
        )
        return curve

    async def _lookup_curve(
        self,
        session: AsyncSession,
        brand: str,
        category: str,
        condition_grade: ConditionGrade,
    ) -> dict[str, float | int] | None:
        cached = await self.cache.get_curve(brand, category, condition_grade.value)
        if cached is not None:
            return cached

        stmt = select(MarketCurve).where(
            func.lower(col(MarketCurve.brand)) == brand.strip().lower(),
            func.lower(col(MarketCurve.category)) == category.strip().lower(),
            col(MarketCurve.condition_grade) == condition_grade,
        )
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            return None

        data: dict[str, float | int] = {
            "resale_retention_percentage": row.resale_retention_percentage,
            "sales_velocity_score": row.sales_velocity_score,
            "sample_size": row.sample_size,
        }
        await self.cache.set_curve(brand, category, condition_grade.value, data)
        return data

    async def valuate(self, session: AsyncSession, req: ValuationRequest) -> ValuationResponse:
        """Compute fair-market resale range using live analytics curves when available."""
        msrp = req.original_msrp or self.estimate_baseline_msrp(req.brand, req.category)
        curve = await self._lookup_curve(session, req.brand, req.category, req.condition_grade)

        if curve is not None:
            rrp = float(curve["resale_retention_percentage"])
            velocity = float(curve["sales_velocity_score"])
            sample_size = int(curve["sample_size"])
            # Higher sample size increases confidence smoothly from 0.72 up to 0.96
            confidence = round(min(0.96, 0.70 + 0.26 * (1.0 - 1.0 / (1.0 + sample_size / 10.0))), 3)
            source = "analytics_curve"
        else:
            rrp = CONDITION_BASELINE_RRP[req.condition_grade]
            velocity = 12.0
            confidence = 0.65
            source = "heuristic_baseline"

        # High sales velocity commands a slight upward adjustment (+0% to +8%)
        velocity_factor = 1.0 + min(0.08, max(0.0, (velocity - 15.0) * 0.002))
        target = max(8, int(round(msrp * (rrp / 100.0) * velocity_factor)))
        low = max(5, int(round(target * 0.82)))
        high = max(target + 5, int(round(target * 1.18)))

        return ValuationResponse(
            item_id=req.item_id,
            brand=req.brand.strip(),
            category=req.category.strip(),
            condition_grade=req.condition_grade,
            currency=req.currency.upper(),
            valuation_low=low,
            valuation_target=target,
            valuation_high=high,
            resale_retention_percentage=round(rrp, 2),
            sales_velocity_score=round(velocity, 2),
            confidence_score=confidence,
            source=source,
        )

    async def list_curves(
        self,
        session: AsyncSession,
        *,
        brand: str | None = None,
        category: str | None = None,
        limit: int = 50,
    ) -> list[MarketCurve]:
        stmt = select(MarketCurve)
        if brand:
            stmt = stmt.where(func.lower(col(MarketCurve.brand)) == brand.strip().lower())
        if category:
            stmt = stmt.where(func.lower(col(MarketCurve.category)) == category.strip().lower())
        stmt = stmt.order_by(desc(col(MarketCurve.resale_retention_percentage))).limit(limit)
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def record_price_and_check_drop(
        self,
        session: AsyncSession,
        req: PriceCheckRequest,
    ) -> PriceDropAlertResponse:
        """Record a garment price observation and determine if a price-drop alert should fire."""
        prev_stmt = (
            select(PriceObservation)
            .where(col(PriceObservation.item_id) == req.item_id)
            .order_by(desc(col(PriceObservation.observed_at)))
            .limit(1)
        )
        prev_res = await session.execute(prev_stmt)
        prev = prev_res.scalar_one_or_none()

        obs = PriceObservation(
            item_id=req.item_id,
            price_units=req.new_price_units,
            currency=req.currency.upper(),
        )
        session.add(obs)
        await session.commit()

        if prev is None or prev.price_units <= 0 or req.new_price_units >= prev.price_units:
            return PriceDropAlertResponse(
                item_id=req.item_id,
                previous_price_units=prev.price_units if prev else None,
                new_price_units=req.new_price_units,
                currency=req.currency.upper(),
                drop_percentage=0.0,
                alert_triggered=False,
            )

        drop_pct = round(((prev.price_units - req.new_price_units) / prev.price_units) * 100.0, 2)
        triggered = drop_pct >= settings.PRICE_DROP_ALERT_THRESHOLD_PCT
        return PriceDropAlertResponse(
            item_id=req.item_id,
            previous_price_units=prev.price_units,
            new_price_units=req.new_price_units,
            currency=req.currency.upper(),
            drop_percentage=drop_pct,
            alert_triggered=triggered,
        )


pricing_engine = PricingEngine()
