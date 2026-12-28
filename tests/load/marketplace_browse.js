import http from "k6/http";
import { check, sleep } from "k6";

/**
 * ReWearIt Marketplace Read, Trending & Valuation Load Test (k6)
 *
 * Exercises API Gateway routing, Redis rate limits, catalog browsing,
 * trending queries, and pricing-service fair-market valuations.
 */

const BASE_URL = (__ENV.BASE_URL || "http://localhost:8000").replace(/\/$/, "");

export const options = {
  stages: [
    { duration: "15s", target: 15 },
    { duration: "30s", target: 30 },
    { duration: "15s", target: 0 },
  ],
  thresholds: {
    http_req_failed: ["rate<0.02"],
    http_req_duration: ["p(95)<500"],
  },
};

const SAMPLE_VALUATIONS = [
  { brand: "Patagonia", category: "Outerwear", condition_grade: "EXCELLENT", original_msrp: 190 },
  { brand: "Levi's", category: "Bottoms", condition_grade: "VERY_GOOD", original_msrp: 110 },
  { brand: "Nike", category: "Footwear", condition_grade: "GOOD", original_msrp: 140 },
];

export default function () {
  const catalogRes = http.get(`${BASE_URL}/api/v1/items?limit=20`);
  check(catalogRes, { "browse catalog 200": (r) => r.status === 200 });

  const trendingRes = http.get(`${BASE_URL}/api/v1/trending?limit=10`);
  check(trendingRes, { "trending items 200": (r) => r.status === 200 });

  const sample = SAMPLE_VALUATIONS[__VU % SAMPLE_VALUATIONS.length];
  const valRes = http.post(`${BASE_URL}/api/v1/pricing/valuate`, JSON.stringify(sample), {
    headers: { "Content-Type": "application/json" },
  });
  check(valRes, {
    "pricing valuation 200": (r) => r.status === 200,
    "valuation range valid": (r) => {
      if (r.status !== 200) return false;
      const body = r.json();
      return body.valuation_low < body.valuation_target && body.valuation_target < body.valuation_high;
    },
  });

  sleep(0.5);
}
