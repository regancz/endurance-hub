"""Write-side tools.

Drafts stay local until `commit_plan` pushes them, and manual wellness entries
are recorded with the `manual` source so they win over device data for the
fields they cover.
"""

import datetime

from .service import plan as plan_service
from .store import WELLNESS_COLUMNS
from .timeutil import utc_now_iso


def propose_plan(
    store,
    *,
    event_date: str,
    distance_m: float,
    sport: str,
    weekly_hours: float,
    start_date: str | None = None,
    save: bool = True,
) -> dict:
    """Generate a plan from current fitness; store it as local drafts when `save`."""
    plan = plan_service.generate_plan(
        event_date=datetime.date.fromisoformat(event_date),
        distance_m=distance_m,
        sport=sport,
        weekly_hours=weekly_hours,
        ctl=plan_service.latest_ctl(store),
        start_date=datetime.date.fromisoformat(start_date) if start_date else None,
    )
    saved = plan_service.save_drafts(store, plan["sessions"], utc_now_iso()) if save else 0
    return {**plan, "saved_drafts": saved}


def commit_plan(store, intervals, oldest: str, newest: str, dry_run: bool = False) -> dict:
    """Push local drafts to Intervals.icu; drafts are only marked synced on success."""
    return plan_service.commit_drafts(store, intervals, oldest, newest, dry_run)


def log_wellness(store, ownership, date: str, fields: dict) -> dict:
    """Record manual wellness values; unknown fields and non-numbers are skipped."""
    fetched_at = utc_now_iso()
    written = {}
    skipped = []
    for field, value in fields.items():
        if field not in WELLNESS_COLUMNS or isinstance(value, bool) or not isinstance(value, (int, float)):
            skipped.append(field)
            continue
        if store.apply_wellness_field(date, field, value, "manual", fetched_at, ownership):
            written[field] = value
        else:
            skipped.append(field)
    return {"date": date, "written": written, "skipped": skipped}


def delete_event(store, intervals, external_id: str) -> dict:
    """Delete a draft or event; an already-synced event is removed upstream first."""
    row = store.conn.execute(
        "SELECT sync_status FROM events WHERE external_id = ?", (external_id,)
    ).fetchone()
    if row is None:
        return {"external_id": external_id, "deleted": False, "reason": "not found"}

    remote = False
    if row["sync_status"] == "synced":
        if intervals is None:
            return {
                "external_id": external_id,
                "deleted": False,
                "reason": "event is synced but Intervals.icu is not configured",
            }
        try:
            intervals.delete_events([external_id])
        except Exception as e:
            return {"external_id": external_id, "deleted": False, "reason": str(e)}
        remote = True

    return {"external_id": external_id, "deleted": store.delete_event(external_id), "remote": remote}
