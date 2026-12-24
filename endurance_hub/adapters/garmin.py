"""Garmin Connect adapter: daily wellness metrics, activities, body composition.

Parsers are ported from regancz/garmin-icu-sync so the proven field semantics
(respiration / readiness / avgSleepingHR / weight / bodyFat) stay identical.
"""

import datetime

from ..timeutil import iso_seconds, parse_utc

SOURCE = "garmin"


def parse_respiration(raw):
    if not isinstance(raw, dict):
        return None
    return raw.get("avgSleepRespirationValue")


def _snapshot_ts(snapshot: dict) -> str:
    return snapshot.get("timestamp") or snapshot.get("timestampLocal") or ""


def _more_recent(a: dict, b: dict) -> bool:
    va, vb = _snapshot_ts(a), _snapshot_ts(b)
    da, db = parse_utc(va), parse_utc(vb)
    if da is not None and db is not None:
        return da > db
    return va > vb


def parse_readiness(raw):
    if isinstance(raw, dict):
        snapshots = [raw]
    elif isinstance(raw, list):
        snapshots = [s for s in raw if isinstance(s, dict)]
    else:
        return None
    if not snapshots:
        return None
    latest = snapshots[0]
    for snapshot in snapshots[1:]:
        if _more_recent(snapshot, latest):
            latest = snapshot
    score = latest.get("score")
    return None if score is None else int(score)


def parse_avg_sleeping_hr(raw):
    if not isinstance(raw, dict):
        return None
    dto = raw.get("dailySleepDTO")
    if not isinstance(dto, dict):
        return None
    return dto.get("avgHeartRate")


def _latest_weight_entry(raw):
    if not isinstance(raw, dict):
        return None
    entries = [e for e in (raw.get("dateWeightList") or []) if isinstance(e, dict)]
    if not entries:
        return None
    return max(entries, key=lambda e: e.get("date") or 0)


def parse_weight(raw):
    entry = _latest_weight_entry(raw)
    grams = entry.get("weight") if entry else None
    return None if grams is None else round(grams / 1000, 3)


def parse_body_fat(raw):
    entry = _latest_weight_entry(raw)
    return entry.get("bodyFat") if entry else None


def parse_activity(raw: dict) -> dict:
    start_local = raw.get("startTimeLocal") or ""
    activity_id = raw.get("activityId")
    return {
        "source_id": None if activity_id is None else str(activity_id),
        "start_utc": iso_seconds(raw.get("startTimeGMT")),
        "local_date": start_local[:10] or None,
        "sport": (raw.get("activityType") or {}).get("typeKey"),
        "name": raw.get("activityName"),
        "duration_s": raw.get("duration"),
        "distance_m": raw.get("distance"),
        "tss": raw.get("trainingStressScore"),
        "avg_hr": raw.get("averageHR"),
        "max_hr": raw.get("maxHR"),
        "avg_power": raw.get("averagePower"),
        "raw": raw,
    }


class GarminAdapter:
    def __init__(self, client):
        self.client = client

    def day_metrics(self, date: str) -> dict:
        body = self.client.get_body_composition(date, date)
        return {
            "respiration": parse_respiration(self.client.get_respiration_data(date)),
            "readiness": parse_readiness(self.client.get_training_readiness(date)),
            "avgSleepingHR": parse_avg_sleeping_hr(self.client.get_sleep_data(date)),
            "weight": parse_weight(body),
            "bodyFat": parse_body_fat(body),
        }

    def activities(self, oldest: str, newest: str) -> list[dict]:
        raw = self.client.get_activities_by_date(oldest, newest) or []
        return [parse_activity(item) for item in raw if isinstance(item, dict)]

    def existing_weigh_in_timestamps(self, oldest: str, newest: str) -> set:
        """UTC second-level timestamps already stored in Garmin (timestampGMT, not local date)."""
        existing = set()
        try:
            data = self.client.get_weigh_ins(oldest, newest) or {}
        except Exception:
            return existing
        for summary in data.get("dailyWeightSummaries") or []:
            for metric in summary.get("allWeightMetrics") or []:
                if metric.get("timestampGMT"):
                    existing.add(int(metric["timestampGMT"] // 1000))
            latest = summary.get("latestWeight") or {}
            if latest.get("timestampGMT"):
                existing.add(int(latest["timestampGMT"] // 1000))
        return existing

    def push_body_composition(self, record: dict) -> None:
        timestamp = datetime.datetime.fromtimestamp(record["ts_utc"]).isoformat(timespec="seconds")
        self.client.add_body_composition(
            timestamp=timestamp,
            weight=record["weight_kg"],
            percent_fat=record.get("body_fat_pct"),
            percent_hydration=record.get("body_water_pct"),
            bone_mass=record.get("bone_mass_kg"),
            muscle_mass=record.get("muscle_mass_kg"),
            basal_met=record.get("basal_met"),
            metabolic_age=record.get("metabolic_age"),
            visceral_fat_rating=record.get("visceral_fat"),
            bmi=record.get("bmi"),
        )
