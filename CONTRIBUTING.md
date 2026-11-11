# Contributing to DevPulse

Thanks for your interest in improving DevPulse! This document describes the
development workflow, coding standards and quality gates.

## Getting set up

```bash
git clone <repository-url> && cd <repository>/devpulse
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest            # verify everything works before you start
```

## Branching and commits

- Work on a feature branch, e.g. `feature/<short-name>` off `main`.
- Keep commits small and meaningful; use imperative summaries:
  `devpulse: add streak freeze option to analytics`.
- Do not commit generated artifacts (`.venv/`, `data/*.db`, exports).

## Code standards

- **Python >= 3.14**, standard library only for runtime code.
- Type hints on all public functions; PEP 8 formatting.
- Docstrings in Google-ish style (summary + `Args:`/`Returns:`/`Raises:`).
- Layered architecture — keep responsibilities separated:
  - `models.py`  → validation and domain rules only
  - `db.py`      → SQL, migrations, persistence only
  - `analytics.py` → aggregations, no I/O beyond the connection passed in
  - `cli.py`     → argument parsing, formatting, exit codes
  - `dashboard/` → HTTP concerns, reuses analytics
- Prefer exceptions over returning magic sentinels; define domain errors in
  `models.DevPulseError`.

## Schema changes

If you need to change the database schema:

1. Add a new migration function to `MIGRATIONS` in `db.py` (next version
   number, never edit an applied migration).
2. Bump `SCHEMA_VERSION`.
3. Add a test that migrates a fresh database and one that migrates a
   database created at the previous version.

## Testing

Every change that alters behaviour must come with tests. Run the full suite
before opening a PR:

```bash
pytest -v
```

Areas that are easy to forget:

- invalid input rejection (both model-level and CLI exit codes),
- duplicate handling on insert and import,
- ISO-week and midnight date boundaries,
- zero-filled analytics windows.

## Manual verification checklist

Before requesting review on user-facing changes:

1. `devpulse add ... && devpulse list` round trip works.
2. `devpulse stats`, `devpulse report`, `devpulse projects` render sanely.
3. A CSV export re-imports into a fresh database with identical content.
4. `devpulse serve` loads the dashboard at `http://127.0.0.1:8765` and
   `/api/stats` returns JSON.
5. No new dependencies were added without discussion.

## Reporting issues

Open a GitHub issue with the command you ran, the unexpected output, and the
`devpulse --help` version line. Include a minimal reproduction dataset
(anonymised CSV) when the bug involves import/export.
