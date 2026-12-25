# ReWearIt API Gateway (`rewearit-gateway`)

Edge entry point for the ReWearIt marketplace providing:
- Unified HTTP routing across `catalog-service` (`:8001`) and `order-service` (`:8003`)
- Stateless HS256 JWT validation with trusted `X-User-ID` / `X-User-Email` / `X-User-Name` injection
- Redis-backed sliding-window rate limiting with graceful in-memory fallback
- Automated Redis IP blacklist enforcement (`security:blacklist:ip:<ip>`) fed by `rewearit-data-pipeline`
- Non-blocking clickstream telemetry emission to Kafka (`rewearit.telemetry.events`)
- Real-time trending items endpoint (`GET /api/v1/trending`) backed by Redis `trending_items`
- OpenTelemetry distributed tracing (`OTLP` -> Jaeger) and Kubernetes `/healthz` + `/ready` probes

## Running Locally

```bash
cd services/gateway
uv sync --all-extras
uv run pytest -v
uv run ruff check
uv run mypy app
```
