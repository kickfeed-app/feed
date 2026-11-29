"""Zeit-Helfer. Intern immer UTC, angezeigt in deutscher Zeit."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    value = value.strip()
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        dt = datetime.fromisoformat(value)
    except ValueError:
        dt = parsedate_to_datetime(value)    # RSS-Format "Sun, 29 Nov 2026 10:02:26 GMT"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def berlin_short(dt: datetime) -> str:
    """z. B. 'Sa 18:30'"""
    local = dt.astimezone(BERLIN)
    return f"{WEEKDAYS[local.weekday()]} {local:%H:%M}"


def berlin_date(dt: datetime) -> str:
    local = dt.astimezone(BERLIN)
    return f"{local:%d.%m.}"
