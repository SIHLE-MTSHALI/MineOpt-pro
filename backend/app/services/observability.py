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
from typing import Any, Dict, Optional, Tuple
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
_FLUSH_LOCK = threading.Lock()
_METRICS: Dict[str, int] = {}
_PENDING_REDIS_DELTAS: Dict[str, int] = {}
_INFLIGHT_BATCH: Optional[Tuple[str, Dict[str, int]]] = None
_REDIS_IDEMPOTENT_FLUSH_TTL_S = 3600
_REDIS_IDEMPOTENT_FLUSH_LUA = """
-- KEYS[1] = metrics hash key, KEYS[2] = applied batch marker key
-- ARGV[1] = ttl_seconds, ARGV[2..n] = alternating field, delta
if redis.call('EXISTS', KEYS[2]) == 1 then
  return 0
end
redis.call('SET', KEYS[2], '1', 'EX', tonumber(ARGV[1]))
for i = 2, #ARGV, 2 do
  redis.call('HINCRBY', KEYS[1], ARGV[i], tonumber(ARGV[i + 1]))
end
return 1
""".strip()
_REDIS_METRICS_PREFIX = "mineopt:metrics"
_REDIS_METRICS_CLIENT: Any = None
_REDIS_METRICS_URL: str = ""
_REDIS_METRICS_NEXT_RETRY: float = 0.0


def _get_metrics_redis() -> Any:
    """Return Redis client for multi-worker metric aggregation with thread-safe 30s retry cooldown (DEL-F01)."""
    global _REDIS_METRICS_CLIENT, _REDIS_METRICS_URL, _REDIS_METRICS_NEXT_RETRY
    url = os.environ.get("REDIS_URL", "").strip()
    with _METRICS_LOCK:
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
        with _METRICS_LOCK:
            _REDIS_METRICS_CLIENT = client
            _REDIS_METRICS_NEXT_RETRY = 0.0
        return client
    except Exception:
        with _METRICS_LOCK:
            _REDIS_METRICS_CLIENT = None
            _REDIS_METRICS_NEXT_RETRY = time.monotonic() + 30.0
        return None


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


def _flush_pending_redis_deltas(r_client: Any) -> bool:
    """Idempotently flush buffered outage deltas using Redis Lua + persistent batch ID (DEL-F01)."""
    global _INFLIGHT_BATCH
    with _FLUSH_LOCK:
        # Retry any prior timed-out/failed batch with its EXACT same batch_id first.
        for _ in range(2):
            with _METRICS_LOCK:
                if _INFLIGHT_BATCH is None:
                    if not _PENDING_REDIS_DELTAS:
                        return True
                    claimed = {k: v for k, v in _PENDING_REDIS_DELTAS.items() if v != 0}
                    _PENDING_REDIS_DELTAS.clear()
                    if not claimed:
                        return True
                    batch_id = uuid.uuid4().hex
                    _INFLIGHT_BATCH = (batch_id, claimed)
                else:
                    batch_id, claimed = _INFLIGHT_BATCH

            if hasattr(r_client, "eval"):
                flat_args: list[Any] = [_REDIS_IDEMPOTENT_FLUSH_TTL_S]
                for k, v in claimed.items():
                    flat_args.append(k)
                    flat_args.append(int(v))
                try:
                    r_client.eval(
                        _REDIS_IDEMPOTENT_FLUSH_LUA,
                        2,
                        _REDIS_METRICS_PREFIX,
                        f"{_REDIS_METRICS_PREFIX}:applied:{batch_id}",
                        *flat_args,
                    )
                except Exception:
                    # Preserve _INFLIGHT_BATCH with the exact same batch_id for idempotent retry.
                    return False
                with _METRICS_LOCK:
                    _INFLIGHT_BATCH = None
                continue

            # Legacy fallback for minimal mocks lacking Redis Lua .eval support.
            items = list(claimed.items())
            for idx, (k, v) in enumerate(items):
                if v == 0:
                    continue
                try:
                    r_client.hincrby(_REDIS_METRICS_PREFIX, k, v)
                except Exception:
                    with _METRICS_LOCK:
                        _INFLIGHT_BATCH = None
                        for rem_k, rem_v in items[idx:]:
                            if rem_v != 0:
                                _PENDING_REDIS_DELTAS[rem_k] = _PENDING_REDIS_DELTAS.get(rem_k, 0) + rem_v
                    return False
            with _METRICS_LOCK:
                _INFLIGHT_BATCH = None
        return True


