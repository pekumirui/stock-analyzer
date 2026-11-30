#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/home/stock/stock-analyzer}"
cd "$APP_DIR"
if [[ -x "$APP_DIR/.venv/bin/python3" ]]; then
  PY="$APP_DIR/.venv/bin/python3"
elif [[ -x "$APP_DIR/.venv/bin/python" ]]; then
  PY="$APP_DIR/.venv/bin/python"
else
  echo "venv python missing" >&2
  exit 1
fi
WORKERS="$("$PY" "$APP_DIR/deploy/uvicorn_workers.py")"
echo "uvicorn workers=${WORKERS}"
HEALTHCHECK_TIMEOUT=10
if [[ -x "$APP_DIR/.venv/bin/uvicorn" ]]; then
  exec "$APP_DIR/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8000 \
    --workers "$WORKERS" --timeout-worker-healthcheck "$HEALTHCHECK_TIMEOUT" \
    --log-config deploy/uvicorn-log.json
fi
exec "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 \
  --workers "$WORKERS" --timeout-worker-healthcheck "$HEALTHCHECK_TIMEOUT" \
  --log-config deploy/uvicorn-log.json
