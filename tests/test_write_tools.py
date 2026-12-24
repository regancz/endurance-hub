import json

from endurance_hub import write_tools
from endurance_hub.service import query


class FakeIntervals:
    def __init__(self, fail_upsert=False, fail_delete=False):
        self.upserts = []
        self.deletes = []
        self.fail_upsert = fail_upsert
        self.fail_delete = fail_delete

    def upsert_events(self, events):
        if self.fail_upsert:
            raise RuntimeError("icu down")
        self.upserts.append(events)
        return events

    def delete_events(self, external_ids):
        if self.fail_delete:
            raise RuntimeError("icu down")
        self.deletes.append(list(external_ids))
        return len(external_ids)


def propose(store, **kwargs):
    params = {
        "event_date": "2027-01-05",
        "distance_m": 100_000,
        "sport": "cycling",
        "weekly_hours": 8,
        "start_date": "2026-12-24",
    }
    params.update(kwargs)
    return write_tools.propose_plan(store, **params)


def test_propose_stores_drafts_only(store):
    result = propose(store)
    drafts = query.events(store, "2026-12-24", "2027-01-05", status="draft")
    assert result["saved_drafts"] == len(result["sessions"]) == len(drafts)
    assert {draft["sync_status"] for draft in drafts} == {"draft"}
    assert {draft["source"] for draft in drafts} == {"local"}


def test_propose_without_save_writes_nothing(store):
    result = propose(store, save=False)
    assert result["saved_drafts"] == 0
    assert query.events(store, "2026-12-24", "2027-01-05") == []


def test_commit_pushes_and_marks_synced(store):
    propose(store)
    intervals = FakeIntervals()

    report = write_tools.commit_plan(store, intervals, "2026-12-24", "2027-01-05")

    assert report["errors"] == []
    assert len(report["pushed"]) == report["drafts"] > 0
    assert len(intervals.upserts) == 1
    assert query.events(store, "2026-12-24", "2027-01-05", status="draft") == []


def test_commit_dry_run_sends_nothing(store):
    propose(store)
    intervals = FakeIntervals()

    report = write_tools.commit_plan(store, intervals, "2026-12-24", "2027-01-05", dry_run=True)

    assert intervals.upserts == []
    assert report["payload"] and all("external_id" in item for item in report["payload"])
    assert len(query.events(store, "2026-12-24", "2027-01-05", status="draft")) == report["drafts"]


def test_failed_commit_keeps_drafts(store):
    propose(store)
    intervals = FakeIntervals(fail_upsert=True)

    report = write_tools.commit_plan(store, intervals, "2026-12-24", "2027-01-05")

    assert report["pushed"] == []
    assert report["errors"] and "icu down" in report["errors"][0]["error"]
    assert query.events(store, "2026-12-24", "2027-01-05", status="draft")


def test_corrupt_draft_payload_is_reported_not_fatal(store):
    propose(store)
    store.conn.execute(
        "UPDATE events SET payload_json = 'not json' WHERE external_id = "
        "(SELECT external_id FROM events ORDER BY local_date LIMIT 1)"
    )
    store.conn.commit()

    report = write_tools.commit_plan(store, FakeIntervals(), "2026-12-24", "2027-01-05")

    assert len(report["errors"]) == 1
    assert "载荷" in report["errors"][0]["error"]
    assert len(report["pushed"]) == report["drafts"] - 1


def test_manual_wellness_wins_over_device_data(store, ownership):
    store.apply_wellness_field("2026-12-24", "weight", 70.0, "garmin", "2026-12-24T00:00:00", ownership)

    result = write_tools.log_wellness(store, ownership, "2026-12-24", {"weight": 71.5, "sleepSecs": 28800})

    assert result["written"] == {"weight": 71.5, "sleepSecs": 28800}
    stored = store.get_wellness("2026-12-24")
    assert stored["weight"]["value"] == 71.5
    assert stored["weight"]["source"] == "manual"


def test_manual_wellness_rejects_unknown_fields(store, ownership):
    result = write_tools.log_wellness(store, ownership, "2026-12-24", {"nonsense": 1})
    assert result["written"] == {}
    assert result["skipped"] == ["nonsense"]


def test_delete_draft_is_local_only(store):
    propose(store)
    external_id = query.events(store, "2026-12-24", "2027-01-05")[0]["external_id"]
    intervals = FakeIntervals()

    result = write_tools.delete_event(store, intervals, external_id)

    assert result == {"external_id": external_id, "deleted": True, "remote": False}
    assert intervals.deletes == []


def test_delete_synced_event_also_removes_it_upstream(store):
    propose(store)
    intervals = FakeIntervals()
    write_tools.commit_plan(store, intervals, "2026-12-24", "2027-01-05")
    external_id = query.events(store, "2026-12-24", "2027-01-05")[0]["external_id"]

    result = write_tools.delete_event(store, intervals, external_id)

    assert result["deleted"] is True and result["remote"] is True
    assert intervals.deletes == [[external_id]]


def test_delete_keeps_event_when_upstream_fails(store):
    propose(store)
    intervals = FakeIntervals()
    write_tools.commit_plan(store, intervals, "2026-12-24", "2027-01-05")
    external_id = query.events(store, "2026-12-24", "2027-01-05")[0]["external_id"]

    result = write_tools.delete_event(store, FakeIntervals(fail_delete=True), external_id)

    assert result["deleted"] is False and "icu down" in result["reason"]
    assert query.events(store, "2026-12-24", "2027-01-05")


def test_delete_unknown_event(store):
    assert write_tools.delete_event(store, FakeIntervals(), "nope") == {
        "external_id": "nope",
        "deleted": False,
        "reason": "not found",
    }


def test_event_payload_round_trips(store):
    propose(store)
    draft = query.events(store, "2026-12-24", "2027-01-05")[0]
    payload = json.loads(draft["payload_json"])
    assert payload["external_id"] == draft["external_id"]
    assert payload["category"] == "WORKOUT"
