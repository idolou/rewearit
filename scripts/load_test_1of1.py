#!/usr/bin/env python3
"""Zero-dependency Python 1-of-1 garment checkout concurrency stress test.

Registers a seller and N distinct buyers, lists a single ACTIVE garment, and fires
N simultaneous POST /api/v1/orders calls via ThreadPoolExecutor + Barrier to verify
strictly 1 HTTP 201 Created and N-1 HTTP 409 Conflict responses (zero double-sells).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid


def _validate_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"Unsupported URL scheme: {url}")
    return url


def _post_json(url: str, payload: dict[str, object], headers: dict[str, str] | None = None) -> tuple[int, dict[str, object]]:
    safe_url = _validate_url(url)
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(
        safe_url,
        data=json.dumps(payload).encode("utf-8"),
        headers=req_headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = {"detail": raw}
        return err.code, body


def run_concurrency_test(base_url: str, buyers: int) -> int:
    base = _validate_url(base_url.rstrip("/"))
    run_id = uuid.uuid4().hex[:8]

    # 1. Register seller and publish a single ACTIVE 1-of-1 garment
    status, seller = _post_json(
        f"{base}/api/v1/auth/register",
        {"email": f"load-seller-{run_id}@rewearit.test", "password": "LoadPassword123!", "display_name": "Load Seller"},
    )
    if status != 201:
        print(f"FAIL: could not register seller (HTTP {status}): {seller}")
        return 1

    seller_token = str(seller["access_token"])
    seller_id = str(seller["user"]["id"])  # type: ignore[index]

    status, item = _post_json(
        f"{base}/api/v1/items",
        {
            "seller_id": seller_id,
            "title": f"1-of-1 Race Test Jacket {run_id}",
            "description": "Concurrent checkout integrity verification",
            "category": "Outerwear",
            "brand": "Patagonia",
            "size": "L",
            "condition_grade": "EXCELLENT",
            "price_units": 120,
            "status": "ACTIVE",
            "image_urls": [],
        },
        headers={"Authorization": f"Bearer {seller_token}"},
    )
    if status != 201:
        print(f"FAIL: could not create item (HTTP {status}): {item}")
        return 1

    item_id = str(item["id"])
    print(f"Created 1-of-1 garment {item_id}. Registering {buyers} concurrent buyers...")

    buyer_tokens: list[str] = []
    for i in range(buyers):
        b_status, b_data = _post_json(
            f"{base}/api/v1/auth/register",
            {
                "email": f"load-buyer-{i}-{run_id}@rewearit.test",
                "password": "LoadPassword123!",
                "display_name": f"Buyer {i}",
            },
        )
        if b_status != 201:
            print(f"FAIL: could not register buyer {i} (HTTP {b_status})")
            return 1
        buyer_tokens.append(str(b_data["access_token"]))

    # 2. Fire all N checkout requests simultaneously behind a threading.Barrier
    barrier = threading.Barrier(buyers)

    def attempt_checkout(idx: int) -> tuple[int, float]:
        barrier.wait()
        t0 = time.perf_counter()
        code, _ = _post_json(
            f"{base}/api/v1/orders",
            {"item_id": item_id, "total_amount_units": 120, "currency": "USD"},
            headers={
                "Authorization": f"Bearer {buyer_tokens[idx]}",
                "Idempotency-Key": f"py-race-{run_id}-{idx}",
            },
        )
        return code, (time.perf_counter() - t0) * 1000.0

    with concurrent.futures.ThreadPoolExecutor(max_workers=buyers) as pool:
        results = list(pool.map(attempt_checkout, range(buyers)))

    created = sum(1 for code, _ in results if code == 201)
    conflicts = sum(1 for code, _ in results if code == 409)
    other = [code for code, _ in results if code not in (201, 409)]
    latencies = sorted(ms for _, ms in results)
    p95 = latencies[min(len(latencies) - 1, int(len(latencies) * 0.95))]

    print(f"Results ({buyers} simultaneous checkouts): 201 Created={created}, 409 Conflict={conflicts}, Other={len(other)}, p95={p95:.1f}ms")
    if created == 1 and conflicts == buyers - 1 and not other:
        print("PASS: Zero double-sells! Atomic 1-of-1 reservation verified.")
        return 0

    print(f"FAIL: Expected 1 Created and {buyers - 1} Conflicts, got other statuses={other}")
    return 1


def main() -> None:
    parser = argparse.ArgumentParser(description="1-of-1 checkout concurrency load test")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--buyers", type=int, default=15)
    args = parser.parse_args()
    sys.exit(run_concurrency_test(args.base_url, buyers=args.buyers))


if __name__ == "__main__":
    main()
