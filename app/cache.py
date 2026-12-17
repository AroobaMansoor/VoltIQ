"""API response cache (optimisation).

Dashboard queries only change when the ETL loads new data, so their results are
cached in memory and keyed by (endpoint, parameters, latest successful ETL run id).
A new ETL run changes the run id, which automatically invalidates every entry —
the cache can never serve stale warehouse data. Entries also expire after a TTL.
"""
from __future__ import annotations

import functools
import threading
import time
from collections import OrderedDict

from .db import fetch_one

TTL_SECONDS = 600
MAX_ENTRIES = 500
_store: "OrderedDict[str, tuple[float, object]]" = OrderedDict()
_lock = threading.Lock()
stats = {"hits": 0, "misses": 0}
enabled = {"on": True}


def _version() -> str:
    r = fetch_one("SELECT MAX(Run_ID) AS r FROM etl_run_log WHERE Status='SUCCESS'")
    return str(r.get("r"))


def clear() -> None:
    with _lock:
        _store.clear()


def cached(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not enabled["on"]:
            return fn(*args, **kwargs)
        key = f"{fn.__module__}.{fn.__name__}|{_version()}|{args!r}|{sorted((k, repr(v)) for k, v in kwargs.items())}"
        now = time.time()
        with _lock:
            hit = _store.get(key)
            if hit and now - hit[0] < TTL_SECONDS:
                _store.move_to_end(key)
                stats["hits"] += 1
                return hit[1]
        value = fn(*args, **kwargs)
        with _lock:
            stats["misses"] += 1
            _store[key] = (now, value)
            while len(_store) > MAX_ENTRIES:
                _store.popitem(last=False)
        return value
    return wrapper


def info() -> dict:
    total = stats["hits"] + stats["misses"]
    return {**stats, "entries": len(_store), "hit_rate_pct": round(100 * stats["hits"] / total, 1) if total else None,
            "ttl_seconds": TTL_SECONDS}
