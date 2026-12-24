"""Zwift adapter: import rides from local FIT files.

Zwift has no public API, so activities are read from the FIT files Zwift writes
locally (or from a zoffline storage directory). Import is incremental: only files
modified inside the requested window are parsed.
"""

import datetime
import logging
import os

from ..sports import canonical_sport
from ..timeutil import iso_seconds, parse_utc

SOURCE = "zwift"

_LOGGER = logging.getLogger(__name__)


class ZwiftError(Exception):
    """FIT directory unusable or a file cannot be parsed."""


def _local_date(start_utc: str | None) -> str | None:
    parsed = parse_utc(start_utc)
    if parsed is None:
        return None
    return parsed.replace(tzinfo=datetime.timezone.utc).astimezone().date().isoformat()


def parse_fit_file(path: str) -> dict:
    try:
        from fitparse import FitFile
    except ImportError as e:
        raise ZwiftError("缺少 fitparse，请安装 endurance-hub[zwift]") from e

    try:
        fit = FitFile(path)
        session = next(iter(fit.get_messages("session")), None)
    except Exception as e:
        raise ZwiftError(f"无法解析 FIT 文件 {path}: {e}") from e
    if session is None:
        raise ZwiftError(f"FIT 文件缺少 session 记录: {path}")

    def value(name):
        try:
            return session.get_value(name)
        except Exception:
            return None

    start = value("start_time")
    start_utc = iso_seconds(start.isoformat()) if isinstance(start, datetime.datetime) else None
    sport = value("sport") or value("sub_sport")
    return {
        "source_id": os.path.basename(path),
        "start_utc": start_utc,
        "local_date": _local_date(start_utc),
        "sport": canonical_sport(str(sport) if sport else None),
        "name": os.path.splitext(os.path.basename(path))[0],
        "duration_s": value("total_elapsed_time"),
        "distance_m": value("total_distance"),
        "tss": None,
        "avg_hr": value("avg_heart_rate"),
        "max_hr": value("max_heart_rate"),
        "avg_power": value("avg_power"),
        "raw": {"file": os.path.basename(path)},
    }


class ZwiftAdapter:
    def __init__(self, fit_dir: str):
        self.fit_dir = os.path.expanduser(fit_dir)

    def activities(self, oldest: str, newest: str) -> list[dict]:
        if not os.path.isdir(self.fit_dir):
            raise ZwiftError(f"FIT 目录不存在: {self.fit_dir}")

        # A ride inside the window can only live in a file touched around that
        # time, so older files are skipped without parsing.
        cutoff = datetime.date.fromisoformat(oldest) - datetime.timedelta(days=1)
        cutoff_ts = datetime.datetime.combine(cutoff, datetime.time.min).timestamp()

        records = []
        for name in sorted(os.listdir(self.fit_dir)):
            if not name.lower().endswith(".fit"):
                continue
            path = os.path.join(self.fit_dir, name)
            try:
                if os.path.getmtime(path) < cutoff_ts:
                    continue
            except OSError as e:
                _LOGGER.warning("跳过无法读取的 FIT 文件 %s: %s", path, e)
                continue
            try:
                record = parse_fit_file(path)
            except ZwiftError as e:
                _LOGGER.warning("跳过无法解析的 FIT 文件: %s", e)
                continue
            local_date = record["local_date"]
            if not local_date or local_date < oldest or local_date > newest:
                continue
            records.append(record)
        return records
