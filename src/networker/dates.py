"""Date parsing and timestamp helpers."""

from __future__ import annotations

from datetime import datetime

DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S UTC",
    "%Y/%m/%d %H:%M:%S UTC",
    "%d %b %Y",
    "%m/%d/%y, %I:%M %p",
)


def parse_date(value: str) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def month_bucket(dt: datetime | None) -> str:
    if dt is None:
        return "Unknown"
    return dt.strftime("%Y-%m")


def max_timestamp(a: str, b: str) -> str:
    if not a:
        return b
    if not b:
        return a
    return max(a, b)


def utc_now_text() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
