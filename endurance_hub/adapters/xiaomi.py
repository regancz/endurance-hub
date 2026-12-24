"""Xiaomi smart-scale adapter (cloud token; BLE capture lands in v0.2).

Ported from regancz/garmin-icu-sync. Records are normalised into the canonical
body-composition shape so the sync engine can store them and push to Garmin.
"""

import datetime

from .xiaomi_client import XiaomiClient, unmarshal_fitness_data

SOURCE = "xiaomi"


class XiaomiReader:
    def __init__(self, client, model: str = "yunmai.scales.ms103"):
        self.client = client
        self.model = model

    def login(self, token: dict | None) -> dict | None:
        """Log in with the saved token; return a refreshed token when it changed."""
        if not token:
            return None
        self.client.set_credentials(
            user_id=token["userId"],
            ssecurity_encoded=token.get("ssecurity"),
            pass_token=token["passToken"],
        )
        return self.client.login_from_token() or None

    def fetch_weights(self) -> list:
        """Fetch weigh-ins, falling back to the legacy endpoint. Drops weight-less records."""
        try:
            weights = self.client.get_model_weights(self.model) or []
        except Exception:
            weights = []
        if not weights:
            raw = self.client.get_fitness_data_by_time(key="weight")
            weights = unmarshal_fitness_data(raw) or []
        return [w for w in weights if w.get("Weight")]


def to_body_composition(record: dict) -> dict:
    """Xiaomi weigh-in -> canonical body-composition record."""
    ts = int(record.get("Timestamp") or 0)

    def val(key):
        value = record.get(key)
        return value if value else None

    return {
        "ts_utc": ts,
        "local_date": datetime.date.fromtimestamp(ts).isoformat() if ts else None,
        "weight_kg": record.get("Weight"),
        "body_fat_pct": val("BodyFat"),
        "muscle_mass_kg": val("MuscleMass"),
        "body_water_pct": val("BodyWater"),
        "bone_mass_kg": val("BoneMass"),
        "basal_met": val("BasalMetabolism"),
        "metabolic_age": val("MetabolicAge"),
        "visceral_fat": val("VisceralFat"),
        "bmi": val("BMI"),
        "raw": record,
    }


def build_reader(config: dict) -> XiaomiReader:
    client = XiaomiClient(username=config.get("username"), password=config.get("password"))
    return XiaomiReader(client, model=config.get("model", "yunmai.scales.ms103"))
