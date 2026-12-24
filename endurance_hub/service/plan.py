"""Deterministic training-plan drafts.

Nothing here calls a model: phases come from the weeks left before the event,
weekly load ramps from the current fitness with a 10% cap, and intensity follows
an 80/20 split. Drafts are stored locally and only reach Intervals.icu through an
explicit commit.
"""

import datetime
import json

from ..sports import canonical_sport

RAMP_CAP = 0.10
TAPER_WEEKS = 2
PEAK_WEEKS = 3
BUILD_WEEKS = 4
LONG_SESSION_SHARE = 0.35
INTENSITY_SHARE = {"base": 0.10, "build": 0.20, "peak": 0.20, "taper": 0.10}
TAPER_FACTORS = {2: 0.70, 1: 0.45}
TSS_PER_HOUR_CAP = 110
LOW_INTENSITY_TSS_PER_MIN = 0.8
THRESHOLD_TSS_PER_MIN = 1.1

ICU_TYPES = {
    "cycling": "Ride",
    "running": "Run",
    "swimming": "Swim",
    "walking": "Walk",
    "hiking": "Hike",
    "strength": "Strength",
    "rowing": "Row",
    "skiing": "Ski",
}


class PlanError(ValueError):
    """The requested plan cannot be generated."""


def icu_type(sport: str | None) -> str:
    canonical = canonical_sport(sport)
    return ICU_TYPES.get(canonical, (canonical or "Other").title())


def phase_for(weeks_left: int) -> str:
    if weeks_left <= TAPER_WEEKS:
        return "taper"
    if weeks_left <= TAPER_WEEKS + PEAK_WEEKS:
        return "peak"
    if weeks_left <= TAPER_WEEKS + PEAK_WEEKS + BUILD_WEEKS:
        return "build"
    return "base"


def _weekly_targets(weeks_left_list: list[int], start_tss: float, cap_tss: float) -> list[int]:
    """Week 1 matches the current load; later weeks grow by at most RAMP_CAP.

    Each week is derived from the emitted (integer) previous week and floored, so
    rounding can never push growth past the cap.
    """
    targets = []
    previous = int(round(start_tss))
    for index, weeks_left in enumerate(weeks_left_list):
        if index == 0:
            value = previous
        elif weeks_left <= TAPER_WEEKS:
            value = int(round(previous * TAPER_FACTORS.get(weeks_left, 0.45)))
        else:
            value = int(min(previous * (1 + RAMP_CAP), cap_tss))
        targets.append(value)
        previous = value
    return targets


def _session_days(sessions: int) -> list[int]:
    if sessions <= 1:
        return [6]
    return [round(index * 6 / (sessions - 1)) for index in range(sessions)]


def _description(phase, week_index, weeks_left, tss, minutes, kind, reps) -> str:
    lines = [
        f"Phase: {phase} (week {week_index}, {weeks_left} week(s) to event)",
        f"Target: {tss} TSS, ~{minutes} min",
    ]
    if kind == "interval":
        lines += [
            "Warmup 15min Z1-Z2",
            f"Main: {reps} x 8min Z4, 3min Z1 recovery",
            "Cooldown 10min Z1",
        ]
    elif kind == "long":
        lines += ["Warmup 10min Z1-Z2", "Steady Z2, keep HR under the Z2 ceiling", "Cooldown 10min Z1"]
    else:
        lines += ["Steady Z2 throughout"]
    return "\n".join(lines)


