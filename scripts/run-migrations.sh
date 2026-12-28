#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

for svc in catalog-service order-service pricing-service; do
  echo "=== Running Alembic upgrade head for $svc ==="
  (cd "$ROOT_DIR/services/$svc" && uv run alembic upgrade head)
done

echo "All database migrations applied successfully."
