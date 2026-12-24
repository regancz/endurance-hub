import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from endurance_hub.profiles import ProfileError
from endurance_hub.service import query, recovery
from endurance_hub.web import app, render

FETCHED = "2026-12-24T00:00:00"


def test_sparkline():
    assert "样本不足" in render.sparkline([1])
    svg = render.sparkline([1, 2, 3])
    assert svg.startswith("<svg") and "polyline" in svg


def test_snapshot_page_contains_evidence(store, ownership):
    store.apply_wellness_field("2026-12-24", "readiness", 35, "garmin", FETCHED, ownership)
    store.upsert_activity(
        {"source_id": "1", "start_utc": "2026-12-24T02:00:00", "local_date": "2026-12-24",
         "sport": "cycling", "name": "ride", "duration_s": 3600, "distance_m": 30000, "tss": 80, "raw": {}},
        "garmin", FETCHED,
    )

    page = render.snapshot_page(
        query.daily_snapshot(store, "2026-12-24"), recovery.assess(store, "2026-12-24")
    )
    assert "2026-12-24" in page
    assert 'class="badge red"' in page
    assert "训练准备度" in page
    assert "garmin" in page
    assert "1h00m" in page and "30.0 km" in page


def test_pages_escape_untrusted_values(store):
    store.upsert_activity(
        {"source_id": "1", "start_utc": "2026-12-24T02:00:00", "local_date": "2026-12-24",
         "sport": "cycling", "name": "<script>alert(1)</script>", "duration_s": 60, "raw": {}},
        "garmin", FETCHED,
    )
    page = render.activities_page(query.activities(store, "2026-12-24", "2026-12-24"))
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


def test_report_page_is_self_contained(store, ownership):
    store.apply_wellness_field("2026-12-24", "readiness", 35, "garmin", FETCHED, ownership)
    snapshot = query.daily_snapshot(store, "2026-12-24")
    assessment = recovery.assess(store, "2026-12-24")

    page = render.report_page(snapshot, assessment, "2026-12-24T02:00:00")

    assert "<nav>" not in page
    assert "<style>" in page, "CSS must be inlined"
    assert "生成于 2026-12-24T02:00:00" in page
    assert "2026-12-24" in page
    assert "<nav>" in render.snapshot_page(snapshot, assessment)


def test_trends_and_sources_pages(store, ownership):
    store.apply_wellness_field("2026-12-23", "hrv", 51, "intervals", FETCHED, ownership)
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership)
    store.record_sync("garmin", "wellness", watermark="2026-12-24")

    trends_page = render.trends_page(query.trends(store, days=2, fields=("hrv",)))
    assert "<svg" in trends_page and "HRV" in trends_page

    sources_page = render.sources_page(query.sources_health(store), query.freshness(store))
    assert "garmin" in sources_page and "最近采集" in sources_page


def test_race_routes(store, ownership):
    store.apply_wellness_field("2026-12-24", "ctl", 70, "intervals", FETCHED, ownership)
    server, base = _serve(store)
    try:
        for path in ("/race", "/race/2027-03-01/100/cycling"):
            status, body = _get(base + path)
            assert status == 200, path
            assert "赛事" in body

        try:
            _get(base + "/race/not-a-date/100/cycling")
            raise AssertionError("expected 404")
        except urllib.error.HTTPError as e:
            assert e.code == 404

        status, body = _get(base + "/race/2027-03-01/100")
        assert status == 200 and "地址后加上赛事信息" in body
    finally:
        server.shutdown()
        server.server_close()


def test_athlete_query_parameter_selects_the_dataset(store, ownership, tmp_path):
    from endurance_hub.store import Store

    other = Store(str(tmp_path / "bob.db"))
    other.apply_wellness_field("2026-12-24", "hrv", 70, "intervals", FETCHED, ownership)
    store.apply_wellness_field("2026-12-24", "hrv", 48, "intervals", FETCHED, ownership)

    def provider(athlete=None):
        if athlete == "bob":
            return other
        if athlete in (None, "default"):
            return store
        raise ProfileError(f"unknown athlete: {athlete}")

    server, base = _serve(provider)
    try:
        _, default_body = _get(base + "/day/2026-12-24")
        _, bob_body = _get(base + "/day/2026-12-24?athlete=bob")
        assert "<td>48</td>" in default_body and "<td>70</td>" not in default_body
        assert "<td>70</td>" in bob_body

        try:
            _get(base + "/day/2026-12-24?athlete=carol")
            raise AssertionError("expected 404")
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        server.shutdown()
        server.server_close()
        other.close()


def _serve(store):
    server = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(store))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _get(url):
    with urllib.request.urlopen(url) as response:
        return response.status, response.read().decode("utf-8")


def test_dashboard_routes(store, ownership):
    store.apply_wellness_field("2026-12-24", "readiness", 35, "garmin", FETCHED, ownership)
    server, base = _serve(store)
    try:
        for path in ("/", "/trends", "/activities", "/sources", "/day/2026-12-24"):
            status, body = _get(base + path)
            assert status == 200, path
            assert "endurance-hub" in body

        try:
            _get(base + "/day/not-a-date")
            raise AssertionError("expected 404")
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        server.shutdown()
        server.server_close()
