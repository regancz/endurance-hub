import time

import pytest

from endurance_hub.adapters import strava


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status
        self.text = str(payload)

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, token_payload=None, pages=None, token_status=200):
        self.token_payload = token_payload or {
            "access_token": "new-access",
            "refresh_token": "new-refresh",
            "expires_at": int(time.time()) + 3600,
        }
        self.pages = pages or {}
        self.token_status = token_status
        self.posts = []
        self.gets = []

    def post(self, url, data=None, timeout=None):
        self.posts.append({"url": url, "data": data})
        return FakeResponse(self.token_payload, self.token_status)

    def get(self, url, headers=None, params=None, timeout=None):
        self.gets.append({"url": url, "headers": headers, "params": params})
        return FakeResponse(self.pages.get(params.get("page", 1), []))


def activity(activity_id, start_local="2026-12-24T10:00:00", **extra):
    payload = {
        "id": activity_id,
        "start_date": "2026-12-24T02:00:00Z",
        "start_date_local": start_local,
        "sport_type": "Ride",
        "type": "Ride",
        "name": "morning ride",
        "moving_time": 3600,
        "distance": 30000,
        "average_heartrate": 140,
        "max_heartrate": 175,
        "average_watts": 210,
    }
    payload.update(extra)
    return payload


def test_parse_activity():
    record = strava.parse_activity(activity(123))
    assert record["source_id"] == "123"
    assert record["start_utc"] == "2026-12-24T02:00:00"
    assert record["local_date"] == "2026-12-24"
    assert record["sport"] == "cycling"
    assert record["duration_s"] == 3600
    assert record["tss"] is None, "suffer_score is not a training stress score"
    assert strava.parse_activity({})["source_id"] is None


def test_expired_token_is_refreshed():
    session = FakeSession()
    adapter = strava.StravaAdapter("cid", "secret", "old-refresh", expires_at=0, session=session)

    adapter.activities("2026-12-23", "2026-12-24")

    assert session.posts[0]["data"]["grant_type"] == "refresh_token"
    assert session.posts[0]["data"]["refresh_token"] == "old-refresh"
    assert session.gets[0]["headers"]["Authorization"] == "Bearer new-access"
    assert adapter.token_changed is True
    assert adapter.token["refresh_token"] == "new-refresh"


def test_valid_token_is_not_refreshed():
    session = FakeSession()
    adapter = strava.StravaAdapter(
        "cid", "secret", "refresh", access_token="cached", expires_at=int(time.time()) + 3600, session=session
    )

    adapter.activities("2026-12-23", "2026-12-24")

    assert session.posts == []
    assert adapter.token_changed is False


def test_activities_drop_records_outside_the_window():
    session = FakeSession(pages={1: [
        activity(1, start_local="2026-12-22T10:00:00"),
        activity(2, start_local="2026-12-24T10:00:00"),
    ]})
    adapter = strava.StravaAdapter(
        "cid", "secret", "refresh", access_token="cached", expires_at=int(time.time()) + 3600, session=session
    )

    records = adapter.activities("2026-12-23", "2026-12-24")

    assert [record["source_id"] for record in records] == ["2"]


def test_activities_paginate_and_cap_at_newest():
    first_page = [activity(i, start_local="2026-12-24T10:00:00") for i in range(strava.PER_PAGE)]
    second_page = [activity(999, start_local="2026-12-30T10:00:00")]
    session = FakeSession(pages={1: first_page, 2: second_page})
    adapter = strava.StravaAdapter(
        "cid", "secret", "refresh", access_token="cached", expires_at=int(time.time()) + 3600, session=session
    )

    records = adapter.activities("2026-12-23", "2026-12-24")

    assert len(records) == strava.PER_PAGE
    assert [call["params"]["page"] for call in session.gets] == [1, 2]
    assert all(record["local_date"] <= "2026-12-24" for record in records)


def test_auth_error_carries_hint():
    session = FakeSession(token_status=401, token_payload={"message": "Authorization Error"})
    adapter = strava.StravaAdapter("cid", "secret", "refresh", expires_at=0, session=session)

    with pytest.raises(strava.StravaError) as excinfo:
        adapter.activities("2026-12-23", "2026-12-24")
    assert "401" in str(excinfo.value) and "refresh_token" in str(excinfo.value)


def test_refresh_response_without_token_is_an_error():
    session = FakeSession(token_payload={"message": "nope"})
    adapter = strava.StravaAdapter("cid", "secret", "refresh", expires_at=0, session=session)

    with pytest.raises(strava.StravaError):
        adapter.activities("2026-12-23", "2026-12-24")
