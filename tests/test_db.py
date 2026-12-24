import re
import sys
import types

import pytest

from endurance_hub import db
from endurance_hub.ownership import Ownership
from endurance_hub.store import Store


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
    log = []
    module = types.ModuleType("psycopg")
    module.connect = lambda dsn, row_factory=None: FakeConnection(log, dsn, row_factory)
    rows = types.ModuleType("psycopg.rows")
    rows.dict_row = object()
    monkeypatch.setitem(sys.modules, "psycopg", module)
    monkeypatch.setitem(sys.modules, "psycopg.rows", rows)
    return log


def _columns(schema):
    tables = {}
    for name, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", schema, re.S):
        columns = []
        for line in body.splitlines():
            line = line.strip().rstrip(",")
            if not line or line.startswith(("PRIMARY KEY", "UNIQUE", "FOREIGN KEY", ")")):
                continue
            columns.append(line.split()[0])
        tables[name] = columns
    return tables


def test_both_schemas_declare_the_same_tables_and_columns():
    assert _columns(db.SQLITE_SCHEMA) == _columns(db.POSTGRES_SCHEMA)


def test_target_detection_and_placeholder_translation():
    assert db.is_postgres("postgresql://user:pw@host/db")
    assert db.is_postgres("POSTGRES://user:pw@host/db")
    assert not db.is_postgres("data/endurance-hub.db")
    assert not db.is_postgres(None)
    assert db.translate("SELECT * FROM t WHERE a = ? AND b = ?") == (
        "SELECT * FROM t WHERE a = %s AND b = %s"
    )


def test_connect_dispatches_on_the_target(tmp_path, fake_psycopg):
    assert isinstance(db.connect(str(tmp_path / "x.db")), db.SqliteBackend)
    assert isinstance(db.connect("postgresql://user:pw@host/db"), db.PostgresBackend)


def test_postgres_backend_translates_and_uses_a_cursor(fake_psycopg):
    backend = db.PostgresBackend("postgresql://user:pw@host/db")
    backend.execute("SELECT * FROM wellness_daily WHERE local_date = ?", ("2026-12-24",))
    backend.execute("UPDATE activities SET duplicate_of = NULL")
    backend.executemany("UPDATE activities SET duplicate_of = ? WHERE id = ?", [(1, 2)])
    backend.commit()

    statements = [entry for entry in fake_psycopg if entry[0] in ("execute", "executemany")]
    assert statements[0] == ("execute", "SELECT * FROM wellness_daily WHERE local_date = %s", ("2026-12-24",))
    assert statements[1] == ("execute", "UPDATE activities SET duplicate_of = NULL", None)
    assert statements[2] == ("executemany", "UPDATE activities SET duplicate_of = %s WHERE id = %s", [(1, 2)])
    assert ("commit",) in fake_psycopg


def test_postgres_backend_applies_every_schema_statement(fake_psycopg):
    db.PostgresBackend("postgresql://user:pw@host/db").apply_schema()

    executed = [entry[1] for entry in fake_psycopg if entry[0] == "execute"]
    assert len(executed) == db.POSTGRES_SCHEMA.count("CREATE TABLE")
    assert all("?" not in statement for statement in executed)


def test_postgres_backend_requires_psycopg(monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg", None)
    monkeypatch.setitem(sys.modules, "psycopg.rows", None)
    with pytest.raises(RuntimeError):
        db.PostgresBackend("postgresql://user:pw@host/db")


def test_store_writes_through_the_postgres_backend(fake_psycopg):
    ownership = Ownership.load("ownership.yaml")
    store = Store("postgresql://user:pw@host/db")

    assert store.apply_wellness_field(
        "2026-12-24", "hrv", 48, "intervals", "2026-12-24T00:00:00", ownership
    ) is True
    store.record_sync("garmin", "wellness", watermark="2026-12-24")

    statements = [entry[1] for entry in fake_psycopg if entry[0] == "execute"]
    assert any(statement.startswith("INSERT INTO wellness_daily") for statement in statements)
    assert any(statement.startswith("INSERT INTO field_provenance") for statement in statements)
    assert any(statement.startswith("INSERT INTO sync_state") for statement in statements)
    assert all("?" not in statement for statement in statements)
    assert fake_psycopg.count(("commit",)) >= 2
