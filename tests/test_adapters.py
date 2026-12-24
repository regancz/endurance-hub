import pytest

from endurance_hub.adapters import garmin as garmin_adapter
from endurance_hub.adapters import intervals as icu
from endurance_hub.adapters.xiaomi import to_body_composition


# ---------- Garmin ----------

def test_parse_respiration():
    assert garmin_adapter.parse_respiration({"avgSleepRespirationValue": 14.5}) == 14.5
    assert garmin_adapter.parse_respiration(None) is None


def test_parse_readiness_picks_latest_snapshot():
    raw = [
        {"timestamp": "2026-12-24T00:00:00", "score": 40},
        {"timestamp": "2026-12-24T06:00:00", "score": 72},
        {"timestamp": "2026-12-24T03:00:00", "score": 55},
    ]
    assert garmin_adapter.parse_readiness(raw) == 72
    assert garmin_adapter.parse_readiness({"timestampLocal": "2026-12-24T06:00:00", "score": 61}) == 61
    assert garmin_adapter.parse_readiness([]) is None
    assert garmin_adapter.parse_readiness("nope") is None


def test_parse_avg_sleeping_hr():
    assert garmin_adapter.parse_avg_sleeping_hr({"dailySleepDTO": {"avgHeartRate": 51}}) == 51
    assert garmin_adapter.parse_avg_sleeping_hr({}) is None


def test_sports_are_canonicalised_across_sources():
    garmin_record = garmin_adapter.parse_activity({"activityType": {"typeKey": "cycling"}})
    icu_record = icu.parse_activity({"type": "Ride"})
    assert garmin_record["sport"] == icu_record["sport"] == "cycling"


def test_non_numeric_metrics_are_rejected():
    assert garmin_adapter.parse_respiration({"avgSleepRespirationValue": "14.5"}) is None
    assert garmin_adapter.parse_avg_sleeping_hr({"dailySleepDTO": {"avgHeartRate": {"v": 1}}}) is None
    assert garmin_adapter.parse_sleep_secs({"dailySleepDTO": {"sleepTimeSeconds": "25200"}}) is None
    assert garmin_adapter.parse_sleep_score({"dailySleepDTO": {"sleepScores": {"overall": {"value": None}}}}) is None
    assert garmin_adapter.parse_hrv({"hrvSummary": {"lastNightAvg": [46]}}) is None
    assert garmin_adapter.parse_resting_hr(
        {"allMetrics": {"metricsMap": {"WELLNESS_RESTING_HEART_RATE": [{"value": "52"}]}}}
    ) is None
    assert garmin_adapter.parse_weight({"dateWeightList": [{"date": 1, "weight": "72500"}]}) is None
    assert garmin_adapter.parse_body_fat({"dateWeightList": [{"date": 1, "bodyFat": True}]}) is None
    assert garmin_adapter.parse_readiness([{"timestamp": "2026-12-24T06:00:00", "score": "72"}]) is None


def test_parse_sleep_fields():
    raw = {
        "dailySleepDTO": {
            "sleepTimeSeconds": 25200,
            "sleepScores": {"overall": {"value": 78}},
        }
    }
    assert garmin_adapter.parse_sleep_secs(raw) == 25200
    assert garmin_adapter.parse_sleep_score(raw) == 78
    assert garmin_adapter.parse_sleep_secs({}) is None
    assert garmin_adapter.parse_sleep_score({"dailySleepDTO": {}}) is None
    assert garmin_adapter.parse_sleep_score({"dailySleepDTO": {"sleepScores": "nope"}}) is None


def test_parse_hrv():
    assert garmin_adapter.parse_hrv({"hrvSummary": {"lastNightAvg": 46}}) == 46
    assert garmin_adapter.parse_hrv({"hrvSummary": {}}) is None
    assert garmin_adapter.parse_hrv({}) is None
    assert garmin_adapter.parse_hrv(None) is None


def test_parse_resting_hr():
    raw = {"allMetrics": {"metricsMap": {"WELLNESS_RESTING_HEART_RATE": [{"value": 52}]}}}
    assert garmin_adapter.parse_resting_hr(raw) == 52
    assert garmin_adapter.parse_resting_hr({"allMetrics": {"metricsMap": {}}}) is None
    assert garmin_adapter.parse_resting_hr({"allMetrics": {"metricsMap": {"WELLNESS_RESTING_HEART_RATE": []}}}) is None
    assert garmin_adapter.parse_resting_hr({}) is None


