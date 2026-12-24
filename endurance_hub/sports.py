"""Canonical sport names.

Every source spells sports differently — Garmin says `cycling`, Intervals.icu
says `Ride`, Strava says `ride` — while cross-source deduplication only matches
activities with the same sport. Everything is normalised here first.
"""

CANONICAL_SPORTS = {
    # cycling
    "cycling": "cycling",
    "ride": "cycling",
    "biking": "cycling",
    "virtualride": "cycling",
    "virtual_ride": "cycling",
    "indoor_cycling": "cycling",
    "road_biking": "cycling",
    "mountain_biking": "cycling",
    "gravel_cycling": "cycling",
    "ebikeride": "cycling",
    "handcycling": "cycling",
    # running
    "running": "running",
    "run": "running",
    "trail_running": "running",
    "treadmill_running": "running",
    "street_running": "running",
    "track_running": "running",
    "virtualrun": "running",
    "virtual_run": "running",
    # swimming
    "swimming": "swimming",
    "swim": "swimming",
    "lap_swimming": "swimming",
    "pool_swimming": "swimming",
    "open_water_swimming": "swimming",
    # walking / hiking
    "walking": "walking",
    "walk": "walking",
    "hiking": "hiking",
    "hike": "hiking",
    # strength
    "strength_training": "strength",
    "strength": "strength",
    "weight_training": "strength",
    # rowing
    "rowing": "rowing",
    "row": "rowing",
    "indoor_rowing": "rowing",
    # skiing
    "skiing": "skiing",
    "ski": "skiing",
    "alpine_skiing": "skiing",
    "nordic_skiing": "skiing",
    "cross_country_skiing": "skiing",
}


def canonical_sport(value) -> str | None:
    """Normalise a source's sport label; unknown sports pass through lower-cased."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower().replace(" ", "_").replace("-", "_")
    if not key:
        return None
    return CANONICAL_SPORTS.get(key, key)
