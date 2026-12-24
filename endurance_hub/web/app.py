"""Read-only dashboard server built on the stdlib http.server."""

import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from ..service import query, recovery
from ..service.race import RaceError, assess_race
from . import render


def make_handler(store_or_provider):
    """Accept a Store, or a callable that resolves an athlete to its Store."""

    def resolve_store(athlete=None):
        if callable(store_or_provider):
            return store_or_provider(athlete)
        return store_or_provider

    class Handler(BaseHTTPRequestHandler):
        server_version = "endurance-hub"

        def _send(self, body: str, status: int = 200) -> None:
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _day(self, store, date: str) -> str:
            return render.snapshot_page(
                query.daily_snapshot(store, date), recovery.assess(store, date)
            )

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            path = parts.path.rstrip("/") or "/"
            athlete = (parse_qs(parts.query).get("athlete") or [None])[0]
            today = datetime.date.today()

            try:
                store = resolve_store(athlete)
            except Exception:
                self._send(render.layout("404", '<p class="empty">未知的 athlete</p>'), 404)
                return

            if path == "/":
                self._send(self._day(store, today.isoformat()))
            elif path.startswith("/day/"):
                date = path[len("/day/"):]
                try:
                    datetime.date.fromisoformat(date)
                except ValueError:
                    self._send(render.layout("404", '<p class="empty">日期格式应为 YYYY-MM-DD</p>'), 404)
                    return
                self._send(self._day(store, date))
            elif path == "/trends":
                self._send(render.trends_page(query.trends(store, today=today)))
            elif path == "/activities":
                oldest = (today - datetime.timedelta(days=30)).isoformat()
                self._send(
                    render.activities_page(query.activities(store, oldest, today.isoformat(), limit=100))
                )
            elif path == "/race":
                self._send(render.race_hint_page())
            elif path.startswith("/race/"):
                segments = path[len("/race/"):].split("/")
                if len(segments) != 3:
                    self._send(render.race_hint_page())
                    return
                date, distance_km, sport = segments
                try:
                    report = assess_race(
                        store, event_date=date, distance_m=float(distance_km) * 1000, sport=sport
                    )
                except (RaceError, ValueError):
                    self._send(render.layout("404", '<p class="empty">赛事参数无效</p>'), 404)
                    return
                self._send(render.race_page(report))
            elif path == "/sources":
                self._send(render.sources_page(query.sources_health(store), query.freshness(store)))
            else:
                self._send(render.layout("404", '<p class="empty">页面不存在</p>'), 404)

        def log_message(self, *args) -> None:
            pass

    return Handler


def serve(store_or_provider, host: str = "127.0.0.1", port: int = 8787) -> None:
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "警告：看板没有鉴权，绑定到非本机地址会把健康数据暴露给同网段设备。",
            flush=True,
        )
    server = ThreadingHTTPServer((host, port), make_handler(store_or_provider))
    print(f"endurance-hub dashboard → http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
