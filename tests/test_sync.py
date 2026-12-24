import datetime
import json

import pytest
from conftest import FakeGarmin, FakeIntervals, FakeXiaomi

from endurance_hub.sync import run_sync

CONFIG = {"sync": {"days": 2, "write_back": True}, "xiaomi": {"token": {}}}


def ts(date: str, hour: int = 8) -> int:
    return int(datetime.datetime.fromisoformat(f"{date}T{hour:02d}:00:00").timestamp())


def activity(source_id, start_utc, sport="cycling", duration=3600):
    return {
        "source_id": source_id,
        "start_utc": start_utc,
        "local_date": start_utc[:10],
        "sport": sport,
        "name": "ride",
        "duration_s": duration,
        "distance_m": 30000,
        "tss": 80,
        "raw": {},
    }


def test_garmin_field_wins_and_writes_back(store, ownership, today):
    garmin = FakeGarmin(metrics={"2026-12-24": {"readiness": 72, "respiration": 14.5}})
    intervals = FakeIntervals(days={"2026-12-24": {"readiness": 10, "restingHR": 48}})

    report = run_sync(
        CONFIG, store, ownership, garmin=garmin, intervals=intervals, today=today
    )

    stored = store.get_wellness("2026-12-24")
    assert stored["readiness"] == {"value": 72, "source": "garmin", "fetched_at": stored["readiness"]["fetched_at"]}
    assert stored["restingHR"]["value"] == 48
    assert stored["restingHR"]["source"] == "intervals"
    assert report["wellness"]["2026-12-24"]["readiness"]["source"] == "garmin"
    assert intervals.puts == [("2026-12-24", {"readiness": 72, "respiration": 14.5})]


def test_lower_priority_source_does_not_overwrite_owner(store, ownership, today):
    garmin = FakeGarmin(metrics={"2026-12-24": {"weight": 70.0}})
    run_sync(CONFIG, store, ownership, garmin=garmin, today=today)

    intervals = FakeIntervals(days={"2026-12-24": {"weight": 99.0}})
    run_sync(CONFIG, store, ownership, garmin=garmin, intervals=intervals, today=today)

    stored = store.get_wellness("2026-12-24")
    assert stored["weight"]["value"] == 70.0
    assert stored["weight"]["source"] == "garmin"


def test_xiaomi_weight_owns_and_pushes_to_garmin(store, ownership, today):
    xiaomi = FakeXiaomi(
        records=[
            {"Timestamp": ts("2026-12-24"), "Weight": 71.2, "BodyFat": 15.4},
            {"Timestamp": ts("2026-12-23"), "Weight": 71.5, "BodyFat": 15.6},
        ]
    )
    garmin = FakeGarmin(metrics={"2026-12-24": {"weight": 99.0}})

    report = run_sync(
        CONFIG, store, ownership, garmin=garmin, intervals=FakeIntervals(), xiaomi=xiaomi, today=today
    )

    stored = store.get_wellness("2026-12-24")
    assert stored["weight"]["value"] == 71.2
    assert stored["weight"]["source"] == "xiaomi"
    assert stored["bodyFat"]["value"] == 15.4
    assert len(garmin.pushed) == 2
    assert report["body_composition"]["stored"] == 2


def test_rerun_is_idempotent(store, ownership, today):
    xiaomi = FakeXiaomi(records=[{"Timestamp": ts("2026-12-24"), "Weight": 71.2}])
    garmin = FakeGarmin(
        metrics={"2026-12-24": {"readiness": 72}},
        activities=[activity("1", "2026-12-24T02:00:00")],
    )
    intervals = FakeIntervals(days={"2026-12-24": {"restingHR": 48}})

    run_sync(CONFIG, store, ownership, garmin=garmin, intervals=intervals, xiaomi=xiaomi, today=today)
    snapshot = _snapshot(store)

    run_sync(CONFIG, store, ownership, garmin=garmin, intervals=intervals, xiaomi=xiaomi, today=today)

    assert _snapshot(store) == snapshot
    assert len(garmin.pushed) == 1, "already-pushed weigh-ins must be skipped on rerun"


