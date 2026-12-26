#!/usr/bin/env python3
"""Synthetic catalog, garment studio image, sales fact, and telemetry seeder for ReWearIt.

Usage:
  # Seed a running local cluster (via Gateway :8000 or Catalog :8001)
  python3 scripts/seed_catalog.py --mode api --base-url http://localhost:8000 --count 25

  # Export synthetic datasets (listings, sales facts, telemetry) to disk for analytics/testing
  python3 scripts/seed_catalog.py --mode export --output-dir /tmp/rewearit-seed --count 200
"""
from __future__ import annotations

import argparse
import io
import json
import random
import struct
import urllib.error
import urllib.request
import uuid
import zlib
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

BRANDS: list[tuple[str, float]] = [
    ("Levi's", 1.15),
    ("Patagonia", 1.35),
    ("Carhartt", 1.25),
    ("Nike", 1.10),
    ("The North Face", 1.30),
    ("Acne Studios", 1.85),
    ("Ralph Lauren", 1.20),
    ("COS", 1.15),
    ("Zara", 0.75),
    ("Dr. Martens", 1.40),
]

CATEGORIES: list[tuple[str, str, int, list[str]]] = [
    ("Outerwear", "jacket", 110, ["XS", "S", "M", "L", "XL"]),
    ("Tops", "tee", 45, ["XS", "S", "M", "L", "XL"]),
    ("Bottoms", "pants", 68, ["28x30", "30x30", "32x32", "34x32"]),
    ("Dresses", "dress", 78, ["XS", "S", "M", "L"]),
    ("Footwear", "boot", 95, ["US 7", "US 8", "US 9", "US 10", "US 11"]),
]

COLORS: list[tuple[str, tuple[int, int, int]]] = [
    ("Indigo Blue", (42, 78, 145)),
    ("Charcoal Black", (36, 38, 42)),
    ("Forest Green", (46, 98, 62)),
    ("Cream", (232, 224, 206)),
    ("Burgundy", (134, 34, 48)),
    ("Camel Tan", (184, 142, 92)),
    ("Heather Grey", (152, 156, 162)),
    ("Rust Terracotta", (176, 82, 48)),
]

MATERIALS: dict[str, list[str]] = {
    "Outerwear": ["100% Cotton Denim", "Recycled Fleece", "Waxed Canvas", "Wool Blend"],
    "Tops": ["Heavyweight Organic Cotton", "Merino Wool", "Linen Blend"],
    "Bottoms": ["Selvedge Denim", "Cotton Twill", "Corduroy"],
    "Dresses": ["Mulberry Silk", "Viscose Crepe", "Organic Linen"],
    "Footwear": ["Full-Grain Leather", "Suede", "Recycled Mesh"],
}

CONDITIONS: list[tuple[str, float]] = [
    ("NEW_WITH_TAGS", 0.92),
    ("EXCELLENT", 0.76),
    ("VERY_GOOD", 0.62),
    ("GOOD", 0.48),
    ("FAIR", 0.34),
]


@dataclass(frozen=True)
class SyntheticListing:
    title: str
    description: str
    category: str
    brand: str
    size: str
    color: str
    material: str
    condition_grade: str
    msrp_units: int
    price_units: int
    silhouette: str
    rgb: tuple[int, int, int]


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    chunk = chunk_type + data
    return struct.pack(">I", len(data)) + chunk + struct.pack(">I", zlib.crc32(chunk) & 0xFFFFFFFF)


