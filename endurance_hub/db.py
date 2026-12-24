"""Database backends: SQLite by default, PostgreSQL when the target is a DSN.

Both expose the small surface the store needs — execute, executemany, commit,
rollback, close and apply_schema. The store keeps writing SQL with `?`
placeholders; the PostgreSQL backend translates them.
"""

import sqlite3

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS wellness_daily (
  local_date       TEXT PRIMARY KEY,
  resting_hr       REAL,
  hrv              REAL,
  sleep_secs       REAL,
  sleep_score      REAL,
  avg_sleeping_hr  REAL,
  respiration      REAL,
  readiness        REAL,
  weight_kg        REAL,
  body_fat_pct     REAL,
  steps            REAL,
  ctl              REAL,
  atl              REAL,
  ramp_rate        REAL,
  updated_at       TEXT
);

CREATE TABLE IF NOT EXISTS field_provenance (
  table_name  TEXT NOT NULL,
  row_key     TEXT NOT NULL,
  field       TEXT NOT NULL,
  source      TEXT NOT NULL,
  fetched_at  TEXT NOT NULL,
  PRIMARY KEY (table_name, row_key, field)
);

CREATE TABLE IF NOT EXISTS activities (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  source        TEXT NOT NULL,
  source_id     TEXT NOT NULL,
  start_utc     TEXT,
  local_date    TEXT,
  sport         TEXT,
  name          TEXT,
  duration_s    REAL,
  distance_m    REAL,
  tss           REAL,
  avg_hr        REAL,
  max_hr        REAL,
  avg_power     REAL,
  duplicate_of  INTEGER,
  raw_json      TEXT,
  fetched_at    TEXT,
  UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS body_composition (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  source          TEXT NOT NULL,
  ts_utc          INTEGER NOT NULL,
  local_date      TEXT,
  weight_kg       REAL,
  body_fat_pct    REAL,
  muscle_mass_kg  REAL,
  body_water_pct  REAL,
  bone_mass_kg    REAL,
  basal_met       REAL,
  metabolic_age   REAL,
  visceral_fat    REAL,
  bmi             REAL,
  raw_json        TEXT,
  fetched_at      TEXT,
  UNIQUE (source, ts_utc)
);

CREATE TABLE IF NOT EXISTS events (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  external_id   TEXT NOT NULL UNIQUE,
  local_date    TEXT,
  category      TEXT,
  sport         TEXT,
  name          TEXT,
  description   TEXT,
  source        TEXT,
  sync_status   TEXT,
  payload_json  TEXT,
  updated_at    TEXT
);

CREATE TABLE IF NOT EXISTS sync_state (
  adapter      TEXT NOT NULL,
  resource     TEXT NOT NULL,
  watermark    TEXT,
  last_ok_at   TEXT,
  last_error   TEXT,
  retry_count  INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (adapter, resource)
);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS wellness_daily (
  local_date       TEXT PRIMARY KEY,
  resting_hr       DOUBLE PRECISION,
  hrv              DOUBLE PRECISION,
  sleep_secs       DOUBLE PRECISION,
  sleep_score      DOUBLE PRECISION,
  avg_sleeping_hr  DOUBLE PRECISION,
  respiration      DOUBLE PRECISION,
  readiness        DOUBLE PRECISION,
  weight_kg        DOUBLE PRECISION,
  body_fat_pct     DOUBLE PRECISION,
  steps            DOUBLE PRECISION,
  ctl              DOUBLE PRECISION,
  atl              DOUBLE PRECISION,
  ramp_rate        DOUBLE PRECISION,
  updated_at       TEXT
);

CREATE TABLE IF NOT EXISTS field_provenance (
  table_name  TEXT NOT NULL,
  row_key     TEXT NOT NULL,
  field       TEXT NOT NULL,
  source      TEXT NOT NULL,
  fetched_at  TEXT NOT NULL,
  PRIMARY KEY (table_name, row_key, field)
);

CREATE TABLE IF NOT EXISTS activities (
  id            BIGSERIAL PRIMARY KEY,
  source        TEXT NOT NULL,
  source_id     TEXT NOT NULL,
  start_utc     TEXT,
  local_date    TEXT,
  sport         TEXT,
  name          TEXT,
  duration_s    DOUBLE PRECISION,
  distance_m    DOUBLE PRECISION,
  tss           DOUBLE PRECISION,
  avg_hr        DOUBLE PRECISION,
  max_hr        DOUBLE PRECISION,
  avg_power     DOUBLE PRECISION,
  duplicate_of  INTEGER,
  raw_json      TEXT,
  fetched_at    TEXT,
  UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS body_composition (
  id              BIGSERIAL PRIMARY KEY,
  source          TEXT NOT NULL,
  ts_utc          BIGINT NOT NULL,
  local_date      TEXT,
  weight_kg       DOUBLE PRECISION,
  body_fat_pct    DOUBLE PRECISION,
  muscle_mass_kg  DOUBLE PRECISION,
  body_water_pct  DOUBLE PRECISION,
  bone_mass_kg    DOUBLE PRECISION,
  basal_met       DOUBLE PRECISION,
  metabolic_age   DOUBLE PRECISION,
  visceral_fat    DOUBLE PRECISION,
  bmi             DOUBLE PRECISION,
  raw_json        TEXT,
  fetched_at      TEXT,
  UNIQUE (source, ts_utc)
);

CREATE TABLE IF NOT EXISTS events (
  id            BIGSERIAL PRIMARY KEY,
  external_id   TEXT NOT NULL UNIQUE,
  local_date    TEXT,
  category      TEXT,
  sport         TEXT,
  name          TEXT,
  description   TEXT,
  source        TEXT,
  sync_status   TEXT,
  payload_json  TEXT,
  updated_at    TEXT
);

CREATE TABLE IF NOT EXISTS sync_state (
  adapter      TEXT NOT NULL,
  resource     TEXT NOT NULL,
  watermark    TEXT,
  last_ok_at   TEXT,
  last_error   TEXT,
  retry_count  INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (adapter, resource)
);
"""

POSTGRES_PREFIXES = ("postgres://", "postgresql://")


def is_postgres(target) -> bool:
    return isinstance(target, str) and target.lower().startswith(POSTGRES_PREFIXES)


def translate(sql: str) -> str:
    """`?` placeholders become `%s`. The store never puts a `?` inside a literal."""
    return sql.replace("?", "%s")


class Backend:
    """The surface the store relies on."""

    def execute(self, sql: str, params=()):
        raise NotImplementedError

    def executemany(self, sql: str, sequence):
        raise NotImplementedError

    def commit(self) -> None:
        raise NotImplementedError

    def rollback(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def apply_schema(self) -> None:
        raise NotImplementedError


class SqliteBackend(Backend):
    def __init__(self, path: str):
        # check_same_thread is disabled so close() can release connections that
        # other threads created; each thread still gets its own connection.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    def execute(self, sql: str, params=()):
        return self._conn.execute(sql, params)

    def executemany(self, sql: str, sequence):
        return self._conn.executemany(sql, sequence)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def apply_schema(self) -> None:
        self._conn.executescript(SQLITE_SCHEMA)
        self._conn.commit()


class PostgresBackend(Backend):
    def __init__(self, dsn: str):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as e:
            raise RuntimeError("缺少 psycopg，请安装 endurance-hub[postgres]") from e
        self._conn = psycopg.connect(dsn, row_factory=dict_row)

    def execute(self, sql: str, params=()):
        cursor = self._conn.cursor()
        cursor.execute(translate(sql), params if params else None)
        return cursor

    def executemany(self, sql: str, sequence):
        cursor = self._conn.cursor()
        cursor.executemany(translate(sql), list(sequence))
        return cursor

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def apply_schema(self) -> None:
        cursor = self._conn.cursor()
        for statement in (part.strip() for part in POSTGRES_SCHEMA.split(";")):
            if statement:
                cursor.execute(statement)
        self._conn.commit()


def ensure_parent(target: str) -> None:
    """Create the parent directory of a SQLite target; DSNs need nothing."""
    if is_postgres(target):
        return
    import os

    directory = os.path.dirname(target)
    if directory:
        os.makedirs(directory, exist_ok=True)


def connect(target: str) -> Backend:
    """Open a backend for a SQLite path or a PostgreSQL DSN."""
    if is_postgres(target):
        return PostgresBackend(target)
    return SqliteBackend(target)
