"""
Inventory service - owns product stock in Postgres.

Routes:
  GET  /health
  GET  /products
  POST /reserve   body: {"sku": str, "quantity": int}  -> decrements stock, returns price
  POST /release   body: {"sku": str, "quantity": int}  -> gives stock back (compensation)

Each route does real SQL so database spans show up in traces later.
"""
import os

import psycopg2
import psycopg2.extras
from flask import Flask, jsonify, request

from opentelemetry import trace
from opentelemetry.propagate import extract, inject

app = Flask(__name__)
tracer = trace.get_tracer(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://shop:shop@postgres:5432/shop")


def db_execute(sql, params=(), fetch=False):
    conn = psycopg2.connect(DATABASE_URL)
    try:
        with conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return cur.fetchall() if fetch else None
    finally:
        conn.close()


def parse_body():
    data = request.get_json(silent=True) or {}
    sku = data.get("sku")
    try:
        quantity = int(data.get("quantity", 1))
    except (TypeError, ValueError):
        quantity = 0
    return sku, quantity


@app.get("/health")
def health():
    return {"status": "ok", "service": "inventory"}


@app.get("/products")
def products():
    ctx = extract(request.headers)

    with tracer.start_as_current_span("inventory-get-products", context=ctx):
        rows = db_execute(
            "SELECT sku, name, price_cents, stock FROM products ORDER BY sku", fetch=True
        )
        return jsonify(rows)


@app.post("/reserve")
def reserve():
    ctx = extract(request.headers)
    sku, quantity = parse_body()

    if not sku or quantity < 1:
        return jsonify({"error": "invalid sku or quantity"}), 400

    # Atomic: only decrement if enough stock is left.
    with tracer.start_as_current_span("inventory-reserve", context=ctx):
        rows = db_execute(
            "UPDATE products SET stock = stock - %s "
            "WHERE sku = %s AND stock >= %s "
            "RETURNING price_cents, stock",
            (quantity, sku, quantity),
            fetch=True,
        )
        if not rows:
            exists = db_execute("SELECT 1 FROM products WHERE sku = %s", (sku,), fetch=True)
            if not exists:
                return jsonify({"error": f"unknown sku {sku}"}), 404
            return jsonify({"error": "insufficient stock"}), 409

        row = rows[0]
        return jsonify({
            "sku": sku,
            "quantity": quantity,
            "amount_cents": row["price_cents"] * quantity,
            "stock_left": row["stock"],
        })


@app.post("/release")
def release():
    ctx = extract(request.headers)
    sku, quantity = parse_body()

    with tracer.start_as_current_span("inventory-release", context=ctx):
        if not sku or quantity < 1:
            return jsonify({"error": "invalid sku or quantity"}), 400
        db_execute("UPDATE products SET stock = stock + %s WHERE sku = %s", (quantity, sku))
        return jsonify({"released": quantity, "sku": sku})
