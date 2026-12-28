# ReWearIt Pricing Service (`rewearit-pricing-service`)

Dynamic market valuation & price discovery microservice for secondhand garments:
- Computes fair-market resale ranges (`valuation_low`, `valuation_target`, `valuation_high`, `confidence_score`) combining live brand/category/condition **Resale Retention Percentage (RRP)** curves with fallback heuristics.
- Consumes `PricingMetricsBatchPayload` messages from Kafka (`rewearit.analytics.pricing_metrics`) emitted by `rewearit-data-pipeline`, persisting curves to its private PostgreSQL database (`pricing_db`) and caching hot lookups in Redis.
- Detects significant garment price drops (≥ 15%) and emits `pricing.valuation_computed` and `pricing.price_drop_alert` events to `rewearit.pricing.events`.
- Exposes REST API on `:8004` with `/healthz`, `/ready`, and OpenTelemetry tracing.

## Running Locally

```bash
cd services/pricing-service
uv sync --all-extras
uv run pytest -v --cov=app
uv run ruff check
uv run mypy app
```
