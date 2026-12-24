import datetime

import pytest

from endurance_hub.ownership import Ownership
from endurance_hub.store import Store


@pytest.fixture
def ownership():
    return Ownership.load("ownership.yaml")


@pytest.fixture
def store(tmp_path):
    instance = Store(str(tmp_path / "test.db"))
    yield instance
    instance.close()


@pytest.fixture
def today():
    return datetime.date(2026, 12, 24)


class FakeGarmin:
    def __init__(self, metrics=None, activities=None, existing=(), fail_dates=()):
        self.metrics = metrics or {}
        self.activity_records = activities or []
        self.existing = set(existing)
        self.fail_dates = set(fail_dates)
        self.pushed = []

    def day_metrics(self, date):
        if date in self.fail_dates:
            raise RuntimeError(f"garmin boom {date}")
        return self.metrics.get(date, {})

    def activities(self, oldest, newest):
        return self.activity_records

    def existing_weigh_in_timestamps(self, oldest, newest):
        return set(self.existing)

    def push_body_composition(self, record):
        self.pushed.append(record)
        self.existing.add(record["ts_utc"])


class FakeIntervals:
    def __init__(self, days=None, activities=None, events=None, fail_wellness=False):
        self.days = days or {}
        self.activity_records = activities or []
        self.event_records = events or []
        self.fail_wellness = fail_wellness
        self.puts = []

    def wellness(self, oldest, newest):
        if self.fail_wellness:
            raise RuntimeError("icu boom")
        return self.days

    def activities(self, oldest, newest):
        return self.activity_records

    def events(self, oldest, newest):
        return self.event_records

    def put_wellness(self, date, payload):
        self.puts.append((date, dict(payload)))
        return {}


class FakeXiaomi:
    def __init__(self, records=None, token=None):
        self.records = records or []
        self.token = token

    def login(self, token):
        return self.token

    def fetch_weights(self):
        return self.records
