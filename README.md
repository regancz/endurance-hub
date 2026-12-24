# endurance-hub

Self-hosted endurance data hub. It pulls Garmin, Intervals.icu, Strava, Zwift and your smart scale into **one local dataset**, keeps per-field provenance, and puts a read-only dashboard, an MCP server and a coaching skill on top.

**中文摘要**：自托管的耐力运动数据中枢——把 Garmin / Intervals.icu / Strava / Zwift / 小米秤统一成一份本地数据，每个字段都记来源；之上提供只读看板、MCP server 和教练 skill（恢复判断 / 训练负荷 / 赛事准备）。

Why: the watch, the training platform and the scale each hold a slice of the picture, and none of them talk to each other. This project is the missing join — local-first, no cloud account, no data leaving your machine.

---

## What you get

| Surface | How you use it |
|---|---|
| Local dashboard | `endurance serve` → `http://127.0.0.1:8787` (today / trends / activities / sources) |
| MCP server | 4 read-only tools (`daily_snapshot`, `wellness_range`, `activities`, `race_readiness`) plus 4 write tools behind `mcp.allow_write` |
| Coaching skill | `skill/` — recovery verdicts with evidence, never invented numbers |
| CLI | `endurance sync`, `doctor`, `snapshot`, `plan`, `plan-commit`, `race`, `scale-scan` |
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

Optional extras: `garmin` (garminconnect), `zwift` (fitparse), `ble` (bleak), `mcp`, `postgres` (psycopg).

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
| `db` | `data/endurance-hub.db` | SQLite path, or a PostgreSQL DSN such as `postgresql://user:pw@host/db` |
| `sync.days` | 7 | how many days back to sync |
| `sync.write_back` | true | push owned fields to Intervals.icu |
| `sync.xiaomi_days` | 30 | how far back scale weigh-ins are pushed to Garmin (older ones are still stored locally) |
| `strava.*` | — | `client_id`, `client_secret`, `refresh_token`; refreshed tokens are written back |
| `zwift.fit_dir` | — | directory with Zwift `.fit` files |
| `mcp.allow_write` | false | expose the write tools to agents (plan commit, manual wellness, event removal) |

`endurance sync --dry-run` writes nothing at all — no rows, no watermarks, no token refresh — and reports what would be written back.

## Scheduled sync on GitHub Actions

`.github/workflows/sync.yml` runs daily and on demand. Set one secret, `CONFIG_JSON`, to the whole `config.json` content. The Garmin tokenstore and the database are kept in `actions/cache`, so runs stay incremental and no training data is committed to the repo.

Note: GitHub disables scheduled workflows on public repos after 60 days without activity — re-enable it from the Actions tab if that happens.

## BLE scale

`endurance scale-scan` lists nearby BLE devices with their advertised payloads, which is how you identify a scale. `endurance scale-read --address <addr> --decoder <name>` then reads one weight.

Three decoders ship, none enabled by default — a wrong guess must never write weights into the store:

