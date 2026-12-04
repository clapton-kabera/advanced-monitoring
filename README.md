# observability-shop

A small Flask microservice shop used to demonstrate metrics, logs and distributed tracing
(OpenTelemetry, Prometheus, Grafana, Jaeger).

```
client ──► gateway :8000 ──► orders :8001 ──┬──► inventory :8002 ──► postgres
                     │                      ├──► payments  :8003 (fault injection)
                     └──► inventory         └──► postgres
```

| Service   | Host port | Role |
|-----------|-----------|------|
| gateway   | 8000 | Public entry point: `GET /products`, `POST /checkout` |
| orders    | 8001 | Runs the checkout: reserve stock → charge → save order (releases stock if payment fails) |
| inventory | 8002 | Stock and prices in Postgres: `/products`, `/reserve`, `/release` |
| payments  | 8003 | Fake payment provider; `/admin/chaos` injects errors and latency (test route) |
| postgres  | —    | Products and orders tables |

## Run

```bash
docker compose up --build -d
./scripts/smoke_test.sh
```

## Fault injection (test route)

```bash
# 30% of payments fail, each takes ~400 ms
curl -X POST localhost:8003/admin/chaos -H 'Content-Type: application/json' \
     -d '{"failure_rate":0.3,"latency_ms":400}'
# back to normal
curl -X POST localhost:8003/admin/chaos -H 'Content-Type: application/json' \
     -d '{"failure_rate":0,"latency_ms":50}'
```

## Stop

```bash
docker compose down        # keep data
docker compose down -v     # also wipe the database
```
