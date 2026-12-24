"""Intervals.icu adapter.

REST API, HTTP Basic auth with the literal username `API_KEY` and the personal
API key as password. Athlete id `0` resolves from the key. Wellness writes are
field-level merges: only the keys present in the payload are touched.
"""

import logging

import requests

from ..sports import canonical_sport

_LOGGER = logging.getLogger(__name__)
from ..timeutil import iso_seconds

SOURCE = "intervals"
BASE_URL = "https://intervals.icu/api/v1"

WELLNESS_FIELDS = (
    "restingHR", "hrv", "sleepSecs", "sleepScore", "avgSleepingHR",
    "respiration", "readiness", "weight", "bodyFat", "steps",
    "ctl", "atl", "rampRate",
)

ERROR_HINTS = {
    401: "认证失败，检查 intervals_icu.api_key",
    403: "无权限，检查 intervals_icu.api_key",
    404: "资源不存在，检查 intervals_icu.user_id",
    429: "请求限流，稍后重试",
}


class IntervalsError(Exception):
    """Intervals.icu request failed."""


def parse_wellness_day(raw: dict) -> dict:
    """Raw wellness day -> {field: value}, dropping empty fields."""
    return {field: raw.get(field) for field in WELLNESS_FIELDS if raw.get(field) is not None}


def is_available(raw: dict) -> bool:
    """ICU returns a stub for activities it does not expose (e.g. Strava-sourced).

    Those carry a `_note` and no metrics at all, so they must never be stored.
    Anything with a sport or a metric is treated as real.
    """
    if raw.get("_note"):
        return False
    return any(raw.get(key) is not None for key in ("type", "sport_type", "moving_time", "distance"))


def parse_activity(raw: dict) -> dict:
    start_local = raw.get("start_date_local") or ""
    activity_id = raw.get("id")
    return {
        "source_id": None if activity_id is None else str(activity_id),
        "start_utc": iso_seconds(raw.get("start_date")),
        "local_date": start_local[:10] or None,
        "sport": canonical_sport(raw.get("type") or raw.get("sport_type")),
        "name": raw.get("name"),
        "duration_s": raw.get("moving_time"),
        "distance_m": raw.get("distance"),
        "tss": raw.get("icu_training_load"),
        "avg_hr": raw.get("average_heartrate"),
        "max_hr": raw.get("max_heartrate"),
        "avg_power": raw.get("average_watts"),
        "raw": raw,
    }


def parse_event(raw: dict) -> dict:
    start_local = raw.get("start_date_local") or ""
    event_id = raw.get("external_id") or raw.get("id")
    return {
        "external_id": None if event_id is None else str(event_id),
        "local_date": start_local[:10] or None,
        "category": raw.get("category"),
        "sport": canonical_sport(raw.get("type") or raw.get("sport_type")),
        "name": raw.get("name"),
        "description": raw.get("description"),
        "payload": raw,
    }


class IntervalsAdapter:
    def __init__(self, user_id: str = "0", api_key: str = "", session=None, base_url: str = BASE_URL):
        self.user_id = user_id or "0"
        self.api_key = api_key
        self.session = session if session is not None else requests
        self.base_url = base_url.rstrip("/")

    def _request(self, method: str, path: str, **kwargs):
        url = f"{self.base_url}{path}"
        try:
            response = self.session.request(
                method, url, auth=("API_KEY", self.api_key), timeout=30, **kwargs
            )
        except Exception as e:
            raise IntervalsError(f"{method} {path} 网络失败: {e}") from e
        if response.status_code >= 400:
            hint = ERROR_HINTS.get(response.status_code)
            suffix = f"（{hint}）" if hint else ""
            raise IntervalsError(f"{method} {path} 失败 HTTP {response.status_code}: {response.text}{suffix}")
        return response

    def _json(self, method: str, path: str, **kwargs):
        response = self._request(method, path, **kwargs)
        try:
            return response.json()
        except Exception as e:
            raise IntervalsError(f"{method} {path} 响应不是 JSON: {e}") from e

    def wellness(self, oldest: str, newest: str) -> dict:
        """{local_date: {field: value}} for the requested range."""
        data = self._json(
            "GET",
            f"/athlete/{self.user_id}/wellness.json",
            params={"oldest": oldest, "newest": newest, "fields": ",".join(("id", *WELLNESS_FIELDS))},
        )
        days = {}
        for item in data or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            days[item["id"]] = parse_wellness_day(item)
        return days

    def activities(self, oldest: str, newest: str) -> list[dict]:
        data = self._json(
            "GET", f"/athlete/{self.user_id}/activities", params={"oldest": oldest, "newest": newest}
        )
        items = [item for item in (data or []) if isinstance(item, dict)]
        usable = [item for item in items if is_available(item)]
        if len(usable) < len(items):
            _LOGGER.warning(
                "Intervals.icu 返回 %d 条不可用活动（多为 Strava 来源），已跳过",
                len(items) - len(usable),
            )
        return [parse_activity(item) for item in usable]

    def events(self, oldest: str, newest: str) -> list[dict]:
        data = self._json(
            "GET", f"/athlete/{self.user_id}/events", params={"oldest": oldest, "newest": newest}
        )
        return [parse_event(item) for item in (data or []) if isinstance(item, dict)]

    def put_wellness(self, date: str, payload: dict) -> dict:
        """Field-level merge: only non-empty keys are sent, never null."""
        body = {"id": date, **{k: v for k, v in payload.items() if v is not None}}
        if len(body) == 1:
            return {}
        data = self._json("PUT", f"/athlete/{self.user_id}/wellness/{date}", json=body)
        return data if isinstance(data, dict) else {}

    def delete_events(self, external_ids: list[str]) -> int:
        """Delete calendar events created by this application, matched by external_id."""
        if not external_ids:
            return 0
        data = self._json(
            "PUT",
            f"/athlete/{self.user_id}/events/bulk-delete",
            json=[{"external_id": external_id} for external_id in external_ids],
        )
        if isinstance(data, int):
            return data
        deleted = data.get("eventsDeleted") if isinstance(data, dict) else None
        if isinstance(deleted, int):
            return deleted
        raise IntervalsError(f"删除事件返回了意外响应: {data!r}")

    def upsert_events(self, events: list[dict]) -> list:
        if not events:
            return []
        data = self._json(
            "POST",
            f"/athlete/{self.user_id}/events/bulk",
            params={"upsert": "true"},
            json=events,
        )
        return data if isinstance(data, list) else []
