"""HTML rendering for the read-only dashboard. Pure functions, easy to test."""

import datetime
import html

CSS = """
:root { color-scheme: light dark; --fg:#1c1f1d; --bg:#f4f5f2; --card:#fff; --line:#dfe2dc;
        --muted:#6b726c; --green:#2f7d4f; --yellow:#b7791f; --red:#b4342b; }
* { box-sizing: border-box; }
body { margin:0; padding:24px; background:var(--bg); color:var(--fg);
       font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC",sans-serif; }
a { color:inherit; }
nav { display:flex; gap:16px; margin-bottom:20px; font-weight:600; }
nav a { text-decoration:none; padding:6px 10px; border:1px solid var(--line); border-radius:8px; background:var(--card); }
h1 { font-size:22px; margin:0 0 4px; }
h2 { font-size:15px; margin:24px 0 8px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
.card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px; margin-bottom:16px; }
table { border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; }
th,td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); }
th { color:var(--muted); font-weight:600; font-size:13px; }
.badge { display:inline-block; padding:2px 10px; border-radius:999px; font-weight:700; color:#fff; }
.green { background:var(--green); } .yellow { background:var(--yellow); }
.red { background:var(--red); } .unknown { background:var(--muted); }
.muted { color:var(--muted); }
.spark { display:block; margin:6px 0; }
.empty { color:var(--muted); font-style:italic; }
"""

NAV = (
    '<nav><a href="/">今日</a><a href="/trends">趋势</a>'
    '<a href="/activities">活动</a><a href="/race">赛事</a><a href="/sources">数据源</a></nav>'
)

RACE_LEVEL_CLASS = {"ready": "green", "nearly": "yellow", "behind": "red"}
COMPONENT_LABELS = {
    "coverage": "长距离覆盖",
    "fitness": "体能",
    "consistency": "训练一致性",
    "freshness": "数据新鲜度",
}

FIELD_LABELS = {
    "restingHR": "静息心率", "hrv": "HRV", "sleepSecs": "睡眠时长", "sleepScore": "睡眠评分",
    "avgSleepingHR": "睡眠平均心率", "respiration": "睡眠呼吸率", "readiness": "训练准备度",
    "weight": "体重", "bodyFat": "体脂", "steps": "步数",
    "ctl": "CTL 体能", "atl": "ATL 疲劳", "rampRate": "RampRate",
}

SIGNAL_LABELS = {"hrv": "HRV", "restingHR": "静息心率", "sleepSecs": "睡眠", "readiness": "准备度", "load": "负荷比"}


def esc(value) -> str:
    return html.escape("" if value is None else str(value))


def num(value) -> str:
    """Render a stored number without a pointless trailing .0."""
    if isinstance(value, float) and value.is_integer():
        return esc(int(value))
    return esc(value)


def layout(title: str, body: str, nav: bool = True) -> str:
    return (
        "<!doctype html><html lang=\"zh\"><head><meta charset=\"utf-8\">"
        f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{esc(title)} · endurance-hub</title><style>{CSS}</style></head>"
        f"<body>{NAV if nav else ''}{body}</body></html>"
    )


def badge(level: str) -> str:
    return f'<span class="badge {esc(level)}">{esc(level)}</span>'


def race_badge(level: str) -> str:
    return badge(RACE_LEVEL_CLASS.get(level, "unknown"))


def _list(items: list[str], empty: str) -> str:
    if not items:
        return f'<p class="empty">{esc(empty)}</p>'
    return "<ul>" + "".join(f"<li>{esc(item)}</li>" for item in items) + "</ul>"


def race_page(report: dict) -> str:
    event = report["event"]
    rows = [
        [
            esc(COMPONENT_LABELS.get(component["name"], component["name"])),
            esc(f"{component['score']:.2f}"),
            esc(component["note"]),
        ]
        for component in report["components"]
    ]
    body = (
        "<h1>赛事准备度</h1>"
        f'<p class="card">{race_badge(report["level"])} score {esc(report["score"])}/100'
        f'<br><span class="muted">{esc(event["date"])} · {esc(event["sport"])} · '
        f'{event["distance_m"] / 1000:.1f} km · {esc(report["weeks_to_event"])} 周后</span></p>'
        '<h2>分项</h2><div class="card">'
        + _table(["项", "得分", "说明"], rows, "无数据")
        + '</div><h2>缺口</h2><div class="card">'
        + _list(report["gaps"], "没有明显缺口")
        + '</div><h2>提示</h2><div class="card">'
        + _list(report["notes"], "无")
        + '</div><h2>赛前清单</h2><div class="card">'
        + _list(report["checklist"], "无")
        + "</div>"
    )
    return layout("赛事", body)


def race_hint_page() -> str:
    example = (datetime.date.today() + datetime.timedelta(days=42)).isoformat()
    body = (
        "<h1>赛事准备度</h1>"
        '<p class="card">在地址后加上赛事信息，例如 '
        f'<a href="/race/{example}/42.195/running">/race/{example}/42.195/running</a>'
        "（日期 / 距离公里 / 项目）。</p>"
    )
    return layout("赛事", body)


def sparkline(values: list, width: int = 260, height: int = 44) -> str:
    points = [float(v) for v in values if v is not None]
    if len(points) < 2:
        return '<span class="empty">样本不足</span>'
    low, high = min(points), max(points)
    span = (high - low) or 1.0
    step = width / (len(points) - 1)
    coords = " ".join(
        f"{i * step:.1f},{height - (v - low) / span * (height - 4) - 2:.1f}" for i, v in enumerate(points)
    )
    return (
        f'<svg class="spark" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
        f'<polyline fill="none" stroke="currentColor" stroke-width="1.6" points="{coords}"/></svg>'
    )


