import datetime

import pytest

from endurance_hub.service import scale

FETCHED = "2026-12-24T01:00:00"


def test_reading_is_stored_and_owns_the_weight(store, ownership):
    store.apply_wellness_field("2026-12-24", "weight", 99.0, "garmin", FETCHED, ownership)

    result = scale.record_reading(
        store,
        ownership,
        {"weight_kg": 71.2, "body_fat_pct": 15.4, "measured_at": "2026-12-24T07:30:00"},
        fetched_at=FETCHED,
    )

    assert result["local_date"] == "2026-12-24"
    assert result["wellness"] == {"weight": 71.2, "bodyFat": 15.4}
    stored = store.get_wellness("2026-12-24")
    assert stored["weight"] == {"value": 71.2, "source": "ble", "fetched_at": FETCHED}
    row = store.conn.execute("SELECT source, weight_kg, body_fat_pct FROM body_composition").fetchone()
    assert (row["source"], row["weight_kg"], row["body_fat_pct"]) == ("ble", 71.2, 15.4)


def test_reading_without_timestamp_uses_now(store, ownership):
    result = scale.record_reading(store, ownership, {"weight_kg": 70.0}, fetched_at=FETCHED)
    assert result["local_date"] == datetime.date.today().isoformat()


def test_reading_with_broken_timestamp_falls_back(store, ownership):
    result = scale.record_reading(
        store, ownership, {"weight_kg": 70.0, "measured_at": "not-a-date"}, fetched_at=FETCHED
    )
    assert result["local_date"] == datetime.date.today().isoformat()


def test_reading_requires_a_weight(store, ownership):
    with pytest.raises(ValueError):
        scale.record_reading(store, ownership, {"body_fat_pct": 15.0}, fetched_at=FETCHED)


def test_manual_entry_still_wins_over_the_scale(store, ownership):
    store.apply_wellness_field("2026-12-24", "weight", 70.0, "manual", FETCHED, ownership)

    result = scale.record_reading(
        store, ownership, {"weight_kg": 71.2, "measured_at": "2026-12-24T07:30:00"}, fetched_at=FETCHED
    )

    assert result["wellness"] == {}
    assert store.get_wellness("2026-12-24")["weight"]["source"] == "manual"
