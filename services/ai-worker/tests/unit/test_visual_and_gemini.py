"""Unit tests for upgraded perceptual visual embeddings and live Gemini VLM client."""
import io
import json
import math

import httpx
import pytest
from PIL import Image, ImageDraw

from app.pipeline.embeddings.encoder import VisualEmbeddingEncoder
from app.pipeline.vlm.gemini import GeminiVLMClient


def _render_garment_png(color: tuple[int, int, int], shape: str = "jacket", fmt: str = "PNG") -> bytes:
    img = Image.new("RGB", (160, 160), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    if shape == "jacket":
        draw.rectangle([40, 30, 120, 130], fill=color)
        draw.rectangle([15, 35, 42, 115], fill=color)
        draw.rectangle([118, 35, 145, 115], fill=color)
    elif shape == "dress":
        draw.polygon([(60, 20), (100, 20), (130, 145), (30, 145)], fill=color)
    else:
        draw.rectangle([45, 25, 115, 145], fill=color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_perceptual_embeddings_cluster_visually_similar_garments() -> None:
    encoder = VisualEmbeddingEncoder(dimension=512, provider="perceptual")

    # Same blue denim jacket saved in two different encodings / slight shade variation
    blue_jacket_png = _render_garment_png((45, 85, 155), shape="jacket", fmt="PNG")
    blue_jacket_jpg = _render_garment_png((50, 90, 160), shape="jacket", fmt="JPEG")
    red_dress_png = _render_garment_png((195, 30, 45), shape="dress", fmt="PNG")

    v1 = encoder.encode_image(blue_jacket_png)
    v2 = encoder.encode_image(blue_jacket_jpg)
    v3 = encoder.encode_image(red_dress_png)

    assert len(v1) == 512
    assert abs(math.sqrt(sum(x * x for x in v1)) - 1.0) < 1e-5
    assert encoder.active_backend == "perceptual"

    sim_same = _cosine(v1, v2)
    sim_diff = _cosine(v1, v3)
    assert sim_same > 0.85
    assert sim_same > sim_diff + 0.25


@pytest.mark.asyncio
async def test_gemini_vlm_parses_structured_json_response() -> None:
    sample_png = _render_garment_png((45, 85, 155), shape="jacket")
    gemini_payload = {
        "brand": "Patagonia",
        "category": "Outerwear",
        "condition_grade": "EXCELLENT",
        "condition_confidence": 0.94,
        "detected_attributes": ["fleece", "outdoor", "navy"],
        "suggested_title": "Patagonia Navy Fleece Jacket",
        "detected_color": "Navy",
        "detected_size": "L",
        "detected_material": "Recycled Polyester Fleece",
        "suggested_min_price": 65,
        "suggested_target_price": 85,
        "suggested_max_price": 110,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "generateContent" in str(request.url)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": f"```json\n{json.dumps(gemini_payload)}\n```"}]
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        client = GeminiVLMClient(api_key="test-key", model="gemini-2.5-flash", http_client=mock_client)
        result = await client.analyze(sample_png, title="Fleece", description="Warm navy jacket")

    assert result.brand == "Patagonia"
    assert result.category == "Outerwear"
    assert result.condition_grade == "EXCELLENT"
    assert result.suggested_min_price == 65
    assert result.suggested_target_price == 85
    assert result.suggested_max_price == 110


@pytest.mark.asyncio
async def test_gemini_vlm_falls_back_gracefully_on_http_error() -> None:
    sample_png = _render_garment_png((30, 30, 30), shape="jacket")

    def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "service unavailable"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(failing_handler)) as mock_client:
        client = GeminiVLMClient(api_key="test-key", http_client=mock_client)
        result = await client.analyze(sample_png, title="Levi's Denim Jacket", description="Vintage denim")

    # Should gracefully return heuristic appraisal rather than raising
    assert result.brand == "Levi's"
    assert result.suggested_max_price >= result.suggested_min_price
