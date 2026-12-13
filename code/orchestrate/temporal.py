"""Temporal helpers used to enforce the ``as_of`` evidence cutoff."""
from __future__ import annotations

import re
from datetime import date, datetime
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


def parse_flexible_date(value: Optional[str], default_year: int | None = None) -> Optional[date]:
    """Parse ISO or a human deadline, optionally filling a missing year."""
    parsed = parse_date(value)
    if parsed is not None:
        return parsed
    if not value:
        return None
    text = " ".join(value.strip().replace(",", " ").split())
    for pattern in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    if default_year is not None:
        for pattern in ("%d %B", "%d %b", "%B %d", "%b %d"):
            try:
                parsed = datetime.strptime(text, pattern).date()
                return parsed.replace(year=default_year)
            except ValueError:
                continue
    return None


_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December"
    r"|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)"
)
_DATE_TEXT = (
    rf"(?:\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}\s+{_MONTH}(?:\s+\d{{4}})?|"
    rf"{_MONTH}\s+\d{{1,2}}(?:,?\s+\d{{4}})?)"
)
_RESULT_DEADLINE = re.compile(
    rf"(?:settled\s+result|result|readout|review|settle|settled|report|decision)"
    rf"[^.!?\n]{{0,80}}?\b(?:by|on|before)\b\s*(?:the\s+)?(?P<date>{_DATE_TEXT})",
    re.IGNORECASE,
)
_TRAILING_DEADLINE = re.compile(
    rf"\b(?:by|before)\b\s*(?:the\s+)?(?P<date>{_DATE_TEXT})\s+"
    rf"(?:readout|review|result|deadline)",
    re.IGNORECASE,
)
_START_DEADLINE = re.compile(
    rf"(?:start|launch|begin|run|set\s+up|book)\b[^.!?\n]{{0,50}}?\b(?:before|by|on)\b"
    rf"\s*(?:the\s+)?(?P<date>{_DATE_TEXT})",
    re.IGNORECASE,
)


def find_test_deadline(question: str) -> tuple[Optional[str], Optional[str]]:
    """Return ``(date_text, kind)`` where kind is result or start."""
    for pattern in (_TRAILING_DEADLINE, _RESULT_DEADLINE):
        match = pattern.search(question or "")
        if match:
            return match.group("date").strip(), "result"
    match = _START_DEADLINE.search(question or "")
    if match:
        return match.group("date").strip(), "start"
    return None, None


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
