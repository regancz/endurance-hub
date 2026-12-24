"""Build source adapters from config.

Live clients are imported lazily so commands and tests that do not touch a
source stay free of optional dependencies.
"""

from .adapters.garmin import GarminAdapter
from .adapters.intervals import IntervalsAdapter
from .adapters.strava import StravaAdapter
from .adapters.xiaomi import build_reader
from .adapters.zwift import ZwiftAdapter


class SourceError(Exception):
    """A source could not be constructed."""


def build_garmin(config: dict) -> GarminAdapter:
    garmin = config["garmin"]
    try:
        from garminconnect import Garmin
    except ImportError as e:
        raise SourceError("缺少 garminconnect，请安装 endurance-hub[garmin]") from e
    client = Garmin(garmin["email"], garmin["password"], is_cn=garmin.get("domain") == "CN")
    client.login(tokenstore=garmin.get("tokenstore"))
    return GarminAdapter(client)


def build_intervals(config: dict) -> IntervalsAdapter:
    icu = config["intervals_icu"]
    return IntervalsAdapter(user_id=icu.get("user_id") or "0", api_key=icu["api_key"])


def build_xiaomi(config: dict):
    if "xiaomi" not in config:
        return None
    return build_reader(config["xiaomi"])


def build_strava(config: dict) -> StravaAdapter | None:
    strava = config.get("strava")
    if not strava:
        return None
    return StravaAdapter(
        client_id=strava["client_id"],
        client_secret=strava["client_secret"],
        refresh_token=strava["refresh_token"],
        access_token=strava.get("access_token"),
        expires_at=strava.get("expires_at") or 0,
    )


def build_zwift(config: dict) -> ZwiftAdapter | None:
    zwift = config.get("zwift")
    if not zwift:
        return None
    return ZwiftAdapter(zwift["fit_dir"])
