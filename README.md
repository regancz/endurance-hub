# endurance-hub

Self-hosted endurance data hub. It pulls Garmin, Intervals.icu, Strava, Zwift and your smart scale into **one local dataset**, keeps per-field provenance, and puts a read-only dashboard, an MCP server and a coaching skill on top.

**中文摘要**：自托管的耐力运动数据中枢——把 Garmin / Intervals.icu / Strava / Zwift / 小米秤统一成一份本地数据，每个字段都记来源；之上提供只读看板、MCP server 和教练 skill（恢复判断 / 训练负荷 / 赛事准备）。

Why: the watch, the training platform and the scale each hold a slice of the picture, and none of them talk to each other. This project is the missing join — local-first, no cloud account, no data leaving your machine.

---

## What you get

| Surface | How you use it |
|---|---|
| Local dashboard | `endurance serve` → `http://127.0.0.1:8787` (today / trends / activities / sources) |
| MCP server | 3 read-only tools for any agent: `daily_snapshot`, `wellness_range`, `activities` |
| Coaching skill | `skill/` — recovery verdicts with evidence, never invented numbers |
| CLI | `endurance sync`, `endurance doctor`, `endurance snapshot`, `endurance scale-scan` |
| Zero-server mode | `.github/workflows/sync.yml` — daily sync on GitHub Actions |

## Quickstart

```bash
pip install -e ".[garmin,mcp]"          # add zwift / ble as needed
cp config.example.json config.json       # fill in your credentials

endurance sync --days 7                         # pull data into data/endurance-hub.db
endurance doctor                                # config, watermark, freshness
endurance serve                                 # read-only dashboard
```

Credentials stay in `config.json`, which is git-ignored. Nothing is uploaded anywhere.

## Sources

| Source | Reads | Writes |
|---|---|---|
| Garmin | wellness, activities, body composition | weigh-ins from the scale, owned wellness fields to Intervals.icu |
| Intervals.icu | wellness, activities, calendar events | field-level wellness merges |
| Strava | activities (OAuth2 refresh token) | — |
| Zwift | activities from local FIT files | — |
| Xiaomi scale | weigh-ins (cloud token) | weigh-ins to Garmin |

Optional extras: `garmin` (garminconnect), `zwift` (fitparse), `ble` (bleak), `mcp`.

## The idea that makes it different: field ownership

Every field has one authoritative source, and every write is explainable.

```yaml
# ownership.yaml
weight:      { priority: [xiaomi, garmin], write_to: [intervals], conflict: owner_wins }
respiration: { priority: [garmin], write_to: [intervals], conflict: owner_wins }
ctl:         { priority: [intervals], conflict: owner_wins }
```

- `priority` — the first source that actually has data for that day owns the field.
- `write_to` — the owner pushes its value downstream (Intervals.icu wellness writes are field-level merges, so nothing else is touched).
- `conflict` — `owner_wins` / `fill_only` / `never`.

Each stored field keeps `source` and `fetched_at`, so any number can be traced: `endurance snapshot --date 2026-12-24` prints the value, who wrote it and when.

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `sync.days` | 7 | how many days back to sync |
| `sync.write_back` | true | push owned fields to Intervals.icu |
| `sync.xiaomi_days` | 30 | how far back scale weigh-ins are pushed to Garmin (older ones are still stored locally) |
| `strava.*` | — | `client_id`, `client_secret`, `refresh_token`; refreshed tokens are written back |
| `zwift.fit_dir` | — | directory with Zwift `.fit` files |

`endurance sync --dry-run` writes nothing at all — no rows, no watermarks, no token refresh — and reports what would be written back.

## Scheduled sync on GitHub Actions

`.github/workflows/sync.yml` runs daily and on demand. Set one secret, `CONFIG_JSON`, to the whole `config.json` content. The Garmin tokenstore and the database are kept in `actions/cache`, so runs stay incremental and no training data is committed to the repo.

Note: GitHub disables scheduled workflows on public repos after 60 days without activity — re-enable it from the Actions tab if that happens.

## BLE scale

`endurance scale-scan` lists nearby BLE devices with their advertised payloads, which is how you identify a scale. Decoding a broadcast into a weight needs a decoder verified against that exact model, so **no decoder is enabled by default** — an unverified guess can never write weights into the store. Register one with `scale_ble.register_decoder(...)` once you have a captured payload.

## Recovery verdict

Thresholds live in code (`endurance_hub/service/recovery.py`), not in a prompt, so results are reproducible:

| Signal | Yellow | Red |
|---|---|---|
| HRV vs 30-day baseline | z ≤ -1 | z ≤ -2 |
| Resting HR vs baseline | +5 bpm | +8 bpm |
| Sleep | < 6.5 h tonight | < 6 h two nights running |
| Garmin readiness | < 60 | < 40 |
| ATL / CTL | > 1.3 | > 1.5 |

The overall level is the worst available signal; a metric with no data is reported as missing, never guessed. Details: `skill/references/recovery.md`.

## Architecture

```
adapters/   garmin · intervals · strava · zwift · xiaomi · scale_ble   fetch + normalise, no writes
store.py    SQLite + field provenance          one dataset, per-field source
ownership.py  who owns what, how conflicts resolve
sync.py     watermark · idempotent · per-day isolation · write-back
service/    queries + deterministic recovery rules
web/        stdlib http.server, server-rendered, no JS
mcp_tools.py + mcp_server.py                   read-only agent surface
skill/      SKILL.md + references + install.sh
```

Re-running a window is idempotent; a failing day or source never aborts the run; failures land in `sync_state` with a retry counter. A whole run commits once.

## Agent setup

MCP (Claude Code, Codex, any MCP client):

```json
{
  "mcpServers": {
    "endurance-hub": {
      "command": "python",
      "args": ["-m", "endurance_hub.mcp_server"],
      "env": { "ENDURANCE_HUB_CONFIG": "/path/to/config.json" }
    }
  }
}
```

Coaching skill:

```bash
./skill/install.sh            # symlinks into ~/.claude/skills
```

The skill works without MCP too — it falls back to `endurance snapshot --date YYYY-MM-DD`.

## Data model

`wellness_daily` (per-field provenance), `activities` (cross-source duplicates linked, canonical row kept), `body_composition`, `events`, `sync_state`, `field_provenance`.

## Roadmap

- **v0.1** — Garmin + Intervals.icu + Xiaomi scale, SQLite, ownership + provenance, dashboard, 3 read-only MCP tools, recovery verdict, coaching skill.
- **v0.2 (current)** — Strava + Zwift FIT import, Garmin-side HRV / resting HR / sleep, scheduled GitHub Actions sync, BLE scale discovery with a decoder registry.
- **v0.3** — training-plan drafts written back to Intervals.icu (propose → confirm → commit), race-readiness report, Postgres option, verified BLE decoders.

## Development

```bash
pip install -e ".[dev,mcp]"
python -m pytest -q
```

Adapters are fully mocked in tests; no test touches the network. Live API shapes still need verification against real accounts — the Garmin HRV / resting-HR payloads and the Strava and Zwift activity shapes are implemented from documentation, not from captured responses. `endurance sync --dry-run` shows exactly what would be written.

## Credits

Field parsers, the Xiaomi client and the Intervals.icu merge semantics are ported from [regancz/garmin-icu-sync](https://github.com/regancz/garmin-icu-sync).

## License

MIT
