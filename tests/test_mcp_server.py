import asyncio
import json

import pytest

pytest.importorskip("mcp")

from endurance_hub.mcp_server import build_server
from endurance_hub.store import Store

FETCHED = "2026-12-24T00:00:00"


def _write_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "db": str(tmp_path / "endurance.db"),
                "garmin": {"email": "a@b.c", "password": "x", "domain": "COM"},
                "intervals_icu": {"user_id": "0", "api_key": "k"},
                "sync": {"days": 7, "write_back": True},
            }
        ),
        encoding="utf-8",
    )
    return str(path)


def test_tools_are_registered_and_callable(tmp_path, ownership):
    store = Store(str(tmp_path / "endurance.db"))
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership)
    store.close()

    server = build_server(_write_config(tmp_path))
    tools = asyncio.run(server.list_tools())
    assert {tool.name for tool in tools} == {"daily_snapshot", "wellness_range", "activities"}

    result = asyncio.run(server.call_tool("daily_snapshot", {"date": "2026-12-24"}))
    payload = json.loads(result.content[0].text)
    assert payload["snapshot"]["wellness"]["hrv"]["value"] == 48
    assert payload["recovery"]["level"] in {"green", "yellow", "red", "unknown"}
    assert "lag_hours" in payload["freshness"]
