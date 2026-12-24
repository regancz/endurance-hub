import pytest

from endurance_hub import profiles
from endurance_hub.config import ConfigError, validate

BASE = {
    "garmin": {"email": "a@b.c", "password": "x", "domain": "COM"},
    "intervals_icu": {"user_id": "0", "api_key": "k"},
}


def test_single_athlete_config_has_one_default_profile():
    config = validate(dict(BASE))

    assert profiles.athlete_ids(config) == ["default"]
    assert profiles.default_athlete(config) == "default"

    profile = profiles.resolve(config)
    assert profile["athlete"] == "default"
    assert profile["db"] == "data/endurance-hub.db"

    with pytest.raises(profiles.ProfileError):
        profiles.resolve(config, "alice")


def test_profiles_inherit_override_and_own_their_dataset():
    config = validate(
        {
            **BASE,
            "athletes": {
                "alice": {"garmin": {"email": "alice@x", "password": "p", "domain": "COM"}},
                "bob": {
                    "db": "data/bob.db",
                    "intervals_icu": {"user_id": "9", "api_key": "z"},
                },
            },
            "default_athlete": "bob",
        },
        require_sources=False,
    )

    assert profiles.athlete_ids(config) == ["alice", "bob"]
    assert profiles.default_athlete(config) == "bob"
    assert profiles.resolve(config)["athlete"] == "bob"

    alice = profiles.resolve(config, "alice")
    assert alice["garmin"]["email"] == "alice@x"
    assert alice["intervals_icu"]["api_key"] == "k", "inherited from the top level"
    assert alice["db"] == "data/alice.db", "each athlete gets its own dataset"

    bob = profiles.resolve(config, "bob")
    assert bob["db"] == "data/bob.db"
    assert bob["intervals_icu"]["api_key"] == "z"


def test_a_profile_merges_sections_instead_of_replacing_them():
    config = validate(
        {
            **BASE,
            "sync": {"days": 7, "write_back": False},
            "athletes": {"alice": {"sync": {"days": 14}}},
        },
        require_sources=False,
    )

    sync = profiles.resolve(config, "alice")["sync"]

    assert sync == {"days": 14, "write_back": False, "xiaomi_days": 30}


def test_unknown_athlete_is_rejected():
    config = validate({**BASE, "athletes": {"alice": {}}}, require_sources=False)
    with pytest.raises(profiles.ProfileError):
        profiles.resolve(config, "carol")


def test_profile_must_satisfy_the_source_requirements():
    config = validate(
        {
            **BASE,
            "athletes": {"alice": {"garmin": {"email": "", "password": "", "domain": "COM"}}},
        },
        require_sources=False,
    )
    with pytest.raises(ConfigError):
        profiles.resolve(config, "alice")


def test_invalid_athletes_sections_are_rejected():
    with pytest.raises(ConfigError):
        validate({**BASE, "athletes": []}, require_sources=False)
    with pytest.raises(ConfigError):
        validate({**BASE, "athletes": {"a": 1}}, require_sources=False)
    with pytest.raises(ConfigError):
        validate({**BASE, "athletes": {"a": {}}, "default_athlete": "b"}, require_sources=False)
