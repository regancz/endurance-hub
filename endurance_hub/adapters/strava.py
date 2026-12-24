"""Strava adapter: OAuth2 refresh-token auth plus read-only activity polling.

Strava is read-only here: activities are pulled in, nothing is written back.
Its `suffer_score` is not a training stress score, so `tss` stays empty.
"""

import datetime
import time

import requests

from ..sports import canonical_sport
from ..timeutil import iso_seconds

SOURCE = "strava"
TOKEN_URL = "https://www.strava.com/oauth/token"
API_URL = "https://www.strava.com/api/v3"
PER_PAGE = 100

ERROR_HINTS = {
    401: "access_token 无效或已过期，检查 strava.refresh_token",
    403: "缺少权限，重新授权时勾选 activity:read",
    429: "触发限流（100 次/15 分钟，1000 次/天），稍后重试",
}


class StravaError(Exception):
    """Strava request failed."""


def parse_activity(raw: dict) -> dict:
    start_local = raw.get("start_date_local") or ""
    activity_id = raw.get("id")
    return {
        "source_id": None if activity_id is None else str(activity_id),
        "start_utc": iso_seconds(raw.get("start_date")),
        "local_date": start_local[:10] or None,
        "sport": canonical_sport(raw.get("sport_type") or raw.get("type")),
        "name": raw.get("name"),
        "duration_s": raw.get("moving_time"),
        "distance_m": raw.get("distance"),
        "tss": None,
        "avg_hr": raw.get("average_heartrate"),
        "max_hr": raw.get("max_heartrate"),
        "avg_power": raw.get("average_watts"),
        "raw": raw,
    }


class StravaAdapter:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        access_token: str | None = None,
        expires_at: int = 0,
        session=None,
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.access_token = access_token
        self.expires_at = int(expires_at or 0)
        self.session = session if session is not None else requests
        self._initial_token = (access_token, refresh_token, self.expires_at)

    @property
    def token(self) -> dict:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
        }

    @property
    def token_changed(self) -> bool:
        return (self.access_token, self.refresh_token, self.expires_at) != self._initial_token

    def _describe(self, response) -> str:
        try:
            data = response.json()
        except Exception:
            return getattr(response, "text", "") or ""
        return str(data) if not isinstance(data, dict) else str(data.get("message") or data)

    def _ensure_token(self) -> None:
        if self.access_token and self.expires_at > int(time.time()) + 60:
            return
        try:
            response = self.session.post(
                TOKEN_URL,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "refresh_token",
                    "refresh_token": self.refresh_token,
                },
                timeout=30,
            )
        except Exception as e:
            raise StravaError(f"刷新 token 网络失败: {e}") from e
        if response.status_code >= 400:
            hint = ERROR_HINTS.get(response.status_code)
            suffix = f"（{hint}）" if hint else ""
            raise StravaError(f"刷新 token 失败 HTTP {response.status_code}: {self._describe(response)}{suffix}")
        payload = response.json()
        if not isinstance(payload, dict) or not payload.get("access_token"):
            raise StravaError(f"刷新 token 响应缺少 access_token: {self._describe(response)}")
        self.access_token = payload["access_token"]
        self.refresh_token = payload.get("refresh_token") or self.refresh_token
        self.expires_at = int(payload.get("expires_at") or 0)

    def _get(self, path: str, params: dict):
        self._ensure_token()
        url = f"{API_URL}{path}"
        try:
            response = self.session.get(
                url,
                headers={"Authorization": f"Bearer {self.access_token}"},
                params=params,
                timeout=30,
            )
        except Exception as e:
            raise StravaError(f"GET {path} 网络失败: {e}") from e
        if response.status_code >= 400:
            hint = ERROR_HINTS.get(response.status_code)
            suffix = f"（{hint}）" if hint else ""
            raise StravaError(f"GET {path} 失败 HTTP {response.status_code}: {self._describe(response)}{suffix}")
        try:
            return response.json()
        except Exception as e:
            raise StravaError(f"GET {path} 响应不是 JSON: {e}") from e

    def activities(self, oldest: str, newest: str) -> list[dict]:
        """Activities starting at or after `oldest`, capped at `newest` (local dates)."""
        after = int(datetime.datetime.fromisoformat(f"{oldest}T00:00:00+00:00").timestamp())
        records: list[dict] = []
        page = 1
        while True:
            batch = self._get(
                "/athlete/activities", {"after": after, "per_page": PER_PAGE, "page": page}
            )
            if not isinstance(batch, list) or not batch:
                break
            for item in batch:
                if not isinstance(item, dict):
                    continue
                record = parse_activity(item)
                local_date = record["local_date"]
                if not local_date or local_date < oldest or local_date > newest:
                    continue
                records.append(record)
            if len(batch) < PER_PAGE:
                break
            page += 1
        return records
