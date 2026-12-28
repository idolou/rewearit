# ReWearIt Load & Concurrency Tests

## 1. 1-of-1 Garment Double-Buy Concurrency Test (`k6`)

Proves that when `N` distinct buyers attempt to check out the exact same 1-of-1 secondhand garment at the same millisecond, **strictly 1 succeeds (`201 Created`)** and **`N - 1` receive `409 Conflict`**.

```bash
# Requires k6 (https://k6.io) and a running ReWearIt stack
k6 run -e BASE_URL=http://localhost:8000 -e BUYERS=20 tests/load/checkout_concurrency.js
```

Or run the zero-dependency Python equivalent directly:

```bash
python3 scripts/load_test_1of1.py --base-url http://localhost:8000 --buyers 20
```

## 2. Marketplace Browse, Trending & Dynamic Valuation Load Test (`k6`)

Simulates concurrent shoppers browsing listings, reading Redis trending feeds, and computing fair-market valuations through the API Gateway (asserting `p(95) < 500ms`):

```bash
k6 run -e BASE_URL=http://localhost:8000 tests/load/marketplace_browse.js
```
