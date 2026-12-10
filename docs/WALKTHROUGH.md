# Walkthrough: set up, understand, validate (≈ 2 hours)

Work through this top to bottom. Each part says **what to do**, **what you should see**, and
**what it teaches**. Tick the boxes as you go; the ⚑ items are screenshots for the submission.

Prerequisites: Docker Desktop (or Docker Engine) with Compose v2, `curl`, `git`, Python 3 (only for
running the load generator from your laptop — optional).

---

## Part 1 — Start everything (≈ 15 min)

```bash
unzip observability-shop.zip && cd observability-shop
git init && git add . && git commit -m "Observability shop: traces, logs, metrics, dashboards, alerts"

ALERT_RULES=alerts.practice.yml docker compose up --build -d   # practice alerts: 1-minute windows
docker compose ps                                              # 10 containers, all "running"
./scripts/smoke_test.sh
```

- [ ] Smoke test shows `HTTP 201`, `400`, `404`, `502`, then a ~0.5 s `201`.
- [ ] Start steady traffic: `docker compose --profile load up -d loadgen`
- [ ] `docker compose logs -f loadgen` prints `{'2xx': ~45, '4xx': ~5}` every 10 s (Ctrl+C to stop following).

| UI | URL | Login |
|---|---|---|
| Grafana | http://localhost:3000 | admin / admin (skip the password change) |
| Jaeger | http://localhost:16686 | — |
| Prometheus | http://localhost:9090 | — |
| Alloy (log pipeline) | http://localhost:12345 | — |

**Why practice rules?** The brief's alerts need the condition to hold for **10 minutes**. For learning,
`alerts.practice.yml` uses 1-minute windows so a drill takes ~2 minutes. You switch back in Part 7.

---

## Part 2 — Traces: *where did the time go?* (≈ 15 min)

1. Jaeger → Service `gateway` → Operation `POST /checkout` → **Find Traces** → open one.
2. Expand everything. You should see ~10 spans across **gateway → orders → inventory / payments**,
   including `UPDATE` / `INSERT` (Postgres) and `payment_provider.charge` (the manual span).
3. Click `payment_provider.charge` → **Attributes**: `chaos.latency_ms`, `payment.outcome`, …

- [ ] Find a trace that includes the `/release` call (a failed payment). Hint: Tags `error=true`.

**What it teaches**
- One `trace_id` is shared by spans in four processes because the `requests` instrumentation adds a
  `traceparent` header and the Flask instrumentation on the other side continues the trace.
- CLIENT span (caller) vs SERVER span (callee): the gap between them is network + queueing.
- Auto-instrumentation gives HTTP/DB spans for free; the manual span adds *business* detail.
- Code: `services/payments/app.py` (manual span), Dockerfiles (`opentelemetry-instrument`),
  `docker-compose.yml` (`x-otel-env`).

---

## Part 3 — Logs: *what did each service say?* (≈ 15 min)

1. `docker compose logs payments | tail -3` — each line is one JSON object with `trace_id` and `span_id`.
2. Grafana → Dashboards → *Observability Shop* → **Shop - Logs & Traces (Loki + Jaeger)**.
3. In "Errors and warnings", expand a line → click **View trace** → the trace opens (log → trace).
4. Copy a trace ID from Jaeger, paste it in the `trace_id` box at the top of the dashboard →
   the bottom logs panel shows every line of that request, from all four services, in order.
5. From a trace in Grafana Explore (Jaeger data source), click the 📄 **Logs for this span** button (trace → logs).

- [ ] ⚑ Screenshot: a log line expanded with its *View trace* link.
- [ ] ⚑ Screenshot: the logs of one trace_id across all four services.

**What it teaches**
- Apps only print JSON to stdout; **Alloy** ships it to **Loki**. Look at the pipeline graph at
  http://localhost:12345.
- Loki **labels** (`service`, `level`) are indexed; `trace_id` stays inside the line and is filtered
  with `| json`. A label per trace_id would create a stream per request (*cardinality*).
- Code: `services/*/observability.py` (`TraceContextFilter`), `alloy/config.alloy`,
  `grafana/provisioning/datasources/datasources.yml` (derived field + tracesToLogs).

