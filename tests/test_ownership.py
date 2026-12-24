import pytest

from endurance_hub.ownership import FILL_ONLY, NEVER, OWNER_WINS, Ownership, OwnershipError


def test_rule_falls_back_to_wildcard(ownership):
    assert ownership.rule("activities", "anything").priority == (
        "garmin", "intervals", "strava", "zwift",
    )
    assert ownership.rule("wellness", "nope") is None


def test_targets_exclude_the_owning_source(ownership):
    assert ownership.targets("wellness", "weight", "xiaomi") == ("intervals",)
    assert ownership.targets("wellness", "weight", "garmin") == ("intervals",)
    assert ownership.targets("wellness", "hrv", "intervals") == ()


def test_owner_wins(ownership):
    assert ownership.decide("wellness", "weight", None, None, 70.0, "garmin") is True
    assert ownership.decide("wellness", "weight", 70.0, "garmin", 71.0, "xiaomi") is True
    assert ownership.decide("wellness", "weight", 71.0, "xiaomi", 70.0, "garmin") is False
    assert ownership.decide("wellness", "weight", 71.0, "xiaomi", 99.0, "intervals") is False


def test_incoming_none_never_writes(ownership):
    assert ownership.decide("wellness", "weight", None, None, None, "garmin") is False


def test_unknown_field_defaults_to_fill_only():
    ownership = Ownership({})
    assert ownership.decide("wellness", "whatever", None, None, 1, "garmin") is True
    assert ownership.decide("wellness", "whatever", 1, "garmin", 2, "garmin") is False


def test_fill_only_and_never_modes():
    rule = {"f": {"priority": ["a"], "conflict": FILL_ONLY}, "g": {"priority": ["a"], "conflict": NEVER}}
    ownership = Ownership({"t": {k: Ownership._parse_rule("t", k, v) for k, v in rule.items()}})
    assert ownership.decide("t", "f", None, None, 1, "a") is True
    assert ownership.decide("t", "f", 1, "a", 2, "a") is False
    assert ownership.decide("t", "g", None, None, 1, "a") is False


def test_invalid_specs_raise(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("wellness:\n  weight: { priority: [], conflict: owner_wins }\n", encoding="utf-8")
    with pytest.raises(OwnershipError):
        Ownership.load(str(path))

    path.write_text("wellness:\n  weight: { priority: [garmin], conflict: whatever }\n", encoding="utf-8")
    with pytest.raises(OwnershipError):
        Ownership.load(str(path))

    with pytest.raises(OwnershipError):
        Ownership.load(str(tmp_path / "missing.yaml"))


def test_dedupe_config_defaults(ownership):
    assert ownership.dedupe_config("activities") == {"tolerance_seconds": 90, "duration_tolerance_pct": 5}
    assert ownership.dedupe_config("unknown") == {"tolerance_seconds": 90, "duration_tolerance_pct": 5}
    assert OWNER_WINS == "owner_wins"
