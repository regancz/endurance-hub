import json
from pathlib import Path

from endurance_hub import cli

OWNERSHIP = str(Path(__file__).resolve().parents[1] / "ownership.yaml")


def _config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "db": str(tmp_path / "eh.db"),
                "garmin": {"email": "a@b.c", "password": "x", "domain": "COM"},
                "intervals_icu": {"user_id": "0", "api_key": "k"},
                "sync": {"days": 7, "write_back": True},
            }
        ),
        encoding="utf-8",
    )
    return str(path)


def _run(tmp_path, *args):
    return cli.main(["--config", _config(tmp_path), "--ownership", OWNERSHIP, *args])


def test_report_command_writes_self_contained_html(tmp_path, capsys):
    out = tmp_path / "reports" / "2026-12-24.html"

    assert _run(tmp_path, "report", "--date", "2026-12-24", "--out", str(out)) == 0

    html = out.read_text(encoding="utf-8")
    assert "<nav>" not in html and "生成于" in html and "2026-12-24" in html
    assert "report:" in capsys.readouterr().out


def test_doctor_reports_an_empty_dataset(tmp_path, capsys):
    assert _run(tmp_path, "doctor") == 0
    output = capsys.readouterr().out
    assert "尚未同步过" in output


def test_snapshot_command_emits_json(tmp_path, capsys):
    assert _run(tmp_path, "snapshot", "--date", "2026-12-24") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["recovery"]["level"] == "unknown"
    assert payload["snapshot"]["date"] == "2026-12-24"


def test_plan_command_rejects_a_past_event(tmp_path, capsys):
    assert _run(tmp_path, "plan", "--event-date", "2020-01-01", "--distance-km", "100") == 1
    assert "无法生成计划" in capsys.readouterr().err


def test_sync_rejects_a_non_positive_window(tmp_path, capsys):
    assert _run(tmp_path, "sync", "--days", "0") == 1
    assert "--days 必须 >= 1" in capsys.readouterr().err


def test_race_command_rejects_a_past_event(tmp_path, capsys):
    assert _run(tmp_path, "race", "--event-date", "2020-01-01", "--distance-km", "42.2") == 1
    assert "无法评估" in capsys.readouterr().err
