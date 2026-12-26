# Security Policy

## Supported Versions

Security updates and dependency patches are applied to the latest state of the `main` branch and tagged releases (`v*.*.*`).

| Version / Branch | Supported |
| :--- | :--- |
| `main` | Yes |
| Latest release tag (`v*.*.*`) | Yes |
| Older commits / tags | No |

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report suspected vulnerabilities privately using **GitHub Private Vulnerability Reporting** under the repository's **Security -> Advisories** tab (or contact the maintainer directly). Include:
1. Affected service(s) or manifest(s) (e.g., `gateway`, `catalog-service`, `order-service`, `ai-worker`, `data-pipeline`, Helm chart).
2. Clear reproduction steps or proof-of-concept request/payload.
3. Estimated impact (e.g., auth bypass, SSRF, privilege escalation, container escape, CVE in a dependency).

We aim to acknowledge reports within **48 hours** and provide a remediation plan or patch timeline within **7 days**.

## Automated Security Controls

This repository runs continuous automated security checks on every push, pull request, and weekly schedule via [`.github/workflows/security.yml`](.github/workflows/security.yml):
- **Python SAST (`Bandit`)** across all microservices and helper scripts
- **Dependency CVE Auditing (`pip-audit`)** against locked production dependencies (`uv.lock`)
- **Container Image & IaC Scanning (`Trivy`)** covering all 5 Docker images, Docker Compose, and Kubernetes Helm charts
- **Secret Detection (`Gitleaks`)** preventing leaked tokens, keys, or credentials
- **Dependabot** automated weekly updates for Python dependencies, Docker base images, and GitHub Actions
