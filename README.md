# observability-shop

A small Flask microservice shop instrumented end to end: **traces** (OpenTelemetry → Jaeger),
**logs** with trace correlation (JSON → Alloy → Loki locally, CloudWatch on ECS), **metrics**
(RED + business metrics → Prometheus), **dashboards** and **alerts** (Grafana, Prometheus rules).
Runs locally with Docker Compose and on **AWS ECS Fargate**.

```
client ─► gateway :8000 ─► orders :8001 ─┬─► inventory :8002 ─► postgres
                                          ├─► payments  :8003  (fault injection: /admin/chaos)
                                          └─► postgres

traces   apps ──OTLP──► Jaeger ◄────────────┐
metrics  Prometheus ──scrape /metrics──► apps │  Grafana: metrics ─exemplar─► trace ─► logs
logs     apps ─stdout JSON─► Alloy ─► Loki ◄──┘           logs ─trace_id─► trace
alerts   Prometheus rules: 5xx rate > 5% or p95 > 300 ms, for 10 minutes
```

## Quick start (local)

```bash
ALERT_RULES=alerts.practice.yml docker compose up --build -d   # practice alerts (1-min windows)
./scripts/smoke_test.sh
docker compose --profile load up -d loadgen                    # steady traffic
./scripts/chaos.sh errors | slow | both | reset                # inject faults
```

| UI | URL |
|---|---|
| Grafana (admin/admin) | http://localhost:3000 |
| Jaeger | http://localhost:16686 |
| Prometheus | http://localhost:9090 |
| Alloy pipeline | http://localhost:12345 |

## Deploy to ECS Fargate

```bash
./deploy/ecs/deploy.sh up       # build + push to ECR, CloudFormation stack, print URLs
./deploy/ecs/deploy.sh destroy  # tear everything down
```

## Repository layout

| Path | Contents |
|---|---|
| `services/*/app.py` | The four Flask services |
| `services/*/observability.py` | JSON logging with trace_id, RED metrics + exemplars, `/metrics` |
| `services/*/Dockerfile` | `opentelemetry-instrument gunicorn …` (zero-code tracing) |
| `docker-compose.yml` | Local stack, shared OTel settings (`x-otel-env`) |
| `prometheus/` | `prometheus.yml`, `alerts.yml` (+ practice version), rule unit tests, ECS config |
| `grafana/` | Provisioned data sources (with cross-links) and dashboard JSON |
| `alloy/config.alloy` | Docker logs → Loki pipeline |
| `deploy/ecs/` | CloudFormation template and deploy script |
| `loadgen/`, `scripts/` | Load generator, smoke test, chaos scenarios |
| `docs/WALKTHROUGH.md` | **Start here**: step-by-step setup, validation and screenshot checklist |
| `docs/decisions.md` | Why everything is built the way it is |

## Tool versions

OpenTelemetry Python SDK 1.45.3 (instrumentation 0.66b3) · Prometheus 3.16.0 · Grafana 13.3.3 ·
Jaeger 2.20.0 · Loki 3.7.11 · Alloy 1.22.0 · prometheus-client 0.26.0 · Python 3.12 · Postgres 16
