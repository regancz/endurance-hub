from endurance_hub.sports import canonical_sport


def test_known_sports_are_canonicalised():
    assert canonical_sport("cycling") == "cycling"
    assert canonical_sport("Ride") == "cycling"
    assert canonical_sport("virtualRide") == "cycling"
    assert canonical_sport("Trail Running") == "running"
    assert canonical_sport("lap_swimming") == "swimming"
    assert canonical_sport("Strength Training") == "strength"


def test_unknown_sports_pass_through_normalised():
    assert canonical_sport("Padel") == "padel"
    assert canonical_sport("  Bouldering  ") == "bouldering"


def test_invalid_values_are_none():
    assert canonical_sport(None) is None
    assert canonical_sport("") is None
    assert canonical_sport("   ") is None
    assert canonical_sport(42) is None
