"""Domain models and API schemas for ReWearIt Pricing Service."""
import enum
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel
from pydantic import Field as PydanticField
from sqlmodel import Field, SQLModel, UniqueConstraint


class ConditionGrade(enum.StrEnum):
    NEW_WITH_TAGS = "NEW_WITH_TAGS"
    EXCELLENT = "EXCELLENT"
    VERY_GOOD = "VERY_GOOD"
    GOOD = "GOOD"
    FAIR = "FAIR"


class MarketCurve(SQLModel, table=True):
    """Persisted brand/category/condition resale retention curve populated by data-pipeline."""

    __tablename__ = "market_curves"
    __table_args__ = (
        UniqueConstraint("brand", "category", "condition_grade", name="uq_market_curve_key"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    brand: str = Field(max_length=100, index=True)
    category: str = Field(max_length=60, index=True)
    condition_grade: ConditionGrade = Field(index=True)
    resale_retention_percentage: float = Field(ge=0.0, le=250.0)
    sales_velocity_score: float = Field(default=10.0, ge=0.0)
    sample_size: int = Field(default=1, ge=1)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class PriceObservation(SQLModel, table=True):
    """Tracks item price observations to detect significant drops and emit alerts."""

    __tablename__ = "price_observations"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    item_id: str = Field(max_length=64, index=True)
    price_units: int = Field(ge=0)
    currency: str = Field(default="USD", max_length=3)
    observed_at: datetime = Field(default_factory=lambda: datetime.now(UTC), index=True)


class ValuationRequest(BaseModel):
    item_id: str | None = None
    brand: str = PydanticField(min_length=1, max_length=100)
    category: str = PydanticField(min_length=1, max_length=60)
    condition_grade: ConditionGrade = ConditionGrade.GOOD
    original_msrp: int | None = PydanticField(default=None, ge=1)
    currency: str = PydanticField(default="USD", max_length=3)


class ValuationResponse(BaseModel):
    item_id: str | None = None
    brand: str
    category: str
    condition_grade: ConditionGrade
    currency: str = "USD"
    valuation_low: int
    valuation_target: int
    valuation_high: int
    resale_retention_percentage: float
    sales_velocity_score: float
    confidence_score: float
    source: str  # "analytics_curve" or "heuristic_baseline"


class MetricsIngestRequest(BaseModel):
    batch_id: str = ""
    brand: str = PydanticField(min_length=1, max_length=100)
    category: str = PydanticField(min_length=1, max_length=60)
    condition_grade: ConditionGrade
    resale_retention_percentage: float = PydanticField(gt=0.0, le=250.0)
    sales_velocity_score: float = PydanticField(ge=0.0)
    sample_size: int = PydanticField(ge=1)


class PriceCheckRequest(BaseModel):
    item_id: str = PydanticField(min_length=1, max_length=64)
    new_price_units: int = PydanticField(ge=1)
    currency: str = PydanticField(default="USD", max_length=3)


class PriceDropAlertResponse(BaseModel):
    item_id: str
    previous_price_units: int | None
    new_price_units: int
    currency: str
    drop_percentage: float
    alert_triggered: bool
