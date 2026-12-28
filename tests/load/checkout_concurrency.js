import http from "k6/http";
import { check } from "k6";
import { Counter } from "k6/metrics";

/**
 * ReWearIt 1-of-1 Garment Concurrency Load Test (k6)
 *
 * Proves atomic single-unit reservation safety under simultaneous checkout spikes:
 *  - setup() creates 1 seller, publishes 1 ACTIVE garment, and registers VUS distinct buyers.
 *  - All VUS execute POST /api/v1/orders simultaneously for that exact same item_id.
 *  - Thresholds strictly assert:
 *      orders_created == 1   (exactly one buyer wins the 1-of-1 garment)
 *      orders_conflict == VUS - 1 (all other concurrent buyers get HTTP 409 Conflict)
 *      unexpected_responses == 0
 */

const BASE_URL = (__ENV.BASE_URL || "http://localhost:8000").replace(/\/$/, "");
const CONCURRENT_BUYERS = Number(__ENV.BUYERS || "20");

const ordersCreated = new Counter("orders_created");
const ordersConflict = new Counter("orders_conflict");
const unexpectedResponses = new Counter("unexpected_responses");

export const options = {
  scenarios: {
    race_1of1_checkout: {
      executor: "per-vu-iterations",
      vus: CONCURRENT_BUYERS,
      iterations: 1,
      maxDuration: "60s",
    },
  },
  thresholds: {
    orders_created: ["count==1"],
    orders_conflict: [`count==${CONCURRENT_BUYERS - 1}`],
    unexpected_responses: ["count==0"],
    http_req_duration: ["p(95)<1500"],
  },
};

function registerUser(prefix, runId) {
  const email = `${prefix}-${runId}@k6.rewearit.test`;
  const res = http.post(
    `${BASE_URL}/api/v1/auth/register`,
    JSON.stringify({
      email,
      password: "LoadTestPassword123!",
      display_name: `K6 ${prefix}`,
    }),
    { headers: { "Content-Type": "application/json" } }
  );
  check(res, { "registered user (201)": (r) => r.status === 201 });
  return res.json();
}

export function setup() {
  const runId = `${Date.now()}-${Math.floor(Math.random() * 100000)}`;
  const seller = registerUser("seller", runId);
  const sellerToken = seller.access_token;
  const sellerId = seller.user.id;

  const itemRes = http.post(
    `${BASE_URL}/api/v1/items`,
    JSON.stringify({
      seller_id: sellerId,
      title: `K6 1-of-1 Vintage Jacket (${runId})`,
      description: "Concurrency stress-test garment",
      category: "Outerwear",
      brand: "Patagonia",
      size: "L",
      condition_grade: "EXCELLENT",
      price_units: 125,
      status: "ACTIVE",
      image_urls: [],
    }),
    {
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${sellerToken}`,
      },
    }
  );
  check(itemRes, { "published ACTIVE 1-of-1 garment (201)": (r) => r.status === 201 });
  const item = itemRes.json();

  const buyers = [];
  for (let i = 0; i < CONCURRENT_BUYERS; i++) {
    const b = registerUser(`buyer-${i}`, runId);
    buyers.push({ id: b.user.id, token: b.access_token });
  }

  return {
    runId,
    itemId: item.id,
    sellerId,
    priceUnits: item.price_units,
    buyers,
  };
}

export default function (data) {
  const vuIndex = __VU - 1;
  const buyer = data.buyers[vuIndex];
  const idempotencyKey = `k6-race-${data.runId}-vu-${__VU}`;

  const res = http.post(
    `${BASE_URL}/api/v1/orders`,
    JSON.stringify({
      item_id: data.itemId,
      total_amount_units: data.priceUnits,
      currency: "USD",
    }),
    {
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${buyer.token}`,
        "Idempotency-Key": idempotencyKey,
      },
    }
  );

  if (res.status === 201) {
    ordersCreated.add(1);
  } else if (res.status === 409) {
    ordersConflict.add(1);
  } else {
    unexpectedResponses.add(1);
  }

  check(res, {
    "status is strictly 201 Created or 409 Conflict": (r) => r.status === 201 || r.status === 409,
  });
}