def _table(headers: list[str], rows: list[list[str]], empty: str) -> str:
    if not rows:
        return f'<p class="empty">{esc(empty)}</p>'
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _snapshot_body(snapshot: dict, assessment: dict) -> str:
    date = snapshot["date"]
    signals = [
        [
            esc(SIGNAL_LABELS.get(s["metric"], s["metric"])),
            num(s["value"]),
            esc(s["rule"]),
            badge(s["level"]),
            esc(s["source"]),
        ]
        for s in assessment["signals"]
    ]
    wellness_rows = [
        [
            esc(FIELD_LABELS.get(field, field)),
            num(entry["value"]),
            esc(entry["source"] or "—"),
            esc(entry["fetched_at"] or "—"),
        ]
        for field, entry in snapshot["wellness"].items()
        if entry["value"] is not None
    ]
    activity_rows = [
        [
            esc(a["start_utc"]),
            esc(a["sport"]),
            esc(a["name"]),
            esc(_duration(a["duration_s"])),
            esc(_distance(a["distance_m"])),
            esc(a["tss"]),
            esc(a["source"]),
        ]
        for a in snapshot["activities"]
    ]
    event_rows = [
        [esc(e["local_date"]), esc(e["category"]), esc(e["sport"]), esc(e["name"]), esc(e["source"])]
        for e in snapshot["events"]
    ]
    missing = "、".join(assessment["missing"]) or "无"

    body = (
        f"<h1>{esc(date)}</h1>"
        f'<p class="card">{badge(assessment["level"])} {esc(assessment["guidance"])}'
        f'<br><span class="muted">缺失指标：{esc(missing)}</span></p>'
        "<h2>恢复判断依据</h2><div class=\"card\">"
        + _table(["指标", "数值", "规则", "结论", "来源"], signals, "无可用指标")
        + "</div><h2>当日指标</h2><div class=\"card\">"
        + _table(["字段", "数值", "来源", "采集时间"], wellness_rows, "当日无数据")
        + "</div><h2>活动</h2><div class=\"card\">"
        + _table(["开始(UTC)", "项目", "名称", "时长", "距离", "TSS", "来源"], activity_rows, "当日无活动")
        + "</div><h2>计划</h2><div class=\"card\">"
        + _table(["日期", "类型", "项目", "名称", "来源"], event_rows, "当日无计划")
        + "</div>"
    )
    return body


def snapshot_page(snapshot: dict, assessment: dict) -> str:
    return layout(snapshot["date"], _snapshot_body(snapshot, assessment))


def report_page(snapshot: dict, assessment: dict, generated_at: str) -> str:
    """Self-contained daily report: no navigation, no server required."""
    body = _snapshot_body(snapshot, assessment) + f'<p class="muted">生成于 {esc(generated_at)}</p>'
    return layout(snapshot["date"], body, nav=False)


def trends_page(trends: dict) -> str:
    blocks = []
    for field, rows in trends.items():
        values = [r["value"] for r in rows]
        latest = f"{values[-1]}" if values else "—"
        blocks.append(
            f'<div class="card"><strong>{esc(FIELD_LABELS.get(field, field))}</strong>'
            f'<span class="muted">　最新 {esc(latest)}　样本 {len(values)}</span>'
            f"{sparkline(values)}</div>"
        )
    body = "<h1>趋势</h1>" + ("".join(blocks) or '<p class="empty">暂无数据</p>')
    return layout("趋势", body)


def activities_page(rows: list[dict]) -> str:
    table = _table(
        ["日期", "项目", "名称", "时长", "距离", "TSS", "来源"],
        [
            [
                esc(a["local_date"]),
                esc(a["sport"]),
                esc(a["name"]),
                esc(_duration(a["duration_s"])),
                esc(_distance(a["distance_m"])),
                esc(a["tss"]),
                esc(a["source"]),
            ]
            for a in rows
        ],
        "暂无活动",
    )
    return layout("活动", f"<h1>活动</h1><div class=\"card\">{table}</div>")


def sources_page(health: list[dict], freshness: dict) -> str:
    rows = [
        [
            esc(h["adapter"]),
            esc(h["resource"]),
            esc(h["watermark"] or "—"),
            esc(h["last_ok_at"] or "—"),
            esc(h["last_error"] or "—"),
            esc(h["retry_count"]),
        ]
        for h in health
    ]
    lag = freshness["lag_hours"]
    lag_text = f"{lag} 小时" if lag is not None else "未知"
    body = (
        "<h1>数据源</h1>"
        f'<p class="card">最近采集：{esc(freshness["latest_fetched_at"] or "—")}'
        f'　<span class="muted">滞后 {esc(lag_text)}</span></p>'
        '<div class="card">'
        + _table(["适配器", "资源", "水位线", "最近成功", "最近错误", "重试"], rows, "尚未同步")
        + "</div>"
    )
    return layout("数据源", body)


def _duration(seconds) -> str:
    if not seconds:
        return "—"
    minutes = int(seconds // 60)
    return f"{minutes // 60}h{minutes % 60:02d}m"


def _distance(meters) -> str:
    if not meters:
        return "—"
    return f"{meters / 1000:.1f} km"
