"""
Shared observability setup for every service: logs + metrics.
(Traces need no code here: `opentelemetry-instrument` in the Dockerfile
patches Flask, requests and psycopg2 at startup.)

LOGS    - one JSON object per line on stdout, with trace_id/span_id:
            {"timestamp": "...", "level": "ERROR", "logger": "orders",
             "message": "payment failed", "service": "orders",
             "trace_id": "4bf92f35...", "span_id": "00f067aa...", "sku": "MUG-002"}
          Shipping is outside the app: Alloy -> Loki locally,
          the awslogs driver -> CloudWatch on ECS.

METRICS - RED metrics on GET /metrics for Prometheus:
            http_requests_total{method, route, status}          Rate + Errors
            http_request_duration_seconds{method, route}        Duration (histogram)
          Latency observations carry a trace_id EXEMPLAR, so Grafana can jump
          from a dot on the latency graph straight to that request's trace.
          CPU and memory come for free from prometheus_client's process
          collector: process_cpu_seconds_total, process_resident_memory_bytes.

This file is identical in every service (each Docker build context is its
own folder, so it is copied rather than shared).
"""
import logging
import os
import sys
import time

from flask import Flask, Response, g, request
from opentelemetry import trace
from prometheus_client import REGISTRY, Counter, Histogram
from prometheus_client.exposition import choose_encoder
from pythonjsonlogger.json import JsonFormatter

SERVICE_NAME = os.getenv("OTEL_SERVICE_NAME", "unknown-service")

# Machine traffic on a timer (health checks, Prometheus scrapes). Excluded from
# the request log and from RED metrics so it doesn't dilute rates or bury logs.
# (Also excluded from traces via OTEL_PYTHON_FLASK_EXCLUDED_URLS in compose.)
QUIET_PATHS = {"/health", "/metrics"}


# --------------------------------------------------------------------------- #
# Trace context helpers
# --------------------------------------------------------------------------- #
def current_trace_ids():
    """(trace_id, span_id) of the active span as lowercase hex, or (None, None).

    The SDK stores IDs as ints; Jaeger, Loki and CloudWatch show them as
    zero-padded hex (32 / 16 chars). Formatting them the same way everywhere is
    what makes copy-paste searches between tools work.
    """
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return None, None
    return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #
class TraceContextFilter(logging.Filter):
    """Adds service, trace_id and span_id to every record reaching the handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.service = SERVICE_NAME
        record.trace_id, record.span_id = current_trace_ids()
        return True


def setup_logging() -> logging.Logger:
    """Configure the root logger once and return this service's logger."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        JsonFormatter(
            "%(levelname)s %(name)s %(message)s",
            rename_fields={"levelname": "level", "name": "logger"},
            timestamp=True,  # ISO-8601 UTC "timestamp" field
        )
    )
    # Filter on the HANDLER: handler filters see records from every logger
    # (ours and libraries'), logger filters only see that logger's own calls.
    handler.addFilter(TraceContextFilter())

    root = logging.getLogger()
    root.handlers = [handler]  # exactly one handler -> no duplicate lines
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())

    # gunicorn's worker messages go through the same JSON handler.
    gunicorn_error = logging.getLogger("gunicorn.error")
    gunicorn_error.handlers = [handler]
    gunicorn_error.propagate = False

    return logging.getLogger(SERVICE_NAME)


# --------------------------------------------------------------------------- #
# RED metrics
# --------------------------------------------------------------------------- #
# No "service" label here: Prometheus adds it from the scrape config, so the
# app doesn't need to know what it is called in each environment.
HTTP_REQUESTS = Counter(
    "http_requests_total",
    "HTTP requests handled, by method, route template and status code.",
    ["method", "route", "status"],
)

# Bucket edges include 0.3 exactly, so "p95 > 300 ms" is measured at a real
# boundary rather than interpolated between 0.25 and 0.5.
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds, by method and route template.",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 2.0, 5.0),
)


def _route_label() -> str:
    # The route TEMPLATE (e.g. /orders), never the raw path: raw paths with IDs
    # in them would create a new time series per ID (cardinality explosion).
    return request.url_rule.rule if request.url_rule else "unmatched"


# --------------------------------------------------------------------------- #
# Wiring into Flask
# --------------------------------------------------------------------------- #
def instrument_app(app: Flask, logger: logging.Logger) -> None:
    """Add /metrics, RED metrics and a JSON request log to a Flask app."""

    @app.get("/metrics")
    def metrics():
        # Prometheus asks for OpenMetrics format; only that format can carry
        # exemplars. choose_encoder picks the format from the Accept header.
        encoder, content_type = choose_encoder(request.headers.get("Accept"))
        return Response(encoder(REGISTRY), headers={"Content-Type": content_type})

    @app.before_request
    def _start_timer():
        g.request_start = time.perf_counter()

    @app.after_request
    def _record_request(response):
        # after_request runs inside the request's server span, so the
        # trace context is still available here.
        if request.path in QUIET_PATHS:
            return response

        duration = time.perf_counter() - g.get("request_start", time.perf_counter())
        route, method, status = _route_label(), request.method, response.status_code
        trace_id, _ = current_trace_ids()

        HTTP_REQUESTS.labels(method=method, route=route, status=str(status)).inc()
        HTTP_DURATION.labels(method=method, route=route).observe(
            duration, exemplar={"trace_id": trace_id} if trace_id else None
        )

        # Replaces gunicorn's plain-text access log (which has no trace_id).
        level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
        logger.log(
            level,
            "request completed",
            extra={
                "http_method": method,
                "http_route": route,
                "http_status": status,
                "duration_ms": round(duration * 1000, 1),
            },
        )
        return response
