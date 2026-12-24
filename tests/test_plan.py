import datetime

import pytest

from endurance_hub.service import plan as plan_service
from endurance_hub.service.plan import PlanError

EVENT = datetime.date(2027, 3, 1)
START = datetime.date(2026, 12, 24)


def make_plan(**kwargs):
    params = {
        "event_date": EVENT,
        "distance_m": 100_000,
        "sport": "Ride",
        "weekly_hours": 8,
        "ctl": 45,
        "start_date": START,
    }
    params.update(kwargs)
    return plan_service.generate_plan(**params)


def test_phase_boundaries():
    assert plan_service.phase_for(1) == "taper"
    assert plan_service.phase_for(2) == "taper"
    assert plan_service.phase_for(3) == "peak"
    assert plan_service.phase_for(5) == "peak"
    assert plan_service.phase_for(6) == "build"
    assert plan_service.phase_for(9) == "build"
    assert plan_service.phase_for(10) == "base"


def test_weekly_growth_never_exceeds_the_ramp_cap():
    plan = make_plan()
    tss = [week["tss"] for week in plan["weeks"]]
    growth = [
        tss[index] / tss[index - 1]
        for index in range(1, len(tss))
        if plan["weeks"][index]["phase"] != "taper"
    ]
    assert growth and all(ratio <= 1.10 + 1e-9 for ratio in growth)
    assert max(tss) <= 8 * plan_service.TSS_PER_HOUR_CAP


def test_first_week_matches_current_load_and_taper_reduces():
    plan = make_plan()
    weeks = plan["weeks"]
    assert weeks[0]["tss"] == 45 * 7
    assert weeks[-1]["phase"] == "taper"
    assert weeks[-1]["tss"] < weeks[-2]["tss"] < weeks[-3]["tss"]


def test_sessions_stay_inside_the_window():
    plan = make_plan()
    assert plan["summary"]["sessions"] == len(plan["sessions"])
    for session in plan["sessions"]:
        assert START.isoformat() <= session["local_date"] < EVENT.isoformat()
        assert session["tss"] > 0
        assert session["duration_s"] > 0
        assert session["payload"]["external_id"] == session["external_id"]
        assert session["payload"]["type"] == "Ride"
        assert session["payload"]["start_date_local"].startswith(session["local_date"])


def test_long_session_closes_the_week():
    plan = make_plan()
    week_end = (START + datetime.timedelta(days=7)).isoformat()
    first_week = [s for s in plan["sessions"] if s["local_date"] < week_end]
    assert "long" in first_week[-1]["name"]


def test_plan_is_deterministic():
    assert make_plan() == make_plan()


def test_invalid_requests_are_rejected():
    with pytest.raises(PlanError):
        make_plan(event_date=START)
    with pytest.raises(PlanError):
        make_plan(distance_m=0)
    with pytest.raises(PlanError):
        make_plan(weekly_hours=0)
    with pytest.raises(PlanError):
        make_plan(sport="")


def test_days_per_week_is_validated():
    with pytest.raises(PlanError):
        make_plan(days_per_week=8)
    with pytest.raises(PlanError):
        make_plan(days_per_week=0)
    plan = make_plan(days_per_week=3)
    assert plan["summary"]["sessions_per_week"] == 3


def test_icu_type_mapping():
    assert plan_service.icu_type("Ride") == "Ride"
    assert plan_service.icu_type("running") == "Run"
    assert plan_service.icu_type(None) == "Other"
