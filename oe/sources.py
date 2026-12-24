"""Build source adapters from config.

Live clients are imported lazily so commands and tests that do not touch a
source stay free of optional dependencies.
"""

from .adapters.garmin import GarminAdapter
from .adapters.intervals import IntervalsAdapter
from .adapters.xiaomi import build_reader


class SourceError(Exception):
    """A source could not be constructed."""


def build_garmin(config: dict) -> GarminAdapter:
    garmin = config["garmin"]
    try:
        from garminconnect import Garmin
    except ImportError as e:
        raise SourceError("缺少 garminconnect，请安装 openendurance[garmin]") from e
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