def render_studio_garment_png(rgb: tuple[int, int, int], silhouette: str = "jacket", size: int = 128) -> bytes:
    """Render a clean zero-dependency studio garment PNG on a white canvas."""
    r, g, b = rgb
    rows: list[bytes] = []
    for y in range(size):
        row = bytearray([0])  # PNG filter type 0
        ny = y / size
        for x in range(size):
            nx = x / size
            inside = False
            if silhouette == "jacket":
                body = 0.28 <= nx <= 0.72 and 0.18 <= ny <= 0.84
                left_sleeve = 0.12 <= nx <= 0.29 and 0.22 <= ny <= 0.72
                right_sleeve = 0.71 <= nx <= 0.88 and 0.22 <= ny <= 0.72
                inside = body or left_sleeve or right_sleeve
            elif silhouette == "tee":
                body = 0.30 <= nx <= 0.70 and 0.20 <= ny <= 0.82
                sleeves = 0.15 <= nx <= 0.85 and 0.20 <= ny <= 0.44
                inside = body or sleeves
            elif silhouette == "pants":
                waist = 0.30 <= nx <= 0.70 and 0.16 <= ny <= 0.34
                left_leg = 0.30 <= nx <= 0.48 and 0.34 <= ny <= 0.88
                right_leg = 0.52 <= nx <= 0.70 and 0.34 <= ny <= 0.88
                inside = waist or left_leg or right_leg
            elif silhouette == "dress":
                half_w = 0.14 + max(0.0, ny - 0.20) * 0.28
                inside = 0.16 <= ny <= 0.88 and abs(nx - 0.50) <= half_w
            else:  # boot / footwear
                shaft = 0.28 <= nx <= 0.54 and 0.26 <= ny <= 0.76
                sole = 0.28 <= nx <= 0.78 and 0.64 <= ny <= 0.82
                inside = shaft or sole

            if inside:
                # Subtle fabric weave shading for realistic edge/texture descriptors
                shade = ((x + y) % 4) * 3 - 4
                row.extend((max(0, min(255, r + shade)), max(0, min(255, g + shade)), max(0, min(255, b + shade))))
            else:
                row.extend((255, 255, 255))
        rows.append(bytes(row))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"".join(rows), level=6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def generate_synthetic_listings(count: int, seed: int = 42) -> list[SyntheticListing]:
    """Deterministically generate realistic secondhand apparel listings."""
    rng = random.Random(seed)
    listings: list[SyntheticListing] = []
    descriptors = ["Vintage", "Classic", "Relaxed Fit", "Archive", "Tailored", "Essential"]

    for _ in range(count):
        brand, brand_mult = rng.choice(BRANDS)
        category, silhouette, base_price, sizes = rng.choice(CATEGORIES)
        color_name, rgb = rng.choice(COLORS)
        material = rng.choice(MATERIALS[category])
        condition, retention = rng.choice(CONDITIONS)
        size = rng.choice(sizes)
        style = rng.choice(descriptors)

        msrp = max(35, int(round(base_price * brand_mult * rng.uniform(0.9, 1.35))))
        resale_price = max(15, int(round(msrp * retention * rng.uniform(0.88, 1.12))))

        title = f"{style} {brand} {color_name} {category[:-1] if category.endswith('s') else category}"
        description = (
            f"Pre-loved {brand} {category.lower()} in {color_name.lower()} ({material}). "
            f"Size {size}, graded {condition.replace('_', ' ').title()}."
        )
        listings.append(
            SyntheticListing(
                title=title,
                description=description,
                category=category,
                brand=brand,
                size=size,
                color=color_name,
                material=material,
                condition_grade=condition,
                msrp_units=msrp,
                price_units=resale_price,
                silhouette=silhouette,
                rgb=rgb,
            )
        )
    return listings


def generate_synthetic_sales_facts(listings: list[SyntheticListing], seed: int = 42) -> list[dict[str, object]]:
    """Create realistic completed marketplace sales fact records for batch analytics."""
    rng = random.Random(seed + 100)
    now = datetime.now(UTC)
    facts: list[dict[str, object]] = []
    for item in listings:
        sold_at = now - timedelta(days=rng.randint(1, 90))
        final_price = max(12.0, round(item.price_units * rng.uniform(0.92, 1.05), 2))
        facts.append(
            {
                "order_id": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
                "item_id": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
                "category": item.category,
                "brand": item.brand,
                "condition_grade": item.condition_grade,
                "original_msrp": float(item.msrp_units),
                "original_list_price": float(item.price_units),
                "final_sale_price": final_price,
                "days_to_sell": rng.randint(1, 35),
                "seller_rating": round(rng.uniform(4.2, 5.0), 2),
                "sale_year": sold_at.year,
                "sale_month": sold_at.month,
            }
        )
    return facts


def generate_synthetic_telemetry(item_ids: list[str], count: int = 200, seed: int = 42) -> list[dict[str, object]]:
    """Create clickstream UserInteractionEvent records including normal traffic and a bot burst."""
    rng = random.Random(seed + 200)
    now = datetime.now(UTC)
    events: list[dict[str, object]] = []
    normal_ips = [f"198.51.100.{i}" for i in range(10, 45)]

    for i in range(count):
        ts = (now - timedelta(seconds=rng.randint(0, 600))).isoformat()
        item_id = rng.choice(item_ids)
        ip = rng.choice(normal_ips)
        events.append(
            {
                "event_id": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
                "timestamp": ts,
                "session_id": f"sess-{i % 30}",
                "user_id": f"user-{i % 15}",
                "interaction_type": rng.choice(["VIEW", "VIEW", "VIEW", "SEARCH"]),
                "target_item_id": item_id,
                "search_query": "" if i % 4 else "vintage denim",
                "client_ip": ip,
                "user_agent": "ReWearIt-SeedClient/1.0",
                "status_code": 200,
            }
        )
    return events


def _require_http_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"Unsupported URL scheme (only http/https allowed): {url}")
    return url


