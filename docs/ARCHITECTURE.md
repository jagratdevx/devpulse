# DevPulse Architecture

DevPulse is a local-first developer productivity platform composed of five
decoupled layers: persistence, domain model, analytics, presentation (CLI +
dashboard) and data transfer (import/export). All runtime code is Python 3.14
standard library; `pytest` is the only extra dependency (dev-only).

## Layer diagram

```
                 ┌─────────────────────────────┐
                 │           cli.py            │  argparse, formatting,
                 │  add list edit rm stats …   │  exit codes
                 └───────────┬─────────────────┘
                             │
        ┌────────────────────┼───────────────────────┐
        ▼                    ▼                       ▼
┌──────────────┐   ┌──────────────────┐   ┌─────────────────────┐
│  importexport │   │   analytics.py   │   │  dashboard/server.py │
│  csv / json   │   │  aggregations,   │   │  http.server, JSON   │
│  validation   │   │  trends, reports │   │  api + html template │
└──────┬───────┘   └────────┬─────────┘   └──────────┬──────────┘
       │                    │                        │
       ▼                    ▼                        ▼
┌──────────────────────────────────────────────────────────────┐
│                           db.py                              │
│   connect() → migrate() → insert/get/update/delete/list      │
│   versioned schema (schema_version table)                    │
└──────────────────────────────┬───────────────────────────────┘
                               ▼
                      ┌─────────────────┐
                      │  SQLite file     │  data/devpulse.db
                      └─────────────────┘

  models.py underpins every layer: Session dataclass, validation,
  UTC normalisation, dict/row conversion, DevPulseError hierarchy.
```

Rules of thumb:

- Only `db.py` speaks SQL.
- `analytics.py` receives a connection; it never opens databases itself.
- `cli.py` and `dashboard/server.py` are the only entry points; both are thin
  over the layers below.
- `importexport.py` reuses `db.insert_session` so duplicate detection is
  identical for manual entry and bulk import.

## Data model

Single table (plus bookkeeping):

```sql
CREATE TABLE sessions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    project          TEXT    NOT NULL,
    language         TEXT    NOT NULL,
    start_time       TEXT    NOT NULL,        -- canonical UTC ISO-8601
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
    created_at       TEXT    NOT NULL DEFAULT (now),
    updated_at       TEXT    NOT NULL DEFAULT (now)
);
CREATE UNIQUE INDEX ux_sessions_project_start ON sessions (project, start_time);
CREATE INDEX ix_sessions_start_time ON sessions (start_time);
```

- **Duplicates** are defined as the same `(project, start_time)` and enforced
  at both the query level (friendly message) and the schema level (unique
  index, defence in depth).
- **Migration v2** adds the nullable `notes` column. Migrations are plain
  functions registered in `MIGRATIONS`; `connect()` applies pending ones
  inside transactions and records them in `schema_version`. Editing an
  already-applied migration is forbidden (see `CONTRIBUTING.md`).

## Time handling

- Every timestamp is normalised to **UTC** at the boundary
  (`models.parse_datetime`): aware inputs are converted; naive inputs are
  interpreted as the machine's local timezone so "9:00" means the user's 9:00.
- Analytics bucket sessions to the **local calendar day**
  (`Session.local_date`), because productivity is perceived in wall-clock
  days. This makes "hours per day" stable even across DST transitions.
- Weeks are **ISO-8601** (Monday start) via `date.isocalendar()`, including
  correct year rollover (e.g. 2026-W01 starting 2025-12-29).
- Streaks count consecutive local dates with ≥ 1 session; today without a
  session does not break a streak (yesterday still anchors it).

## Duplicate strategy (manual vs import)

| Path                  | Behaviour on duplicate                  |
| --------------------- | --------------------------------------- |
| `devpulse add`        | Error, exit code 1, nothing inserted    |
| `devpulse import`     | Skip row, count it, continue importing  |
| `devpulse edit`       | Reject the change with a clear message  |

## Import/export pipeline

1. `detect_format` resolves csv/json from the extension, falling back to a
   first-character sniff (`{` or `[` ⇒ JSON).
2. Every row is validated independently by `models.session_from_dict`
   (aliases `start`/`duration` accepted, numeric strings coerced).
3. Results are aggregated into `ImportResult(inserted, duplicates,
   failures[(line, reason)])`; invalid rows never abort the run.
4. Export serialises the canonical model (UTC timestamps) so an
   export → import round trip into a fresh database reproduces the source
   database exactly (covered by tests).

## Dashboard

`dashboard/server.py` builds a `ThreadingHTTPServer` on `127.0.0.1:8765`
(overridable). Routes: `GET /` (HTML), `GET /api/stats` (JSON payload),
`GET /health`. The HTML page is a single self-contained document (inline
CSS + vanilla JS bar charts, no CDN assets). The stats payload is embedded
in a `<script type="application/json">` block with `</` escaped to
`<\/` so injected text cannot terminate the script block.

## Configuration and logging

`config.Settings` resolves (in order): explicit argument → environment
variable → default. `setup_logging` configures a concise console handler at
the requested level; module loggers (`devpulse.db`, `devpulse.cli`, …) carry
context for debugging.

## Testing strategy

126 pytest tests, mirrored to the module layout:

- `test_db.py` — migrations (fresh + repeat), CRUD, duplicates, filters.
- `test_models.py` — parsing, validation, timezone normalisation.
- `test_analytics.py` — aggregation math, ISO-week and midnight boundaries,
  streak edges, trend/report calculations.
- `test_import_export.py` — format detection, per-row errors, round trips.
- `test_cli.py` — every command, exit codes, env-var configuration.
- `test_dashboard.py` — payload shape, HTML rendering/escaping, and a live
  server on an ephemeral port queried with `urllib`.

Determinism: the suite pins `TZ=UTC` in `conftest.py` so local-bucketing
assertions are machine-independent, and uses in-memory or `tmp_path`
databases — never the developer's real `data/devpulse.db`.
