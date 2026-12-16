#!/bin/sh
# Container entrypoint for the Mini Banking Transaction Server.
#   1. Wait until PostgreSQL accepts TCP connections
#   2. Apply database migrations
#   3. Start Gunicorn
set -e

echo "[entrypoint] Waiting for database ${DB_HOST:-127.0.0.1}:${DB_PORT:-5432} ..."
python - <<'PY'
import os
import socket
import sys
import time

host = os.environ.get("DB_HOST", "127.0.0.1")
port = int(os.environ.get("DB_PORT", "5432"))
deadline = time.time() + int(os.environ.get("DB_WAIT_TIMEOUT", "180"))

while True:
    try:
        with socket.create_connection((host, port), timeout=2):
            print(f"[entrypoint] Database {host}:{port} is reachable", flush=True)
            break
    except OSError:
        if time.time() > deadline:
            print(f"[entrypoint] Timed out waiting for database {host}:{port}", file=sys.stderr, flush=True)
            sys.exit(1)
        time.sleep(2)
PY

echo "[entrypoint] Applying database migrations ..."
python manage.py migrate --noinput

echo "[entrypoint] Starting Gunicorn on 0.0.0.0:8000 (workers=${GUNICORN_WORKERS:-1}, threads=${GUNICORN_THREADS:-32})"
exec gunicorn banking_server.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers "${GUNICORN_WORKERS:-1}" \
    --worker-class gthread \
    --threads "${GUNICORN_THREADS:-32}" \
    --timeout "${GUNICORN_TIMEOUT:-60}" \
    --access-logfile - \
    --error-logfile -
