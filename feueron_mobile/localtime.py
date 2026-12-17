"""Today's date and the time where the fire departments are (Germany), whatever the server's zone.

Containers usually run in UTC: between midnight and 01:00/02:00 German time the report's
default date, ages and "still valid" would be a day off."""
from __future__ import annotations

import datetime as dt

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        _ZONE: dt.tzinfo | None = ZoneInfo("Europe/Berlin")
    except ZoneInfoNotFoundError:  # no time zone data in the image
        _ZONE = None
except ImportError:  # pragma: no cover - zoneinfo is in the standard library since 3.9
    _ZONE = None

_CET, _CEST = dt.timedelta(hours=1), dt.timedelta(hours=2)


def _last_sunday(year: int, month: int) -> dt.date:
    last = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
    return last - dt.timedelta(days=(last.weekday() + 1) % 7)


def _offset(utc: dt.datetime) -> dt.timedelta:
    """Germany's offset by the EU rule: summer time from the last Sunday of March to the last
    Sunday of October, switching at 01:00 UTC."""
    start = dt.datetime.combine(_last_sunday(utc.year, 3), dt.time(1), dt.UTC)
    end = dt.datetime.combine(_last_sunday(utc.year, 10), dt.time(1), dt.UTC)
    return _CEST if start <= utc < end else _CET


def now(utc: dt.datetime | None = None) -> dt.datetime:
    """The current local time in Germany (naive)."""
    utc = utc or dt.datetime.now(dt.UTC)
    if _ZONE is not None:
        return utc.astimezone(_ZONE).replace(tzinfo=None)
    return (utc + _offset(utc)).replace(tzinfo=None)


def today(utc: dt.datetime | None = None) -> dt.date:
    """Today's date in Germany."""
    return now(utc).date()


def de_date(d: dt.date) -> str:
    """A date as feueron writes it ("24.12.2026")."""
    return d.strftime("%d.%m.%Y")


def de_time(t: dt.datetime) -> str:
    """A time as feueron writes it ("19:30")."""
    return t.strftime("%H:%M")
