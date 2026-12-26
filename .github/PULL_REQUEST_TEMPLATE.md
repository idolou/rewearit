## Summary
- What changed and why?

## Affected Services / Components
- [ ] `services/gateway`
- [ ] `services/catalog-service`
- [ ] `services/ai-worker`
- [ ] `services/order-service`
- [ ] `services/data-pipeline`
- [ ] `contracts/` (Protobuf / gRPC)
- [ ] `deploy/` (Docker Compose / Kubernetes Helm)

## Verification Checklist
- [ ] `ruff check` and `mypy app` pass with zero errors
- [ ] Unit, integration, and coverage gates (`pytest --cov`) pass
- [ ] No hardcoded secrets, tokens, or private keys introduced
- [ ] Security checks (`bandit`, `pip-audit`, `trivy`) pass cleanly
- [ ] Service boundaries preserved (no cross-service DB access)
