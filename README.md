# DevPulse

DevPulse is a **local-first developer productivity platform**: track your coding
sessions, import history from CSV/JSON, analyse your habits, and visualise your
activity in a local web dashboard. Everything runs on your machine — no cloud,
no accounts, no telemetry, no external dependencies at runtime.

![status](https://img.shields.io/badge/python-3.14-blue) ![tests](https://img.shields.io/badge/tests-126%20passed-brightgreen) ![deps](https://img.shields.io/badge/runtime%20deps-0-success)

## Features

- **Session tracking** — record project, language, start time and duration;
  manual entry via CLI, or bulk import from CSV/JSON with row-level validation.
- **SQLite storage** — versioned schema with idempotent migrations, duplicate
  detection (same project + start time), and full CRUD.
- **Analytics** — daily/weekly coding hours, language & project distributions,
  productivity trends (rolling 7-day windows), daily coding streaks, and a
  formatted weekly report.
- **Polished CLI** — `add`, `list`, `edit`, `rm`, `stats`, `report`, `import`,
  `export`, `projects`, `serve` with helpful messages and proper exit codes.
- **Web dashboard** — a dependency-free local dashboard (stdlib
  `http.server`) showing daily and weekly activity charts, project/language
  distributions and trend indicators.
- **Zero runtime dependencies** — pure Python 3.14 standard library.

## Quick start

```bash
git clone git@github.com:jagratdevx/devpulse.git
cd devpulse

# 1. Create a virtual environment (any Python >= 3.14 works)
python3 -m venv .venv
source .venv/bin/activate

# 2. Install DevPulse (editable) plus the dev extras (pytest)
pip install -e ".[dev]"

# 3. Track your first session
devpulse add --project devpulse --language Python --duration 90 --start "2026-11-12 09:00"

# 4. Explore
devpulse list
devpulse stats --days 14
devpulse report
devpulse projects

# 5. Open the dashboard
devpulse serve            # http://127.0.0.1:8765
```

The SQLite database is created automatically at `data/devpulse.db`
(or `$DEVPULSE_DB` if set).

## CLI usage

All commands accept `--db PATH` to use a specific database file.

```
devpulse add       Record a coding session
  -p, --project      Project name (required)
  -l, --language     Primary language (required)
  -d, --duration     Duration in minutes (> 0, required)
  -s, --start        Start time, ISO-8601 (default: now; naive = local time)
  -n, --notes        Optional notes

devpulse list      List sessions [--project] [--since DATE] [--limit N] [--oldest]
devpulse edit ID   Edit fields of a session (-p/-l/-d/-s/-n)
devpulse rm ID     Delete a session by id
devpulse stats     Coding statistics [--days N]  (daily breakdown, languages, streaks, trend)
devpulse report    Weekly report [--week 2026-W45]  (ISO weeks, Monday start)
devpulse import    Import from a CSV/JSON file [--format auto|csv|json]
devpulse export    Export to a CSV/JSON file [--format auto|csv|json] [-p PROJECT]
devpulse projects  Per-project statistics table
devpulse serve     Start the web dashboard [--host] [--port]
```

### Examples

```bash
# Quick entry: 45 minutes of TypeScript on webapp starting now
devpulse add -p webapp -l TypeScript -d 45

# Yesterday evening with a note
devpulse add -p devpulse -l Python -d 120 -s "2026-11-11 20:00" -n "migrated ORM layer"

# Import legacy data (duplicates and invalid rows are skipped and reported)
devpulse import ~/logs/2025-coding.csv

# Export everything, then re-import into a fresh database
devpulse export backup.json
devpulse --db fresh.db import backup.json

# Weekly report for a specific ISO week
devpulse report --week 2026-W45
```

### Import format

CSV (with header) or JSON array of objects; `duration` is accepted as an
alias of `duration_minutes`, `start` of `start_time`:

```csv
project,language,start_time,duration_minutes,notes
devpulse,Python,2026-11-12T09:00:00,90,focus block
```

```json
[
  {"project": "devpulse", "language": "Python",
   "start_time": "2026-11-12T09:00:00", "duration_minutes": 90, "notes": "focus block"}
]
```

Rules enforced on import:

- `project` and `language` must be non-empty strings.
- `start_time` must parse as ISO-8601 (`Z` suffix and offsets allowed).
- `duration_minutes` must be a positive number (≤ 1440).
- A row whose (project, start_time) already exists is counted as a duplicate
  and skipped; invalid rows are reported with their line number and reason.

## Configuration

| Environment variable | Meaning                                | Default                 |
| -------------------- | -------------------------------------- | ----------------------- |
| `DEVPULSE_DB`        | SQLite database path                   | `data/devpulse.db`      |
| `DEVPULSE_HOST`      | Dashboard bind address                 | `127.0.0.1` (local-only)|
| `DEVPULSE_PORT`      | Dashboard port                         | `8765`                  |
| `DEVPULSE_LOG_LEVEL` | `DEBUG` / `INFO` / `WARNING` / `ERROR` | `INFO`                  |

## Testing

```bash
source .venv/bin/activate
pytest            # full suite (126 tests)
pytest -v         # verbose
pytest tests/test_analytics.py -k streaks   # a focused slice
```

The suite covers database creation & migrations, CRUD, duplicate handling,
CSV/JSON import (including invalid rows), export round trips, analytics
calculations, ISO-week/midnight date boundaries, streak edge cases, CLI
commands with exit codes, and a live HTTP server check.

## Project layout

```
devpulse/
├── pyproject.toml            # package metadata, dev extras, pytest config
├── src/devpulse/
│   ├── cli.py                # argument parsing and command handlers
│   ├── config.py             # settings + logging setup
│   ├── models.py             # Session domain model and validation
│   ├── db.py                 # SQLite layer, migrations, CRUD
│   ├── analytics.py          # aggregations, trends, streaks, reports
│   ├── importexport.py       # CSV/JSON import & export
│   └── dashboard/            # stdlib web dashboard
│       ├── server.py         # http.server wiring and routes
│       └── templates.py      # self-contained HTML/CSS/JS page
├── tests/                    # pytest suite (mirrors the modules above)
├── data/                     # default database location (gitignored)
└── docs/ARCHITECTURE.md      # design decisions and data flow
```

## Design notes

- **Local-first**: the dashboard binds to `127.0.0.1` by default and all data
  stays in a local SQLite file.
- **Times are stored in UTC** (ISO-8601) and bucketed to your *local* calendar
  day for daily statistics, so numbers match your wall clock. Naive input
  times are interpreted as local time.
- **Weeks are ISO-8601** (Monday–Sunday).
- **No runtime dependencies**: CLI uses `argparse`, dashboard uses
  `http.server`, storage uses `sqlite3` — all stdlib.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for details, and
[CONTRIBUTING.md](CONTRIBUTING.md) for the development workflow.

## Known limitations

- Single-user, single-machine: no authentication on the dashboard, no sync.
- Sessions are attributed to their start day; sessions crossing midnight
  count entirely on the start day.
- No interactive TUI or editor integration (editor plugins could post
  sessions via the `import` mechanism).

## License

MIT — see the header in `pyproject.toml`.
