#!/usr/bin/env bash
# Switch the payments fault injection between named scenarios.
#   ./scripts/chaos.sh errors   # 20% of payments fail  -> HighErrorRate
#   ./scripts/chaos.sh slow     # ~450 ms provider latency -> HighLatencyP95
#   ./scripts/chaos.sh both
#   ./scripts/chaos.sh reset    # back to healthy
#   ./scripts/chaos.sh status
# PAY=http://<host>:8003 overrides the target (e.g. on ECS).
set -euo pipefail
PAY=${PAY:-http://localhost:8003}

set_chaos() {
  curl -fsS -X POST "$PAY/admin/chaos" -H 'Content-Type: application/json' -d "$1"; echo
}

case "${1:-status}" in
  errors) set_chaos '{"failure_rate":0.2,"latency_ms":50}' ;;
  slow)   set_chaos '{"failure_rate":0,"latency_ms":450}' ;;
  both)   set_chaos '{"failure_rate":0.2,"latency_ms":450}' ;;
  reset)  set_chaos '{"failure_rate":0,"latency_ms":50}' ;;
  status) curl -fsS "$PAY/admin/chaos"; echo ;;
  *) echo "usage: $0 errors|slow|both|reset|status" >&2; exit 1 ;;
esac
