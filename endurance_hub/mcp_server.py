"""MCP server exposing the read-only tools. Requires the `mcp` extra.

    pip install "endurance-hub[mcp]"
    ENDURANCE_HUB_CONFIG=config.json python -m endurance_hub.mcp_server
"""

import datetime
import os

from .config import load_config
from .mcp_tools import get_activities, get_daily_snapshot, get_wellness_range
from .store import Store


def _server_class():
    """mcp 2.x renamed FastMCP to MCPServer; both expose `.tool()` and `.run()`."""
    try:
        from mcp.server.mcpserver import MCPServer
        return MCPServer
    except ImportError:
        from mcp.server.fastmcp import FastMCP
        return FastMCP


def build_server(config_path: str = "config.json"):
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

    return server


def main() -> None:
    build_server(os.environ.get("ENDURANCE_HUB_CONFIG", "config.json")).run()


if __name__ == "__main__":
    main()
