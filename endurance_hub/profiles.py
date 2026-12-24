"""Athlete profiles.

Each athlete gets its own dataset: a profile inherits the top-level config and
overrides what it needs, and its `db` (SQLite path or PostgreSQL DSN) points at
its own store. Nothing is shared between athletes, so a family or a coach's
roster can live in one config file without mixing data.
"""

from .config import validate

DEFAULT_ATHLETE = "default"
RESERVED_KEYS = ("athletes", "default_athlete")


class ProfileError(ValueError):
    """The requested athlete does not exist."""


def athlete_ids(config: dict) -> list[str]:
    athletes = config.get("athletes") or {}
    return sorted(athletes) if athletes else [DEFAULT_ATHLETE]


def default_athlete(config: dict) -> str:
    athletes = config.get("athletes") or {}
    if not athletes:
        return DEFAULT_ATHLETE
    default = config.get("default_athlete")
    return default if default in athletes else sorted(athletes)[0]


def resolve(config: dict, athlete: str | None = None) -> dict:
    """Return a fully validated config for one athlete."""
    athletes = config.get("athletes") or {}

    if not athletes:
        if athlete not in (None, DEFAULT_ATHLETE):
            raise ProfileError(f"未知 athlete: {athlete}")
        merged = {key: value for key, value in config.items() if key not in RESERVED_KEYS}
        merged["athlete"] = DEFAULT_ATHLETE
        return validate(merged)

    target = athlete or default_athlete(config)
    profile = athletes.get(target)
    if profile is None:
        raise ProfileError(f"未知 athlete: {target}（可选: {', '.join(sorted(athletes))}）")

    merged = {key: value for key, value in config.items() if key not in RESERVED_KEYS}
    for key, value in profile.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    merged["athlete"] = target
    # Profiles never share a dataset: an explicit per-athlete db wins, otherwise
    # each athlete gets its own file.
    merged["db"] = profile.get("db") or f"data/{target}.db"
    return validate(merged)
