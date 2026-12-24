import os
import time

import pytest

from endurance_hub.adapters import zwift


def record(name, start_utc="2026-12-24T02:00:00"):
    return {
        "source_id": name,
        "start_utc": start_utc,
        "local_date": start_utc[:10],
        "sport": "cycling",
        "name": name.removesuffix(".fit"),
        "duration_s": 3600,
        "distance_m": 30000,
        "tss": None,
        "raw": {},
    }


def write_fit(path, mtime):
    path.write_bytes(b"not a real fit file")
    os.utime(path, (mtime, mtime))


def test_local_date_is_derived_from_utc():
    assert zwift._local_date("2026-12-24T02:00:00") in {"2026-12-23", "2026-12-24", "2026-12-25"}
    assert zwift._local_date(None) is None


def test_missing_directory_raises(tmp_path):
    adapter = zwift.ZwiftAdapter(str(tmp_path / "nope"))
    with pytest.raises(zwift.ZwiftError):
        adapter.activities("2026-12-23", "2026-12-24")


def test_only_recent_files_inside_the_window_are_parsed(tmp_path, monkeypatch):
    now = time.time()
    write_fit(tmp_path / "recent.fit", now)
    write_fit(tmp_path / "old.fit", now - 40 * 86400)
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")

    parsed = []

    def fake_parse(path):
        parsed.append(os.path.basename(path))
        return record(os.path.basename(path))

    monkeypatch.setattr(zwift, "parse_fit_file", fake_parse)
    adapter = zwift.ZwiftAdapter(str(tmp_path))

    records = adapter.activities("2026-12-23", "2026-12-24")

    assert parsed == ["recent.fit"]
    assert [r["source_id"] for r in records] == ["recent.fit"]


def test_records_outside_the_window_are_dropped(tmp_path, monkeypatch):
    write_fit(tmp_path / "future.fit", time.time())
    monkeypatch.setattr(
        zwift, "parse_fit_file", lambda path: record("future.fit", start_utc="2026-12-30T02:00:00")
    )

    adapter = zwift.ZwiftAdapter(str(tmp_path))
    assert adapter.activities("2026-12-23", "2026-12-24") == []


def test_unparseable_files_are_skipped(tmp_path, monkeypatch):
    write_fit(tmp_path / "broken.fit", time.time())

    def boom(path):
        raise zwift.ZwiftError("bad file")

    monkeypatch.setattr(zwift, "parse_fit_file", boom)
    adapter = zwift.ZwiftAdapter(str(tmp_path))

    assert adapter.activities("2026-12-23", "2026-12-24") == []


def test_parse_fit_file_rejects_garbage(tmp_path):
    path = tmp_path / "broken.fit"
    path.write_bytes(b"definitely not a FIT file")
    with pytest.raises(zwift.ZwiftError):
        zwift.parse_fit_file(str(path))