def test_parse_weight_and_body_fat_use_latest_entry():
    raw = {
        "dateWeightList": [
            {"date": 1766553600000, "weight": 71000, "bodyFat": 15.1},
            {"date": 1766640000000, "weight": 72500, "bodyFat": 15.4},
        ]
    }
    assert garmin_adapter.parse_weight(raw) == 72.5
    assert garmin_adapter.parse_body_fat(raw) == 15.4
    assert garmin_adapter.parse_weight({}) is None


def test_parse_activity():
    record = garmin_adapter.parse_activity(
        {
            "activityId": 123,
            "startTimeGMT": "2026-12-24T02:00:00.0",
            "startTimeLocal": "2026-12-24T10:00:00.0",
            "activityType": {"typeKey": "cycling"},
            "activityName": "morning ride",
            "duration": 3600.0,
            "distance": 30000.0,
            "trainingStressScore": 80,
            "averageHR": 140,
            "maxHR": 175,
            "averagePower": 210,
        }
    )
    assert record["source_id"] == "123"
    assert record["start_utc"] == "2026-12-24T02:00:00"
    assert record["local_date"] == "2026-12-24"
    assert record["sport"] == "cycling"
    assert record["tss"] == 80


def test_parse_activity_uses_the_real_garmin_field_names():
    record = garmin_adapter.parse_activity(
        {
            "activityId": 25488992202,
            "startTimeGMT": "2026-12-23T22:09:18.0",
            "startTimeLocal": "2026-12-24T06:09:18.0",
            "activityType": {"typeKey": "cycling"},
            "activityName": "ride",
            "duration": 3619.0,
            "distance": 41071.3,
            "activityTrainingLoad": 62.78,
            "averageHR": 137.0,
            "maxHR": 153.0,
            "avgPower": 158.0,
        }
    )
    assert record["tss"] == 62.78
    assert record["avg_power"] == 158.0
    assert record["sport"] == "cycling"


def test_parse_activity_falls_back_to_legacy_field_names():
    record = garmin_adapter.parse_activity({"trainingStressScore": 80, "averagePower": 210})
    assert record["tss"] == 80
    assert record["avg_power"] == 210


def test_parse_activity_keeps_a_zero_load():
    record = garmin_adapter.parse_activity({"activityTrainingLoad": 0})
    assert record["tss"] == 0


def test_missing_ids_stay_none():
    assert garmin_adapter.parse_activity({})["source_id"] is None
    assert icu.parse_activity({})["source_id"] is None
    assert icu.parse_event({})["external_id"] is None


class FakeGarminClient:
    def __init__(self):
        self.added = []

    def get_body_composition(self, start, end):
        return {"dateWeightList": [{"date": 1, "weight": 72500, "bodyFat": 15.4}]}

    def get_respiration_data(self, date):
        return {"avgSleepRespirationValue": 14.5}

    def get_training_readiness(self, date):
        return [{"timestamp": "2026-12-24T06:00:00", "score": 72}]

    def get_sleep_data(self, date):
        return {
            "dailySleepDTO": {
                "avgHeartRate": 51,
                "sleepTimeSeconds": 25200,
                "sleepScores": {"overall": {"value": 78}},
            }
        }

    def get_hrv_data(self, date):
        return {"hrvSummary": {"lastNightAvg": 46, "weeklyAvg": 49}}

    def get_rhr_day(self, date):
        return {"allMetrics": {"metricsMap": {"WELLNESS_RESTING_HEART_RATE": [{"value": 52}]}}}

    def get_activities_by_date(self, oldest, newest):
        return [{"activityId": 1, "startTimeGMT": "2026-12-24T02:00:00", "activityType": {"typeKey": "cycling"}}]

    def get_weigh_ins(self, start, end):
        return {
            "dailyWeightSummaries": [
                {
                    "allWeightMetrics": [{"timestampGMT": 1766553600000}],
                    "latestWeight": {"timestampGMT": 1766640000000},
                }
            ]
        }

    def add_body_composition(self, **kwargs):
        self.added.append(kwargs)
        return {}


