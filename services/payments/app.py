"""
Payments service - a fake payment provider with built-in fault injection.

Routes:
  GET  /health
  POST /charge         body: {"amount_cents": int}
  GET  /admin/chaos    -> show current fault settings
  POST /admin/chaos    body: {"failure_rate": 0.0-1.0, "latency_ms": int}

The /admin/chaos route is a TEST ROUTE. It lets you inject errors and
latency at runtime so you can trigger alerts and find the cause in traces.
The project brief asks you to remove test routes at the end; that happens
in the final iteration.
"""
import os
import random
import threading
import time
import uuid

from flask import Flask, jsonify, request
from prometheus_client import Counter, Gauge, Histogram
from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from observability import instrument_app, setup_logging

log = setup_logging()
app = Flask(__name__)
instrument_app(app, log)

tracer = trace.get_tracer(__name__)

# Custom metrics for the external dependency. When the whole checkout is slow,
# these answer "is it US or the PROVIDER?" without opening a single trace.
PROVIDER_REQUESTS = Counter(
    "payment_provider_requests_total", "Calls to the payment provider.", ["outcome"]
)
PROVIDER_DURATION = Histogram(
    "payment_provider_duration_seconds",
    "Time spent waiting on the payment provider.",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 2.0),
)
# TEST-ONLY: current chaos settings as gauges, so dashboards show exactly when
# faults were switched on. Remove together with /admin/chaos at the end.
CHAOS_FAILURE_RATE = Gauge("payment_chaos_failure_rate", "Injected failure rate (0-1).")
CHAOS_LATENCY = Gauge("payment_chaos_latency_seconds", "Injected base latency.")

_lock = threading.Lock()
CHAOS = {
    "failure_rate": float(os.getenv("PAYMENT_FAILURE_RATE", "0")),
    "latency_ms": int(os.getenv("PAYMENT_LATENCY_MS", "50")),
}


def _publish_chaos():
    CHAOS_FAILURE_RATE.set(CHAOS["failure_rate"])
    CHAOS_LATENCY.set(CHAOS["latency_ms"] / 1000)


_publish_chaos()


@app.get("/health")
def health():
    return {"status": "ok", "service": "payments"}


@app.post("/charge")
def charge():
    data = request.get_json(silent=True) or {}
    amount = data.get("amount_cents")
    if not isinstance(amount, int) or amount <= 0:
        return jsonify({"error": "amount_cents must be a positive integer"}), 400

    with _lock:
        failure_rate = CHAOS["failure_rate"]
        latency_ms = CHAOS["latency_ms"]

    # Manual span around the "external provider call". The auto-instrumented
    # POST /charge span says THAT the request was slow or failed; this child
    # span and its attributes say WHERE the time went and WHY it failed.
    with tracer.start_as_current_span("payment_provider.charge") as span:
        span.set_attribute("payment.amount_cents", amount)
        span.set_attribute("payment.provider", "fakepay")
        span.set_attribute("chaos.latency_ms", latency_ms)
        span.set_attribute("chaos.failure_rate", failure_rate)

        # Simulated provider latency: base +/- 20% jitter.
        started = time.perf_counter()
        time.sleep(latency_ms * random.uniform(0.8, 1.2) / 1000)
        PROVIDER_DURATION.observe(time.perf_counter() - started)

        if random.random() < failure_rate:
            PROVIDER_REQUESTS.labels(outcome="declined").inc()
            span.set_status(Status(StatusCode.ERROR, "provider unavailable"))
            span.set_attribute("payment.outcome", "declined")
            log.error(
                "payment provider unavailable",
                extra={
                    "amount_cents": amount,
                    "provider": "fakepay",
                    "chaos_failure_rate": failure_rate,
                    "chaos_latency_ms": latency_ms,
                },
            )
            return jsonify({"error": "payment provider unavailable"}), 503

        PROVIDER_REQUESTS.labels(outcome="approved").inc()
        transaction_id = str(uuid.uuid4())
        span.set_attribute("payment.outcome", "approved")
        span.set_attribute("payment.transaction_id", transaction_id)

    log.info("payment approved", extra={"amount_cents": amount, "transaction_id": transaction_id})
    return jsonify({
        "status": "approved",
        "amount_cents": amount,
        "transaction_id": transaction_id,
    })


@app.get("/admin/chaos")
def get_chaos():
    with _lock:
        return jsonify(CHAOS)


@app.post("/admin/chaos")
def set_chaos():
    data = request.get_json(silent=True) or {}
    with _lock:
        if "failure_rate" in data:
            CHAOS["failure_rate"] = max(0.0, min(1.0, float(data["failure_rate"])))
        if "latency_ms" in data:
            CHAOS["latency_ms"] = max(0, int(data["latency_ms"]))
        _publish_chaos()
        current = dict(CHAOS)
    # Chaos changes are logged at WARNING so they show up when you search for
    # "what changed right before the incident?" - a real root-cause clue.
    log.warning("chaos settings changed", extra={"chaos": current})
    return jsonify(current)
