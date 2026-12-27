#!/bin/sh
set -eu

if [ "${RUN_MIGRATIONS_ON_STARTUP:-true}" = "true" ]; then
  python -m app.cli migrate --with-lock
fi

exec uvicorn app.main:app --host 0.0.0.0 --port 8000