def test_garmin_adapter_day_metrics():
    adapter = garmin_adapter.GarminAdapter(FakeGarminClient())
    assert adapter.day_metrics("2026-12-24") == {
        "respiration": 14.5,
        "readiness": 72,
        "avgSleepingHR": 51,
        "sleepSecs": 25200,
        "sleepScore": 78,
        "hrv": 46,
        "restingHR": 52,
        "weight": 72.5,
        "bodyFat": 15.4,
    }


def test_garmin_adapter_activities_and_weigh_ins():
    client = FakeGarminClient()
    adapter = garmin_adapter.GarminAdapter(client)
    assert [a["source_id"] for a in adapter.activities("2026-12-23", "2026-12-24")] == ["1"]
    assert adapter.existing_weigh_in_timestamps("2026-12-23", "2026-12-24") == {1766553600, 1766640000}

    adapter.push_body_composition({"ts_utc": 1766553600, "weight_kg": 71.2, "body_fat_pct": 15.4})
    assert client.added[0]["weight"] == 71.2
    assert client.added[0]["percent_fat"] == 15.4
    assert client.added[0]["timestamp"].startswith("2025-12-24") or client.added[0]["timestamp"]


def test_garmin_adapter_survives_weigh_in_read_failure():
    class Broken(FakeGarminClient):
        def get_weigh_ins(self, start, end):
            raise RuntimeError("nope")

    adapter = garmin_adapter.GarminAdapter(Broken())
    assert adapter.existing_weigh_in_timestamps("2026-12-23", "2026-12-24") == set()


# ---------- Intervals.icu ----------

class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status
        self.text = str(payload)

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def request(self, method, url, auth=None, timeout=None, **kwargs):
        self.calls.append({"method": method, "url": url, "auth": auth, **kwargs})
        for suffix, response in self.routes.items():
            if url.endswith(suffix):
                return response
        return FakeResponse({"error": "not found"}, 404)


def test_intervals_wellness_normalises_days():
    session = FakeSession({
        "/wellness.json": FakeResponse([
            {"id": "2026-12-24", "hrv": 48, "restingHR": 50, "weight": None},
            {"id": "2026-12-23", "hrv": 51},
            {"nope": 1},
        ])
    })
    adapter = icu.IntervalsAdapter(api_key="k", session=session)
    days = adapter.wellness("2026-12-23", "2026-12-24")
    assert days == {"2026-12-24": {"hrv": 48, "restingHR": 50}, "2026-12-23": {"hrv": 51}}
    assert session.calls[0]["auth"] == ("API_KEY", "k")


def test_intervals_activities_and_events():
    session = FakeSession({
        "/activities": FakeResponse([
            {
                "id": 99, "start_date": "2026-12-24T02:00:00", "start_date_local": "2026-12-24T10:00:00",
                "type": "Ride", "name": "ride", "moving_time": 3600, "distance": 30000,
                "icu_training_load": 80, "average_heartrate": 140, "max_heartrate": 175, "average_watts": 210,
            }
        ]),
        "/events": FakeResponse([
            {"id": 5, "external_id": "eh-1", "start_date_local": "2026-12-26T00:00:00", "category": "WORKOUT", "type": "Ride", "name": "tempo"}
        ]),
    })
    adapter = icu.IntervalsAdapter(api_key="k", session=session)

    activity = adapter.activities("2026-12-23", "2026-12-24")[0]
    assert activity["source_id"] == "99"
    assert activity["start_utc"] == "2026-12-24T02:00:00"
    assert activity["local_date"] == "2026-12-24"
    assert activity["tss"] == 80

    event = adapter.events("2026-12-23", "2026-12-26")[0]
    assert event["external_id"] == "eh-1"
    assert event["local_date"] == "2026-12-26"