def generate_plan(
    *,
    event_date: datetime.date,
    distance_m: float,
    sport: str,
    weekly_hours: float,
    ctl: float | None = None,
    start_date: datetime.date | None = None,
    days_per_week: int | None = None,
) -> dict:
    """Build weekly phases and daily session drafts for an event."""
    canonical = canonical_sport(sport)
    if canonical is None:
        raise PlanError("sport 不能为空")
    if distance_m <= 0:
        raise PlanError("distance_m 必须 > 0")
    if weekly_hours <= 0:
        raise PlanError("weekly_hours 必须 > 0")
    if days_per_week is not None and (isinstance(days_per_week, bool) or not 1 <= days_per_week <= 7):
        raise PlanError("days_per_week 必须在 1 到 7 之间")

    start = start_date or datetime.date.today()
    if event_date <= start:
        raise PlanError("event_date 必须晚于 start_date")

    total_days = (event_date - start).days
    weeks = max(1, -(-total_days // 7))
    weeks_left_list = [weeks - index for index in range(weeks)]

    cap_tss = weekly_hours * TSS_PER_HOUR_CAP
    start_tss = min(ctl * 7 if ctl else weekly_hours * 60 * 0.7, cap_tss)

    targets = _weekly_targets(weeks_left_list, start_tss, cap_tss)
    sessions_per_week = days_per_week or min(6, max(3, round(weekly_hours / 1.5)))
    offsets = _session_days(sessions_per_week)

    plan_weeks = []
    sessions = []
    for index, (weeks_left, weekly_tss) in enumerate(zip(weeks_left_list, targets)):
        phase = phase_for(weeks_left)
        week_start = start + datetime.timedelta(days=7 * index)
        intensity_tss = weekly_tss * INTENSITY_SHARE[phase]
        long_tss = weekly_tss * (LONG_SESSION_SHARE if phase != "taper" else 0.30)
        easy_tss = max(weekly_tss - intensity_tss - long_tss, 0)
        easy_count = max(len(offsets) - 2, 1)

        plan_weeks.append(
            {
                "week": index + 1,
                "start": week_start.isoformat(),
                "weeks_left": weeks_left,
                "phase": phase,
                "tss": weekly_tss,
            }
        )

        for position, offset in enumerate(offsets):
            if position == len(offsets) - 1:
                kind, tss = "long", long_tss
            elif position == len(offsets) - 2 and intensity_tss > 0:
                kind, tss = "interval", intensity_tss
            else:
                kind, tss = "easy", easy_tss / easy_count
            tss = int(round(tss))
            if tss <= 0:
                continue
            per_min = THRESHOLD_TSS_PER_MIN if kind == "interval" else LOW_INTENSITY_TSS_PER_MIN
            minutes = int(round(tss / per_min))
            session_date = week_start + datetime.timedelta(days=offset)
            if session_date >= event_date:
                continue
            name = f"{phase.title()} W{index + 1} · {kind}"
            external_id = f"eh-{session_date.isoformat()}-{canonical}-{position}"
            description = _description(
                phase, index + 1, weeks_left, tss, minutes, kind, reps=max(1, round(minutes * 0.5 / 11))
            )
            sessions.append(
                {
                    "external_id": external_id,
                    "local_date": session_date.isoformat(),
                    "category": "WORKOUT",
                    "sport": canonical,
                    "name": name,
                    "description": description,
                    "duration_s": minutes * 60,
                    "tss": tss,
                    "payload": {
                        "category": "WORKOUT",
                        "start_date_local": f"{session_date.isoformat()}T00:00:00",
                        "type": icu_type(canonical),
                        "name": name,
                        "description": description,
                        "external_id": external_id,
                    },
                }
            )

    return {
        "event": {"date": event_date.isoformat(), "distance_m": distance_m, "sport": canonical},
        "start_date": start.isoformat(),
        "weeks": plan_weeks,
        "sessions": sessions,
        "summary": {
            "weeks": weeks,
            "sessions": len(sessions),
            "peak_weekly_tss": max(targets),
            "final_weekly_tss": targets[-1],
            "sessions_per_week": sessions_per_week,
        },
    }


def latest_ctl(store) -> float | None:
    row = store.conn.execute(
        "SELECT ctl FROM wellness_daily WHERE ctl IS NOT NULL ORDER BY local_date DESC LIMIT 1"
    ).fetchone()
    return row["ctl"] if row else None


def save_drafts(store, sessions: list[dict], updated_at: str) -> int:
    for session in sessions:
        store.upsert_event(session, "local", updated_at, sync_status="draft")
    return len(sessions)


def commit_drafts(store, intervals, oldest: str, newest: str, dry_run: bool = False) -> dict:
    """Push local drafts to Intervals.icu. Drafts are only marked synced on success."""
    from .query import events

    drafts = events(store, oldest, newest, status="draft")
    report = {"drafts": len(drafts), "pushed": [], "errors": []}

    payloads = {}
    for event in drafts:
        try:
            payloads[event["external_id"]] = json.loads(event["payload_json"])
        except (TypeError, ValueError) as e:
            report["errors"].append({"external_id": event["external_id"], "error": f"草案载荷无法解析: {e}"})

    if dry_run or not payloads:
        report["payload"] = list(payloads.values())
        return report

    try:
        intervals.upsert_events(list(payloads.values()))
    except Exception as e:
        report["errors"].append({"error": str(e)})
        return report

    for external_id in payloads:
        store.mark_event_synced(external_id, "synced")
        report["pushed"].append(external_id)
    return report
