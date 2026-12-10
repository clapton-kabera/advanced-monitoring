"""
Steady synthetic traffic for the shop, so dashboards have data and alerts
have something to evaluate.

Mix per request:  80% checkout (valid SKU)   10% GET /products
                   5% checkout unknown SKU (-> 404, a CLIENT error)
                   5% checkout invalid body (-> 400, a CLIENT error)
The 4xx share is deliberate: it proves the error-rate alert ignores client errors.

Env:  TARGET (default http://gateway:8000)   RPS (default 5)
Run:  docker compose --profile load up -d loadgen
      python loadgen/loadgen.py   (from your laptop, with TARGET=http://localhost:8000)
"""
import os
import random
import threading
import time
from collections import Counter

import requests

TARGET = os.getenv("TARGET", "http://gateway:8000").rstrip("/")
RPS = float(os.getenv("RPS", "5"))
SKUS = ["BOOK-001", "MUG-002", "TEE-003"]

stats = Counter()
lock = threading.Lock()


def one_request(session: requests.Session):
    roll = random.random()
    try:
        if roll < 0.80:
            r = session.post(f"{TARGET}/checkout", json={"sku": random.choice(SKUS), "quantity": random.randint(1, 3)}, timeout=10)
        elif roll < 0.90:
            r = session.get(f"{TARGET}/products", timeout=10)
        elif roll < 0.95:
            r = session.post(f"{TARGET}/checkout", json={"sku": "NOPE-404", "quantity": 1}, timeout=10)
        else:
            r = session.post(f"{TARGET}/checkout", json={"sku": "BOOK-001", "quantity": 0}, timeout=10)
        key = f"{r.status_code // 100}xx"
    except requests.RequestException:
        key = "conn_error"
    with lock:
        stats[key] += 1




def main():
    print(f"loadgen: {RPS} req/s -> {TARGET}", flush=True)
    # Fire requests on a fixed schedule in short-lived threads, so a slow
    # backend does NOT reduce the request rate (it would hide latency problems).
    interval = 1.0 / RPS
    session = requests.Session()
    next_at = time.monotonic()
    last_report = time.monotonic()
    while True:
        threading.Thread(target=one_request, args=(session,), daemon=True).start()
        next_at += interval
        time.sleep(max(0.0, next_at - time.monotonic()))
        if time.monotonic() - last_report >= 10:
            with lock:
                snapshot = dict(stats)
                stats.clear()
            print(f"last 10s: {snapshot}", flush=True)
            last_report = time.monotonic()


if __name__ == "__main__":
    main()
