# Design decisions

A running log of the choices made in each iteration and why. Useful material for the final report.

## Iteration 1 – Baseline app

| Decision | Why |
|---|---|
| 4 Flask services + Postgres instead of extending the monolith | A single process can't show context propagation; a request crossing 4 services can. |
| orders calls inventory **then** payments, and releases stock on failure | Sequential calls make latency attribution visible in a trace; the compensation call gives failed traces a distinct shape. |
| `/admin/chaos` on payments | Inject errors/latency at runtime to trigger alerts on demand. A test route, removed at the end. |
| gunicorn `--workers 1 --threads 4` | Avoids the pre-fork problems of the OTel batch exporter and Prometheus client. |

## Iteration 2 – Tracing (OpenTelemetry → Jaeger)

| Decision | Why |
|---|---|
| Zero-code instrumentation (`opentelemetry-instrument`) | Flask, requests and psycopg2 are patched without code changes; HTTP/DB spans and `traceparent` propagation for free. |
| Pinned SDK `1.45.3` with instrumentation `0.66b3` | Contrib packages are released in lock-step with the SDK; mismatches fail silently. |
| Jaeger pinned to **2.20.0** | Jaeger 2.21 removed the legacy `/api/services` + `/api/traces` search API that Grafana's Jaeger data source uses; found while testing. |
| Export OTLP/gRPC straight to Jaeger v2 (no Collector) | Jaeger v2 accepts OTLP natively. A Collector adds value in production (sampling, fan-out), not here. |
| Only Jaeger UI port published | Apps reach `jaeger:4317` on the compose network; nothing on the host needs the OTLP ports. |
| Shared OTel env via YAML anchor `x-otel-env` | One place to change exporter settings for all services. |
| Port per service (8000-8003) via `PORT` env | The same config works on ECS, where all four containers share one task's localhost. |
| `/health` and `/metrics` excluded from traces (`OTEL_PYTHON_FLASK_EXCLUDED_URLS`) | Prometheus scrapes every 5 s would otherwise flood Jaeger with useless traces. |
| `cursor_factory` passed to `psycopg2.connect()`, not `conn.cursor()` | The psycopg2 instrumentation wraps the connection's default cursor; a per-call factory bypasses it → no DB spans. |
| Manual span `payment_provider.charge` with attributes + ERROR status | Auto spans show *that* `/charge` was slow; the custom span shows *why* (latency/failure settings, outcome). |

## Iteration 3 – Structured logs with trace correlation (Loki + Alloy)

| Decision | Why |
|---|---|
| JSON lines to **stdout**, shipping done outside the app | Twelve-factor logging: same code works with Alloy→Loki locally and awslogs→CloudWatch on AWS. App never blocks on a log backend. |
| One `observability.py` per service (logs + metrics + request hook) | One timer, one hook per request feeds both the request log and the RED metrics. |
| `python-json-logger` + a custom `logging.Filter` (not `OTEL_PYTHON_LOG_CORRELATION`) | We control field names (`trace_id`, `span_id`, `service`) and understand exactly how they're produced. |
| Filter attached to the **handler**, single handler on the root logger | Handler filters see records from every logger (app + libraries); one handler means no duplicate lines. |
| IDs formatted as `032x` / `016x` hex | Matches what Jaeger and Loki display; otherwise searches by ID never match. |
| Own `request completed` log in `after_request`; gunicorn access log removed | gunicorn's access line is plain text and has no trace_id. `after_request` still runs inside the server span. |
| `/health` and `/metrics` excluded from the request log | Machine traffic on a timer would bury the useful lines. |
| Log events = decisions/outcomes with fields via `extra={}` | Fields stay queryable (`| json | sku="MUG-002"`) instead of being buried in message text. |
| Chaos changes logged at WARNING | "What changed right before the incident?" is a real root-cause question. |
| Alloy, not Promtail | Promtail reached end of life on 2 March 2026; Alloy is its replacement. |
| Alloy keeps only the 4 app containers; labels = `service`, `level` | Low-cardinality labels only. `trace_id` stays in the line (a label per request would explode the number of streams). |
| `stage.timestamp` uses the app's `timestamp` field | Lines are ordered by when they were written, not when Alloy read them. |
| Grafana data sources provisioned from a file with fixed uids | Reproducible setup; Iteration 5's log↔trace links refer to the uids. |

## Iteration 4 – Metrics (Prometheus)