---

## Part 4 — Metrics: *is something wrong right now?* (≈ 15 min)

1. `curl -s localhost:8000/metrics | grep -E '^http_requests_total|^process_resident'`
2. Prometheus → **Status → Target health**: 4 shop targets + prometheus, all `UP`.
3. Prometheus → **Query**, try:
   ```promql
   sum by (service) (rate(http_requests_total[1m]))                                   # Rate
   sum by (service) (rate(http_requests_total{status=~"5.."}[1m]))
     / sum by (service) (rate(http_requests_total[1m]))                               # Errors
   histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket[1m])))  # Duration
   ```

- [ ] The error-rate query shows ~0 even though the load generator sends ~10% 4xx. Why? (Only 5xx count.)

**What it teaches**
- **RED**: Rate, Errors, Duration — three questions you ask of every request-driven service.
- A **histogram** stores counts per latency bucket; percentiles are computed at query time.
  Bucket edges include 0.3 s so the 300 ms threshold sits on a real boundary.
- `route` uses the route *template* (`/orders`), never the raw path → bounded cardinality.
- CPU/memory come from `prometheus_client`'s process collector — works the same on ECS.
- Custom metrics: `shop_orders_total{status}`, `payment_provider_duration_seconds`, …
- Code: `services/*/observability.py`, `prometheus/prometheus.yml`.

---

## Part 5 — Dashboard: *see it all together* (≈ 10 min)

Grafana home = **Shop - Service Overview**.

- Top row: Requests/s, Error rate, p95 latency, Alerts firing (red when over threshold).
- **p95 latency by service** has small dots = **exemplars**. Hover one → **Query with Jaeger** → the
  exact request's trace (metric → trace).
- Business row: checkout outcomes, provider latency vs injected latency, decline ratio vs injected rate.
- Resources row: CPU and memory per service. Alerts row: pending/firing timeline.

- [ ] ⚑ Screenshot: the overview dashboard (healthy state).

---

## Part 6 — The failure drill: alert → trace → log (≈ 20 min)

**A. Errors**
```bash
./scripts/chaos.sh errors        # 20% of payment-provider calls fail
```
1. Within ~30 s the error-rate panels rise. Prometheus → **Alerts**: `HighErrorRate` goes
   **pending** (threshold breached, waiting out `for`) then **firing** (~1–2 min).
2. Note *which services* alert and *in what order*: payments and orders first, then gateway.
3. Find a failing request: Logs & Traces dashboard → "Recent FAILED checkouts" → open one.
   The red span deepest in the tree is `payment_provider.charge` in **payments**.
4. From that trace, open its logs: `payments: payment provider unavailable`, `orders: payment failed`
   with `stock_released: true`.
5. Overview → "decline ratio vs injected failure rate": both jumped at the same moment → root cause.

- [ ] ⚑ Screenshot: Prometheus Alerts page with `HighErrorRate` firing.
- [ ] ⚑ Screenshot: the failed trace with the red `payment_provider.charge` span.
- [ ] ⚑ Screenshot: the logs for that trace_id.

**B. Latency**
```bash
./scripts/chaos.sh slow          # provider takes ~450 ms
```
1. `HighLatencyP95` goes pending → firing; `HighErrorRate` resolves on its own.
2. Overview → p95 latency → click a high exemplar dot → trace: `payment_provider.charge` ≈ 450 ms of
   the ≈ 470 ms total. Everything else is a few ms.
3. "Provider p95 vs injected latency" — the lines overlap: the dependency is the cause.

- [ ] ⚑ Screenshot: exemplar tooltip on the latency graph, then the slow trace it opens.

```bash
./scripts/chaos.sh reset
```

**Symptom → trace → root cause (for the report):** gateway alerts (symptom users feel) → trace shows
the time/error inside `payment_provider.charge` → logs + decline/latency panels show the provider
started failing at the moment chaos was switched on (`chaos settings changed` WARNING log).

---

## Part 7 — Real alert rules for submission (≈ 15 min, mostly waiting)

