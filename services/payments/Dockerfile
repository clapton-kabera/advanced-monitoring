FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py .

# PORT is set per service (8000-8003) so all four can also run side by side
# in ONE ECS task, where containers share localhost.
ENV PORT=5000
EXPOSE 5000

# opentelemetry-instrument patches Flask/requests/psycopg2 before the app loads.
# One worker + threads: the OTel batch exporter thread is not fork-safe, and
# Prometheus metrics stay correct without multiprocess mode.
# No access log: gunicorn's is plain text with no trace_id; the app writes its
# own JSON request log (observability.py). `exec` makes gunicorn PID 1 so it
# receives SIGTERM from Docker/ECS and shuts down cleanly.
CMD ["sh", "-c", "exec opentelemetry-instrument gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 4 app:app"]
