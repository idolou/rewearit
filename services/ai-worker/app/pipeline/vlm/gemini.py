"""Google Gemini Vision-Language model client with structured JSON parsing and heuristic fallback."""
import base64
import json
import re
from typing import Any

import httpx

from app.core.config import settings
from app.core.logging import logger
from app.pipeline.vlm.base import VLMAppraisalResult, VLMClient
from app.pipeline.vlm.heuristic import HeuristicVLMClient

VALID_CONDITIONS = frozenset({"NEW_WITH_TAGS", "EXCELLENT", "VERY_GOOD", "GOOD", "FAIR"})
CODE_FENCE_PATTERN = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

APPRAISAL_PROMPT = """You are an expert secondhand fashion appraiser for ReWearIt.
Inspect the garment image and seller notes, and return ONLY a valid JSON object matching this exact schema:
{
  "brand": "Detected or inferred brand (or Unbranded)",
  "category": "One of: Outerwear, Tops, Bottoms, Dresses, Footwear, Accessories",
  "condition_grade": "One of: NEW_WITH_TAGS, EXCELLENT, VERY_GOOD, GOOD, FAIR",
  "condition_confidence": 0.0 to 1.0,
  "detected_attributes": ["3 to 6 concise lowercase style/material tags"],
  "suggested_title": "Concise marketplace listing title",
  "detected_color": "Dominant garment color",
  "detected_size": "Apparel size (e.g. XS, S, M, L, XL, 32x30, US 9)",
  "detected_material": "Primary fabric/material",
  "suggested_min_price": integer USD lower resale bound,
  "suggested_target_price": integer USD recommended resale price,
  "suggested_max_price": integer USD upper resale bound
}
"""


def _detect_mime_type(image_bytes: bytes) -> str:
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _parse_gemini_json(raw_text: str) -> dict[str, Any]:
    cleaned = CODE_FENCE_PATTERN.sub("", raw_text.strip()).strip()
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Gemini response JSON must be an object")
    return data


def _normalize_appraisal(data: dict[str, Any], fallback_title: str) -> VLMAppraisalResult:
    condition = str(data.get("condition_grade", "GOOD")).upper().strip()
    if condition not in VALID_CONDITIONS:
        condition = "GOOD"

    min_price = max(5, int(data.get("suggested_min_price", 20)))
    max_price = max(min_price + 5, int(data.get("suggested_max_price", min_price + 20)))
    raw_target = int(data.get("suggested_target_price", (min_price + max_price) // 2))
    target_price = min(max(raw_target, min_price), max_price)

    confidence = float(data.get("condition_confidence", 0.85))
    confidence = min(max(confidence, 0.0), 1.0)

    attrs = data.get("detected_attributes", [])
    attr_list = [str(a).strip().lower() for a in attrs if str(a).strip()] if isinstance(attrs, list) else []

    brand = str(data.get("brand", "Unbranded")).strip() or "Unbranded"
    category = str(data.get("category", "Tops")).strip() or "Tops"
    color = str(data.get("detected_color", "Multi")).strip() or "Multi"
    title = str(data.get("suggested_title", "")).strip() or fallback_title or f"{brand} {color} {category}"

    return VLMAppraisalResult(
        brand=brand,
        category=category,
        condition_grade=condition,
        condition_confidence=round(confidence, 3),
        detected_attributes=attr_list[:8],
        suggested_title=title,
        detected_color=color,
        detected_size=str(data.get("detected_size", "M")).strip() or "M",
        detected_material=str(data.get("detected_material", "Cotton Blend")).strip() or "Cotton Blend",
        suggested_min_price=min_price,
        suggested_target_price=target_price,
        suggested_max_price=max_price,
    )


class GeminiVLMClient:
    """Async Gemini generateContent multimodal VLM client with deterministic heuristic fallback."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self.model = model or settings.GEMINI_MODEL
        self._http_client = http_client
        self.fallback = HeuristicVLMClient()

    async def analyze(
        self,
        image_bytes: bytes,
        title: str,
        description: str,
        declared_condition: str | None = None,
    ) -> VLMAppraisalResult:
        if not self.api_key:
            logger.info("No GEMINI_API_KEY configured; utilizing heuristic appraisal pipeline.")
            return await self.fallback.analyze(image_bytes, title, description, declared_condition)

        try:
            return await self._call_gemini(
                image_bytes=image_bytes,
                title=title,
                description=description,
                declared_condition=declared_condition,
            )
        except Exception as exc:
            logger.warning(f"Gemini VLM call failed ({exc}); falling back to heuristic appraisal.")
            return await self.fallback.analyze(image_bytes, title, description, declared_condition)

    async def _call_gemini(
        self,
        *,
        image_bytes: bytes,
        title: str,
        description: str,
        declared_condition: str | None,
    ) -> VLMAppraisalResult:
        assert self.api_key is not None
        endpoint = (
            f"{settings.GEMINI_API_BASE_URL.rstrip('/')}/models/{self.model}:generateContent"
            f"?key={self.api_key}"
        )
        seller_context = (
            f"Seller title hint: {title or 'None'}\n"
            f"Seller description: {description or 'None'}\n"
            f"Declared condition: {declared_condition or 'Unspecified'}"
        )
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": f"{APPRAISAL_PROMPT}\n\n{seller_context}"},
                        {
                            "inline_data": {
                                "mime_type": _detect_mime_type(image_bytes),
                                "data": base64.b64encode(image_bytes).decode("ascii"),
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }

        if self._http_client is not None:
            response = await self._http_client.post(endpoint, json=payload)
        else:
            async with httpx.AsyncClient(timeout=settings.GEMINI_TIMEOUT_SECONDS) as client:
                response = await client.post(endpoint, json=payload)

        response.raise_for_status()
        body = response.json()
        candidates = body.get("candidates") or []
        if not candidates:
            raise ValueError("Gemini API returned no candidates")
        parts = candidates[0].get("content", {}).get("parts") or []
        text_chunks = [str(p.get("text", "")) for p in parts if "text" in p]
        raw_json = "\n".join(text_chunks).strip()
        if not raw_json:
            raise ValueError("Gemini API returned empty text content")

        parsed = _parse_gemini_json(raw_json)
        return _normalize_appraisal(parsed, fallback_title=title)


def get_vlm_client() -> VLMClient:
    if settings.VLM_PROVIDER.lower() == "gemini":
        return GeminiVLMClient()
    return HeuristicVLMClient()