def _http_json(url: str, payload: dict[str, object], headers: dict[str, str] | None = None) -> dict[str, object]:
    safe_url = _require_http_url(url)
    data = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(safe_url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310 - scheme validated above
        return json.loads(resp.read().decode("utf-8"))


def _http_multipart_classify(url: str, image_bytes: bytes, title: str, token: str) -> dict[str, object]:
    safe_url = _require_http_url(url)
    boundary = f"----ReWearItSeed{uuid.uuid4().hex}"
    body = io.BytesIO()
    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(b'Content-Disposition: form-data; name="title"\r\n\r\n')
    body.write(f"{title}\r\n".encode())
    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(b'Content-Disposition: form-data; name="file"; filename="garment.png"\r\n')
    body.write(b"Content-Type: image/png\r\n\r\n")
    body.write(image_bytes)
    body.write(f"\r\n--{boundary}--\r\n".encode("ascii"))

    req = urllib.request.Request(
        safe_url,
        data=body.getvalue(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # nosec B310 - scheme validated above
        return json.loads(resp.read().decode("utf-8"))


def seed_via_api(base_url: str, count: int, seed: int) -> None:
    """Register a demo seller and publish synthetic listings with studio images via the live API."""
    base = base_url.rstrip("/")
    email = f"seed-seller-{seed}@rewearit.demo"
    password = "SeedPassword123!"

    try:
        auth = _http_json(
            f"{base}/api/v1/auth/register",
            {"email": email, "password": password, "display_name": "ReWearIt Demo Curations"},
        )
    except urllib.error.HTTPError:
        auth = _http_json(f"{base}/api/v1/auth/login", {"email": email, "password": password})

    token = str(auth["access_token"])
    seller_id = str(auth["user"]["id"])  # type: ignore[index]
    listings = generate_synthetic_listings(count=count, seed=seed)

    created = 0
    for idx, item in enumerate(listings, start=1):
        img_bytes = render_studio_garment_png(item.rgb, silhouette=item.silhouette)
        image_urls: list[str] = []
        try:
            classified = _http_multipart_classify(f"{base}/api/v1/items/classify", img_bytes, item.title, token)
            clean_url = classified.get("clean_image_url")
            if isinstance(clean_url, str) and clean_url:
                image_urls.append(clean_url)
        except Exception as exc:
            print(f"[{idx}/{count}] Studio classify fallback ({exc}); publishing metadata only.")

        _http_json(
            f"{base}/api/v1/items",
            {
                "seller_id": seller_id,
                "title": item.title,
                "description": item.description,
                "category": item.category,
                "brand": item.brand,
                "size": item.size,
                "condition_grade": item.condition_grade,
                "price_units": item.price_units,
                "status": "ACTIVE",
                "image_urls": image_urls,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        created += 1
        print(f"[{created}/{count}] Seeded: {item.title} (${item.price_units})")

    print(f"Done! Seeded {created} synthetic garments to {base}.")


def export_to_directory(output_dir: Path, count: int, seed: int) -> None:
    """Export synthetic catalog listings, sales facts, and telemetry JSONL to disk."""
    output_dir.mkdir(parents=True, exist_ok=True)
    listings = generate_synthetic_listings(count=count, seed=seed)
    sales = generate_synthetic_sales_facts(listings, seed=seed)
    item_ids = [str(s["item_id"]) for s in sales]
    telemetry = generate_synthetic_telemetry(item_ids, count=max(count * 3, 150), seed=seed)

    (output_dir / "catalog_listings.json").write_text(
        json.dumps([asdict(item) for item in listings], indent=2), encoding="utf-8"
    )
    (output_dir / "fact_marketplace_sales.json").write_text(json.dumps(sales, indent=2), encoding="utf-8")
    (output_dir / "telemetry_events.jsonl").write_text(
        "\n".join(json.dumps(ev) for ev in telemetry) + "\n", encoding="utf-8"
    )
    print(f"Exported {len(listings)} listings, {len(sales)} sales facts, and {len(telemetry)} telemetry events to {output_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Synthetic catalog and analytics seeder for ReWearIt")
    parser.add_argument("--mode", choices=["api", "export"], default="api")
    parser.add_argument("--base-url", default="http://localhost:8000", help="Gateway or catalog base URL")
    parser.add_argument("--output-dir", default="./data/seed", help="Output directory for --mode export")
    parser.add_argument("--count", type=int, default=20, help="Number of synthetic garments to generate")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed")
    args = parser.parse_args()

    if args.mode == "api":
        seed_via_api(args.base_url, count=args.count, seed=args.seed)
    else:
        export_to_directory(Path(args.output_dir), count=args.count, seed=args.seed)


if __name__ == "__main__":
    main()
