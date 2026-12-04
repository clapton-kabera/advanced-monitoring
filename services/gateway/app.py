"""
Gateway service - the only entry point users talk to.

Routes:
  GET  /health      -> liveness check
  GET  /products    -> proxies to inventory-service
  POST /checkout    -> proxies to orders-service

Every request that comes in here fans out to other services over HTTP,
which is what will make a multi-service trace in Jaeger later.
"""
import os

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

ORDERS_URL = os.getenv("ORDERS_URL", "http://orders:5000")
INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory:5000")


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
        return jsonify({"error": "inventory unreachable", "detail": str(exc)}), 502
    return forward(resp)


@app.post("/checkout")
def checkout():
    payload = request.get_json(silent=True) or {}
    try:
        resp = requests.post(f"{ORDERS_URL}/orders", json=payload, timeout=10)
    except requests.RequestException as exc:
        return jsonify({"error": "orders unreachable", "detail": str(exc)}), 502
    return forward(resp)