def _mark_redis_metrics_down() -> None:
    """Reset Redis metrics client and apply 30s retry cooldown under lock."""
    global _REDIS_METRICS_CLIENT, _REDIS_METRICS_NEXT_RETRY
    with _METRICS_LOCK:
        _REDIS_METRICS_CLIENT = None
        _REDIS_METRICS_NEXT_RETRY = time.monotonic() + 30.0


def increment_metric(name: str, amount: int = 1) -> int:
    """Thread-safely increment a metric counter via idempotent Lua flush (SIX-24)."""
    delta = int(amount)
    with _METRICS_LOCK:
        next_val = _METRICS.get(name, 0) + delta
        _METRICS[name] = next_val
    redis_configured = bool(os.environ.get("REDIS_URL", "").strip())
    r_client = _get_metrics_redis()
    if r_client is not None:
        if delta != 0:
            with _METRICS_LOCK:
                _PENDING_REDIS_DELTAS[name] = _PENDING_REDIS_DELTAS.get(name, 0) + delta
        if not _flush_pending_redis_deltas(r_client):
            _mark_redis_metrics_down()
        return next_val
    if redis_configured and delta != 0:
        with _METRICS_LOCK:
            _PENDING_REDIS_DELTAS[name] = _PENDING_REDIS_DELTAS.get(name, 0) + delta
    return next_val


def get_metrics_snapshot() -> Dict[str, int]:
    """Return merged multi-worker Redis snapshot without double-counting ambiguous inflights (SIX-24)."""
    r_client = _get_metrics_redis()
    if r_client is not None:
        flushed = _flush_pending_redis_deltas(r_client)
        if not flushed:
            _mark_redis_metrics_down()
            with _METRICS_LOCK:
                return dict(_METRICS)
        try:
            raw = r_client.hgetall(_REDIS_METRICS_PREFIX) or {}
            merged = {
                (k.decode("utf-8") if isinstance(k, bytes) else str(k)): int(v)
                for k, v in raw.items()
            }
            with _METRICS_LOCK:
                for k, v in _PENDING_REDIS_DELTAS.items():
                    if v != 0:
                        merged[k] = merged.get(k, 0) + v
            return merged
        except Exception:
            _mark_redis_metrics_down()
    with _METRICS_LOCK:
        return dict(_METRICS)


def render_prometheus_metrics() -> str:
    """Render registered operational & security counters with valid per-metric # TYPE headers (DEL-F01)."""
    snap = get_metrics_snapshot()
    if not snap:
        return "# No metrics recorded yet.\n"
    lines = []
    for name in sorted(snap.keys()):
        safe_name = _PROM_NAME_RE.sub("_", name)
        metric_id = f"mineopt_{safe_name}"
        lines.append(f"# HELP {metric_id} Operational counter for {safe_name}.")
        lines.append(f"# TYPE {metric_id} counter")
        lines.append(f"{metric_id} {int(snap[name])}")
    return "\n".join(lines) + "\n"


def reset_metrics() -> None:
    """Clear in-process counters, pending Redis deltas, marker keys, and Redis metrics hash (for tests)."""
    global _INFLIGHT_BATCH
    with _FLUSH_LOCK:
        with _METRICS_LOCK:
            _METRICS.clear()
            _PENDING_REDIS_DELTAS.clear()
            _INFLIGHT_BATCH = None
        r_client = _get_metrics_redis()
        if r_client is not None:
            try:
                r_client.delete(_REDIS_METRICS_PREFIX)
                marker_pattern = f"{_REDIS_METRICS_PREFIX}:applied:*"
                if hasattr(r_client, "scan_iter"):
                    marker_keys = list(r_client.scan_iter(match=marker_pattern))
                    if marker_keys:
                        r_client.delete(*marker_keys)
                elif hasattr(r_client, "keys"):
                    marker_keys = list(r_client.keys(marker_pattern))
                    if marker_keys:
                        r_client.delete(*marker_keys)
            except Exception:
                pass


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
