"""Deterministic recovery assessment.

Thresholds are explicit and fixed so the coaching skill never invents them.
Every verdict carries the evidence it was derived from: metric, value, source,
baseline and the rule that fired. Missing data is reported, never guessed.
"""

import datetime
import statistics

BASELINE_DAYS = 30
MIN_BASELINE_SAMPLES = 7
SLEEP_HARD_SECS = 6 * 3600
SLEEP_SOFT_SECS = 6.5 * 3600
RHR_YELLOW_BPM = 5
RHR_RED_BPM = 8
READINESS_YELLOW = 60
READINESS_RED = 40
LOAD_YELLOW = 1.3
LOAD_RED = 1.5

LEVEL_ORDER = {"green": 0, "yellow": 1, "red": 2}
GUIDANCE = {
    "green": "按计划训练",
    "yellow": "降强度：以低强度或恢复训练为主",
    "red": "休息或极低强度，优先恢复",
    "unknown": "数据不足，先同步再判断",
}


def _baseline(store, field: str, date: str, days: int = BASELINE_DAYS) -> dict:
    end = datetime.date.fromisoformat(date) - datetime.timedelta(days=1)
    start = end - datetime.timedelta(days=days - 1)
    samples = [row["value"] for row in store.wellness_series(field, start.isoformat(), end.isoformat())]
    if len(samples) < MIN_BASELINE_SAMPLES:
        return {"samples": len(samples), "mean": None, "std": None}
    return {
        "samples": len(samples),
        "mean": round(statistics.fmean(samples), 2),
        "std": round(statistics.pstdev(samples), 2),
    }


def _signal(metric, value, source, fetched_at, baseline, rule, level) -> dict:
    return {
        "metric": metric,
        "value": value,
        "source": source,
        "fetched_at": fetched_at,
        "baseline": baseline,
        "rule": rule,
        "level": level,
    }


def assess(store, date: str) -> dict:
    wellness = store.get_wellness(date)
    signals: list[dict] = []
    missing: list[str] = []

    hrv = wellness["hrv"]
    if hrv["value"] is None:
        missing.append("hrv")
    else:
        baseline = _baseline(store, "hrv", date)
        if baseline["mean"] is None:
            missing.append("hrv baseline")
        elif baseline["std"] == 0:
            level = "yellow" if hrv["value"] < baseline["mean"] else "green"
            rule = "基线无波动，低于基线记黄灯"
            signals.append(_signal("hrv", hrv["value"], hrv["source"], hrv["fetched_at"], baseline, rule, level))
        else:
            z = (hrv["value"] - baseline["mean"]) / baseline["std"]
            level = "red" if z <= -2 else "yellow" if z <= -1 else "green"
            rule = f"z={z:.2f}（≤-2 红，≤-1 黄）"
            signals.append(_signal("hrv", hrv["value"], hrv["source"], hrv["fetched_at"], baseline, rule, level))

    rhr = wellness["restingHR"]
    if rhr["value"] is None:
        missing.append("restingHR")
    else:
        baseline = _baseline(store, "restingHR", date)
        if baseline["mean"] is None:
            missing.append("restingHR baseline")
        else:
            delta = rhr["value"] - baseline["mean"]
            level = "red" if delta >= RHR_RED_BPM else "yellow" if delta >= RHR_YELLOW_BPM else "green"
            rule = f"较基线 {delta:+.1f} bpm（≥{RHR_YELLOW_BPM} 黄，≥{RHR_RED_BPM} 红）"
            signals.append(_signal("restingHR", rhr["value"], rhr["source"], rhr["fetched_at"], baseline, rule, level))

    sleep = wellness["sleepSecs"]
    if sleep["value"] is None:
        missing.append("sleepSecs")
    else:
        yesterday = (datetime.date.fromisoformat(date) - datetime.timedelta(days=1)).isoformat()
        previous = store.get_wellness(yesterday)["sleepSecs"]["value"]
        if sleep["value"] < SLEEP_HARD_SECS and previous is not None and previous < SLEEP_HARD_SECS:
            level = "red"
            rule = "连续两晚低于 6 小时"
        elif sleep["value"] < SLEEP_SOFT_SECS:
            level = "yellow"
            rule = "当晚低于 6.5 小时"
        else:
            level = "green"
            rule = "睡眠时长充足"
        signals.append(
            _signal("sleepSecs", sleep["value"], sleep["source"], sleep["fetched_at"],
                    {"previous_night": previous}, rule, level)
        )

    readiness = wellness["readiness"]
    if readiness["value"] is None:
        missing.append("readiness")
    else:
        level = "red" if readiness["value"] < READINESS_RED else "yellow" if readiness["value"] < READINESS_YELLOW else "green"
        rule = f"Garmin 训练准备度（<{READINESS_RED} 红，<{READINESS_YELLOW} 黄）"
        signals.append(_signal("readiness", readiness["value"], readiness["source"], readiness["fetched_at"], None, rule, level))

    ctl = wellness["ctl"]["value"]
    atl = wellness["atl"]["value"]
    if ctl is None or atl is None or ctl <= 0:
        missing.append("ctl/atl")
    else:
        ratio = atl / ctl
        level = "red" if ratio > LOAD_RED else "yellow" if ratio > LOAD_YELLOW else "green"
        rule = f"ATL/CTL={ratio:.2f}（>{LOAD_YELLOW} 黄，>{LOAD_RED} 红）"
        signals.append(
            _signal("load", round(ratio, 2), wellness["atl"]["source"], wellness["atl"]["fetched_at"],
                    {"ctl": ctl, "atl": atl}, rule, level)
        )

    if not signals:
        overall = "unknown"
    else:
        overall = max((s["level"] for s in signals), key=lambda level: LEVEL_ORDER[level])

    return {
        "date": date,
        "level": overall,
        "guidance": GUIDANCE[overall],
        "signals": signals,
        "missing": missing,
    }
