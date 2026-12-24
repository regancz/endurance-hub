import datetime

from endurance_hub.mcp_tools import get_activities, get_daily_snapshot, get_wellness_range
from endurance_hub.service import query

FETCHED = "2026-12-24T00:00:00"


def activity(source_id, start_utc, sport="cycling", duration=3600):
    return {
        "source_id": source_id, "start_utc": start_utc, "local_date": start_utc[:10],
        "sport": sport, "name": "ride", "duration_s": duration, "distance_m": 30000,
        "tss": 80, "raw": {},
    }


def test_daily_snapshot_shape(store, ownership):
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership)
    store.upsert_activity(activity("1", "2026-12-24T02:00:00"), "garmin", FETCHED)
    store.upsert_event(
        {"external_id": "eh-1", "local_date": "2026-12-24", "category": "WORKOUT", "sport": "Ride", "name": "tempo", "payload": {}},
        "local", FETCHED,
    )

    snapshot = query.daily_snapshot(store, "2026-12-24")
    assert snapshot["date"] == "2026-12-24"
    assert snapshot["wellness"]["hrv"] == {"value": 48, "source": "intervals", "fetched_at": FETCHED}
    assert [a["source_id"] for a in snapshot["activities"]] == ["1"]
    assert [e["external_id"] for e in snapshot["events"]] == ["eh-1"]


def test_activities_hide_duplicates_and_filter_sport(store, ownership):
    store.upsert_activity(activity("g1", "2026-12-24T02:00:00"), "garmin", FETCHED)
    store.upsert_activity(activity("i1", "2026-12-24T02:00:30"), "intervals", FETCHED)
    store.upsert_activity(activity("g2", "2026-12-24T06:00:00", sport="running"), "garmin", FETCHED)
    store.link_duplicates(ownership)

    visible = query.activities(store, "2026-12-24", "2026-12-24")
    assert {a["source_id"] for a in visible} == {"g1", "g2"}
    assert len(query.activities(store, "2026-12-24", "2026-12-24", include_duplicates=True)) == 3
    assert [a["sport"] for a in query.activities(store, "2026-12-24", "2026-12-24", sport="running")] == ["running"]


def test_wellness_range_and_trends(store, ownership):
    for date, value in (("2026-12-23", 51), ("2026-12-24", 48)):
        store.apply_wellness_field(date, "hrv", value, "intervals", FETCHED, ownership)

    days = query.wellness_range(store, "2026-12-23", "2026-12-24", ["hrv"])
    assert [d["date"] for d in days] == ["2026-12-23", "2026-12-24"]
    assert days[0]["fields"]["hrv"]["value"] == 51

    trends = query.trends(store, days=2, today=datetime.date(2026, 12, 24), fields=("hrv",))
    assert [row["value"] for row in trends["hrv"]] == [51, 48]


def test_freshness_reports_lag(store, ownership):
    assert query.freshness(store) == {"latest_fetched_at": None, "lag_hours": None}
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", "2026-12-24T00:00:00", ownership)
    fresh = query.freshness(store)
    assert fresh["latest_fetched_at"] == "2026-12-24T00:00:00"
    assert fresh["lag_hours"] is not None and fresh["lag_hours"] >= 0


def test_sources_health_exposes_sync_state(store):
    store.record_sync("garmin", "wellness", watermark="2026-12-24")
    store.record_sync("intervals", "wellness", error="boom")
    rows = {r["adapter"]: r for r in query.sources_health(store)}
    assert rows["garmin"]["last_error"] is None
    assert rows["intervals"]["last_error"] == "boom"


def test_mcp_tools_are_read_only_and_complete(store, ownership):
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership)
    store.upsert_activity(activity("1", "2026-12-24T02:00:00"), "garmin", FETCHED)
    before = store.conn.execute("SELECT COUNT(*) FROM wellness_daily").fetchone()[0]

    snapshot = get_daily_snapshot(store, "2026-12-24")
    assert set(snapshot) == {"snapshot", "recovery", "freshness"}
    assert snapshot["recovery"]["level"] in {"green", "yellow", "red", "unknown"}

    assert get_wellness_range(store, "2026-12-23", "2026-12-24", ["hrv"])["range"] == ["2026-12-23", "2026-12-24"]
    assert len(get_activities(store, "2026-12-24", "2026-12-24")["activities"]) == 1

    after = store.conn.execute("SELECT COUNT(*) FROM wellness_daily").fetchone()[0]
    assert before == after
