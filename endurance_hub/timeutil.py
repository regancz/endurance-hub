"""Time helpers shared by adapters, sync and the store."""

import datetime


def parse_utc(value):
    """Parse an ISO timestamp into a naive UTC datetime; None when unparseable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def iso_seconds(value):
    """Normalise an ISO timestamp to `YYYY-MM-DDTHH:MM:SS` in UTC."""
    dt = parse_utc(value)
    return dt.isoformat(timespec="seconds") if dt else None


def utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def date_range(days: int, today: datetime.date | None = None) -> list[str]:
    today = today or datetime.date.today()
    return [(today - datetime.timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
