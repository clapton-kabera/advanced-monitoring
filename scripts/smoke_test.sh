#!/usr/bin/env bash
# Exercises the happy path and the failure path of the shop.
# Usage: ./scripts/smoke_test.sh   (stack must be running)
set -euo pipefail

HOST=${HOST:-localhost}          # on ECS: HOST=<shop task public IP>
GW=${GW:-http://$HOST:8000}
PAY=${PAY:-http://$HOST:8003}

echo "== 1. Health checks"
if [ "$HOST" = "localhost" ]; then ports="8000 8001 8002 8003"; else ports="8000 8003"; fi  # ECS only exposes these two
for port in $ports; do
  curl -fsS "http://$HOST:${port}/health"; echo
done

echo "== 2. List products (gateway -> inventory -> postgres)"
curl -fsS "$GW/products"; echo

echo "== 3. Successful checkout (gateway -> orders -> inventory + payments + postgres)"
curl -sS -w '\nHTTP %{http_code}\n' -X POST "$GW/checkout" \
  -H 'Content-Type: application/json' -d '{"sku":"BOOK-001","quantity":2}'

echo "== 4. Bad input (expect 400)"
curl -sS -w '\nHTTP %{http_code}\n' -X POST "$GW/checkout" \
  -H 'Content-Type: application/json' -d '{"sku":"BOOK-001","quantity":0}'

echo "== 5. Unknown product (expect 404)"
curl -sS -w '\nHTTP %{http_code}\n' -X POST "$GW/checkout" \
  -H 'Content-Type: application/json' -d '{"sku":"NOPE-999","quantity":1}'

echo "== 6. Payment failure (force 100% failures, expect 502, stock released)"
curl -fsS -X POST "$PAY/admin/chaos" -H 'Content-Type: application/json' -d '{"failure_rate":1.0}'; echo
curl -sS -w '\nHTTP %{http_code}\n' -X POST "$GW/checkout" \
  -H 'Content-Type: application/json' -d '{"sku":"MUG-002","quantity":1}'

echo "== 7. Slow payments (500 ms, expect roughly 0.4-0.6 s instead of ~0.05 s)"
curl -fsS -X POST "$PAY/admin/chaos" -H 'Content-Type: application/json' -d '{"failure_rate":0,"latency_ms":500}'; echo
curl -sS -o /dev/null -w 'HTTP %{http_code} in %{time_total}s\n' -X POST "$GW/checkout" \
  -H 'Content-Type: application/json' -d '{"sku":"TEE-003","quantity":1}'

echo "== 8. Reset chaos to normal"
curl -fsS -X POST "$PAY/admin/chaos" -H 'Content-Type: application/json' -d '{"failure_rate":0,"latency_ms":50}'; echo

echo "== 9. Recent orders (expect PAID and PAYMENT_FAILED rows)"
if [ "$HOST" = "localhost" ]; then curl -fsS "http://localhost:8001/orders"; echo; else echo "(orders port not exposed on ECS - check Grafana/CloudWatch instead)"; fi