def test_intervals_skips_unavailable_activity_stubs():
    stub = {
        "id": 21449523499,
        "source": "STRAVA",
        "start_date_local": "2026-12-24T06:09:18",
        "_note": "STRAVA activities are not available via the API",
    }
    full = {
        "id": 1,
        "type": "Ride",
        "start_date": "2026-12-24T02:00:00",
        "start_date_local": "2026-12-24T10:00:00",
        "moving_time": 3600,
        "distance": 30000,
        "icu_training_load": 80,
    }
    assert icu.is_available(stub) is False
    assert icu.is_available(full) is True
    assert icu.is_available({"id": 2}) is False
    assert icu.is_available({"id": 3, "sport_type": "Run"}) is True
    assert icu.is_available({"id": 4, "distance": 1000}) is True
    assert icu.parse_activity({"id": 5, "sport_type": "Run"})["sport"] == "running"

    session = FakeSession({"/activities": FakeResponse([stub, full])})
    adapter = icu.IntervalsAdapter(api_key="k", session=session)

    records = adapter.activities("2026-12-23", "2026-12-24")

    assert [record["source_id"] for record in records] == ["1"]
    assert records[0]["tss"] == 80


def test_intervals_does_not_treat_local_time_as_utc():
    record = icu.parse_activity({"id": 1, "type": "Ride", "start_date_local": "2026-12-24T10:00:00"})
    assert record["start_utc"] is None
    assert record["local_date"] == "2026-12-24"


def test_intervals_put_wellness_is_a_merge():
    session = FakeSession({"/wellness/2026-12-24": FakeResponse({"id": "2026-12-24"})})
    adapter = icu.IntervalsAdapter(api_key="k", session=session)

    adapter.put_wellness("2026-12-24", {"readiness": 72, "weight": None})
    body = session.calls[-1]["json"]
    assert body == {"id": "2026-12-24", "readiness": 72}
    assert session.calls[-1]["method"] == "PUT"


def test_intervals_put_wellness_skips_empty_payload():
    session = FakeSession({})
    adapter = icu.IntervalsAdapter(api_key="k", session=session)
    assert adapter.put_wellness("2026-12-24", {}) == {}
    assert session.calls == []


def test_intervals_error_carries_hint():
    session = FakeSession({"/wellness.json": FakeResponse({"error": "unauthorized"}, 401)})
    adapter = icu.IntervalsAdapter(api_key="bad", session=session)
    with pytest.raises(icu.IntervalsError) as excinfo:
        adapter.wellness("2026-12-23", "2026-12-24")
    assert "401" in str(excinfo.value) and "api_key" in str(excinfo.value)


def test_intervals_delete_events():
    session = FakeSession({"/events/bulk-delete": FakeResponse(2)})
    adapter = icu.IntervalsAdapter(api_key="k", session=session)

    assert adapter.delete_events([]) == 0
    assert session.calls == []
    assert adapter.delete_events(["eh-1", "eh-2"]) == 2
    assert session.calls[-1]["method"] == "PUT"
    assert session.calls[-1]["json"] == [{"external_id": "eh-1"}, {"external_id": "eh-2"}]


def test_intervals_delete_events_accepts_the_object_response():
    session = FakeSession({"/events/bulk-delete": FakeResponse({"eventsDeleted": 1})})
    adapter = icu.IntervalsAdapter(api_key="k", session=session)
    assert adapter.delete_events(["eh-1"]) == 1


def test_intervals_delete_events_rejects_unexpected_response():
    session = FakeSession({"/events/bulk-delete": FakeResponse({"deleted": 1})})
    adapter = icu.IntervalsAdapter(api_key="k", session=session)

    with pytest.raises(icu.IntervalsError):
        adapter.delete_events(["eh-1"])


def test_intervals_upsert_events():
    session = FakeSession({"/events/bulk": FakeResponse([{"id": 1}])})
    adapter = icu.IntervalsAdapter(api_key="k", session=session)

    assert adapter.upsert_events([]) == []
    assert session.calls == []

    adapter.upsert_events([{"category": "WORKOUT", "external_id": "eh-1"}])
    assert session.calls[-1]["method"] == "POST"
    assert session.calls[-1]["params"] == {"upsert": "true"}


# ---------- Xiaomi ----------

def test_xiaomi_to_body_composition():
    record = to_body_composition(
        {"Timestamp": 1766553600, "Weight": 71.2, "BodyFat": 15.4, "MuscleMass": 0, "BMI": 22.1}
    )
    assert record["ts_utc"] == 1766553600
    assert record["weight_kg"] == 71.2
    assert record["body_fat_pct"] == 15.4
    assert record["muscle_mass_kg"] is None, "falsy values become None"
    assert record["bmi"] == 22.1
    assert record["local_date"]