| Decoder | Scale | Source of truth |
|---|---|---|
| `weight-measurement` | any scale exposing the SIG 0x2A9D characteristic | Bluetooth SIG spec |
| `mi-scale-v2` | Xiaomi Mi Body Composition Scale 2 (13-byte frame, 0x181B) | reverse-engineering and captured frames in [KristianP26/ble-scale-sync](https://github.com/KristianP26/ble-scale-sync) |
| `mi-scale-legacy` | Xiaomi Mi Smart Scale XMTZC04HM (10-byte frame, 0x181D) | same |

`--decoder mi-scale` tries both Xiaomi layouts. Readings are only accepted when the frame is stable and someone is on the scale; `scale-read` retries while the reading settles. Register your own with `scale_ble.register_decoder(...)`.

## PostgreSQL

Point `db` at a DSN and install the extra:

```bash
pip install -e ".[postgres,garmin,mcp]"
# config.json: "db": "postgresql://user:pw@host/endurance"
```

The store keeps one connection per thread and writes `?` placeholders; the PostgreSQL backend translates them and applies its own schema. Both dialects declare the same tables and columns, and that parity is asserted in the tests. The PostgreSQL path has **not** been exercised against a live server in this environment — the adapter is covered by tests against a fake driver.

## Docker

```bash
cp config.docker.example.json data/config.json   # fill in credentials
docker compose up -d --build
open http://localhost:8787
```

The image installs `.[garmin,mcp,zwift]`, runs from `/data` (mounted from `./data`) and starts `endurance serve` on 0.0.0.0:8787. The dashboard has no auth, so keep the port on localhost or behind a reverse proxy.

## Multiple athletes

Each athlete gets its own dataset — profiles never share a store. A profile inherits the top-level config and overrides what it needs; without an explicit `db` it gets `data/<id>.db`. See `config.multi.example.json`.

```json
{
  "default_athlete": "alice",
  "athletes": {
    "alice": { "db": "data/alice.db" },
    "bob": { "db": "postgresql://user:pw@host/bob", "garmin": { "email": "...", "password": "...", "domain": "CN" } }
  }
}
```

- CLI: `--athlete <id>`; `sync` and `doctor` also accept `--athlete all`
- Dashboard: `?athlete=<id>` on any page
- MCP: every tool takes an optional `athlete`

## Training plans (propose → confirm → commit)

`endurance plan --event-date 2027-03-01 --distance-km 100 --sport cycling --hours 8` generates a periodised plan and stores it as **local drafts**. Nothing leaves the machine until you run `endurance plan-commit --yes`, which upserts the drafts into Intervals.icu by `external_id` (idempotent) and marks them synced. A failed push keeps the drafts.

The plan is rule-based, not model-generated: phases come from the weeks left before the event, weekly load starts at your current fitness and grows by at most 10%, intensity follows an 80/20 split, and the last two weeks taper.

## Race readiness

`endurance race --event-date 2027-03-01 --distance-km 100 --sport cycling` scores four things the data can actually support — long-session coverage, fitness against a distance-based target, consistency over whole weeks, and data freshness — and prints the gaps. The fitness target is a heuristic for comparability, not a physiological constant.

## Write tools

With `mcp.allow_write: true` the MCP server also exposes `propose_training_plan`, `commit_training_plan`, `log_manual_wellness` and `remove_event`. Manual wellness entries are stored with the `manual` source and win over device data for weight, body fat and sleep. Removing a synced event deletes it upstream first.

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
service/    queries + deterministic recovery, plan and race rules
write_tools.py  propose / commit / manual wellness / event removal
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
      "env": {
        "ENDURANCE_HUB_CONFIG": "/path/to/config.json",
        "ENDURANCE_HUB_OWNERSHIP": "/path/to/ownership.yaml"
      }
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
- **v0.2** — Strava + Zwift FIT import, Garmin-side HRV / resting HR / sleep, scheduled GitHub Actions sync, BLE scale discovery with a decoder registry.
- **v0.3** — training-plan drafts written back to Intervals.icu (propose → confirm → commit), race-readiness report, gated MCP write tools, manual wellness entries.
- **v0.4** — BLE scale decoding and reads (`scale-read`), static HTML day report, Docker image.
- **v0.5** — PostgreSQL backend behind a small database adapter.
- **v1.0 (current)** — multiple athletes, each with its own dataset.

Everything is implemented; what remains is verification against live services, listed under Development.

## Development

```bash
pip install -e ".[dev,mcp]"
python -m pytest -q
```

Adapters are fully mocked in tests; no test touches the network. Implemented from documentation rather than captured responses, so these still need a live check:

- Garmin HRV / resting-HR payloads, Strava and Zwift activity shapes
- Intervals.icu event payloads for plan commits
- the PostgreSQL backend beyond the integration test: run
  `ENDURANCE_HUB_TEST_DSN=postgresql://... pytest tests/test_postgres_integration.py`
  against a scratch database
- the Xiaomi BLE decoders on your own scale model (they are checked against
  ble-scale-sync's captured frames, not against your hardware)

`endurance sync --dry-run`, `endurance plan-commit --dry-run` and `endurance scale-scan` show exactly what would be read or written.

## Credits

Field parsers, the Xiaomi client and the Intervals.icu merge semantics are ported from [regancz/garmin-icu-sync](https://github.com/regancz/garmin-icu-sync).

## License

MIT
