import argparse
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


def test_scale_read_stores_the_reading(tmp_path, monkeypatch, capsys):
    from endurance_hub.adapters import scale_ble

    monkeypatch.setattr(
        scale_ble,
        "read_weight",
        lambda address, timeout=15.0, decoder=None: {
            "decoder": "weight-measurement",
            "weight_kg": 71.2,
            "measured_at": "2026-12-24T07:30:00",
        },
    )

    assert _run(tmp_path, "scale-read", "--address", "AA:BB") == 0

    output = capsys.readouterr().out
    assert "weight=71.2kg" in output and "date=2026-12-24" in output


def test_scale_read_keeps_the_reading_when_the_push_fails(tmp_path, monkeypatch, capsys):
    from endurance_hub.adapters import scale_ble

    monkeypatch.setattr(
        scale_ble,
        "read_weight",
        lambda address, timeout=15.0, decoder=None: {"decoder": "mi-scale", "weight_kg": 70.0},
    )

    def boom(config):
        raise RuntimeError("garmin login failed")

    monkeypatch.setattr(cli, "build_garmin", boom)

    assert _run(tmp_path, "scale-read", "--address", "AA:BB", "--push") == 1

    captured = capsys.readouterr()
    assert "读数已保存" in captured.err
    assert "weight=70.0kg" in captured.out


def test_load_does_not_create_a_directory_for_a_dsn(tmp_path, monkeypatch, fake_psycopg):
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "db": "postgresql://user:pw@host/endurance",
                "garmin": {"email": "a@b.c", "password": "x", "domain": "COM"},
                "intervals_icu": {"user_id": "0", "api_key": "k"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    _, _, store = cli._load(
        argparse.Namespace(config=str(config), ownership=OWNERSHIP)
    )
    store.close()

    assert not [name for name in tmp_path.iterdir() if name.is_dir()]


def _multi_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "garmin": {"email": "a@b.c", "password": "x", "domain": "COM"},
                "intervals_icu": {"user_id": "0", "api_key": "k"},
                "athletes": {
                    "alice": {"db": str(tmp_path / "alice.db")},
                    "bob": {
                        "db": str(tmp_path / "bob.db"),
                        "garmin": {"email": "bob@x", "password": "p", "domain": "COM"},
                    },
                },
                "default_athlete": "alice",
            }
        ),
        encoding="utf-8",
    )
    return str(path)


def test_writeback_target_follows_the_config_shape():
    assert cli._writeback_athlete({}, "default") is None
    assert cli._writeback_athlete({"athletes": {"default": {}}}, "default") == "default"
    assert cli._writeback_athlete({"athletes": {"bob": {}}}, "bob") == "bob"


def test_doctor_lists_every_athlete(tmp_path, capsys):
    code = cli.main(
        ["--config", _multi_config(tmp_path), "--ownership", OWNERSHIP, "--athlete", "all", "doctor"]
    )

    assert code == 0
    output = capsys.readouterr().out
    assert "athlete: alice" in output and "athlete: bob" in output


def test_snapshot_uses_the_selected_athlete(tmp_path, capsys):
    code = cli.main(
        [
            "--config", _multi_config(tmp_path), "--ownership", OWNERSHIP,
            "--athlete", "bob", "snapshot", "--date", "2026-12-24",
        ]
    )

    assert code == 0
    assert json.loads(capsys.readouterr().out)["snapshot"]["date"] == "2026-12-24"
    assert (tmp_path / "bob.db").exists()
    assert not (tmp_path / "alice.db").exists()


def test_unknown_athlete_exits_with_an_error(tmp_path, capsys):
    code = cli.main(
        ["--config", _multi_config(tmp_path), "--ownership", OWNERSHIP, "--athlete", "carol", "snapshot"]
    )

    assert code == 1
    assert "配置错误" in capsys.readouterr().err


def test_race_command_rejects_a_past_event(tmp_path, capsys):
    assert _run(tmp_path, "race", "--event-date", "2020-01-01", "--distance-km", "42.2") == 1
    assert "无法评估" in capsys.readouterr().err
