"""FastAPI application entrypoint for ReWearIt Dynamic Pricing Service."""
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, status
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy import text

from app.api.v1 import api_v1_router
from app.core.config import settings
from app.core.database import engine, init_db
from app.core.logging import logger, setup_logging
from app.core.telemetry import init_tracer, instrument_app
from app.events.consumer import pricing_consumer
from app.events.producer import pricing_producer
from app.services.cache import pricing_cache

tracer = init_tracer(settings.SERVICE_NAME)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Startup and shutdown lifecycle for database, Redis cache, and Kafka workers."""
    setup_logging()
    logger.info(f"Starting {settings.SERVICE_NAME} on port {settings.REST_PORT}...")
    try:
        await init_db()
    except Exception as exc:
        logger.error(f"Failed to initialize pricing_db: {exc}", exc_info=True)
    await pricing_cache.connect()
    await pricing_producer.start()
    await pricing_consumer.start()
    yield
    logger.info(f"Shutting down {settings.SERVICE_NAME}...")
    await pricing_consumer.stop()
    await pricing_producer.stop()
    await pricing_cache.close()
    await engine.dispose()


app = FastAPI(
    title="ReWearIt Pricing Service",
    description="Dynamic fair-market garment valuation engine, depreciation curves, and price-drop alert service",
    version="1.0.0",
    lifespan=lifespan,
)

instrument_app(app)
Instrumentator(
    should_group_status_codes=False,
    excluded_handlers=["/metrics", "/healthz", "/ready"],
).instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)
app.include_router(api_v1_router)


@app.get("/healthz", status_code=status.HTTP_200_OK, tags=["Health"])
async def healthz() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok", "service": settings.SERVICE_NAME}


@app.get("/ready", status_code=status.HTTP_200_OK, tags=["Health"], response_model=None)
async def ready() -> dict[str, str] | JSONResponse:
    """Readiness probe verifying pricing_db connectivity."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return {"status": "ready", "service": settings.SERVICE_NAME}
    except Exception as exc:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready", "service": settings.SERVICE_NAME, "error": str(exc)},
        )


if __name__ == "__main__":
    uvicorn.run("app.main:app", host=settings.REST_HOST, port=settings.REST_PORT, reload=False)
