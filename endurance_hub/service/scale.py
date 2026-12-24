"""Persist a decoded smart-scale reading."""

import datetime

from ..timeutil import utc_now_iso


def record_reading(store, ownership, reading: dict, fetched_at: str | None = None) -> dict:
    """Store a reading as a body-composition row and a wellness weight.

    `reading` must carry `weight_kg`; `body_fat_pct` and `measured_at` are optional.
    """
    weight = reading.get("weight_kg")
    if weight is None:
        raise ValueError("reading 缺少 weight_kg")

    fetched_at = fetched_at or utc_now_iso()
    measured = reading.get("measured_at")
    try:
        moment = datetime.datetime.fromisoformat(measured) if measured else datetime.datetime.now()
    except (TypeError, ValueError):
        moment = datetime.datetime.now()
    ts = int(moment.timestamp())
    local_date = datetime.date.fromtimestamp(ts).isoformat()

    record = {
        "ts_utc": ts,
        "local_date": local_date,
        "weight_kg": weight,
        "body_fat_pct": reading.get("body_fat_pct"),
        "raw": reading,
    }
    store.upsert_body_composition(record, "ble", fetched_at)

    wellness = {}
    if store.apply_wellness_field(local_date, "weight", weight, "ble", fetched_at, ownership):
        wellness["weight"] = weight
    if reading.get("body_fat_pct") is not None and store.apply_wellness_field(
        local_date, "bodyFat", reading["body_fat_pct"], "ble", fetched_at, ownership
    ):
        wellness["bodyFat"] = reading["body_fat_pct"]

    return {"local_date": local_date, "ts_utc": ts, "record": record, "wellness": wellness}
