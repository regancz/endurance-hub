"""Race readiness from the unified dataset.

Four things can be judged from data: whether long sessions cover the distance,
whether fitness matches the distance, whether training has been consistent, and
whether the data is fresh enough to trust. This module scores those and names the
gaps. It is a data report, not a prescription.
"""

import datetime
from collections import Counter

from ..sports import canonical_sport
from . import query
from .plan import latest_ctl

WINDOW_DAYS = 56
LONG_SESSION_TARGET_RATIO = 0.8
CONSISTENCY_SESSIONS_PER_WEEK = 3
FRESHNESS_LIMIT_HOURS = 48
WEIGHTS = {"coverage": 0.4, "fitness": 0.3, "consistency": 0.2, "freshness": 0.1}

CHECKLIST = (
    "确认报名、出发时间与路线",
    "确认装备：鞋 / 车 / 胎压 / 码表 / 备用件",
    "确认补给方案，并在训练中演练过",
    "按计划进入 taper，不要在赛前补训练量",
)


class RaceError(ValueError):
    """The event cannot be assessed."""


def target_ctl(distance_m: float) -> float:
    """Rough fitness target for an event distance.

    A heuristic, not a physiological constant: it only makes the fitness
    component comparable across distances.
    """
    return max(35.0, min(90.0, 30.0 + distance_m / 1000 * 0.35))


def _level(score: int) -> str:
    if score >= 80:
        return "ready"
    if score >= 60:
        return "nearly"
    return "behind"


def _component(name, value, target, score, note) -> dict:
    return {
        "name": name,
        "value": value,
        "target": target,
        "score": round(max(0.0, min(1.0, score)), 3),
        "note": note,
    }


def assess_race(
    store,
    *,
    event_date: str,
    distance_m: float,
    sport: str,
    today: datetime.date | None = None,
) -> dict:
    canonical = canonical_sport(sport)
    if canonical is None:
        raise RaceError("sport 不能为空")
    if distance_m <= 0:
        raise RaceError("distance_m 必须 > 0")
    try:
        event = datetime.date.fromisoformat(event_date)
    except ValueError as e:
        raise RaceError(f"event_date 格式应为 YYYY-MM-DD: {event_date}") from e

    today = today or datetime.date.today()
    if event <= today:
        raise RaceError("event_date 必须晚于今天")

    days_to_event = (event - today).days
    # Align the window to whole ISO weeks so no partial week can be judged.
    window_start = today - datetime.timedelta(days=WINDOW_DAYS - 1)
    window_start -= datetime.timedelta(days=window_start.weekday())
    oldest = window_start.isoformat()
    newest = today.isoformat()

    rows = store.conn.execute(
        "SELECT local_date, distance_m FROM activities "
        "WHERE duplicate_of IS NULL AND sport = ? AND local_date BETWEEN ? AND ? "
        "ORDER BY distance_m DESC",
        (canonical, oldest, newest),
    ).fetchall()
    distances = [row["distance_m"] for row in rows if row["distance_m"]]
    longest = max(distances) if distances else 0.0

    coverage_target = distance_m * LONG_SESSION_TARGET_RATIO
    components = [
        _component(
            "coverage",
            round(longest, 1),
            round(coverage_target, 1),
            longest / coverage_target if coverage_target else 0.0,
            f"近 {WINDOW_DAYS} 天最长 {canonical} 训练 {longest / 1000:.1f} km，目标 {coverage_target / 1000:.1f} km",
        )
    ]

    ctl = latest_ctl(store)
    fitness_target = target_ctl(distance_m)
    components.append(
        _component(
            "fitness",
            ctl,
            round(fitness_target, 1),
            (ctl / fitness_target) if ctl else 0.0,
            "CTL 缺失" if ctl is None else f"CTL {ctl:.0f}，该距离参考值 {fitness_target:.0f}",
        )
    )

    weeks = Counter()
    for row in rows:
        if not row["local_date"]:
            continue
        day = datetime.date.fromisoformat(row["local_date"])
        weeks[day.isocalendar()[:2]] += 1

    # The current week is still in progress, so it is excluded from both sides.
    current_week = today.isocalendar()[:2]
    total_weeks = (today - window_start).days // 7
    completed_weeks = max(total_weeks, 1)
    consistent = sum(
        1
        for key, count in weeks.items()
        if key != current_week and count >= CONSISTENCY_SESSIONS_PER_WEEK
    )
    components.append(
        _component(
            "consistency",
            consistent,
            completed_weeks,
            consistent / completed_weeks,
            f"最近 {completed_weeks} 个完整周里有 {consistent} 周达到每周 {CONSISTENCY_SESSIONS_PER_WEEK} 次以上",
        )
    )

    lag = query.freshness(store)["lag_hours"]
    if lag is None:
        freshness_score, freshness_note = 0.0, "没有任何采集记录"
    elif lag <= FRESHNESS_LIMIT_HOURS:
        freshness_score, freshness_note = 1.0, f"数据滞后 {lag} 小时"
    else:
        freshness_score, freshness_note = 0.5, f"数据滞后 {lag} 小时，超过 {FRESHNESS_LIMIT_HOURS} 小时"
    components.append(_component("freshness", lag, FRESHNESS_LIMIT_HOURS, freshness_score, freshness_note))

    score = int(round(100 * sum(WEIGHTS[item["name"]] * item["score"] for item in components)))
    gaps = [item["note"] for item in components if item["score"] < 0.8]

    notes = []
    if days_to_event <= 21:
        notes.append("已进入 taper 窗口：不再追训练量，按计划减量")
    if not rows:
        notes.append(f"近 {WINDOW_DAYS} 天没有 {canonical} 记录，覆盖度与一致性无法判断")

    return {
        "event": {"date": event.isoformat(), "distance_m": distance_m, "sport": canonical},
        "days_to_event": days_to_event,
        "weeks_to_event": round(days_to_event / 7, 1),
        "score": score,
        "level": _level(score),
        "components": components,
        "gaps": gaps,
        "notes": notes,
        "checklist": list(CHECKLIST),
    }