| Decision | Why |
|---|---|
| `prometheus_client` with a `/metrics` route, Prometheus **pulls** | Pull model: Prometheus knows when a target is down (`up == 0`); apps don't need to know where metrics go. |
| `http_requests_total{method,route,status}` + `http_request_duration_seconds{method,route}` | Rate and Errors come from one counter (filter on status), Duration from a histogram. |
| No `service` label in the app; added in `prometheus.yml` | The app doesn't need to know its name per environment; same label name as Jaeger and Loki. |
| `route` = Flask route template, `unmatched` for 404s | Raw paths (with IDs, typos, scanners) would create unbounded series. |
| Histogram buckets include 0.3 s | The 300 ms alert is evaluated at a real bucket edge instead of interpolated. |
| **Exemplars** (`trace_id`) on duration observations, OpenMetrics format, `--enable-feature=exemplar-storage` | Turns a point on a latency graph into a link to the exact slow request's trace. |
| CPU/memory from the process collector, not cAdvisor | Works identically on Docker Desktop and on Fargate (cAdvisor needs host access Fargate doesn't give). |
| Custom metrics: `shop_orders_total{status}`, `inventory_reservations_total{result}`, `payment_provider_*` | RED says requests fail; business metrics say orders are lost; dependency metrics separate "us" from "the provider". |
| `payment_chaos_*` gauges (test-only) | Makes "when did the fault start" visible on the dashboard; removed with the test route. |
| Scrape every 5 s | Lab setting so graphs react quickly; 15–60 s is typical in production. |
| gunicorn 1 worker + threads | Multiple worker processes would each have their own counters (needs multiprocess mode). |

## Iteration 5 – Grafana

| Decision | Why |
|---|---|
| Data sources and dashboards provisioned from files | Reproducible, reviewable in git, identical on every start; deliverable "Grafana dashboard JSON" is the file itself. |
| Links: exemplar → Jaeger, Loki derived field → Jaeger, Jaeger tracesToLogs → Loki | The three hops of "alert → trace → log" become clicks instead of copy-paste. |
| Overview dashboard shared by local and ECS; logs dashboard differs (Loki vs CloudWatch) | Metrics and traces are the same in both environments; only the log backend changes. |
| `$service` variable built from Prometheus labels | One dashboard for any subset of services; new services appear automatically. |
| Threshold lines (5%, 300 ms) drawn on the panels | You can see how close you are to alerting before it happens. |
| Alert state timeline from the `ALERTS` series | Shows pending vs firing over time next to the metrics that caused it. |

## Iteration 6 – Alerts

| Decision | Why |
|---|---|
| Prometheus alerting rules (not Grafana-managed alerts) | Rules live in a plain YAML file next to `prometheus.yml`, are unit-testable with `promtool`, and don't depend on Grafana being up. |
| Error rate counts **5xx only** | 4xx are client mistakes; paging on them would make the alert noisy (verified: ~10% 4xx traffic, no alert). |
| Latency = **p95** over 5 min | Average hides a slow tail; max pages on a single outlier. |
| `for: 10m` | The brief's requirement; also filters out short blips. |
| Per-service alerts (`by (service)`) | The order in which services start alerting points at the root cause (payments before gateway). |
| `alerts.practice.yml` (1-minute windows) selected with `ALERT_RULES=` | Drills take 2 minutes instead of 15, without touching the real rules. |
| `promtool` unit tests (`prometheus/tests/alerts_test.yml`) | Proves the rules fire after 10 min, not before, and ignore 4xx — without waiting. |
| No Alertmanager | The brief asks for alert rules that trigger; Alertmanager (routing to email/Slack) is the next step in a real setup. |

## Iteration 7 – ECS Fargate

| Decision | Why |
|---|---|
| Fargate, not EC2 launch type | No instances to patch or size; you pay per task. |
| Two ECS services: `shop` (4 apps + Postgres) and `obs` (Jaeger, Prometheus, Grafana) | App and monitoring have different lifecycles; monitoring survives app redeploys. |
| Containers of one task talk over `localhost` | awsvpc mode gives a task one network namespace; no service discovery needed inside a task. |
| Cloud Map private DNS (`shop.shop.local`, `obs.shop.local`) between tasks | Task IPs change on every restart; DNS names don't. |
| Postgres inside the task, min 0% / max 100% deployment | Lab simplicity; avoids two DB copies during a deploy. Production would use RDS. |
| Logs → CloudWatch via `awslogs` (not Loki) | Fargate has no Docker socket for Alloy; CloudWatch is native and allowed by the brief. Logs Insights reads the JSON fields automatically. |
| Grafana reads CloudWatch with the **task role** | No AWS keys stored in config. |
| Configs baked into images (`Dockerfile.ecs`) | Fargate can't bind-mount files from a host. |
| Public subnets + public IP, security group open only to your IP | No NAT gateway (saves ~US$30/month); UIs not exposed to the internet. |
| Images built `--platform linux/amd64`, unique tag per deploy | Apple-silicon builds would fail on X86_64 Fargate; a new tag forces a new task-definition revision. |
| CloudFormation template + `deploy.sh` | Whole environment is code: create with one command, delete with one command. |
| ECS Exec enabled | Shell into a running container for debugging without SSH. |
