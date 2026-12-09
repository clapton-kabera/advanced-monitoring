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

from opentelemetry import trace
from opentelemetry.propagate import extract, inject

app = Flask(__name__)
tracer = trace.get_tracer(__name__)

_lock = threading.Lock()
CHAOS = {
    "failure_rate": float(os.getenv("PAYMENT_FAILURE_RATE", "0")),
    "latency_ms": int(os.getenv("PAYMENT_LATENCY_MS", "50")),
}


@app.get("/health")
def health():
    return {"status": "ok", "service": "payments"}


@app.post("/charge")
def charge():
    ctx = extract(request.headers)
    data = request.get_json(silent=True) or {}
    amount = data.get("amount_cents")

    with tracer.start_as_current_span("payment-charge", context=ctx):
        if not isinstance(amount, int) or amount <= 0:
            return jsonify({"error": "amount_cents must be a positive integer"}), 400

        with _lock:
            failure_rate = CHAOS["failure_rate"]
            latency_ms = CHAOS["latency_ms"]

        # Simulated call to an external provider: base latency +/- 20% jitter.
        time.sleep(latency_ms * random.uniform(0.8, 1.2) / 1000)

        if random.random() < failure_rate:
            return jsonify({"error": "payment provider unavailable"}), 503

        return jsonify({
            "status": "approved",
            "amount_cents": amount,
            "transaction_id": str(uuid.uuid4()),
        })


@app.get("/admin/chaos")
def get_chaos():
    ctx = extract(request.headers)

    with tracer.start_as_current_span("payment-get-chaos", context=ctx):
        with _lock:
            return jsonify(CHAOS)


@app.post("/admin/chaos")
def set_chaos():
    ctx = extract(request.headers)
    data = request.get_json(silent=True) or {}

    with tracer.start_as_current_span("payment-create-chaos", context=ctx):
        with _lock:
            if "failure_rate" in data:
                CHAOS["failure_rate"] = max(0.0, min(1.0, float(data["failure_rate"])))
            if "latency_ms" in data:
                CHAOS["latency_ms"] = max(0, int(data["latency_ms"]))
            return jsonify(CHAOS)
