"""`endurance` command line: sync, doctor, serve, snapshot."""

import argparse
import datetime
import json
import os
import sys

from .config import ConfigError, load_config
from .db import ensure_parent
from .ownership import Ownership, OwnershipError
from .profiles import ProfileError, athlete_ids, default_athlete, resolve
from .service import query, recovery
from .service.plan import PlanError
from .service.race import RaceError, assess_race
from .write_tools import commit_plan, propose_plan
from .sources import (
    SourceError,
    build_garmin,
    build_intervals,
    build_strava,
    build_xiaomi,
    build_zwift,
)
from .store import Store
from .timeutil import utc_now_iso
from .web import render
from .sync import run_sync


def _open_store(target: str) -> Store:
    ensure_parent(target)
    return Store(target)


def _load(args):
    """Resolve the requested athlete profile and open its store."""
    config = load_config(args.config)
    ownership = Ownership.load(args.ownership)
    profile = resolve(config, getattr(args, "athlete", None))
    return profile, ownership, _open_store(profile["db"])


def _writeback_athlete(config: dict, athlete: str | None) -> str | None:
    """Tokens belong to the profile when profiles exist, otherwise to the top level."""
    return athlete if config.get("athletes") else None


def _selected_athletes(config: dict, requested: str | None) -> list[str | None]:
    if requested == "all":
        return athlete_ids(config)
    return [requested]


def _sync_profile(profile: dict, ownership, args, writeback_athlete: str | None) -> int:
    store = _open_store(profile["db"])
    try:
        try:
            garmin = build_garmin(profile)
            intervals = build_intervals(profile)
            xiaomi = build_xiaomi(profile)
            strava = build_strava(profile)
            zwift = build_zwift(profile)
        except SourceError as e:
            print(f"[{profile['athlete']}] 数据源不可用: {e}", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"[{profile['athlete']}] 数据源初始化失败: {e}", file=sys.stderr)
            return 1

        report = run_sync(
            profile,
            store,
            ownership,
            garmin=garmin,
            intervals=intervals,
            xiaomi=xiaomi,
            strava=strava,
            zwift=zwift,
            days=args.days,
            dry_run=args.dry_run,
            config_path=args.config,
            athlete=writeback_athlete,
        )
    finally:
        store.close()

    marker = " (dry-run)" if args.dry_run else ""
    print(f"[{profile['athlete']}]", end=" ")
    written = sum(len(fields) for fields in report["wellness"].values())
    print(
        f"sync{marker}: days={len(report['dates'])} wellness_fields={written} "
        f"activities={report['activities']} events={report['events']} "
        f"duplicates={report['duplicates_linked']} errors={len(report['errors'])}"
    )
    body = report["body_composition"]
    print(
        f"body_composition{marker}: stored={body['stored']} pushed={len(body['pushed'])} "
        f"skipped={len(body['skipped'])} errors={len(body['errors'])}"
    )
    for date, targets in report["write_back"].items():
        print(f"  write_back {date}: {targets}")
    for date, fields in report["write_back_skipped"].items():
        print(f"  write_back {date} skipped (目标未配置): {fields}")
    for error in report["errors"]:
        print(f"  {error['adapter']}/{error['resource']}: {error['error']}", file=sys.stderr)
    for error in body["errors"]:
        print(f"  xiaomi/{error['record']}: {error['error']}", file=sys.stderr)

    return 1 if report["errors"] or body["errors"] else 0


def cmd_sync(args) -> int:
    if args.days is not None and args.days < 1:
        print("--days 必须 >= 1", file=sys.stderr)
        return 1

    config = load_config(args.config)
    ownership = Ownership.load(args.ownership)
    failures = 0
    for athlete in _selected_athletes(config, args.athlete):
        profile = resolve(config, athlete)
        failures += _sync_profile(profile, ownership, args, _writeback_athlete(config, profile["athlete"]))
    return 1 if failures else 0


def cmd_doctor(args) -> int:
    try:
        config = load_config(args.config)
        ownership = Ownership.load(args.ownership)
        profiles = [resolve(config, athlete) for athlete in _selected_athletes(config, args.athlete)]
    except (ConfigError, OwnershipError, ProfileError) as e:
        print(f"配置错误: {e}", file=sys.stderr)
        return 1

    for profile in profiles:
        store = _open_store(profile["db"])
        try:
            _doctor_report(profile, ownership, store)
        finally:
            store.close()
    return 0


def _doctor_report(profile: dict, ownership, store) -> None:
    print(f"athlete: {profile['athlete']}")
    print(f"  db: {profile['db']}")
    print(f"  ownership: {len(ownership.tables)} 张表")
    fresh = query.freshness(store)
    print(f"  最近采集: {fresh['latest_fetched_at'] or '—'}（滞后 {fresh['lag_hours']} 小时）")
    rows = query.sources_health(store)
    if not rows:
        print("  尚未同步过，先跑 endurance sync")
    for row in rows:
        status = "ok" if not row["last_error"] else f"error x{row['retry_count']}"
        print(f"  {row['adapter']}/{row['resource']}: {status} watermark={row['watermark'] or '—'}")