def test_single_failing_day_does_not_abort(store, ownership, today):
    garmin = FakeGarmin(
        metrics={"2026-12-24": {"readiness": 72}}, fail_dates={"2026-12-23"}
    )
    report = run_sync(CONFIG, store, ownership, garmin=garmin, today=today)

    assert store.get_wellness("2026-12-24")["readiness"]["value"] == 72
    assert [e["resource"] for e in report["errors"]] == ["wellness:2026-12-23"]
    state = store.get_sync_state("garmin", "wellness:2026-12-23")
    assert state["last_error"] and state["retry_count"] == 1


def test_failing_source_does_not_block_others(store, ownership, today):
    garmin = FakeGarmin(metrics={"2026-12-24": {"readiness": 72}})
    intervals = FakeIntervals(fail_wellness=True)

    report = run_sync(CONFIG, store, ownership, garmin=garmin, intervals=intervals, today=today)

    assert store.get_wellness("2026-12-24")["readiness"]["value"] == 72
    assert any(e["adapter"] == "intervals" and e["resource"] == "wellness" for e in report["errors"])


def test_dry_run_touches_nothing(store, ownership, today):
    garmin = FakeGarmin(metrics={"2026-12-24": {"readiness": 72}}, activities=[activity("1", "2026-12-24T02:00:00")])
    intervals = FakeIntervals()

    report = run_sync(
        CONFIG, store, ownership, garmin=garmin, intervals=intervals, today=today, dry_run=True
    )

    assert report["wellness"]["2026-12-24"]["readiness"]["value"] == 72
    assert report["write_back_preview"]["2026-12-24"]["intervals"] == ["readiness"]
    assert store.get_wellness("2026-12-24")["readiness"]["value"] is None
    assert intervals.puts == []
    assert store.conn.execute("SELECT COUNT(*) FROM activities").fetchone()[0] == 0
    assert store.all_sync_state() == [], "dry run must not record watermarks or errors"


def test_dry_run_does_not_refresh_the_token(store, ownership, today, tmp_path):
    config_path = tmp_path / "config.json"
    config_path.write_text('{"xiaomi": {"token": {"userId": "1"}}}', encoding="utf-8")
    xiaomi = FakeXiaomi(records=[], token={"userId": "2", "passToken": "new"})

    run_sync(
        CONFIG, store, ownership, xiaomi=xiaomi, today=today, dry_run=True, config_path=str(config_path)
    )

    assert '"userId": "1"' in config_path.read_text(encoding="utf-8")


def test_empty_scale_history_is_not_an_error(store, ownership, today):
    garmin = FakeGarmin()
    report = run_sync(
        CONFIG, store, ownership, garmin=garmin, xiaomi=FakeXiaomi(records=[]), today=today
    )

    assert report["body_composition"]["stored"] == 0
    assert garmin.pushed == []
    assert report["errors"] == []


def test_old_weigh_ins_are_stored_but_not_pushed(store, ownership, today):
    xiaomi = FakeXiaomi(
        records=[
            {"Timestamp": ts("2026-12-24"), "Weight": 71.2},
            {"Timestamp": ts("2026-10-20"), "Weight": 73.0},
        ]
    )
    garmin = FakeGarmin()

    report = run_sync(
        CONFIG, store, ownership, garmin=garmin, xiaomi=xiaomi, today=today
    )

    assert report["body_composition"]["stored"] == 2
    assert [r["weight_kg"] for r in garmin.pushed] == [71.2]


def test_watermark_is_not_advanced_when_a_day_fails(store, ownership, today):
    garmin = FakeGarmin(metrics={"2026-12-24": {"readiness": 72}}, fail_dates={"2026-12-23"})

    run_sync(CONFIG, store, ownership, garmin=garmin, today=today)

    assert store.get_sync_state("garmin", "wellness") is None
    assert store.get_sync_state("garmin", "wellness:2026-12-23")["last_error"]


def test_days_must_be_positive(store, ownership, today):
    for bad in (0, -1, True):
        with pytest.raises(ValueError):
            run_sync(CONFIG, store, ownership, days=bad, today=today)


