"""PostgreSQL integration test.

Skipped unless a real server is provided:

    ENDURANCE_HUB_TEST_DSN=postgresql://user:pw@host/db pytest tests/test_postgres_integration.py

It truncates the tables it uses, so point it at a scratch database.
"""

import datetime
import os

import pytest

from conftest import FakeGarmin, FakeIntervals, FakeXiaomi
from endurance_hub import write_tools
from endurance_hub.ownership import Ownership
from endurance_hub.service import plan as plan_service
from endurance_hub.service import query, race, recovery
from endurance_hub.store import Store
from endurance_hub.sync import run_sync

DSN = os.environ.get("ENDURANCE_HUB_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="set ENDURANCE_HUB_TEST_DSN to run")

TODAY = datetime.date(2026, 12, 24)
FETCHED = "2026-12-24T01:00:00"
CONFIG = {"sync": {"days": 2, "write_back": True}, "xiaomi": {"token": {}}}


@pytest.fixture
def pg_store():
    store = Store(DSN)
    for table in ("field_provenance", "wellness_daily", "activities", "body_composition", "events", "sync_state"):
        store.conn.execute(f"TRUNCATE TABLE {table}")
    store.commit()
    yield store
    store.close()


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


def test_sync_and_reads_on_postgres(pg_store, ownership):
    garmin = FakeGarmin(
        metrics={"2026-12-24": {"readiness": 72, "hrv": 44, "restingHR": 52, "sleepSecs": 22000}},
        activities=[activity("g1", "2026-12-24T02:00:00")],
    )
    intervals = FakeIntervals(
        days={"2026-12-24": {"ctl": 60, "atl": 66}},
        activities=[activity("i1", "2026-12-24T02:00:30")],
        events=[{"external_id": "e1", "local_date": "2026-12-24", "category": "WORKOUT", "sport": "Ride", "name": "tempo", "payload": {}}],
    )
    xiaomi = FakeXiaomi(records=[{"Timestamp": 1798060800, "Weight": 71.2, "BodyFat": 15.4}])

    report = run_sync(
        CONFIG, pg_store, ownership, garmin=garmin, intervals=intervals, xiaomi=xiaomi, today=TODAY
    )

    assert report["errors"] == []
    assert report["activities"] == {"garmin": 1, "intervals": 1}
    assert report["duplicates_linked"] == 1

    wellness = pg_store.get_wellness("2026-12-24")
    assert wellness["hrv"]["value"] == 44
    assert wellness["hrv"]["source"] == "garmin"
    assert wellness["ctl"]["value"] == 60
    assert wellness["weight"]["value"] == 71.2
    assert wellness["weight"]["source"] == "xiaomi"

    assert [row["value"] for row in pg_store.wellness_series("hrv", "2026-12-23", "2026-12-24")] == [44]
    assert len(query.activities(pg_store, "2026-12-24", "2026-12-24")) == 1
    assert len(query.activities(pg_store, "2026-12-24", "2026-12-24", include_duplicates=True)) == 2
    assert [event["external_id"] for event in query.events(pg_store, "2026-12-24", "2026-12-24")] == ["e1"]
    assert query.freshness(pg_store)["latest_fetched_at"]
    assert len(query.body_composition(pg_store, "2026-12-24", "2026-12-24")) == 1

    verdict = recovery.assess(pg_store, "2026-12-24")
    assert verdict["level"] in {"green", "yellow", "red", "unknown"}

    readiness = race.assess_race(
        pg_store, event_date="2027-03-01", distance_m=100_000, sport="cycling", today=TODAY
    )
    assert 0 <= readiness["score"] <= 100

    state = pg_store.get_sync_state("garmin", "wellness")
    assert state["watermark"] == "2026-12-24"


def test_plan_and_write_tools_on_postgres(pg_store, ownership):
    pg_store.apply_wellness_field("2026-12-24", "ctl", 50, "intervals", FETCHED, ownership)

    proposed = write_tools.propose_plan(
        pg_store,
        event_date="2027-01-05",
        distance_m=100_000,
        sport="cycling",
        weekly_hours=8,
        start_date="2026-12-24",
    )
    assert proposed["saved_drafts"] == len(proposed["sessions"])
    assert plan_service.latest_ctl(pg_store) == 50

    drafts = query.events(pg_store, "2026-12-24", "2027-01-05", status="draft")
    assert len(drafts) == proposed["saved_drafts"]

    intervals = FakeIntervals()
    report = write_tools.commit_plan(pg_store, intervals, "2026-12-24", "2027-01-05")
    assert report["errors"] == []
    assert len(report["pushed"]) == proposed["saved_drafts"]
    assert len(intervals.upserts) == 1
    assert query.events(pg_store, "2026-12-24", "2027-01-05", status="draft") == []

    logged = write_tools.log_wellness(pg_store, ownership, "2026-12-24", {"weight": 70.5, "bogus": 1})
    assert logged["written"] == {"weight": 70.5}
    assert logged["skipped"] == ["bogus"]

    external_id = report["pushed"][0]
    removed = write_tools.delete_event(pg_store, intervals, external_id)
    assert removed["deleted"] is True


def test_idempotent_rerun_on_postgres(pg_store, ownership):
    garmin = FakeGarmin(metrics={"2026-12-24": {"hrv": 44}}, activities=[activity("g1", "2026-12-24T02:00:00")])

    def count_activities():
        row = pg_store.conn.execute("SELECT COUNT(*) AS n FROM activities").fetchone()
        return row["n"]

    run_sync(CONFIG, pg_store, ownership, garmin=garmin, today=TODAY)
    first = count_activities()
    run_sync(CONFIG, pg_store, ownership, garmin=garmin, today=TODAY)
    second = count_activities()

    assert first == second == 1