def cmd_serve(args) -> int:
    from .web.app import serve

    config = load_config(args.config)
    stores: dict[str, Store] = {}

    def store_for(athlete=None):
        profile = resolve(config, athlete)
        key = profile["athlete"]
        if key not in stores:
            stores[key] = _open_store(profile["db"])
        return stores[key]

    web = config.get("web", {})
    try:
        serve(
            store_for,
            host=args.host or web.get("host", "127.0.0.1"),
            port=args.port or web.get("port", 8787),
        )
    finally:
        for store in stores.values():
            store.close()
    return 0


def cmd_snapshot(args) -> int:
    _, _, store = _load(args)
    try:
        date = args.date or datetime.date.today().isoformat()
        payload = {
            "snapshot": query.daily_snapshot(store, date),
            "recovery": recovery.assess(store, date),
        }
    finally:
        store.close()
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_plan(args) -> int:
    _, _, store = _load(args)
    try:
        result = propose_plan(
            store,
            event_date=args.event_date,
            distance_m=args.distance_km * 1000,
            sport=args.sport,
            weekly_hours=args.hours,
            start_date=args.start,
            save=not args.dry_run,
        )
    except (PlanError, ValueError) as e:
        print(f"无法生成计划: {e}", file=sys.stderr)
        return 1
    finally:
        store.close()

    summary = result["summary"]
    print(
        f"plan: weeks={summary['weeks']} sessions={summary['sessions']} "
        f"peak_weekly_tss={summary['peak_weekly_tss']} saved_drafts={result['saved_drafts']}"
    )
    for week in result["weeks"]:
        print(
            f"  W{week['week']:02d} {week['start']} {week['phase']:6s} "
            f"{week['tss']:4d} TSS  {week['weeks_left']}w to go"
        )
    if args.dry_run:
        for session in result["sessions"]:
            print(f"  {session['local_date']} {session['name']:24s} {session['tss']:4d} TSS")
    return 0


def cmd_plan_commit(args) -> int:
    config, _, store = _load(args)
    today = datetime.date.today()
    oldest = args.oldest or today.isoformat()
    newest = args.newest or (today + datetime.timedelta(days=365)).isoformat()
    try:
        intervals = build_intervals(config)
        if not args.yes and not args.dry_run:
            preview = commit_plan(store, intervals, oldest, newest, dry_run=True)
            print(
                f"{preview['drafts']} draft(s) ready — re-run with --yes to push them to Intervals.icu"
            )
            return 0
        report = commit_plan(store, intervals, oldest, newest, dry_run=args.dry_run)
    finally:
        store.close()

    marker = " (dry-run)" if args.dry_run else ""
    print(
        f"plan-commit{marker}: drafts={report['drafts']} "
        f"pushed={len(report['pushed'])} errors={len(report['errors'])}"
    )
    for error in report["errors"]:
        print(f"  {error['error']}", file=sys.stderr)
    return 1 if report["errors"] else 0


def cmd_scale_read(args) -> int:
    from .adapters import scale_ble
    from .service.scale import record_reading

    try:
        reading = scale_ble.read_weight(args.address, timeout=args.timeout, decoder=args.decoder)
    except scale_ble.BleError as e:
        print(f"读取失败: {e}", file=sys.stderr)
        return 1

    config, ownership, store = _load(args)
    try:
        result = record_reading(store, ownership, reading)
    finally:
        store.close()

    print(
        f"scale-read: decoder={reading.get('decoder')} weight={reading['weight_kg']}kg "
        f"date={result['local_date']} wellness={sorted(result['wellness'])}"
    )
    if not args.push:
        return 0

    try:
        build_garmin(config).push_body_composition(result["record"])
    except Exception as e:
        print(f"读数已保存，但推送到 Garmin 失败: {e}", file=sys.stderr)
        return 1
    print("pushed to Garmin")
    return 0


def cmd_race(args) -> int:
    _, _, store = _load(args)
    try:
        report = assess_race(
            store,
            event_date=args.event_date,
            distance_m=args.distance_km * 1000,
            sport=args.sport,
        )
    except RaceError as e:
        print(f"无法评估: {e}", file=sys.stderr)
        return 1
    finally:
        store.close()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        return 0

    event = report["event"]
    print(
        f"race {event['date']} {event['sport']} {event['distance_m'] / 1000:.1f}km "
        f"score={report['score']} level={report['level']} weeks_to_event={report['weeks_to_event']}"
    )
    for component in report["components"]:
        print(f"  {component['name']:12s} {component['score']:.2f}  {component['note']}")
    for gap in report["gaps"]:
        print(f"  gap: {gap}")
    for note in report["notes"]:
        print(f"  note: {note}")
    return 0


