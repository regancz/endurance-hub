"""Garmin Connect adapter: daily wellness metrics, activities, body composition.

Parsers are ported from regancz/garmin-icu-sync so the proven field semantics
(respiration / readiness / avgSleepingHR / weight / bodyFat) stay identical.
"""

import datetime

from ..sports import canonical_sport
from ..timeutil import iso_seconds, parse_utc

SOURCE = "garmin"


def _number(value):
    """Keep real numbers only: some payloads carry dicts or strings where a metric belongs."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def parse_respiration(raw):
    if not isinstance(raw, dict):
        return None
    return _number(raw.get("avgSleepRespirationValue"))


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
    score = _number(latest.get("score"))
    return None if score is None else int(score)


def parse_avg_sleeping_hr(raw):
    if not isinstance(raw, dict):
        return None
    dto = raw.get("dailySleepDTO")
    if not isinstance(dto, dict):
        return None
    return _number(dto.get("avgHeartRate"))


def parse_sleep_secs(raw):
    dto = raw.get("dailySleepDTO") if isinstance(raw, dict) else None
    if not isinstance(dto, dict):
        return None
    return _number(dto.get("sleepTimeSeconds"))


def parse_sleep_score(raw):
    dto = raw.get("dailySleepDTO") if isinstance(raw, dict) else None
    if not isinstance(dto, dict):
        return None
    scores = dto.get("sleepScores")
    if not isinstance(scores, dict):
        return None
    overall = scores.get("overall")
    if not isinstance(overall, dict):
        return None
    return _number(overall.get("value"))


def parse_hrv(raw):
    """Last night's HRV average.

    The payload shape is inferred from garminconnect's `get_hrv_data` and is not
    yet verified against a live account, so anything unexpected yields None.
    """
    if not isinstance(raw, dict):
        return None
    summary = raw.get("hrvSummary")
    if not isinstance(summary, dict):
        return None
    return _number(summary.get("lastNightAvg"))


def parse_resting_hr(raw):
    """Resting heart rate from `get_rhr_day`; unverified against a live account."""
    if not isinstance(raw, dict):
        return None
    metrics = raw.get("allMetrics")
    if not isinstance(metrics, dict):
        return None
    metrics_map = metrics.get("metricsMap")
    if not isinstance(metrics_map, dict):
        return None
    entries = metrics_map.get("WELLNESS_RESTING_HEART_RATE")
    if not isinstance(entries, list) or not entries or not isinstance(entries[0], dict):
        return None
    return _number(entries[0].get("value"))


def _latest_weight_entry(raw):
    if not isinstance(raw, dict):
        return None
    entries = [e for e in (raw.get("dateWeightList") or []) if isinstance(e, dict)]
    if not entries:
        return None
    return max(entries, key=lambda e: e.get("date") or 0)


def parse_weight(raw):
    entry = _latest_weight_entry(raw)
    grams = _number(entry.get("weight")) if entry else None
    return None if grams is None else round(grams / 1000, 3)


def parse_body_fat(raw):
    entry = _latest_weight_entry(raw)
    return _number(entry.get("bodyFat")) if entry else None


def _first(raw: dict, *keys):
    for key in keys:
        if raw.get(key) is not None:
            return raw[key]
    return None


def parse_activity(raw: dict) -> dict:
    start_local = raw.get("startTimeLocal") or ""
    activity_id = raw.get("activityId")
    return {
        "source_id": None if activity_id is None else str(activity_id),
        "start_utc": iso_seconds(raw.get("startTimeGMT")),
        "local_date": start_local[:10] or None,
        "sport": canonical_sport((raw.get("activityType") or {}).get("typeKey")),
        "name": raw.get("activityName"),
        "duration_s": raw.get("duration"),
        "distance_m": raw.get("distance"),
        "tss": _first(raw, "activityTrainingLoad", "trainingStressScore"),
        "avg_hr": raw.get("averageHR"),
        "max_hr": raw.get("maxHR"),
        "avg_power": _first(raw, "avgPower", "averagePower"),
        "raw": raw,
    }


class GarminAdapter:
    def __init__(self, client):
        self.client = client

    def day_metrics(self, date: str) -> dict:
        body = self.client.get_body_composition(date, date)
        sleep = self.client.get_sleep_data(date)
        return {
            "respiration": parse_respiration(self.client.get_respiration_data(date)),
            "readiness": parse_readiness(self.client.get_training_readiness(date)),
            "avgSleepingHR": parse_avg_sleeping_hr(sleep),
            "sleepSecs": parse_sleep_secs(sleep),
            "sleepScore": parse_sleep_score(sleep),
            "hrv": parse_hrv(self.client.get_hrv_data(date)),
            "restingHR": parse_resting_hr(self.client.get_rhr_day(date)),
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
