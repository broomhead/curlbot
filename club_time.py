"""The club's wall clock — the one place "now" and "today" come from.

Everything the bot reads (calendar events, league draws, rink feeds) and stores is
naive club-local wall time, so the only thing daylight saving can get wrong is the
bot's own idea of the current time. Take it from a real time zone, never a fixed UTC
offset (an hour out for half the year), and never from the host clock: containers
run on UTC, where "today" becomes tomorrow in the middle of the club's evening.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time as clock_time
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.environ.get("CLUB_TIMEZONE") or "America/Chicago")


def now() -> datetime:
    """Current club-local time, naive to match event, draw and stored datetimes."""
    return datetime.now(TZ).replace(tzinfo=None)


def today() -> date:
    return now().date()


def midnight(day: datetime) -> datetime:
    """The start of `day`. Bounds are built from calendar dates, so a day is
    [midnight, next midnight) whether it lasts 23, 24 or 25 hours."""
    return datetime.combine(day.date(), clock_time.min)
