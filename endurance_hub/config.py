"""Config loading and validation."""

import json
import os

REQUIRED_KEYS = (
    ("garmin", "email"),
    ("garmin", "password"),
    ("garmin", "domain"),
    ("intervals_icu", "api_key"),
)


class ConfigError(ValueError):
    """Config file missing or a field is invalid."""


def load_config(path: str) -> dict:
    if not os.path.exists(path):
        raise ConfigError(f"配置文件不存在: {path}")
    try:
        with open(path, encoding="utf-8") as handle:
            config = json.load(handle)
    except json.JSONDecodeError as e:
        raise ConfigError(f"配置文件不是合法 JSON: {e}") from e
    if not isinstance(config, dict):
        raise ConfigError("配置必须是 JSON 对象")

    for section, key in REQUIRED_KEYS:
        section_value = config.get(section)
        value = section_value.get(key) if isinstance(section_value, dict) else None
        if not value:
            raise ConfigError(f"配置缺少或为空: {section}.{key}")

    config.setdefault("db", "data/endurance-hub.db")
    config.setdefault("web", {"host": "127.0.0.1", "port": 8787})

    sync = config.get("sync")
    if sync is None:
        sync = {}
    if not isinstance(sync, dict):
        raise ConfigError("配置非法: sync 必须是对象")
    days = sync.get("days", 7)
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ConfigError("配置非法: sync.days 必须是 >= 1 的整数")
    write_back = sync.get("write_back", True)
    if not isinstance(write_back, bool):
        raise ConfigError("配置非法: sync.write_back 必须是布尔值")
    xiaomi_days = sync.get("xiaomi_days", 30)
    if isinstance(xiaomi_days, bool) or not isinstance(xiaomi_days, int) or xiaomi_days < 1:
        raise ConfigError("配置非法: sync.xiaomi_days 必须是 >= 1 的整数")
    config["sync"] = {"days": days, "write_back": write_back, "xiaomi_days": xiaomi_days}

    xiaomi = config.get("xiaomi")
    if xiaomi is not None:
        if not isinstance(xiaomi, dict):
            raise ConfigError("配置非法: xiaomi 必须是对象")
        if not xiaomi.get("username"):
            raise ConfigError("配置缺少或为空: xiaomi.username")
        token = xiaomi.get("token") or {}
        has_token = bool(token.get("userId") and token.get("passToken"))
        if not has_token and not xiaomi.get("password"):
            raise ConfigError("配置缺少 xiaomi.token 或 xiaomi.password")
        xiaomi.setdefault("model", "yunmai.scales.ms103")

    strava = config.get("strava")
    if strava is not None:
        if not isinstance(strava, dict):
            raise ConfigError("配置非法: strava 必须是对象")
        for key in ("client_id", "client_secret", "refresh_token"):
            if not strava.get(key):
                raise ConfigError(f"配置缺少或为空: strava.{key}")

    mcp = config.get("mcp")
    if mcp is not None:
        if not isinstance(mcp, dict):
            raise ConfigError("配置非法: mcp 必须是对象")
        allow_write = mcp.get("allow_write", False)
        if not isinstance(allow_write, bool):
            raise ConfigError("配置非法: mcp.allow_write 必须是布尔值")
        config["mcp"] = {"allow_write": allow_write}

    zwift = config.get("zwift")
    if zwift is not None:
        if not isinstance(zwift, dict):
            raise ConfigError("配置非法: zwift 必须是对象")
        if not isinstance(zwift.get("fit_dir"), str) or not zwift["fit_dir"]:
            raise ConfigError("配置缺少或为空: zwift.fit_dir")

    return config


def _write_config(path: str, config: dict) -> None:
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2, ensure_ascii=False)
    os.replace(tmp_path, path)


def update_xiaomi_token(path: str, token: dict) -> None:
    """Write a refreshed Xiaomi token back to the config file, leaving other fields intact."""
    with open(path, encoding="utf-8") as handle:
        config = json.load(handle)
    config.setdefault("xiaomi", {})["token"] = token
    _write_config(path, config)


def update_strava_token(path: str, token: dict) -> None:
    """Write refreshed Strava OAuth tokens back to the config file."""
    with open(path, encoding="utf-8") as handle:
        config = json.load(handle)
    config.setdefault("strava", {}).update(token)
    _write_config(path, config)
