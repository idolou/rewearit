"""Unit tests for buyer catalog and seller studio web interfaces."""
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_root_serves_buyer_catalog() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/")
        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")
        assert "ReWearIt Marketplace" in response.text
        assert "Search by Photo" in response.text
        assert "Trending Now" in response.text
        assert "loadTrendingItems" in response.text


@pytest.mark.asyncio
async def test_explore_route_serves_buyer_catalog() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/explore")
        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")
        assert "ReWearIt Marketplace" in response.text


@pytest.mark.asyncio
async def test_upload_route_serves_seller_studio_with_live_pricing() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/upload")
        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")
        assert "pricing-curve-meta" in response.text
        assert "refreshLiveValuation" in response.text


@pytest.mark.asyncio
async def test_trending_fallback_endpoint() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/trending")
        assert response.status_code == 200
        assert response.json() == {"items": [], "count": 0}


@pytest.mark.asyncio
async def test_pricing_valuate_proxy_forwards_response() -> None:
    mock_resp = httpx.Response(
        status_code=200,
        json={
            "suggested_price_cents": 12400,
            "price_range_low_cents": 10500,
            "price_range_high_cents": 14300,
            "retention_ratio": 0.62,
            "velocity_score": 8.4,
            "confidence": 0.88,
            "source": "market_curve",
        },
    )
    mock_upstream = AsyncMock()
    mock_upstream.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch("app.main.httpx.AsyncClient", return_value=mock_upstream):
            response = await client.post(
                "/api/v1/pricing/valuate",
                json={"brand": "Patagonia", "category": "Outerwear", "condition": "GOOD"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["suggested_price_cents"] == 12400
            assert data["source"] == "market_curve"


@pytest.mark.asyncio
async def test_pricing_valuate_proxy_returns_502_when_upstream_unavailable() -> None:
    mock_upstream = AsyncMock()
    mock_upstream.__aenter__.return_value.post = AsyncMock(
        side_effect=httpx.ConnectError("refused")
    )
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch("app.main.httpx.AsyncClient", return_value=mock_upstream):
            response = await client.post(
                "/api/v1/pricing/valuate",
                json={"brand": "Nike", "category": "Footwear", "condition": "GOOD"},
            )
            assert response.status_code == 502

