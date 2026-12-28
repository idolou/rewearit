"""FastAPI entrypoint for ReWearIt Edge API Gateway."""
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import BackgroundTasks, FastAPI, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator

from app.core.auth import (
    AuthenticatedUser,
    JWTVerificationError,
    decode_access_token,
    extract_bearer_token,
    requires_edge_auth,
)
from app.core.config import settings
from app.core.logging import logger, setup_logging
from app.core.rate_limit import security_store
from app.core.telemetry import init_tracer, instrument_app
from app.events.producer import telemetry_producer
from app.proxy.router import (
    classify_telemetry_interaction,
    forward_request,
    resolve_upstream_base_url,
)

tracer = init_tracer(settings.SERVICE_NAME)
RATE_LIMITED_COUNTER = Counter(
    "rewearit_gateway_rate_limited_total",
    "Total requests rejected by edge rate limiting",
)
BLACKLISTED_COUNTER = Counter(
    "rewearit_gateway_blacklisted_total",
    "Total requests blocked by automated fraud IP blacklist",
)


def _get_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage Redis, Kafka telemetry, and pooled HTTP upstream connections."""
    setup_logging()
    logger.info(f"Starting {settings.SERVICE_NAME} on port {settings.PORT}...")
    await security_store.connect()
    await telemetry_producer.start()
    app.state.http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(settings.UPSTREAM_TIMEOUT_SECONDS),
        follow_redirects=False,
    )
    yield
    logger.info(f"Shutting down {settings.SERVICE_NAME}...")
    await app.state.http_client.aclose()
    await telemetry_producer.stop()
    await security_store.close()


app = FastAPI(
    title="ReWearIt API Gateway",
    description="Unified edge gateway for routing, JWT auth verification, Redis rate limiting, and clickstream telemetry",
    version="1.0.0",
    lifespan=lifespan,
)

instrument_app(app)
Instrumentator(
    should_group_status_codes=False,
    excluded_handlers=["/metrics", "/healthz", "/ready"],
).instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/healthz", status_code=status.HTTP_200_OK, tags=["Health"])
async def healthz() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok", "service": settings.SERVICE_NAME}


@app.get("/ready", status_code=status.HTTP_200_OK, tags=["Health"], response_model=None)
async def ready() -> dict[str, object] | JSONResponse:
    """Readiness probe reporting Redis status."""
    redis_ok = await security_store.ping()
    if not redis_ok and settings.ENVIRONMENT == "production":
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready", "service": settings.SERVICE_NAME, "redis": "disconnected"},
        )
    return {
        "status": "ready",
        "service": settings.SERVICE_NAME,
        "redis": "connected" if redis_ok else "fallback",
    }


@app.get("/api/v1/trending", status_code=status.HTTP_200_OK, tags=["Analytics"])
async def get_trending_items(limit: int = Query(default=10, ge=1, le=50)) -> dict[str, object]:
    """Return hot trending item IDs populated by the PySpark streaming pipeline."""
    items = await security_store.get_trending_items(limit=limit)
    return {"items": items, "count": len(items)}


@app.api_route(
    "/{full_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
async def gateway_proxy(full_path: str, request: Request, background_tasks: BackgroundTasks) -> Response:
    """Edge enforcement (blacklist, JWT auth, rate limit, telemetry) + reverse proxy dispatch."""
    correlation_id = request.headers.get("x-correlation-id") or str(uuid.uuid4())
    client_ip = _get_client_ip(request)
    path = f"/{full_path}" if full_path else "/"

    # 1. Automated fraud/bot IP blacklist check
    if await security_store.is_ip_blacklisted(client_ip):
        BLACKLISTED_COUNTER.inc()
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "Access temporarily restricted due to suspicious activity"},
            headers={"X-Correlation-ID": correlation_id},
        )

    # 2. Stateless JWT verification
    user: AuthenticatedUser | None = None
    token = extract_bearer_token(request.headers.get("authorization"))
    auth_required = requires_edge_auth(request.method, path)

    if token is not None:
        try:
            user = decode_access_token(token)
        except JWTVerificationError:
            if auth_required:
                return JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"detail": "Invalid or expired authentication token"},
                    headers={"WWW-Authenticate": "Bearer", "X-Correlation-ID": correlation_id},
                )
    elif auth_required:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Authentication required"},
            headers={"WWW-Authenticate": "Bearer", "X-Correlation-ID": correlation_id},
        )

    # 3. Sliding-window rate limiting (tighter bucket for auth endpoints)
    rate_limit_headers: dict[str, str] = {}
    if settings.RATE_LIMIT_ENABLED:
        is_auth_route = path.startswith("/api/v1/auth/")
        subject = f"user:{user.id}" if user is not None else f"ip:{client_ip}"
        if is_auth_route:
            subject = f"auth:{subject}"
        limit = settings.RATE_LIMIT_AUTH_REQUESTS if is_auth_route else settings.RATE_LIMIT_REQUESTS
        rl = await security_store.check_rate_limit(subject_key=subject, limit=limit)
        rate_limit_headers = {
            "X-RateLimit-Limit": str(rl.limit),
            "X-RateLimit-Remaining": str(rl.remaining),
            "X-RateLimit-Reset": str(rl.reset_after_seconds),
        }
        if not rl.allowed:
            RATE_LIMITED_COUNTER.inc()
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded. Please try again shortly."},
                headers={
                    **rate_limit_headers,
                    "Retry-After": str(rl.reset_after_seconds),
                    "X-Correlation-ID": correlation_id,
                },
            )

    # 4. Forward request to owning downstream microservice
    upstream_base = resolve_upstream_base_url(path)
    http_client: httpx.AsyncClient = request.app.state.http_client
    response = await forward_request(
        http_client,
        request,
        upstream_base_url=upstream_base,
        correlation_id=correlation_id,
        client_ip=client_ip,
        user=user,
    )
    for k, v in rate_limit_headers.items():
        response.headers[k] = v

    # 5. Non-blocking clickstream telemetry emission
    interaction = classify_telemetry_interaction(request.method, path, request.url.query)
    if interaction is not None:
        interaction_type, target_item_id, search_query = interaction
        session_id = request.headers.get("x-session-id") or f"sess-{client_ip}"
        background_tasks.add_task(
            telemetry_producer.emit_interaction,
            interaction_type=interaction_type,
            session_id=session_id,
            client_ip=client_ip,
            user_agent=request.headers.get("user-agent", ""),
            correlation_id=correlation_id,
            user_id=str(user.id) if user else "",
            target_item_id=target_item_id,
            search_query=search_query,
            status_code=response.status_code,
        )

    return response


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.PORT, reload=False)  # nosec B104
