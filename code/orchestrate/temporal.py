"""Temporal helpers used to enforce the ``as_of`` evidence cutoff."""
from __future__ import annotations

from datetime import date
from typing import Iterable, Optional, TypeVar

T = TypeVar("T")


def parse_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        y, m, d = value.strip()[:10].split("-")
        return date(int(y), int(m), int(d))
    except (ValueError, AttributeError):
        return None


def on_or_before(value: Optional[str], as_of: Optional[str]) -> bool:
    a, b = parse_date(value), parse_date(as_of)
    if a is None or b is None:
        return False
    return a <= b


def after(value: Optional[str], as_of: Optional[str]) -> bool:
    a, b = parse_date(value), parse_date(as_of)
    if a is None or b is None:
        return False
    return a > b


def latest_by(rows: Iterable[T], key, as_of: str) -> Optional[T]:
    """Return the row with the maximum date (<= as_of) produced by ``key``."""
    best = None
    best_d = None
    for row in rows:
        d = parse_date(key(row))
        if d is None or d > parse_date(as_of):
            continue
        if best_d is None or d > best_d:
            best, best_d = row, d
    return best
