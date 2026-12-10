"""
Orders service - orchestrates a checkout.

Routes:
  GET  /health
  POST /orders   body: {"sku": "BOOK-001", "quantity": 1}
  GET  /orders   -> last 20 orders (handy for checking the DB)

Flow of POST /orders:
  1. inventory-service  POST /reserve   (reserve stock, get price)
  2. payments-service   POST /charge    (charge the customer)
  3a. success -> save order as PAID in Postgres, return 201
  3b. payment failed -> inventory-service POST /release (undo the reservation),
      save order as PAYMENT_FAILED, return 502
"""
import os

import psycopg2
import psycopg2.extras
import requests
from flask import Flask, jsonify, request
from prometheus_client import Counter

from observability import instrument_app, setup_logging

log = setup_logging()
app = Flask(__name__)
instrument_app(app, log)

# Custom business metric: RED metrics say "requests fail"; this says
# "we are losing ORDERS" - the thing the business actually cares about.
ORDERS = Counter("shop_orders_total", "Checkout outcomes.", ["status"])

INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory:8002")
PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://payments:8003")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://shop:shop@postgres:5432/shop")


def db_execute(sql, params=(), fetch=False):
    # cursor_factory is passed to connect(), NOT to cursor(): the psycopg2
    # instrumentation wraps cursors created by the connection's default factory,
    # and conn.cursor(cursor_factory=...) bypasses it -> no DB spans (Iteration 2 bug).
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if fetch else None
    finally:
        conn.close()


def save_order(sku, quantity, amount_cents, status):
    db_execute(
        "INSERT INTO orders (sku, quantity, amount_cents, status) VALUES (%s, %s, %s, %s)",
        (sku, quantity, amount_cents, status),
    )


def safe_json(resp):
    try:
        return resp.json()
    except ValueError:
        return {"raw": resp.text[:200]}


@app.get("/health")
def health():
    return {"status": "ok", "service": "orders"}


@app.get("/orders")
def list_orders():
    rows = db_execute(
        "SELECT id, sku, quantity, amount_cents, status, created_at "
        "FROM orders ORDER BY id DESC LIMIT 20",
        fetch=True,
    )
    return jsonify(rows)


@app.post("/orders")
def create_order():
    data = request.get_json(silent=True) or {}
    sku = data.get("sku")
    try:
        quantity = int(data.get("quantity", 1))
    except (TypeError, ValueError):
        quantity = 0
    if not sku or quantity < 1:
        log.warning("invalid order request", extra={"body": data})
        return jsonify({"error": "body must be {\"sku\": str, \"quantity\": int >= 1}"}), 400

    log.info("checkout started", extra={"sku": sku, "quantity": quantity})

    # 1. Reserve stock
    try:
        reserve = requests.post(
            f"{INVENTORY_URL}/reserve", json={"sku": sku, "quantity": quantity}, timeout=5
        )
    except requests.RequestException as exc:
        log.error("inventory unreachable", extra={"sku": sku, "error": str(exc)})
        return jsonify({"error": "inventory unreachable", "detail": str(exc)}), 502
    if reserve.status_code != 200:
        ORDERS.labels(status="RESERVATION_FAILED").inc()
        log.warning(
            "stock reservation failed",
            extra={"sku": sku, "quantity": quantity, "downstream_status": reserve.status_code},
        )
        return jsonify({"error": "reservation failed", "detail": safe_json(reserve)}), reserve.status_code

    amount_cents = reserve.json()["amount_cents"]

    # 2. Charge payment
    try:
        charge = requests.post(
            f"{PAYMENTS_URL}/charge", json={"amount_cents": amount_cents}, timeout=5
        )
        charge_ok = charge.status_code == 200
        charge_status = charge.status_code
        charge_detail = safe_json(charge)
    except requests.RequestException as exc:
        charge_ok, charge_status, charge_detail = False, None, {"error": str(exc)}

    if not charge_ok:
        # 3b. Compensate: give the stock back
        released = True
        try:
            requests.post(
                f"{INVENTORY_URL}/release", json={"sku": sku, "quantity": quantity}, timeout=5
            )
        except requests.RequestException:
            released = False  # in a real system this would go to a retry queue
        save_order(sku, quantity, amount_cents, "PAYMENT_FAILED")
        ORDERS.labels(status="PAYMENT_FAILED").inc()
        log.error(
            "payment failed",
            extra={
                "sku": sku,
                "quantity": quantity,
                "amount_cents": amount_cents,
                "downstream_status": charge_status,
                "downstream_error": charge_detail.get("error"),
                "stock_released": released,
                "order_status": "PAYMENT_FAILED",
            },
        )
        return jsonify({"error": "payment failed", "detail": charge_detail}), 502

    # 3a. Success
    save_order(sku, quantity, amount_cents, "PAID")
    ORDERS.labels(status="PAID").inc()
    log.info(
        "order paid",
        extra={
            "sku": sku,
            "quantity": quantity,
            "amount_cents": amount_cents,
            "transaction_id": charge_detail.get("transaction_id"),
            "order_status": "PAID",
        },
    )
    return jsonify({
        "status": "PAID",
        "sku": sku,
        "quantity": quantity,
        "amount_cents": amount_cents,
        "transaction_id": charge_detail.get("transaction_id"),
    }), 201
