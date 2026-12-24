"""SQLite store: one unified dataset plus field-level provenance."""

import contextlib
import datetime
import json
import sqlite3
import threading

WELLNESS_COLUMNS = {
    "restingHR": "resting_hr",
    "hrv": "hrv",
    "sleepSecs": "sleep_secs",
    "sleepScore": "sleep_score",
    "avgSleepingHR": "avg_sleeping_hr",
    "respiration": "respiration",
    "readiness": "readiness",
    "weight": "weight_kg",
    "bodyFat": "body_fat_pct",
    "steps": "steps",
    "ctl": "ctl",
    "atl": "atl",
    "rampRate": "ramp_rate",
}

SCHEMA = """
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

ACTIVITY_FIELDS = (
    "start_utc", "local_date", "sport", "name",
    "duration_s", "distance_m", "tss", "avg_hr", "max_hr", "avg_power",
)

BODY_COMP_FIELDS = (
    "ts_utc", "local_date", "weight_kg", "body_fat_pct", "muscle_mass_kg",
    "body_water_pct", "bone_mass_kg", "basal_met", "metabolic_age", "visceral_fat", "bmi",
)

EVENT_FIELDS = ("external_id", "local_date", "category", "sport", "name", "description")


def _parse_iso(value):
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _duration_close(a, b, pct):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if a == 0 and b == 0:
        return True
    return abs(a - b) <= max(a, b) * pct


class Store:
    """SQLite store with one connection per thread, so the dashboard can read
    while a sync runs in another thread."""

    def __init__(self, path: str):
        self.path = path
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._defer_commit = False
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            # Each thread gets its own connection; check_same_thread is disabled
            # only so close() can release connections created by other threads.
            conn = sqlite3.connect(self.path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            self._local.conn = conn
            with self._lock:
                self._connections.append(conn)
        return conn

    def _commit(self) -> None:
        if not self._defer_commit:
            self.conn.commit()

    def commit(self) -> None:
        self.conn.commit()

    @contextlib.contextmanager
    def batch(self):
        """Defer commits so a whole sync run writes once instead of per field.

        An escaping exception rolls the run back; sync is idempotent, so the next
        run rebuilds the same state.
        """
        previous = self._defer_commit
        self._defer_commit = True
        try:
            yield
            self.commit()
        except BaseException:
            self.conn.rollback()
            raise
        finally:
            self._defer_commit = previous

    def close(self) -> None:
        with self._lock:
            connections, self._connections = self._connections, []
        for conn in connections:
            conn.close()
        self._local = threading.local()

    # ---------- wellness ----------

    def read_field(self, date: str, field: str):
        # Column names come from the fixed WELLNESS_COLUMNS whitelist, never from
        # caller input, so interpolating them into SQL is safe.
        column = WELLNESS_COLUMNS[field]
        row = self.conn.execute(
            f"SELECT {column} AS v FROM wellness_daily WHERE local_date = ?", (date,)
        ).fetchone()
        value = row["v"] if row else None
        prov = self.conn.execute(
            "SELECT source FROM field_provenance WHERE table_name='wellness' AND row_key=? AND field=?",
            (date, field),
        ).fetchone()
        return value, (prov["source"] if prov else None)

    def apply_wellness_field(self, date, field, value, source, fetched_at, ownership) -> bool:
        column = WELLNESS_COLUMNS.get(field)
        if column is None:
            raise KeyError(f"未知 wellness 字段: {field}")
        stored, stored_source = self.read_field(date, field)
        if not ownership.decide("wellness", field, stored, stored_source, value, source):
            return False
        self.conn.execute(
            f"INSERT INTO wellness_daily (local_date, {column}, updated_at) VALUES (?, ?, ?) "
            f"ON CONFLICT(local_date) DO UPDATE SET {column}=excluded.{column}, updated_at=excluded.updated_at",
            (date, value, fetched_at),
        )
        self.conn.execute(
            "INSERT INTO field_provenance (table_name,row_key,field,source,fetched_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(table_name,row_key,field) DO UPDATE SET source=excluded.source, fetched_at=excluded.fetched_at",
            ("wellness", date, field, source, fetched_at),
        )
        self._commit()
        return True

    def peek_wellness_field(self, date, field, value, source, fetched_at, ownership) -> bool:
        """Same decision as apply_wellness_field, without writing (dry-run)."""
        stored, stored_source = self.read_field(date, field)
        return ownership.decide("wellness", field, stored, stored_source, value, source)

    def get_wellness(self, date: str) -> dict:
        row = self.conn.execute(
            "SELECT * FROM wellness_daily WHERE local_date = ?", (date,)
        ).fetchone()
        prov = {
            r["field"]: (r["source"], r["fetched_at"])
            for r in self.conn.execute(
                "SELECT field, source, fetched_at FROM field_provenance "
                "WHERE table_name='wellness' AND row_key=?",
                (date,),
            )
        }
        data = {}
        for field, column in WELLNESS_COLUMNS.items():
            source, fetched_at = prov.get(field, (None, None))
            data[field] = {
                "value": row[column] if row else None,
                "source": source,
                "fetched_at": fetched_at,
            }
        return data

    def wellness_series(self, field: str, oldest: str, newest: str) -> list[dict]:
        column = WELLNESS_COLUMNS[field]
        rows = self.conn.execute(
            f"SELECT w.local_date AS date, w.{column} AS value, p.source AS source, p.fetched_at AS fetched_at "
            "FROM wellness_daily w LEFT JOIN field_provenance p "
            "ON p.table_name='wellness' AND p.row_key=w.local_date AND p.field=? "
            f"WHERE w.local_date BETWEEN ? AND ? AND w.{column} IS NOT NULL "
            "ORDER BY w.local_date",
            (field, oldest, newest),
        ).fetchall()
        return [dict(row) for row in rows]

    # ---------- activities ----------

    def upsert_activity(self, record: dict, source: str, fetched_at: str) -> None:
        values = [record.get(f) for f in ACTIVITY_FIELDS]
        self.conn.execute(
            f"INSERT INTO activities (source, source_id, {', '.join(ACTIVITY_FIELDS)}, raw_json, fetched_at) "
            f"VALUES (?, ?, {', '.join('?' * len(ACTIVITY_FIELDS))}, ?, ?) "
            "ON CONFLICT(source, source_id) DO UPDATE SET "
            + ", ".join(f"{f}=excluded.{f}" for f in ACTIVITY_FIELDS)
            + ", raw_json=excluded.raw_json, fetched_at=excluded.fetched_at",
            [
                source,
                record.get("source_id"),
                *values,
                json.dumps(record.get("raw") or {}, ensure_ascii=False),
                fetched_at,
            ],
        )
        self._commit()

    def link_duplicates(self, ownership) -> int:
        """Mark cross-source duplicates; the highest-priority source stays canonical."""
        config = ownership.dedupe_config("activities")
        tolerance = config["tolerance_seconds"]
        pct = config["duration_tolerance_pct"] / 100.0
        rule = ownership.rule("activities", "*")
        priority = list(rule.priority) if rule else []

        rows = [
            dict(r)
            for r in self.conn.execute(
                "SELECT id, source, start_utc, sport, duration_s FROM activities"
            )
        ]
        rows.sort(
            key=lambda r: (
                priority.index(r["source"]) if r["source"] in priority else len(priority),
                r["start_utc"] or "",
            )
        )

        canonical = []
        updates = []
        for row in rows:
            start = _parse_iso(row["start_utc"])
            match = None
            for candidate in canonical:
                if candidate["sport"] != row["sport"]:
                    continue
                if start is None or candidate["start"] is None:
                    continue
                if abs((start - candidate["start"]).total_seconds()) > tolerance:
                    continue
                if not _duration_close(candidate["duration_s"], row["duration_s"], pct):
                    continue
                match = candidate
                break
            if match:
                updates.append((match["id"], row["id"]))
            else:
                canonical.append(
                    {
                        "id": row["id"],
                        "sport": row["sport"],
                        "start": start,
                        "duration_s": row["duration_s"],
                    }
                )

        self.conn.execute("UPDATE activities SET duplicate_of = NULL")
        self.conn.executemany("UPDATE activities SET duplicate_of = ? WHERE id = ?", updates)
        self._commit()
        return len(updates)

    # ---------- body composition ----------

    def upsert_body_composition(self, record: dict, source: str, fetched_at: str) -> None:
        values = [record.get(f) for f in BODY_COMP_FIELDS]
        self.conn.execute(
            f"INSERT INTO body_composition (source, {', '.join(BODY_COMP_FIELDS)}, raw_json, fetched_at) "
            f"VALUES (?, {', '.join('?' * len(BODY_COMP_FIELDS))}, ?, ?) "
            "ON CONFLICT(source, ts_utc) DO UPDATE SET "
            + ", ".join(f"{f}=excluded.{f}" for f in BODY_COMP_FIELDS if f != "ts_utc")
            + ", raw_json=excluded.raw_json, fetched_at=excluded.fetched_at",
            [source, *values, json.dumps(record.get("raw") or {}, ensure_ascii=False), fetched_at],
        )
        self._commit()

    # ---------- events ----------

    def upsert_event(self, record: dict, source: str, updated_at: str, sync_status: str = "local") -> None:
        values = [record.get(f) for f in EVENT_FIELDS]
        self.conn.execute(
            f"INSERT INTO events ({', '.join(EVENT_FIELDS)}, source, sync_status, payload_json, updated_at) "
            f"VALUES ({', '.join('?' * len(EVENT_FIELDS))}, ?, ?, ?, ?) "
            "ON CONFLICT(external_id) DO UPDATE SET "
            + ", ".join(f"{f}=excluded.{f}" for f in EVENT_FIELDS if f != "external_id")
            + ", source=excluded.source, sync_status=excluded.sync_status, "
            "payload_json=excluded.payload_json, updated_at=excluded.updated_at",
            [*values, source, sync_status, json.dumps(record.get("payload") or {}, ensure_ascii=False), updated_at],
        )
        self._commit()

    def mark_event_synced(self, external_id: str, status: str) -> None:
        self.conn.execute(
            "UPDATE events SET sync_status = ? WHERE external_id = ?", (status, external_id)
        )
        self._commit()

    def delete_event(self, external_id: str) -> bool:
        cursor = self.conn.execute("DELETE FROM events WHERE external_id = ?", (external_id,))
        self._commit()
        return cursor.rowcount > 0

    # ---------- sync state ----------

    def record_sync(self, adapter: str, resource: str, watermark: str | None = None, error: str | None = None) -> None:
        now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        self.conn.execute(
            "INSERT INTO sync_state (adapter, resource, watermark, last_ok_at, last_error, retry_count) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(adapter, resource) DO UPDATE SET "
            "watermark = COALESCE(excluded.watermark, sync_state.watermark), "
            "last_ok_at = CASE WHEN excluded.last_error IS NULL THEN excluded.last_ok_at ELSE sync_state.last_ok_at END, "
            "last_error = excluded.last_error, "
            "retry_count = CASE WHEN excluded.last_error IS NULL THEN 0 ELSE sync_state.retry_count + 1 END",
            (adapter, resource, watermark, None if error else now, error, 0 if error is None else 1),
        )
        self._commit()

    def get_sync_state(self, adapter: str, resource: str) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM sync_state WHERE adapter=? AND resource=?", (adapter, resource)
        ).fetchone()
        return dict(row) if row else None

    def all_sync_state(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM sync_state ORDER BY adapter, resource")]
