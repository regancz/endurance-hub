import datetime

import pytest

from endurance_hub.service import race
from endurance_hub.timeutil import utc_now_iso

TODAY = datetime.date(2026, 12, 24)
EVENT = "2027-03-01"
FETCHED = utc_now_iso()


def seed_activity(store, source_id, date, distance_m, sport="cycling"):
    store.upsert_activity(
        {
            "source_id": source_id,
            "start_utc": f"{date}T02:00:00",
            "local_date": date,
            "sport": sport,
            "name": "session",
            "duration_s": 3600,
            "distance_m": distance_m,
            "raw": {},
        },
        "garmin",
        FETCHED,
    )


def seed_weeks(store, weeks=8, per_week=3, distance_m=30_000, sport="cycling"):
    """Seed sessions on Mon/Wed/Fri of the last `weeks` completed ISO weeks."""
    monday = TODAY - datetime.timedelta(days=TODAY.weekday())
    for week in range(1, weeks + 1):
        week_monday = monday - datetime.timedelta(days=7 * week)
        for index in range(per_week):
            date = (week_monday + datetime.timedelta(days=index * 2)).isoformat()
            seed_activity(store, f"{sport}-{week}-{index}", date, distance_m, sport)


def seed_ctl(store, ownership, ctl):
    store.apply_wellness_field(TODAY.isoformat(), "ctl", ctl, "intervals", FETCHED, ownership)


def assess(store, **kwargs):
    params = {"event_date": EVENT, "distance_m": 100_000, "sport": "cycling", "today": TODAY}
    params.update(kwargs)
    return race.assess_race(store, **params)


def test_fully_prepared_athlete(store, ownership):
    seed_weeks(store)
    seed_activity(store, "long", TODAY.isoformat(), 85_000)
    seed_ctl(store, ownership, 70)

    report = assess(store)

    assert report["score"] == 100
    assert report["level"] == "ready"
    assert report["gaps"] == []
    assert [component["score"] for component in report["components"]] == [1.0, 1.0, 1.0, 1.0]


def test_nothing_recorded_is_behind(store):
    report = assess(store)

    assert report["score"] == 0
    assert report["level"] == "behind"
    assert len(report["gaps"]) == 4
    assert any("没有 cycling 记录" in note for note in report["notes"])


def test_fitness_is_scored_against_the_distance(store, ownership):
    seed_weeks(store)
    seed_activity(store, "long", TODAY.isoformat(), 85_000)
    seed_ctl(store, ownership, race.target_ctl(100_000) / 2)

    report = assess(store)
    fitness = next(c for c in report["components"] if c["name"] == "fitness")

    assert fitness["score"] == pytest.approx(0.5, abs=0.01)
    assert any("CTL" in gap for gap in report["gaps"])


def test_current_week_is_excluded_from_consistency(store, ownership):
    seed_weeks(store)
    for index in range(3):
        seed_activity(store, f"current-{index}", TODAY.isoformat(), 10_000)

    report = assess(store)
    consistency = next(c for c in report["components"] if c["name"] == "consistency")

    assert consistency["target"] == 8
    assert consistency["score"] == 1.0, "an in-progress week must not cost consistency"


def test_only_the_target_sport_counts(store, ownership):
    seed_weeks(store, sport="running")
    seed_ctl(store, ownership, 70)

    report = assess(store)

    coverage = next(c for c in report["components"] if c["name"] == "coverage")
    assert coverage["value"] == 0
    assert coverage["score"] == 0


def test_taper_window_is_flagged(store, ownership):
    seed_weeks(store)
    seed_ctl(store, ownership, 70)
    event = (TODAY + datetime.timedelta(days=14)).isoformat()

    report = assess(store, event_date=event)

    assert any("taper" in note for note in report["notes"])


def test_invalid_events_are_rejected(store):
    with pytest.raises(race.RaceError):
        assess(store, event_date=TODAY.isoformat())
    with pytest.raises(race.RaceError):
        assess(store, distance_m=0)
    with pytest.raises(race.RaceError):
        assess(store, sport="")
    with pytest.raises(race.RaceError):
        assess(store, event_date="not-a-date")


def test_target_ctl_is_bounded():
    assert race.target_ctl(1_000) == 35.0
    assert race.target_ctl(400_000) == 90.0
    assert race.target_ctl(100_000) == pytest.approx(65.0)