def cmd_report(args) -> int:
    _, _, store = _load(args)
    try:
        date = args.date or datetime.date.today().isoformat()
        snapshot = query.daily_snapshot(store, date)
        assessment = recovery.assess(store, date)
    finally:
        store.close()

    out = args.out or os.path.join("reports", f"{date}.html")
    directory = os.path.dirname(out)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(out, "w", encoding="utf-8") as handle:
        handle.write(render.report_page(snapshot, assessment, utc_now_iso()))
    print(f"report: {out}")
    return 0


def cmd_scale_scan(args) -> int:
    from .adapters import scale_ble

    try:
        devices = scale_ble.scan(timeout=args.timeout)
    except scale_ble.BleError as e:
        print(f"蓝牙不可用: {e}", file=sys.stderr)
        return 1

    if not devices:
        print("未发现设备")
        return 0
    for device in devices:
        print(f"{device['address']}  rssi={device['rssi']}  name={device['name'] or '—'}")
        if device["service_uuids"]:
            print(f"    services: {', '.join(device['service_uuids'])}")
        for company, payload in device["manufacturer_data"].items():
            print(f"    manufacturer {company}: {payload}")
        for uuid, payload in device["service_data"].items():
            print(f"    service {uuid}: {payload}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="endurance", description="endurance-hub 数据中枢")
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    parser.add_argument("--ownership", default="ownership.yaml", help="字段所有权矩阵路径")
    parser.add_argument(
        "--athlete",
        default=None,
        help="athlete id；sync/doctor 可用 all 表示全部",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="从各数据源同步到本地")
    sync.add_argument("--days", type=int, default=None, help="回看天数（覆盖配置）")
    sync.add_argument("--dry-run", action="store_true", help="只取数不写入")
    sync.set_defaults(func=cmd_sync)

    doctor = sub.add_parser("doctor", help="检查配置、数据库与同步状态")
    doctor.set_defaults(func=cmd_doctor)

    serve = sub.add_parser("serve", help="启动只读看板")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)
    serve.set_defaults(func=cmd_serve)

    snapshot = sub.add_parser("snapshot", help="输出某天的快照与恢复判断（JSON）")
    snapshot.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    snapshot.set_defaults(func=cmd_snapshot)

    plan = sub.add_parser("plan", help="生成周期化训练计划草案（只存本地，不推送）")
    plan.add_argument("--event-date", required=True, help="赛事日期 YYYY-MM-DD")
    plan.add_argument("--distance-km", type=float, required=True, help="赛事距离（公里）")
    plan.add_argument("--sport", default="cycling", help="项目，默认 cycling")
    plan.add_argument("--hours", type=float, default=8.0, help="每周可用训练小时")
    plan.add_argument("--start", default=None, help="计划开始日期，默认今天")
    plan.add_argument("--dry-run", action="store_true", help="只预览不保存草案")
    plan.set_defaults(func=cmd_plan)

    plan_commit = sub.add_parser("plan-commit", help="把本地计划草案推送到 Intervals.icu")
    plan_commit.add_argument("--from", dest="oldest", default=None, help="起始日期，默认今天")
    plan_commit.add_argument("--to", dest="newest", default=None, help="结束日期，默认一年后")
    plan_commit.add_argument("--dry-run", action="store_true", help="只显示将推送的内容")
    plan_commit.add_argument("--yes", action="store_true", help="确认推送")
    plan_commit.set_defaults(func=cmd_plan_commit)

    race = sub.add_parser("race", help="评估目标赛事的准备度")
    race.add_argument("--event-date", required=True, help="赛事日期 YYYY-MM-DD")
    race.add_argument("--distance-km", type=float, required=True, help="赛事距离（公里）")
    race.add_argument("--sport", default="cycling", help="项目，默认 cycling")
    race.add_argument("--json", action="store_true", help="输出 JSON")
    race.set_defaults(func=cmd_race)

    report = sub.add_parser("report", help="生成自包含的静态 HTML 日报")
    report.add_argument("--date", default=None, help="YYYY-MM-DD，默认今天")
    report.add_argument("--out", default=None, help="输出路径，默认 reports/<date>.html")
    report.set_defaults(func=cmd_report)

    scale_scan = sub.add_parser("scale-scan", help="扫描附近 BLE 设备（用于识别体重秤）")
    scale_scan.add_argument("--timeout", type=float, default=10.0, help="扫描秒数")
    scale_scan.set_defaults(func=cmd_scale_scan)

    scale_read = sub.add_parser("scale-read", help="从体重秤读一次重量并落库")
    scale_read.add_argument("--address", required=True, help="设备地址，来自 scale-scan")
    scale_read.add_argument("--decoder", default=None, help="指定广播解码器，例如 mi-scale")
    scale_read.add_argument("--timeout", type=float, default=15.0, help="连接/扫描秒数")
    scale_read.add_argument("--push", action="store_true", help="同时推送到 Garmin")
    scale_read.set_defaults(func=cmd_scale_read)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, OwnershipError, ProfileError) as e:
        print(f"配置错误: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