def test_cross_source_duplicates_are_linked(store, ownership, today):
    garmin = FakeGarmin(activities=[activity("g1", "2026-12-24T02:00:00")])
    intervals = FakeIntervals(activities=[activity("i1", "2026-12-24T02:00:30")])

    report = run_sync(CONFIG, store, ownership, garmin=garmin, intervals=intervals, today=today)

    assert report["duplicates_linked"] == 1
    rows = store.conn.execute(
        "SELECT source, duplicate_of FROM activities ORDER BY source"
    ).fetchall()
    by_source = {row["source"]: row["duplicate_of"] for row in rows}
    assert by_source["garmin"] is None
    assert by_source["intervals"] is not None


def test_events_are_stored_read_only(store, ownership, today):
    intervals = FakeIntervals(
        events=[{"external_id": "e1", "local_date": "2026-12-26", "category": "WORKOUT", "sport": "Ride", "name": "tempo", "description": None, "payload": {}}]
    )

    report = run_sync(CONFIG, store, ownership, intervals=intervals, today=today)

    assert report["events"] == 1
    row = store.conn.execute("SELECT source, sync_status FROM events WHERE external_id='e1'").fetchone()
    assert (row["source"], row["sync_status"]) == ("intervals", "remote")


class FakeStrava:
    def __init__(self, records=None, changed=False):
        self.records = records or []
        self.token = {"access_token": "a", "refresh_token": "r", "expires_at": 1}
        self.token_changed = changed

    def activities(self, oldest, newest):
        return self.records


class FakeZwift:
    def __init__(self, records=None):
        self.records = records or []

    def activities(self, oldest, newest):
        return self.records


def test_strava_and_zwift_activities_are_stored_per_source(store, ownership, today):
    strava = FakeStrava(records=[activity("s1", "2026-12-24T02:00:00")])
    zwift = FakeZwift(records=[activity("z1", "2026-12-24T06:00:00")])

    report = run_sync(CONFIG, store, ownership, strava=strava, zwift=zwift, today=today)

    assert report["activities"] == {"strava": 1, "zwift": 1}
    sources = {row["source"] for row in store.conn.execute("SELECT source FROM activities")}
    assert sources == {"strava", "zwift"}


def test_refreshed_strava_token_is_written_back(store, ownership, today, tmp_path):
    config_path = tmp_path / "config.json"
    config_path.write_text('{"strava": {"client_id": "cid", "refresh_token": "old"}}', encoding="utf-8")
    strava = FakeStrava(records=[activity("s1", "2026-12-24T02:00:00")], changed=True)

    run_sync(
        CONFIG, store, ownership, strava=strava, today=today, config_path=str(config_path)
    )

    written = json.loads(config_path.read_text(encoding="utf-8"))
    assert written["strava"]["access_token"] == "a"
    assert written["strava"]["client_id"] == "cid"


def test_dry_run_does_not_write_the_strava_token(store, ownership, today, tmp_path):
    config_path = tmp_path / "config.json"
    config_path.write_text('{"strava": {"refresh_token": "old"}}', encoding="utf-8")
    strava = FakeStrava(records=[activity("s1", "2026-12-24T02:00:00")], changed=True)

    run_sync(
        CONFIG, store, ownership, strava=strava, today=today, dry_run=True, config_path=str(config_path)
    )

    assert json.loads(config_path.read_text(encoding="utf-8"))["strava"] == {"refresh_token": "old"}


def test_failing_extra_source_does_not_block_others(store, ownership, today):
    class Broken:
        def activities(self, oldest, newest):
            raise RuntimeError("strava down")

    garmin = FakeGarmin(activities=[activity("g1", "2026-12-24T02:00:00")])

    report = run_sync(CONFIG, store, ownership, garmin=garmin, strava=Broken(), today=today)

    assert report["activities"] == {"garmin": 1}
    assert [e["adapter"] for e in report["errors"]] == ["strava"]


def _snapshot(store):
    tables = ("wellness_daily", "field_provenance", "activities", "body_composition", "events")
    return {
        table: [tuple(row) for row in store.conn.execute(f"SELECT * FROM {table}")]
        for table in tables
    }
