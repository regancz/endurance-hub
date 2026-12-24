"""MCP server exposing the read-only tools, plus write tools when enabled.

    pip install "endurance-hub[mcp]"
    ENDURANCE_HUB_CONFIG=config.json python -m endurance_hub.mcp_server

Write tools stay hidden unless `mcp.allow_write` is true in the config.
"""

import datetime
import os

from .config import load_config
from .mcp_tools import get_activities, get_daily_snapshot, get_wellness_range
from .service.race import assess_race
from .store import Store


def _server_class():
    """mcp 2.x renamed FastMCP to MCPServer; both expose `.tool()` and `.run()`."""
    try:
        from mcp.server.mcpserver import MCPServer
        return MCPServer
    except ImportError:
        from mcp.server.fastmcp import FastMCP
        return FastMCP


def _register_write_tools(server, config, store, ownership_path: str) -> None:
    from .ownership import Ownership
    from .sources import build_intervals
    from .write_tools import commit_plan, delete_event, log_wellness, propose_plan

    ownership = Ownership.load(ownership_path)

    @server.tool()
    def propose_training_plan(
        event_date: str,
        distance_m: float,
        sport: str,
        weekly_hours: float,
        start_date: str | None = None,
        save: bool = True,
    ) -> dict:
        """Generate a periodised plan and store it as local drafts. Nothing is pushed.

        Args:
            event_date: race date, YYYY-MM-DD.
            distance_m: race distance in metres.
            sport: e.g. "cycling" or "running".
            weekly_hours: hours available per week.
            start_date: plan start, defaults to today.
            save: store the sessions as local drafts.
        """
        return propose_plan(
            store,
            event_date=event_date,
            distance_m=distance_m,
            sport=sport,
            weekly_hours=weekly_hours,
            start_date=start_date,
            save=save,
        )

    @server.tool()
    def commit_training_plan(oldest: str, newest: str, dry_run: bool = False) -> dict:
        """Push local plan drafts to Intervals.icu.

        Args:
            oldest: first draft date, YYYY-MM-DD.
            newest: last draft date, YYYY-MM-DD.
            dry_run: return the payload without pushing.
        """
        return commit_plan(store, build_intervals(config), oldest, newest, dry_run)

    @server.tool()
    def log_manual_wellness(date: str, fields: dict) -> dict:
        """Record manual wellness values; they win over device data for those fields.

        Args:
            date: YYYY-MM-DD.
            fields: e.g. {"weight": 71.2, "sleepSecs": 28800}.
        """
        return log_wellness(store, ownership, date, fields)

    @server.tool()
    def remove_event(external_id: str) -> dict:
        """Delete a local draft or event; synced events are removed upstream too.

        Args:
            external_id: the event's external id.
        """
        return delete_event(store, build_intervals(config), external_id)


def build_server(config_path: str = "config.json", ownership_path: str = "ownership.yaml"):
    config = load_config(config_path)
    store = Store(config["db"])
    server = _server_class()("endurance-hub")

    @server.tool()
    def daily_snapshot(date: str | None = None) -> dict:
        """One day of unified endurance data plus the recovery verdict.

        Args:
            date: YYYY-MM-DD, defaults to today.
        """
        return get_daily_snapshot(store, date or datetime.date.today().isoformat())

    @server.tool()
    def wellness_range(oldest: str, newest: str, fields: list[str] | None = None) -> dict:
        """Daily wellness values with source and fetch time.

        Args:
            oldest: start date, YYYY-MM-DD.
            newest: end date, YYYY-MM-DD.
            fields: optional subset, e.g. ["hrv", "restingHR", "sleepSecs"].
        """
        return get_wellness_range(store, oldest, newest, fields)

    @server.tool()
    def activities(oldest: str, newest: str, sport: str | None = None, limit: int = 50) -> dict:
        """Completed activities in a date range, cross-source duplicates removed.

        Args:
            oldest: start date, YYYY-MM-DD.
            newest: end date, YYYY-MM-DD.
            sport: optional filter, e.g. "cycling".
            limit: max rows, default 50.
        """
        return get_activities(store, oldest, newest, sport, limit)

    @server.tool()
    def race_readiness(event_date: str, distance_m: float, sport: str) -> dict:
        """Readiness for a target event: long-session coverage, fitness, consistency, freshness.

        Args:
            event_date: race date, YYYY-MM-DD.
            distance_m: race distance in metres.
            sport: e.g. "cycling" or "running".
        """
        return assess_race(store, event_date=event_date, distance_m=distance_m, sport=sport)

    if config.get("mcp", {}).get("allow_write"):
        _register_write_tools(server, config, store, ownership_path)

    return server


def main() -> None:
    build_server(
        os.environ.get("ENDURANCE_HUB_CONFIG", "config.json"),
        os.environ.get("ENDURANCE_HUB_OWNERSHIP", "ownership.yaml"),
    ).run()


if __name__ == "__main__":
    main()
