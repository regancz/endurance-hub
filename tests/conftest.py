import datetime
import sys
import types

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
        self.upserts = []
        self.deletes = []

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

    def upsert_events(self, events):
        self.upserts.append(list(events))
        return list(events)

    def delete_events(self, external_ids):
        self.deletes.append(list(external_ids))
        return len(external_ids)


class FakeXiaomi:
    def __init__(self, records=None, token=None):
        self.records = records or []
        self.token = token

    def login(self, token):
        return self.token

    def fetch_weights(self):
        return self.records


class FakeCursor:
    def __init__(self, log):
        self.log = log
        self.rowcount = 0

    def execute(self, sql, params=None):
        self.log.append(("execute", sql, params))

    def executemany(self, sql, sequence):
        self.log.append(("executemany", sql, list(sequence)))

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class FakeConnection:
    def __init__(self, log, dsn, row_factory=None):
        self.log = log
        self.dsn = dsn
        self.row_factory = row_factory

    def cursor(self):
        return FakeCursor(self.log)

    def commit(self):
        self.log.append(("commit",))

    def rollback(self):
        self.log.append(("rollback",))

    def close(self):
        self.log.append(("close",))


@pytest.fixture
def fake_psycopg(monkeypatch):
    """A stand-in psycopg that records statements instead of talking to a server."""
    log = []
    module = types.ModuleType("psycopg")
    module.connect = lambda dsn, row_factory=None: FakeConnection(log, dsn, row_factory)
    rows = types.ModuleType("psycopg.rows")
    rows.dict_row = object()
    monkeypatch.setitem(sys.modules, "psycopg", module)
    monkeypatch.setitem(sys.modules, "psycopg.rows", rows)
    return log
