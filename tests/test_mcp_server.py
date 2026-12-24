import asyncio
import json

import pytest

pytest.importorskip("mcp")

from endurance_hub.mcp_server import build_server
from endurance_hub.store import Store

FETCHED = "2026-12-24T00:00:00"
READ_TOOLS = {"daily_snapshot", "wellness_range", "activities", "race_readiness"}
WRITE_TOOLS = {
    "propose_training_plan",
    "commit_training_plan",
    "log_manual_wellness",
    "remove_event",
}


def _write_config(tmp_path, allow_write=False):
    config = {
        "db": str(tmp_path / "endurance.db"),
        "garmin": {"email": "a@b.c", "password": "x", "domain": "COM"},
        "intervals_icu": {"user_id": "0", "api_key": "k"},
        "sync": {"days": 7, "write_back": True},
    }
    if allow_write:
        config["mcp"] = {"allow_write": True}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return str(path)


def _tool_names(server):
    return {tool.name for tool in asyncio.run(server.list_tools())}


def test_tools_are_registered_and_callable(tmp_path, ownership):
    store = Store(str(tmp_path / "endurance.db"))
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership)
    store.close()

    server = build_server(_write_config(tmp_path))
    assert _tool_names(server) == READ_TOOLS

    result = asyncio.run(server.call_tool("daily_snapshot", {"date": "2026-12-24"}))
    payload = json.loads(result.content[0].text)
    assert payload["snapshot"]["wellness"]["hrv"]["value"] == 48
    assert payload["recovery"]["level"] in {"green", "yellow", "red", "unknown"}
    assert "lag_hours" in payload["freshness"]


def test_tools_read_the_selected_athlete(tmp_path, ownership):
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "garmin": {"email": "a@b.c", "password": "x", "domain": "COM"},
                "intervals_icu": {"user_id": "0", "api_key": "k"},
                "athletes": {
                    "alice": {"db": str(tmp_path / "alice.db")},
                    "bob": {"db": str(tmp_path / "bob.db")},
                },
            }
        ),
        encoding="utf-8",
    )
    for name, hrv in (("alice", 48), ("bob", 70)):
        store = Store(str(tmp_path / f"{name}.db"))
        store.apply_wellness_field("2026-12-24", "hrv", hrv, "intervals", FETCHED, ownership)
        store.close()

    server = build_server(str(config_path))

    def hrv_for(athlete):
        result = asyncio.run(
            server.call_tool("daily_snapshot", {"date": "2026-12-24", "athlete": athlete})
        )
        return json.loads(result.content[0].text)["snapshot"]["wellness"]["hrv"]["value"]

    assert hrv_for("alice") == 48
    assert hrv_for("bob") == 70


def test_registry_creates_the_parent_directory(tmp_path, ownership):
    from endurance_hub.mcp_server import Registry

    config = {
        "garmin": {"email": "a@b.c", "password": "x", "domain": "COM"},
        "intervals_icu": {"user_id": "0", "api_key": "k"},
        "athletes": {"alice": {"db": str(tmp_path / "nested" / "alice.db")}},
    }
    registry = Registry(config, "ownership.yaml")

    store = registry.store("alice")
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, registry.ownership)

    assert (tmp_path / "nested" / "alice.db").exists()


def test_write_tools_are_hidden_by_default(tmp_path):
    assert _tool_names(build_server(_write_config(tmp_path))) == READ_TOOLS


def test_write_tools_appear_when_enabled(tmp_path):
    server = build_server(_write_config(tmp_path, allow_write=True))
    assert _tool_names(server) == READ_TOOLS | WRITE_TOOLS


def test_propose_tool_generates_a_plan(tmp_path):
    server = build_server(_write_config(tmp_path, allow_write=True))

    result = asyncio.run(
        server.call_tool(
            "propose_training_plan",
            {
                "event_date": "2027-01-05",
                "distance_m": 100000,
                "sport": "cycling",
                "weekly_hours": 8,
                "start_date": "2026-12-24",
                "save": False,
            },
        )
    )
    payload = json.loads(result.content[0].text)
    assert payload["summary"]["sessions"] > 0
    assert payload["saved_drafts"] == 0
