# ReWearIt Platform Expansion Implementation Plan

**Goal:** Complete the next four architectural milestones for the ReWearIt second-hand apparel marketplace: unified API Gateway (`services/gateway`), upgraded visual embeddings + live Gemini VLM + synthetic catalog seeder, PySpark/DuckDB analytics pipeline (`services/data-pipeline`), and production-grade Kubernetes Helm charts & CI/CD workflows.

**Architecture:** All new components preserve the modular monorepo boundaries established in ADR-0006 — each service owns an isolated `pyproject.toml`, test suite, `Dockerfile`, and strict data boundary (communicating via HTTP/gRPC/Kafka/Redis contracts defined in `contracts/`).

---

## Milestone 1: API Gateway (`services/gateway`)

- **Edge Entry Point (`:8000`)**:
  - Proxies UI and catalog endpoints (`/`, `/explore`, `/upload`, `/seller`, `/static/*`, `/api/v1/auth/*`, `/api/v1/items*`) to `catalog-service:8001`.
  - Proxies order endpoints (`/api/v1/orders*`) to `order-service:8003`.
  - Exposes `/api/v1/trending` reading hot item rankings from Redis `trending_items` (populated by `data-pipeline`).
- **Stateless JWT Auth Proxy**:
  - Verifies HS256 JWTs at the edge, strips untrusted incoming `X-User-*` headers, and injects verified `X-User-ID`, `X-User-Email`, `X-User-Name`, and `X-Correlation-ID` headers.
  - Enforces edge authentication on protected mutating endpoints while allowing public catalog reads and auth routes.
- **Redis Rate Limiting & Fraud Blacklist**:
  - Sliding-window/fixed-window Redis rate limiter (per-IP / per-user) with graceful in-memory fallback and `X-RateLimit-*` / `Retry-After` headers.
  - Rejects blacklisted client IPs (`security:blacklist:ip:<ip>`) flagged by `data-pipeline`.
- **Clickstream Telemetry**:
  - Emits non-blocking `UserInteractionEvent` records to Kafka topic `rewearit.telemetry.events`.
- **Verification**: Unit & integration tests (`pytest`), `ruff check`, `mypy --strict`, Docker Compose wiring.

---

## Milestone 2: Real AI, Visual Search Upgrade & Synthetic Seeder

- **Perceptual & Optional CLIP Visual Embeddings (`services/ai-worker`)**:
  - Upgrade `VisualEmbeddingEncoder` with pluggable backends (`EMBEDDING_PROVIDER=perceptual|clip|auto`):
    - `PerceptualVisualEncoder` (default): extracts spatial HSV color histograms, Sobel texture/edge orientation descriptors, aspect/luminance moments, and hashed semantic context tokens into an L2-normalized 512-dim vector so visually similar garments match accurately in `pgvector`.
    - `CLIPVisualEncoder`: optional real CLIP model loader when `[ml]` extras (`transformers`/`torch` or `onnxruntime`) are installed, with graceful fallback.
- **Live Gemini VLM Integration (`services/ai-worker`)**:
  - Implement async Gemini `generateContent` REST invocation in `GeminiVLMClient` with multimodal inline image payload, strict JSON parsing into `VLMAppraisalResult`, configurable `GEMINI_MODEL`, timeout, and automatic fallback to `HeuristicVLMClient`.
  - Wire `GarmentClassifier` to use `get_vlm_client()`.
- **Synthetic Catalog Seeder (`scripts/seed_catalog.py`)**:
  - Generates realistic multi-brand, multi-category apparel listings with procedural studio garment images (distinct silhouettes/colors so visual search works out of the box), registers demo seller accounts, and seeds listings via HTTP API or exports synthetic datasets.
- **Verification**: Unit tests for visual similarity discrimination, L2 normalization, mocked Gemini API responses & fallback paths, and seeder generation.

---

## Milestone 3: Big Data & Analytics Pipeline (`services/data-pipeline`)

- **Isolated PySpark + DuckDB Service (`services/data-pipeline`)**:
  - **Schemas**: Canonical Spark `StructType` and Pydantic models matching `contracts/events.proto`.
  - **Streaming Job 1 (Clickstream & Trending)**: 15-minute sliding window, 5-minute slide, 10-minute late-data watermark writing hot top items to Redis `trending_items` sorted set and raw events to partitioned Parquet lakehouse.
  - **Streaming Job 2 (Bot & Fraud Detection)**: 1-minute per-IP/session window flagging abusive view/order spikes, writing `security:blacklist:ip:<ip>` to Redis, and producing `SecurityAlertPayload` events to `rewearit.security.alerts`.
  - **Batch Job (Brand Depreciation Index)**: Daily PySpark job over `fact_marketplace_sales` Parquet computing Resale Retention Percentage (RRP) and sales velocity per `(brand, category, condition_grade)` and publishing `PricingMetricsBatchPayload` to `rewearit.analytics.pricing_metrics`.
  - **DuckDB Lakehouse Analytics**: Fast analytical query helper over Parquet partitions.
- **Verification**: Real local-mode PySpark & DuckDB unit/integration tests, `ruff`, `mypy`, `Dockerfile`.

---

## Milestone 4: Kubernetes Helm Charts & CI/CD

- **Helm Chart (`deploy/k8s/helm/rewearit/`)**:
  - `Chart.yaml`, `values.yaml`, `values-dev.yaml`, `values-prod.yaml`.
  - Workloads for `gateway`, `catalog-service`, `order-service`, `ai-worker`, `data-pipeline` (CronJob + Streaming Deployment).
  - Production controls: readiness/liveness probes, non-root `securityContext`, resource requests/limits, HPAs, KEDA `ScaledObject` for Kafka lag scaling on `ai-worker`, PodDisruptionBudgets, NetworkPolicies, Ingress, ConfigMaps & Secrets templates.
- **CI/CD Pipelines**:
  - Extend `.github/workflows/ci.yml` for `gateway`, `data-pipeline`, and K8s/Helm chart validation.
  - Add `.github/workflows/cd.yml` for release builds (GHCR/ECR) and Helm deployment.
- **Infra & Docs Sync**:
  - Update `deploy/docker-compose/docker-compose.yml`, `scripts/init-kafka-topics.sh`, and `README.md`.
