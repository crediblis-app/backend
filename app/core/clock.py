"""Local dates in APP_TIMEZONE (Africa/Lagos by default).

Timestamps are stored in UTC. "Today", day boundaries and daily reports use local time.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.config import settings


def as_utc(value: datetime) -> datetime:
    """Treat a naive datetime as UTC (SQLite returns naive values; Postgres doesn't)."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def local_tz() -> ZoneInfo:
    return ZoneInfo(settings.app_timezone)


def local_today() -> date:
    return datetime.now(local_tz()).date()


def local_date(moment: datetime) -> date:
    aware = moment if moment.tzinfo else moment.replace(tzinfo=UTC)  # SQLite returns naive UTC
    return aware.astimezone(local_tz()).date()


def day_bounds_utc(first: date, last: date) -> tuple[datetime, datetime]:
    """[start of `first`, start of the day after `last`) in local time, as UTC datetimes."""
    tz = local_tz()
    start = datetime.combine(first, time.min, tzinfo=tz)
    end = datetime.combine(last + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)
