#!/bin/sh
set -eu

if [ -n "${REDIS_PASSWORD:-}" ] && [ -n "${REDIS_URL:-}" ]; then
  REDIS_URL="$(python -c '
import os, urllib.parse
url = os.environ["REDIS_URL"]
pw = os.environ["REDIS_PASSWORD"]
parts = urllib.parse.urlsplit(url)
if parts.scheme in ("redis", "rediss") and parts.password is None and parts.hostname:
    user = urllib.parse.quote(parts.username, safe="") if parts.username else ""
    qpw = urllib.parse.quote(pw, safe="")
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    port = f":{parts.port}" if parts.port is not None else ""
    netloc = f"{user}:{qpw}@{host}{port}"
    print(urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)))
else:
    print(url)
')"
  export REDIS_URL
fi

if [ "${RUN_MIGRATIONS_ON_STARTUP:-true}" = "true" ]; then
  python -m app.cli migrate --with-lock
fi

# Prevent multi-worker Uvicorn lifespans from re-running migrations concurrently
export RUN_MIGRATIONS_ON_STARTUP=false

if [ "$#" -gt 0 ]; then
  exec "$@"
else
  exec uvicorn app.main:app --host 0.0.0.0 --port 8000
fi
