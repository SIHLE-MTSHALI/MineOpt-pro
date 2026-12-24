"""Structured observability, correlation IDs, redaction, and multi-worker Redis/in-process metrics."""

from __future__ import annotations

from contextvars import ContextVar
import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Optional
import uuid

logger = logging.getLogger("mineopt.observability")

correlation_id_var: ContextVar[str] = ContextVar("correlation_id", default="")

_SAFE_CORR_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_PROM_NAME_RE = re.compile(r"[^a-zA-Z0-9_:]")
_SECRET_KEY_PARTS = (
    "token",
    "password",
    "secret",
    "authorization",
    "cookie",
    "api_key",
    "apikey",
)
_SESSION_REF_KEYS = {"session_id", "invalidated_session", "refresh_token_jti"}

_METRICS_LOCK = threading.Lock()
_METRICS: Dict[str, int] = {}
_REDIS_METRICS_PREFIX = "mineopt:metrics"
_REDIS_METRICS_CLIENT: Any = None
_REDIS_METRICS_URL: str = ""
_REDIS_METRICS_NEXT_RETRY: float = 0.0


def _get_metrics_redis() -> Any:
    """Return Redis client for multi-worker metric aggregation with 30s retry cooldown."""
    global _REDIS_METRICS_CLIENT, _REDIS_METRICS_URL, _REDIS_METRICS_NEXT_RETRY
    url = os.environ.get("REDIS_URL", "").strip()
    if not url:
        _REDIS_METRICS_CLIENT = None
        return None
    now = time.monotonic()
    if url == _REDIS_METRICS_URL and _REDIS_METRICS_CLIENT is not None:
        return _REDIS_METRICS_CLIENT
    if url == _REDIS_METRICS_URL and now < _REDIS_METRICS_NEXT_RETRY:
        return None
    _REDIS_METRICS_URL = url
    try:
        import redis  # type: ignore[import-untyped]

        client = redis.from_url(url, socket_connect_timeout=0.3, socket_timeout=0.3)
        client.ping()
        _REDIS_METRICS_CLIENT = client
        _REDIS_METRICS_NEXT_RETRY = 0.0
    except Exception:
        _REDIS_METRICS_CLIENT = None
        _REDIS_METRICS_NEXT_RETRY = now + 30.0
    return _REDIS_METRICS_CLIENT


def set_correlation_id(cid: Optional[str] = None) -> str:
    """Set and return a validated correlation ID (generating UUID4 if absent/invalid)."""
    cleaned = (cid or "").strip()
    if cleaned and _SAFE_CORR_RE.match(cleaned):
        val = cleaned
    else:
        val = str(uuid.uuid4())
    correlation_id_var.set(val)
    return val


def get_correlation_id() -> str:
    """Return the active request correlation ID (empty string outside request scope)."""
    return correlation_id_var.get()


def increment_metric(name: str, amount: int = 1) -> int:
    """Thread-safely increment a metric counter (and aggregate in Redis when configured)."""
    delta = int(amount)
    with _METRICS_LOCK:
        next_val = _METRICS.get(name, 0) + delta
        _METRICS[name] = next_val
    r_client = _get_metrics_redis()
    if r_client is not None:
        try:
            return int(r_client.hincrby(_REDIS_METRICS_PREFIX, name, delta))
        except Exception:
            pass
    return next_val


def get_metrics_snapshot() -> Dict[str, int]:
    """Return merged multi-worker Redis snapshot (falling back cleanly to in-process dict)."""
    r_client = _get_metrics_redis()
    if r_client is not None:
        try:
            raw = r_client.hgetall(_REDIS_METRICS_PREFIX)
            if raw:
                return {
                    (k.decode("utf-8") if isinstance(k, bytes) else str(k)): int(v)
                    for k, v in raw.items()
                }
        except Exception:
            pass
    with _METRICS_LOCK:
        return dict(_METRICS)


def render_prometheus_metrics() -> str:
    """Render registered operational & security counters in Prometheus text exposition format."""
    snap = get_metrics_snapshot()
    lines = [
        "# HELP mineopt_event_total Aggregated operational and security event counters.",
        "# TYPE mineopt_event_total counter",
    ]
    for name in sorted(snap.keys()):
        safe_name = _PROM_NAME_RE.sub("_", name)
        lines.append(f'mineopt_{safe_name} {int(snap[name])}')
    return "\n".join(lines) + "\n"


def reset_metrics() -> None:
    """Clear in-process metric counters (intended for unit tests)."""
    with _METRICS_LOCK:
        _METRICS.clear()


def _hash_ref(value: Any) -> str:
    digest = hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:12]
    return f"sha256_ref:{digest}"


def redact_sensitive_fields(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Recursively redact secrets/tokens and hash raw session identifiers."""
    if not data or not isinstance(data, dict):
        return {}
    out: Dict[str, Any] = {}
    for k, v in data.items():
        key_l = str(k).lower()
        if key_l in _SESSION_REF_KEYS and v is not None:
            out[k] = _hash_ref(v)
        elif any(part in key_l for part in _SECRET_KEY_PARTS):
            out[k] = "[REDACTED]"
        elif isinstance(v, dict):
            out[k] = redact_sensitive_fields(v)
        elif isinstance(v, list):
            out[k] = [
                redact_sensitive_fields(item) if isinstance(item, dict) else item
                for item in v
            ]
        else:
            out[k] = v
    return out


def record_domain_event(
    event_type: str,
    *,
    site_id: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
    metric_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Emit a structured JSON observability event and optionally bump its metric."""
    if metric_name:
        increment_metric(metric_name)
    payload: Dict[str, Any] = {
        "event_type": event_type,
        "correlation_id": get_correlation_id() or None,
        "site_id": site_id,
        "details": redact_sensitive_fields(details),
    }
    logger.info(json.dumps(payload, default=str))
    return payload
