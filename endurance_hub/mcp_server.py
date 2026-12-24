"""MCP server exposing the read-only tools, plus write tools when enabled.

    pip install "endurance-hub[mcp]"
    ENDURANCE_HUB_CONFIG=config.json python -m endurance_hub.mcp_server

Every tool takes an optional `athlete` so one server can serve several
datasets. Write tools stay hidden unless `mcp.allow_write` is true.
"""

import datetime
import os

from .config import load_config
from .db import ensure_parent
from .mcp_tools import get_activities, get_daily_snapshot, get_wellness_range
from .ownership import Ownership
from .profiles import resolve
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


class Registry:
    """Resolves athletes to their own store, opening each one lazily."""

    def __init__(self, config: dict, ownership_path: str):
        self.config = config
        self.ownership = Ownership.load(ownership_path)
        self._stores: dict[str, Store] = {}

    def profile(self, athlete: str | None = None) -> dict:
        return resolve(self.config, athlete)

    def store(self, athlete: str | None = None) -> Store:
        profile = self.profile(athlete)
        key = profile["athlete"]
        if key not in self._stores:
            ensure_parent(profile["db"])
            self._stores[key] = Store(profile["db"])
        return self._stores[key]


def _register_write_tools(server, registry: Registry) -> None:
    from .sources import build_intervals
    from .write_tools import commit_plan, delete_event, log_wellness, propose_plan

    @server.tool()
    def propose_training_plan(
        event_date: str,
        distance_m: float,
        sport: str,
        weekly_hours: float,
        start_date: str | None = None,
        save: bool = True,
        athlete: str | None = None,
    ) -> dict:
        """Generate a periodised plan and store it as local drafts. Nothing is pushed.

        Args:
            event_date: race date, YYYY-MM-DD.
            distance_m: race distance in metres.
            sport: e.g. "cycling" or "running".
            weekly_hours: hours available per week.
            start_date: plan start, defaults to today.
            save: store the sessions as local drafts.
            athlete: dataset to use, defaults to the configured default athlete.
        """
        return propose_plan(
            registry.store(athlete),
            event_date=event_date,
            distance_m=distance_m,
            sport=sport,
            weekly_hours=weekly_hours,
            start_date=start_date,
            save=save,
        )

    @server.tool()
    def commit_training_plan(
        oldest: str, newest: str, dry_run: bool = False, athlete: str | None = None
    ) -> dict:
        """Push local plan drafts to Intervals.icu.

        Args:
            oldest: first draft date, YYYY-MM-DD.
            newest: last draft date, YYYY-MM-DD.
            dry_run: return the payload without pushing.
            athlete: dataset to use, defaults to the configured default athlete.
        """
        intervals = build_intervals(registry.profile(athlete))
        return commit_plan(registry.store(athlete), intervals, oldest, newest, dry_run)

    @server.tool()
    def log_manual_wellness(date: str, fields: dict, athlete: str | None = None) -> dict:
        """Record manual wellness values; they win over device data for those fields.

        Args:
            date: YYYY-MM-DD.
            fields: e.g. {"weight": 71.2, "sleepSecs": 28800}.
            athlete: dataset to use, defaults to the configured default athlete.
        """
        return log_wellness(registry.store(athlete), registry.ownership, date, fields)

    @server.tool()
    def remove_event(external_id: str, athlete: str | None = None) -> dict:
        """Delete a local draft or event; synced events are removed upstream too.

        Args:
            external_id: the event's external id.
            athlete: dataset to use, defaults to the configured default athlete.
        """
        intervals = build_intervals(registry.profile(athlete))
        return delete_event(registry.store(athlete), intervals, external_id)


def build_server(config_path: str = "config.json", ownership_path: str = "ownership.yaml"):
    config = load_config(config_path)
    registry = Registry(config, ownership_path)
    server = _server_class()("endurance-hub")

    @server.tool()
    def daily_snapshot(date: str | None = None, athlete: str | None = None) -> dict:
        """One day of unified endurance data plus the recovery verdict.

        Args:
            date: YYYY-MM-DD, defaults to today.
            athlete: dataset to use, defaults to the configured default athlete.
        """
        return get_daily_snapshot(
            registry.store(athlete), date or datetime.date.today().isoformat()
        )

    @server.tool()
    def wellness_range(
        oldest: str, newest: str, fields: list[str] | None = None, athlete: str | None = None
    ) -> dict:
        """Daily wellness values with source and fetch time.

        Args:
            oldest: start date, YYYY-MM-DD.
            newest: end date, YYYY-MM-DD.
            fields: optional subset, e.g. ["hrv", "restingHR", "sleepSecs"].
            athlete: dataset to use, defaults to the configured default athlete.
        """
        return get_wellness_range(registry.store(athlete), oldest, newest, fields)

    @server.tool()
    def activities(
        oldest: str,
        newest: str,
        sport: str | None = None,
        limit: int = 50,
        athlete: str | None = None,
    ) -> dict:
        """Completed activities in a date range, cross-source duplicates removed.

        Args:
            oldest: start date, YYYY-MM-DD.
            newest: end date, YYYY-MM-DD.
            sport: optional filter, e.g. "cycling".
            limit: max rows, default 50.
            athlete: dataset to use, defaults to the configured default athlete.
        """
        return get_activities(registry.store(athlete), oldest, newest, sport, limit)

    @server.tool()
    def race_readiness(
        event_date: str, distance_m: float, sport: str, athlete: str | None = None
    ) -> dict:
        """Readiness for a target event: long-session coverage, fitness, consistency, freshness.

        Args:
            event_date: race date, YYYY-MM-DD.
            distance_m: race distance in metres.
            sport: e.g. "cycling" or "running".
            athlete: dataset to use, defaults to the configured default athlete.
        """
        return assess_race(
            registry.store(athlete), event_date=event_date, distance_m=distance_m, sport=sport
        )

    if config.get("mcp", {}).get("allow_write"):
        _register_write_tools(server, registry)

    return server


def main() -> None:
    build_server(
        os.environ.get("ENDURANCE_HUB_CONFIG", "config.json"),
        os.environ.get("ENDURANCE_HUB_OWNERSHIP", "ownership.yaml"),
    ).run()


if __name__ == "__main__":
    main()
