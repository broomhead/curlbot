"""Club-local wall time for comparisons with naive calendar and store values."""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

CLUB_ZONE = ZoneInfo(os.environ.get("CLUB_TIMEZONE") or "America/Chicago")


def now_club() -> datetime:
    return datetime.now(CLUB_ZONE).replace(tzinfo=None)
