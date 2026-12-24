"""Read-side queries over the unified store."""

import datetime

from ..store import WELLNESS_COLUMNS
from ..timeutil import date_range, parse_utc, utc_now_iso

TREND_FIELDS = ("ctl", "atl", "hrv", "restingHR", "weight")


def activities(store, oldest: str, newest: str, sport: str | None = None, limit: int = 50,
               include_duplicates: bool = False) -> list[dict]:
    sql = "SELECT * FROM activities WHERE local_date BETWEEN ? AND ?"
    params: list = [oldest, newest]
    if not include_duplicates:
        sql += " AND duplicate_of IS NULL"
    if sport:
        sql += " AND sport = ?"
        params.append(sport)
    sql += " ORDER BY start_utc DESC LIMIT ?"
    params.append(limit)
    return [dict(row) for row in store.conn.execute(sql, params)]


def events(store, oldest: str, newest: str, status: str | None = None) -> list[dict]:
    sql = "SELECT * FROM events WHERE local_date BETWEEN ? AND ?"
    params: list = [oldest, newest]
    if status:
        sql += " AND sync_status = ?"
        params.append(status)
    sql += " ORDER BY local_date"
    return [dict(row) for row in store.conn.execute(sql, params)]


def body_composition(store, oldest: str, newest: str) -> list[dict]:
    rows = store.conn.execute(
        "SELECT * FROM body_composition WHERE local_date BETWEEN ? AND ? ORDER BY ts_utc DESC",
        (oldest, newest),
    )
    return [dict(row) for row in rows]


def daily_snapshot(store, date: str) -> dict:
    return {
        "date": date,
        "wellness": store.get_wellness(date),
        "activities": activities(store, date, date),
        "events": events(store, date, date),
        "body_composition": body_composition(store, date, date),
    }


def wellness_range(store, oldest: str, newest: str, fields: list[str] | None = None) -> list[dict]:
    fields = fields or list(WELLNESS_COLUMNS)
    start = datetime.date.fromisoformat(oldest)
    end = datetime.date.fromisoformat(newest)
    days = (end - start).days + 1
    result = []
    for date in date_range(days, end):
        wellness = store.get_wellness(date)
        result.append({"date": date, "fields": {field: wellness[field] for field in fields}})
    return result


def trends(store, days: int = 42, today: datetime.date | None = None,
           fields: tuple[str, ...] = TREND_FIELDS) -> dict:
    dates = date_range(days, today)
    return {field: store.wellness_series(field, dates[0], dates[-1]) for field in fields}


def sources_health(store) -> list[dict]:
    return store.all_sync_state()


def freshness(store) -> dict:
    row = store.conn.execute("SELECT MAX(fetched_at) AS latest FROM field_provenance").fetchone()
    latest = row["latest"] if row else None
    lag_hours = None
    if latest:
        parsed = parse_utc(latest)
        now = parse_utc(utc_now_iso())
        if parsed and now:
            lag_hours = round((now - parsed).total_seconds() / 3600, 1)
    return {"latest_fetched_at": latest, "lag_hours": lag_hours}
