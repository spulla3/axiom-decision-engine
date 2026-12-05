"""Small shared helpers (time, hashing, formatting, math)."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def short_hash(text: str, n: int = 12) -> str:
    return text[:n]


def sigmoid(x: float) -> float:
    # Numerically stable logistic.
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def safe_float(value, default=None):
    try:
        if value is None or isinstance(value, bool):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def fmt_money(value) -> str:
    v = safe_float(value)
    if v is None:
        return "n/a"
    return "${:,.0f}".format(v)


def fmt_value(value, spec: dict) -> str:
    if value is None:
        return "missing"
    fmt = spec.get("format")
    if fmt == "money":
        return fmt_money(value)
    if fmt == "percent":
        return "{:.0f}%".format(float(value))
    if fmt == "ratio":
        return "{:.2f}".format(float(value))
    if fmt == "score":
        return "{:.0f}".format(float(value))
    if fmt == "count":
        return "{:.0f}".format(float(value))
    if fmt == "months":
        return "{:.0f} mo".format(float(value))
    if fmt == "bool":
        return "Yes" if value else "No"
    if fmt == "text":
        return str(value).replace("_", " ")
    return str(value)


def values_match(a, b, tolerance: float = 0.0) -> bool:
    """Compare two claim values with a relative tolerance for numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    fa, fb = safe_float(a), safe_float(b)
    if fa is not None and fb is not None:
        if tolerance <= 0:
            return abs(fa - fb) < 1e-9
        scale = max(abs(fa), abs(fb), 1e-9)
        return abs(fa - fb) / scale <= tolerance
    return str(a).strip().lower() == str(b).strip().lower()
