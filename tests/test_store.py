import pytest

from endurance_hub.store import Store

FETCHED = "2026-12-24T00:00:00"


def test_apply_field_records_provenance(store, ownership):
    assert store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership) is True
    entry = store.get_wellness("2026-12-24")["hrv"]
    assert entry == {"value": 48, "source": "intervals", "fetched_at": FETCHED}


def test_owner_overwrites_and_loser_is_rejected(store, ownership):
    store.apply_wellness_field("2026-12-24", "weight", 70.0, "garmin", FETCHED, ownership)
    assert store.apply_wellness_field("2026-12-24", "weight", 71.0, "xiaomi", FETCHED, ownership) is True
    assert store.apply_wellness_field("2026-12-24", "weight", 99.0, "garmin", FETCHED, ownership) is False
    assert store.get_wellness("2026-12-24")["weight"]["value"] == 71.0


def test_peek_does_not_write(store, ownership):
    assert store.peek_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership) is True
    assert store.get_wellness("2026-12-24")["hrv"]["value"] is None


def test_unknown_field_raises(store, ownership):
    with pytest.raises(KeyError):
        store.apply_wellness_field("2026-12-24", "nope", 1, "garmin", FETCHED, ownership)


def test_upsert_activity_is_idempotent(store):
    record = {
        "source_id": "1", "start_utc": "2026-12-24T02:00:00", "local_date": "2026-12-24",
        "sport": "cycling", "name": "ride", "duration_s": 3600, "raw": {"a": 1},
    }
    store.upsert_activity(record, "garmin", FETCHED)
    store.upsert_activity({**record, "name": "renamed"}, "garmin", FETCHED)
    rows = store.conn.execute("SELECT name FROM activities").fetchall()
    assert [row["name"] for row in rows] == ["renamed"]


def test_link_duplicates_keeps_highest_priority_source(store, ownership):
    base = {"sport": "cycling", "duration_s": 3600, "raw": {}}
    store.upsert_activity({**base, "source_id": "g1", "start_utc": "2026-12-24T02:00:00", "local_date": "2026-12-24"}, "garmin", FETCHED)
    store.upsert_activity({**base, "source_id": "i1", "start_utc": "2026-12-24T02:01:00", "local_date": "2026-12-24"}, "intervals", FETCHED)
    store.upsert_activity({**base, "source_id": "g2", "start_utc": "2026-12-24T06:00:00", "local_date": "2026-12-24"}, "garmin", FETCHED)

    assert store.link_duplicates(ownership) == 1
    rows = {r["source_id"]: r["duplicate_of"] for r in store.conn.execute("SELECT source_id, duplicate_of FROM activities")}
    assert rows["g1"] is None and rows["g2"] is None
    assert rows["i1"] is not None


def test_link_duplicates_respects_duration_tolerance(store, ownership):
    base = {"sport": "cycling", "local_date": "2026-12-24", "raw": {}}
    store.upsert_activity({**base, "source_id": "g1", "start_utc": "2026-12-24T02:00:00", "duration_s": 3600}, "garmin", FETCHED)
    store.upsert_activity({**base, "source_id": "i1", "start_utc": "2026-12-24T02:00:30", "duration_s": 7200}, "intervals", FETCHED)

    assert store.link_duplicates(ownership) == 0


def test_body_composition_upsert_by_source_and_timestamp(store):
    record = {"ts_utc": 1766553600, "local_date": "2026-12-24", "weight_kg": 71.2, "raw": {}}
    store.upsert_body_composition(record, "xiaomi", FETCHED)
    store.upsert_body_composition({**record, "weight_kg": 71.4}, "xiaomi", FETCHED)
    rows = store.conn.execute("SELECT weight_kg FROM body_composition").fetchall()
    assert [row["weight_kg"] for row in rows] == [71.4]


def test_record_sync_tracks_retries(store):
    store.record_sync("garmin", "wellness", error="boom")
    store.record_sync("garmin", "wellness", error="boom again")
    state = store.get_sync_state("garmin", "wellness")
    assert state["retry_count"] == 2 and state["last_ok_at"] is None

    store.record_sync("garmin", "wellness", watermark="2026-12-24")
    state = store.get_sync_state("garmin", "wellness")
    assert state["retry_count"] == 0 and state["last_error"] is None
    assert state["watermark"] == "2026-12-24" and state["last_ok_at"]


def test_wellness_series_joins_provenance(store, ownership):
    store.apply_wellness_field("2026-12-23", "hrv", 50, "intervals", FETCHED, ownership)
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership)
    series = store.wellness_series("hrv", "2026-12-23", "2026-12-24")
    assert [row["value"] for row in series] == [50, 48]
    assert {row["source"] for row in series} == {"intervals"}


def test_store_creates_schema_on_reopen(tmp_path):
    path = str(tmp_path / "db.sqlite")
    Store(path).close()
    reopened = Store(path)
    assert reopened.conn.execute("SELECT COUNT(*) FROM wellness_daily").fetchone()[0] == 0
    reopened.close()
