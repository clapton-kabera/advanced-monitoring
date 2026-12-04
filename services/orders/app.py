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

app = Flask(__name__)

INVENTORY_URL = os.getenv("INVENTORY_URL", "http://inventory:5000")
PAYMENTS_URL = os.getenv("PAYMENTS_URL", "http://payments:5000")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://shop:shop@postgres:5432/shop")


def db_execute(sql, params=(), fetch=False):
    conn = psycopg2.connect(DATABASE_URL)
    try:
        with conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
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
        return jsonify({"error": "body must be {\"sku\": str, \"quantity\": int >= 1}"}), 400

    # 1. Reserve stock
    try:
        reserve = requests.post(
            f"{INVENTORY_URL}/reserve", json={"sku": sku, "quantity": quantity}, timeout=5
        )
    except requests.RequestException as exc:
        return jsonify({"error": "inventory unreachable", "detail": str(exc)}), 502
    if reserve.status_code != 200:
        return jsonify({"error": "reservation failed", "detail": safe_json(reserve)}), reserve.status_code

    amount_cents = reserve.json()["amount_cents"]

    # 2. Charge payment
    try:
        charge = requests.post(
            f"{PAYMENTS_URL}/charge", json={"amount_cents": amount_cents}, timeout=5
        )
        charge_ok = charge.status_code == 200
        charge_detail = safe_json(charge)
    except requests.RequestException as exc:
        charge_ok, charge_detail = False, {"error": str(exc)}

    if not charge_ok:
        # 3b. Compensate: give the stock back
        try:
            requests.post(
                f"{INVENTORY_URL}/release", json={"sku": sku, "quantity": quantity}, timeout=5
            )
        except requests.RequestException:
            pass  # in a real system this would go to a retry queue
        save_order(sku, quantity, amount_cents, "PAYMENT_FAILED")
        return jsonify({"error": "payment failed", "detail": charge_detail}), 502

    # 3a. Success
    save_order(sku, quantity, amount_cents, "PAID")
    return jsonify({
        "status": "PAID",
        "sku": sku,
        "quantity": quantity,
        "amount_cents": amount_cents,
        "transaction_id": charge_detail.get("transaction_id"),
    }), 201
