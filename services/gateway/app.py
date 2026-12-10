"""
Gateway service - the only entry point users talk to.

Routes:
  GET  /health      -> liveness check
  GET  /products    -> proxies to inventory-service
  POST /checkout    -> proxies to orders-service

Tracing: zero-code (opentelemetry-instrument patches Flask + requests).
Logs + metrics: observability.py (JSON logs with trace_id, RED metrics, /metrics).
"""
import os

import requests
from flask import Flask, jsonify, request

from observability import instrument_app, setup_logging

log = setup_logging()
app = Flask(__name__)
instrument_app(app, log)

ORDERS_URL = os.getenv("ORDERS_URL", "http://orders:8001")
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory:8002")


def forward(resp: requests.Response):
    """Return a downstream response to the caller, keeping its status code."""
    try:
        body = resp.json()
    except ValueError:
        body = {"error": "non-JSON response from downstream", "raw": resp.text[:200]}
    return jsonify(body), resp.status_code


@app.get("/health")
def health():
    return {"status": "ok", "service": "gateway"}


@app.get("/products")
def products():
    try:
        resp = requests.get(f"{INVENTORY_URL}/products", timeout=5)
    except requests.RequestException as exc:
        log.error("inventory unreachable", extra={"error": str(exc)})
        return jsonify({"error": "inventory unreachable", "detail": str(exc)}), 502
    return forward(resp)


@app.post("/checkout")
def checkout():
    payload = request.get_json(silent=True) or {}
    try:
        resp = requests.post(f"{ORDERS_URL}/orders", json=payload, timeout=10)
    except requests.RequestException as exc:
        log.error("orders unreachable", extra={"error": str(exc)})
        return jsonify({"error": "orders unreachable", "detail": str(exc)}), 502
    return forward(resp)
