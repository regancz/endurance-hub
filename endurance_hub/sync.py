"""Sync engine: fetch -> normalise -> resolve ownership -> store -> write back.

Every step is per-source and per-day: one failing source or day never aborts the
run, and re-running the same window is idempotent. A dry run writes nothing at
all — no rows, no watermarks, no token refresh.
"""

import datetime

from .adapters.xiaomi import to_body_composition
from .config import update_strava_token, update_xiaomi_token
from .timeutil import date_range, utc_now_iso

# Wellness write-back targets this version implements. A supported target whose
# adapter is not configured is skipped, not an error.
SUPPORTED_WRITE_TARGETS = ("intervals",)

DEFAULT_XIAOMI_PUSH_DAYS = 30


def _fail(report: dict, store, adapter: str, resource: str, error, dry_run: bool = False) -> None:
    message = str(error)
    report["errors"].append({"adapter": adapter, "resource": resource, "error": message})
    if not dry_run:
        store.record_sync(adapter, resource, error=message)


def _record(store, adapter: str, resource: str, watermark: str, dry_run: bool) -> None:
    if not dry_run:
        store.record_sync(adapter, resource, watermark=watermark)


def _date_of(ts: int) -> str:
    return datetime.date.fromtimestamp(ts).isoformat()


def _sync_xiaomi(reader, config, store, garmin, ownership, report, fetched_at, dry_run, config_path, athlete):
    """Fetch weigh-ins, store them all, push only a recent window to Garmin.

    Returns the latest record per date so the wellness pass can use them.
    """
    body_report = report["body_composition"]
    try:
        refreshed = reader.login(config["xiaomi"].get("token"))
        if refreshed and config_path and not dry_run:
            update_xiaomi_token(config_path, refreshed, athlete)
        records = reader.fetch_weights()
    except Exception as e:
        _fail(report, store, "xiaomi", "weights", e, dry_run)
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

    # The scale returns its full history; pushing all of it on the first run would
    # write thousands of weigh-ins into Garmin, so only a recent window goes out.
    push_days = config.get("sync", {}).get("xiaomi_days", DEFAULT_XIAOMI_PUSH_DAYS)
    cutoff = int((datetime.datetime.now() - datetime.timedelta(days=push_days)).timestamp())
    pushable = [record for record in canonical if record["ts_utc"] >= cutoff]

    if pushable and garmin is not None and ownership.targets("body_composition", "weight", "xiaomi"):
        stamps = sorted(r["ts_utc"] for r in pushable)
        existing = garmin.existing_weigh_in_timestamps(_date_of(stamps[0]), _date_of(stamps[-1]))
        for record in sorted(pushable, key=lambda r: r["ts_utc"]):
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

    _record(store, "xiaomi", "weights", fetched_at, dry_run)
    return latest_by_date


def run_sync(
    config: dict,
    store,
    ownership,
    *,
    garmin=None,
    intervals=None,
    xiaomi=None,
    strava=None,
    zwift=None,
    days: int | None = None,
    dry_run: bool = False,
    today: datetime.date | None = None,
    config_path: str | None = None,
    athlete: str | None = None,
) -> dict:
    sync_config = config.get("sync", {})
    days = sync_config.get("days", 7) if days is None else days
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("days 必须是 >= 1 的整数")
    write_back = sync_config.get("write_back", True)
    dates = date_range(days, today)
    oldest, newest = dates[0], dates[-1]
    fetched_at = utc_now_iso()

    report = {
        "dates": dates,
        "dry_run": dry_run,
        "wellness": {},
        "write_back": {},
        "write_back_preview": {},
        "write_back_skipped": {},
        "activities": {},
        "events": 0,
        "body_composition": {"stored": 0, "pushed": [], "skipped": [], "errors": []},
        "duplicates_linked": 0,
        "errors": [],
    }
    candidates: dict[str, dict[str, dict[str, object]]] = {date: {} for date in dates}

    with store.batch():
        if xiaomi is not None:
            latest_by_date = _sync_xiaomi(
                xiaomi, config, store, garmin, ownership, report, fetched_at, dry_run, config_path, athlete
            )
            for date, record in latest_by_date.items():
                if date not in candidates:
                    continue
                if record.get("weight_kg") is not None:
                    candidates[date].setdefault("weight", {})["xiaomi"] = record["weight_kg"]
                if record.get("body_fat_pct") is not None:
                    candidates[date].setdefault("bodyFat", {})["xiaomi"] = record["body_fat_pct"]

        if garmin is not None:
            failed = False
            for date in dates:
                try:
                    metrics = garmin.day_metrics(date)
                except Exception as e:
                    failed = True
                    _fail(report, store, "garmin", f"wellness:{date}", e, dry_run)
                    continue
                for field, value in metrics.items():
                    if value is not None:
                        candidates[date].setdefault(field, {})["garmin"] = value
            if not failed:
                _record(store, "garmin", "wellness", newest, dry_run)

        if intervals is not None:
            failed = False
            try:
                icu_days = intervals.wellness(oldest, newest)
            except Exception as e:
                failed = True
                _fail(report, store, "intervals", "wellness", e, dry_run)
                icu_days = {}
            for date, fields in icu_days.items():
                if date not in candidates:
                    continue
                for field, value in fields.items():
                    candidates[date].setdefault(field, {})["intervals"] = value
            if not failed:
                _record(store, "intervals", "wellness", newest, dry_run)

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
                if write_back:
                    for target in ownership.targets("wellness", field, winner):
                        pending.setdefault(date, {}).setdefault(target, {})[field] = value

        write_adapters = {"intervals": intervals}
        for date, targets in pending.items():
            for target, payload in targets.items():
                if target not in SUPPORTED_WRITE_TARGETS:
                    _fail(
                        report, store, target, f"write_back:{date}",
                        RuntimeError(f"v0.1 不支持写回目标: {target}"), dry_run,
                    )
                    continue
                if dry_run:
                    report["write_back_preview"].setdefault(date, {})[target] = sorted(payload)
                    continue
                adapter = write_adapters.get(target)
                if adapter is None:
                    report["write_back_skipped"][date] = sorted(payload)
                    continue
                try:
                    adapter.put_wellness(date, payload)
                    report["write_back"][date] = {target: sorted(payload)}
                except Exception as e:
                    _fail(report, store, target, f"write_back:{date}", e, dry_run)

        for source, adapter in (
            ("garmin", garmin),
            ("intervals", intervals),
            ("strava", strava),
            ("zwift", zwift),
        ):
            if adapter is None:
                continue
            try:
                records = adapter.activities(oldest, newest)
            except Exception as e:
                _fail(report, store, source, "activities", e, dry_run)
                continue
            count = 0
            for record in records:
                if not record.get("source_id"):
                    continue
                if not dry_run:
                    store.upsert_activity(record, source, fetched_at)
                count += 1
            report["activities"][source] = count
            _record(store, source, "activities", newest, dry_run)

        # A token refresh can happen even when the activity fetch then fails, so
        # persist it regardless of the outcome above.
        if strava is not None and not dry_run and config_path and strava.token_changed:
            update_strava_token(config_path, strava.token, athlete)

        if intervals is not None:
            try:
                events = intervals.events(oldest, newest)
            except Exception as e:
                _fail(report, store, "intervals", "events", e, dry_run)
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
