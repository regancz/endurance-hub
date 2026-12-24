"""Read-only tools for agents.

Plain functions over the store so the same code backs the MCP server, the CLI
and the coaching skill scripts. Nothing here writes.
"""

from .service import query, recovery


def get_daily_snapshot(store, date: str) -> dict:
    """One day in full: wellness with per-field provenance, activities, planned
    events, body composition, the recovery verdict and data freshness."""
    return {
        "snapshot": query.daily_snapshot(store, date),
        "recovery": recovery.assess(store, date),
        "freshness": query.freshness(store),
    }


def get_wellness_range(store, oldest: str, newest: str, fields: list[str] | None = None) -> dict:
    """Daily wellness values with source and fetch time for a date range."""
    return {
        "range": [oldest, newest],
        "days": query.wellness_range(store, oldest, newest, fields),
    }


def get_activities(store, oldest: str, newest: str, sport: str | None = None, limit: int = 50) -> dict:
    """Completed activities in a date range, cross-source duplicates removed."""
    return {"activities": query.activities(store, oldest, newest, sport, limit)}