```bash
docker compose up -d prometheus          # without ALERT_RULES -> alerts.yml (5m windows, for: 10m)
./scripts/chaos.sh errors                # leave it running ~12-15 minutes
```
- [ ] ⚑ Screenshot: `HighErrorRate` **pending** with "Active since" a few minutes ago.
- [ ] ⚑ Screenshot: `HighErrorRate` **firing** after 10+ minutes.
- [ ] `./scripts/chaos.sh reset`

Optional, proves the rules are right without waiting:
```bash
docker run --rm -v "$PWD/prometheus:/p" --entrypoint promtool prom/prometheus:v3.16.0 \
  test rules /p/tests/alerts_test.yml          # -> SUCCESS
```

**Tools evidence** (brief asks for versions): `docker compose images` lists Prometheus, Grafana,
Jaeger, Loki, Alloy versions; `docker compose exec gateway pip show opentelemetry-sdk` shows the SDK.

---

## Part 8 — ECS Fargate (separate session, ≈ 45 min)

Prereqs: AWS CLI v2 configured (`aws sts get-caller-identity` works), Docker with `buildx`,
an account with a default VPC. Permissions needed: ECR, ECS, CloudFormation, IAM (create roles),
EC2 (security groups, describe), Cloud Map, CloudWatch Logs.

```bash
ALERT_RULES=alerts.practice.yml ./deploy/ecs/deploy.sh up   # or without ALERT_RULES for the real rules
```
This builds 7 images for `linux/amd64`, pushes them to ECR, creates the CloudFormation stack, waits
until both ECS services are stable, then prints the URLs (only your current IP can reach them).

Validate on ECS:
```bash
HOST=<shop-ip> ./scripts/smoke_test.sh
TARGET=http://<shop-ip>:8000 python3 loadgen/loadgen.py      # needs: pip install requests
PAY=http://<shop-ip>:8003 ./scripts/chaos.sh errors
```
- Grafana `http://<obs-ip>:3000` → same Overview dashboard; logs dashboard is the **CloudWatch** one.
- CloudWatch console → Logs Insights → log group `/ecs/observability-shop`:
  ```
  fields @timestamp, service, level, message, trace_id
  | filter trace_id = "<paste from Jaeger>"
  | sort @timestamp asc
  ```
- [ ] ⚑ Screenshots: ECS cluster with 2 running services; Logs Insights result for one trace_id;
  Grafana on ECS.

Debug inside a running container (ECS Exec, needs the Session Manager plugin):
```bash
aws ecs execute-command --cluster observability-shop --task <task-id> --container orders \
  --interactive --command "sh"
```

**Cost:** ~US$0.10/hour for both tasks + public IPv4 addresses. **Tear down when done:**
```bash
./deploy/ecs/deploy.sh destroy
```

---

## Part 9 — Clean up test routes (final step of the brief)

When all screenshots are taken, remove fault injection while keeping dashboards and alerts:
- `services/payments/app.py`: delete `/admin/chaos` (GET and POST), the `CHAOS_*` gauges and
  `_publish_chaos`; keep `CHAOS` only as env-driven config or remove it.
- Overview dashboard: delete the two panels that use `payment_chaos_*` (or keep the provider series only).
- `scripts/chaos.sh`, smoke-test steps 6–8, and the security-group rule for port 8003 in
  `deploy/ecs/cloudformation.yml`.

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Container keeps restarting | `docker compose logs <service>` |
| No traces in Jaeger | Is `OTEL_EXPORTER_OTLP_ENDPOINT` `http://jaeger:4317`? Any export errors in app logs? |
| No logs in Loki | Alloy UI (localhost:12345): is every component green? Docker socket mounted? |
| Prometheus target DOWN | Port in `prometheus.yml` matches the app's `PORT`? |
| No exemplar dots | Prometheus started with `--enable-feature=exemplar-storage`; panel query has *Exemplars* on |
| Jaeger search empty in Grafana | Jaeger must stay on **2.20.x** (2.21+ removed the search API Grafana uses) |
| ECS task stops at start | ECS console → task → *Stopped reason*; CloudWatch log stream of that container |
| "exec format error" on ECS | Image built for arm64 — `deploy.sh` forces `linux/amd64`; don't build by hand without it |
