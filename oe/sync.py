"""Sync engine: fetch -> normalise -> resolve ownership -> store -> write back.

Every step is per-source and per-day: one failing source or day never aborts the
run, and re-running the same window is idempotent.
"""

import datetime

from .adapters.xiaomi import to_body_composition
from .config import update_xiaomi_token
from .timeutil import date_range, utc_now_iso

# Wellness write-back targets supported in v0.1. A target whose adapter is not
# configured is skipped, not an error.
WRITE_TARGETS = {
    "intervals": lambda garmin, intervals: intervals,
}


def _fail(report: dict, store, adapter: str, resource: str, error) -> None:
    message = str(error)
    report["errors"].append({"adapter": adapter, "resource": resource, "error": message})
    store.record_sync(adapter, resource, error=message)


def _date_of(ts: int) -> str:
    return datetime.date.fromtimestamp(ts).isoformat()


def _sync_xiaomi(reader, config, store, garmin, ownership, report, fetched_at, dry_run, config_path):
    """Fetch weigh-ins, store them, push new ones to Garmin. Returns latest record per date."""
    body_report = report["body_composition"]
    try:
        refreshed = reader.login(config["xiaomi"].get("token"))
        if refreshed and config_path:
            update_xiaomi_token(config_path, refreshed)
        records = reader.fetch_weights()
    except Exception as e:
        _fail(report, store, "xiaomi", "weights", e)
        return {}

    canonical = [to_body_composition(r) for r in records]
    canonical = [r for r in canonical if r["ts_utc"] and r["weight_kg"]]
    latest_by_date: dict[str, dict] = {}
    for record in canonical:
        if not dry_run:
            store.upsert_body_composition(record, "xiaomi", fetched_at)
        body_report["stored"] += 1
        date = record["local_date"]
        if date and (date not in latest_by_date or record["ts_utc"] > latest_by_date[date]["ts_utc"]):
            latest_by_date[date] = record

    if garmin is not None and ownership.targets("body_composition", "weight", "xiaomi"):
        stamps = sorted(r["ts_utc"] for r in canonical)
        existing = garmin.existing_weigh_in_timestamps(_date_of(stamps[0]), _date_of(stamps[-1]))
        for record in sorted(canonical, key=lambda r: r["ts_utc"]):
            label = record["local_date"] or str(record["ts_utc"])
            if record["ts_utc"] in existing:
                body_report["skipped"].append(label)
                continue
            if dry_run:
                body_report["pushed"].append(label)
                continue
            try:
                garmin.push_body_composition(record)
                body_report["pushed"].append(label)
            except Exception as e:
                body_report["errors"].append({"record": label, "error": str(e)})

    store.record_sync("xiaomi", "weights", watermark=fetched_at)
    return latest_by_date


def run_sync(
    config: dict,
    store,
    ownership,
    *,
    garmin=None,
    intervals=None,
    xiaomi=None,
    days: int | None = None,
    dry_run: bool = False,
    today: datetime.date | None = None,
    config_path: str | None = None,
) -> dict:
    sync_config = config.get("sync", {})
    days = days or sync_config.get("days", 7)
    write_back = sync_config.get("write_back", True)
    dates = date_range(days, today)
    oldest, newest = dates[0], dates[-1]
    fetched_at = utc_now_iso()

    report = {
        "dates": dates,
        "dry_run": dry_run,
        "wellness": {},
        "write_back": {},
        "write_back_skipped": {},
        "activities": {},
        "events": 0,
        "body_composition": {"stored": 0, "pushed": [], "skipped": [], "errors": []},
        "duplicates_linked": 0,
        "errors": [],
    }
    candidates: dict[str, dict[str, dict[str, object]]] = {date: {} for date in dates}

    if xiaomi is not None:
        latest_by_date = _sync_xiaomi(
            xiaomi, config, store, garmin, ownership, report, fetched_at, dry_run, config_path
        )
        for date, record in latest_by_date.items():
            if date not in candidates:
                continue
            if record.get("weight_kg") is not None:
                candidates[date].setdefault("weight", {})["xiaomi"] = record["weight_kg"]
            if record.get("body_fat_pct") is not None:
                candidates[date].setdefault("bodyFat", {})["xiaomi"] = record["body_fat_pct"]

    if garmin is not None:
        for date in dates:
            try:
                metrics = garmin.day_metrics(date)
            except Exception as e:
                _fail(report, store, "garmin", f"wellness:{date}", e)
                continue
            for field, value in metrics.items():
                if value is not None:
                    candidates[date].setdefault(field, {})["garmin"] = value
        store.record_sync("garmin", "wellness", watermark=newest)

    if intervals is not None:
        try:
            icu_days = intervals.wellness(oldest, newest)
        except Exception as e:
            _fail(report, store, "intervals", "wellness", e)
            icu_days = {}
        for date, fields in icu_days.items():
            if date not in candidates:
                continue
            for field, value in fields.items():
                candidates[date].setdefault(field, {})["intervals"] = value
        store.record_sync("intervals", "wellness", watermark=newest)

    apply = store.peek_wellness_field if dry_run else store.apply_wellness_field
    pending: dict[str, dict[str, dict]] = {}
    for date in dates:
        for field, by_source in candidates[date].items():
            rule = ownership.rule("wellness", field)
            order = rule.priority if rule else tuple(by_source)
            winner = next((source for source in order if source in by_source), None)
            if winner is None:
                continue
            value = by_source[winner]
            if not apply(date, field, value, winner, fetched_at, ownership):
                continue
            report["wellness"].setdefault(date, {})[field] = {"value": value, "source": winner}
            if write_back and not dry_run:
                for target in ownership.targets("wellness", field, winner):
                    pending.setdefault(date, {}).setdefault(target, {})[field] = value

    for date, targets in pending.items():
        for target, payload in targets.items():
            if target not in WRITE_TARGETS:
                _fail(report, store, target, f"write_back:{date}", RuntimeError(f"v0.1 不支持写回目标: {target}"))
                continue
            adapter = WRITE_TARGETS[target](garmin, intervals)
            if adapter is None:
                report["write_back_skipped"][date] = sorted(payload)
                continue
            try:
                adapter.put_wellness(date, payload)
                report["write_back"][date] = {target: sorted(payload)}
            except Exception as e:
                _fail(report, store, target, f"write_back:{date}", e)

    for source, adapter in (("garmin", garmin), ("intervals", intervals)):
        if adapter is None:
            continue
        try:
            records = adapter.activities(oldest, newest)
        except Exception as e:
            _fail(report, store, source, "activities", e)
            continue
        count = 0
        for record in records:
            if not record.get("source_id"):
                continue
            if not dry_run:
                store.upsert_activity(record, source, fetched_at)
            count += 1
        report["activities"][source] = count
        store.record_sync(source, "activities", watermark=newest)

    if intervals is not None:
        try:
            events = intervals.events(oldest, newest)
        except Exception as e:
            _fail(report, store, "intervals", "events", e)
            events = []
        for event in events:
            if not event.get("external_id"):
                continue
            if not dry_run:
                store.upsert_event(event, "intervals", fetched_at, sync_status="remote")
            report["events"] += 1

    if not dry_run:
        report["duplicates_linked"] = store.link_duplicates(ownership)

    return report
