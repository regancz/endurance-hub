import datetime

from endurance_hub.service import recovery

DATE = "2026-12-24"
YESTERDAY = "2026-12-23"
FETCHED = "2026-12-24T00:00:00"
SPREAD = (-2, -1, 0, 1, 2)


def put(store, ownership, field, value, date=DATE, source="intervals"):
    store.apply_wellness_field(date, field, value, source, FETCHED, ownership)


def seed_baseline(store, ownership, field, base, spread=SPREAD, days=30, source="intervals"):
    end = datetime.date.fromisoformat(DATE) - datetime.timedelta(days=1)
    for i in range(days):
        date = (end - datetime.timedelta(days=i)).isoformat()
        store.apply_wellness_field(date, field, base + spread[i % len(spread)], source, FETCHED, ownership)


def level_of(store):
    return recovery.assess(store, DATE)


def test_all_green(store, ownership):
    seed_baseline(store, ownership, "hrv", 50)
    seed_baseline(store, ownership, "restingHR", 50)
    put(store, ownership, "hrv", 50)
    put(store, ownership, "restingHR", 50)
    put(store, ownership, "sleepSecs", 7 * 3600)
    put(store, ownership, "readiness", 80, source="garmin")
    put(store, ownership, "ctl", 50)
    put(store, ownership, "atl", 55)

    result = level_of(store)
    assert result["level"] == "green"
    assert result["missing"] == []
    assert result["guidance"]
    assert {s["metric"] for s in result["signals"]} == {"hrv", "restingHR", "sleepSecs", "readiness", "load"}


def test_hrv_thresholds(store, ownership):
    seed_baseline(store, ownership, "hrv", 50)  # mean 50, pstdev ~1.41
    put(store, ownership, "hrv", 44)
    assert level_of(store)["level"] == "red"

    put(store, ownership, "hrv", 48)
    assert level_of(store)["level"] == "yellow"

    put(store, ownership, "hrv", 50)
    assert level_of(store)["level"] == "green"


def test_hrv_high_is_not_penalised(store, ownership):
    seed_baseline(store, ownership, "hrv", 50)
    put(store, ownership, "hrv", 70)
    assert level_of(store)["level"] == "green"


def test_hrv_flat_baseline(store, ownership):
    seed_baseline(store, ownership, "hrv", 50, spread=(0,))
    put(store, ownership, "hrv", 47)
    assert level_of(store)["level"] == "yellow"

    put(store, ownership, "hrv", 50)
    assert level_of(store)["level"] == "green"


def test_resting_hr_thresholds(store, ownership):
    seed_baseline(store, ownership, "restingHR", 50)
    put(store, ownership, "restingHR", 59)
    assert level_of(store)["level"] == "red"

    put(store, ownership, "restingHR", 56)
    assert level_of(store)["level"] == "yellow"

    put(store, ownership, "restingHR", 50)
    assert level_of(store)["level"] == "green"


def test_sleep_rules(store, ownership):
    put(store, ownership, "sleepSecs", 5 * 3600)
    put(store, ownership, "sleepSecs", 5 * 3600, date=YESTERDAY)
    assert level_of(store)["level"] == "red"

    put(store, ownership, "sleepSecs", 6.2 * 3600)
    assert level_of(store)["level"] == "yellow"

    put(store, ownership, "sleepSecs", 7 * 3600)
    assert level_of(store)["level"] == "green"


def test_readiness_thresholds(store, ownership):
    put(store, ownership, "readiness", 30, source="garmin")
    assert level_of(store)["level"] == "red"

    put(store, ownership, "readiness", 50, source="garmin")
    assert level_of(store)["level"] == "yellow"

    put(store, ownership, "readiness", 80, source="garmin")
    assert level_of(store)["level"] == "green"


def test_load_ratio_thresholds(store, ownership):
    put(store, ownership, "ctl", 50)
    put(store, ownership, "atl", 80)
    assert level_of(store)["level"] == "red"

    put(store, ownership, "atl", 70)
    assert level_of(store)["level"] == "yellow"

    put(store, ownership, "atl", 55)
    assert level_of(store)["level"] == "green"


def test_overall_level_is_the_worst_signal(store, ownership):
    seed_baseline(store, ownership, "hrv", 50)
    put(store, ownership, "hrv", 50)
    put(store, ownership, "sleepSecs", 5 * 3600)
    put(store, ownership, "sleepSecs", 5 * 3600, date=YESTERDAY)

    result = level_of(store)
    assert result["level"] == "red"
    assert [s["level"] for s in result["signals"] if s["metric"] == "hrv"] == ["green"]


def test_empty_store_is_unknown(store):
    result = level_of(store)
    assert result["level"] == "unknown"
    assert result["signals"] == []
    assert set(result["missing"]) == {"hrv", "restingHR", "sleepSecs", "readiness", "ctl/atl"}


def test_thin_baseline_goes_to_missing(store, ownership):
    for i in range(3):
        date = (datetime.date.fromisoformat(DATE) - datetime.timedelta(days=i + 1)).isoformat()
        put(store, ownership, "hrv", 50, date=date)
    put(store, ownership, "hrv", 30)

    result = level_of(store)
    assert "hrv baseline" in result["missing"]
    assert result["level"] == "unknown"


def test_signals_carry_evidence(store, ownership):
    put(store, ownership, "readiness", 35, source="garmin")
    signal = level_of(store)["signals"][0]
    assert signal["metric"] == "readiness"
    assert signal["value"] == 35
    assert signal["source"] == "garmin"
    assert signal["fetched_at"] == FETCHED
    assert signal["rule"]
    assert signal["level"] == "red"
