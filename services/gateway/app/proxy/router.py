"""Reverse proxy forwarding and upstream route resolution for ReWearIt API Gateway."""
import re

import httpx
from fastapi import HTTPException, Request, Response

from app.core.auth import AuthenticatedUser
from app.core.config import settings

# Hop-by-hop and untrusted client identity headers that must never be blindly forwarded
STRIPPED_REQUEST_HEADERS = frozenset(
    {
        "host",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "x-user-id",
        "x-user-email",
        "x-user-name",
    }
)

STRIPPED_RESPONSE_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-length",
    }
)

ITEM_DETAIL_PATTERN = re.compile(r"^/api/v1/items/([0-9a-fA-F-]{36})$")


def resolve_upstream_base_url(path: str) -> str:
    """Map an incoming gateway path to its owning downstream microservice."""
    normalized = path.rstrip("/") or "/"
    if normalized == "/api/v1/orders" or normalized.startswith("/api/v1/orders/"):
        return settings.ORDER_SERVICE_URL.rstrip("/")
    if normalized == "/api/v1/pricing" or normalized.startswith("/api/v1/pricing/"):
        return settings.PRICING_SERVICE_URL.rstrip("/")
    if normalized == "/api/v1/ai" or normalized.startswith("/api/v1/ai/"):
        return settings.AI_WORKER_URL.rstrip("/")
    return settings.CATALOG_SERVICE_URL.rstrip("/")


def classify_telemetry_interaction(method: str, path: str, query: str) -> tuple[str, str, str] | None:
    """Return (interaction_type, target_item_id, search_query) when a request should emit clickstream telemetry."""
    m = method.upper()
    normalized = path.rstrip("/") or "/"

    if m == "GET":
        match = ITEM_DETAIL_PATTERN.match(normalized)
        if match:
            return ("VIEW", match.group(1), "")
        if normalized == "/api/v1/items" and query:
            return ("SEARCH", "", query)
    elif m == "POST":
        if normalized.startswith("/api/v1/items/search/"):
            return ("SEARCH", "", normalized)
        if normalized == "/api/v1/orders":
            return ("ORDER_ATTEMPT", "", "")
    return None


def build_upstream_headers(
    request: Request,
    *,
    correlation_id: str,
    client_ip: str,
    user: AuthenticatedUser | None = None,
) -> dict[str, str]:
    """Sanitize incoming headers and inject trusted edge identity & tracing headers."""
    forwarded: dict[str, str] = {}
    for name, value in request.headers.items():
        if name.lower() in STRIPPED_REQUEST_HEADERS:
            continue
        forwarded[name] = value

    forwarded["X-Correlation-ID"] = correlation_id
    forwarded["X-Forwarded-For"] = client_ip
    if user is not None:
        forwarded["X-User-ID"] = str(user.id)
        forwarded["X-User-Email"] = user.email
        forwarded["X-User-Name"] = user.display_name
    return forwarded


async def forward_request(
    client: httpx.AsyncClient,
    request: Request,
    *,
    upstream_base_url: str,
    correlation_id: str,
    client_ip: str,
    user: AuthenticatedUser | None = None,
) -> Response:
    """Proxy an incoming HTTP request to the target microservice."""
    query = f"?{request.url.query}" if request.url.query else ""
    target_url = f"{upstream_base_url}{request.url.path}{query}"
    headers = build_upstream_headers(
        request,
        correlation_id=correlation_id,
        client_ip=client_ip,
        user=user,
    )
    body = await request.body() if request.method.upper() not in {"GET", "HEAD", "OPTIONS"} else None

    try:
        upstream_resp = await client.request(
            method=request.method,
            url=target_url,
            headers=headers,
            content=body,
        )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="Upstream service timed out") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Upstream service unavailable: {exc}") from exc

    resp_headers = {
        k: v
        for k, v in upstream_resp.headers.items()
        if k.lower() not in STRIPPED_RESPONSE_HEADERS
    }
    resp_headers["X-Correlation-ID"] = correlation_id
    return Response(
        content=upstream_resp.content,
        status_code=upstream_resp.status_code,
        headers=resp_headers,
    )
