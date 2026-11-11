"""Command-line interface for DevPulse.

Entry point: :func:`main` (installed as the ``devpulse`` console script and
usable via ``python -m devpulse``). All commands accept ``--db`` to point at
a specific SQLite database; without it the path from the environment or
defaults in :mod:`devpulse.config` is used.
"""

from __future__ import annotations

import argparse
import logging
import re
import sqlite3
import sys
from datetime import date, datetime

from . import analytics
from .config import Settings, setup_logging
from .db import (
    connect,
    delete_session,
    get_session,
    insert_session,
    list_sessions,
    update_session,
)
from .importexport import FormatError, export_file, import_file
from .models import DevPulseError, ValidationError, format_utc, parse_datetime

log = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_ERROR = 1


def _fmt_hours(hours: float) -> str:
    return f"{hours:.2f} h"


def _fmt_dt(iso: str) -> str:
    """Render a stored UTC timestamp in the user's local time."""
    return parse_datetime(iso).astimezone().strftime("%Y-%m-%d %H:%M")


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    """Print an aligned plain-text table."""
    if not rows:
        print("(no rows)")
        return
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    header_line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(headers))
    print(header_line)
    print("-" * len(header_line))
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))


def _add_duration(value: str) -> int:
    """argparse type for positive durations in minutes."""
    try:
        minutes = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from exc
    if minutes < 1:
        raise argparse.ArgumentTypeError("duration must be a positive number of minutes")
    return minutes


def build_parser() -> argparse.ArgumentParser:
    """Construct the DevPulse argument parser."""
    parser = argparse.ArgumentParser(
        prog="devpulse",
        description=(
            "DevPulse - local-first developer productivity tracking, "
            "analytics and dashboards."
        ),
        epilog="Set DEVPULSE_DB to change the default database location.",
    )
    parser.add_argument(
        "--db",
        metavar="PATH",
        help="Path to the SQLite database (default: $DEVPULSE_DB or ./data/devpulse.db)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser(
        "add", help="Record a coding session", description="Record a coding session."
    )
    p_add.add_argument("-p", "--project", required=True, help="Project name")
    p_add.add_argument("-l", "--language", required=True, help="Primary language")
    p_add.add_argument(
        "-d",
        "--duration",
        required=True,
        type=_add_duration,
        metavar="MINUTES",
        help="Duration in minutes (> 0)",
    )
    p_add.add_argument(
        "-s",
        "--start",
        default="now",
        metavar="WHEN",
        help="Start time, ISO-8601 (default: now). Naive times are local.",
    )
    p_add.add_argument("-n", "--notes", default=None, help="Optional notes")

    p_list = sub.add_parser(
        "list", help="List recorded sessions", description="List recorded sessions."
    )
    p_list.add_argument("-p", "--project", default=None, help="Filter by project")
    p_list.add_argument(
        "--since", default=None, metavar="DATE", help="Only sessions from this date/time on"
    )
    p_list.add_argument(
        "--limit", type=int, default=20, help="Max rows to show (0 = all; default 20)"
    )
    p_list.add_argument("--oldest", action="store_true", help="Sort oldest first")

    p_stats = sub.add_parser(
        "stats", help="Show coding statistics", description="Show coding statistics."
    )
    p_stats.add_argument(
        "--days", type=int, default=7, help="Length of the daily breakdown window (default 7)"
    )

    p_report = sub.add_parser(
        "report", help="Generate a weekly report", description="Generate a weekly report."
    )
    p_report.add_argument(
        "--week",
        default=None,
        metavar="YYYY-Www",
        help="ISO week to report on, e.g. 2026-W45 (default: current week)",
    )

    p_import = sub.add_parser(
        "import", help="Import sessions from CSV/JSON", description="Import sessions from a CSV or JSON file."
    )
    p_import.add_argument("file", help="Path to the file to import")
    p_import.add_argument(
        "--format",
        dest="fmt",
        choices=["auto", "csv", "json"],
        default="auto",
        help="Input format (default: auto-detect from extension)",
    )

    p_export = sub.add_parser(
        "export", help="Export sessions to CSV/JSON", description="Export sessions to CSV or JSON."
    )
    p_export.add_argument("file", help="Path of the file to write")
    p_export.add_argument(
        "--format",
        dest="fmt",
        choices=["auto", "csv", "json"],
        default="auto",
        help="Output format (default: auto-detect from extension)",
    )
    p_export.add_argument("-p", "--project", default=None, help="Only export this project")

    sub.add_parser(
        "projects", help="List projects with statistics", description="List projects with statistics."
    )

    p_serve = sub.add_parser(
        "serve", help="Start the web dashboard", description="Start the local web dashboard."
    )
    p_serve.add_argument("--host", default=None, help="Bind address (default 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=None, help="Port (default 8765)")

    p_rm = sub.add_parser(
        "rm", help="Delete a session by id", description="Delete a session by id."
    )
    p_rm.add_argument("id", type=int, help="Session id to delete")

    p_edit = sub.add_parser(
        "edit", help="Edit a session by id", description="Edit fields of a session."
    )
    p_edit.add_argument("id", type=int, help="Session id to edit")
    p_edit.add_argument("-p", "--project", default=None, help="New project name")
    p_edit.add_argument("-l", "--language", default=None, help="New language")
    p_edit.add_argument("-d", "--duration", type=_add_duration, default=None, metavar="MINUTES", help="New duration in minutes")
    p_edit.add_argument("-s", "--start", default=None, metavar="WHEN", help="New start time (ISO-8601)")
    p_edit.add_argument("-n", "--notes", default=None, help="New notes")

    return parser


def _parse_week(spec: str) -> tuple[int, int]:
    """Parse a week spec like ``2026-W45`` or ``W45`` (current year).

    Raises:
        ValidationError: If the spec is malformed.
    """
    match = re.fullmatch(r"(?:(\d{4})-)?W(\d{1,2})", spec.strip(), flags=re.IGNORECASE)
    if not match:
        raise ValidationError(
            f"Invalid week {spec!r}; expected 'YYYY-Www' (e.g. 2026-W45) or 'Www'"
        )
    year = int(match.group(1)) if match.group(1) else date.today().isocalendar()[0]
    week = int(match.group(2))
    try:
        date.fromisocalendar(year, week, 1)
    except ValueError as exc:
        raise ValidationError(f"Week {spec!r} is out of range: {exc}") from exc
    return year, week


def _cmd_add(args: argparse.Namespace, settings: Settings) -> int:
    conn = connect(settings.db_path)
    try:
        session = parse_and_build(args)
        status, session_id = insert_session(conn, session)
    except DevPulseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()
    if status == "duplicate":
        print(
            "Error: a session for this project already starts at that exact "
            "time (duplicate). Nothing was added.",
            file=sys.stderr,
        )
        return EXIT_ERROR
    assert session_id is not None
    print(f"Added session #{session_id}: {session.project} ({session.language})")
    print(f"  start : {_fmt_dt(format_utc(session.start_time))}")
    print(f"  length: {session.duration_minutes} min")
    return EXIT_OK


def parse_and_build(args: argparse.Namespace):
    """Build a validated :class:`Session` from ``add`` command arguments."""
    from .models import session_from_dict

    start = (
        datetime.now().astimezone() if args.start == "now" else args.start
    )
    return session_from_dict(
        {
            "project": args.project,
            "language": args.language,
            "start_time": start,
            "duration_minutes": args.duration,
            "notes": args.notes,
        }
    )


def _cmd_list(args: argparse.Namespace, settings: Settings) -> int:
    conn = connect(settings.db_path)
    try:
        sessions = list_sessions(
            conn,
            project=args.project,
            since=args.since,
            limit=args.limit,
            order_desc=not args.oldest,
        )
    finally:
        conn.close()
    rows = [
        [
            str(s.session_id),
            s.project,
            s.language,
            _fmt_dt(format_utc(s.start_time)),
            f"{s.duration_minutes} min",
            s.notes or "",
        ]
        for s in sessions
    ]
    _print_table(
        ["id", "project", "language", "start (local)", "duration", "notes"], rows
    )
    return EXIT_OK


def _cmd_stats(args: argparse.Namespace, settings: Settings) -> int:
    if args.days < 1:
        print("Error: --days must be >= 1", file=sys.stderr)
        return EXIT_ERROR
    conn = connect(settings.db_path)
    try:
        daily = analytics.last_n_days(conn, args.days)
        languages = analytics.language_usage(conn)
        projects = analytics.project_stats(conn)
        streak = analytics.streaks(conn)
        trend = analytics.productivity_trend(conn)
        total_hours = round(sum(h for _, h in analytics.last_n_days(conn, args.days)), 2)
        sessions_count = conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]
    finally:
        conn.close()
    print("DevPulse statistics")
    print("=" * 40)
    print(f"All-time sessions : {sessions_count}")
    print(f"Projects          : {len(projects)}")
    print(f"Languages         : {len(languages)}")
    print(f"Streaks           : current {streak.current} day(s), longest {streak.longest} day(s)")
    print()
    print(f"Last {args.days} days:")
    for day, hours in daily:
        bar = "#" * max(0, int(hours * 2))
        print(f"  {day}  {hours:5.2f} h  {bar}")
    print(f"  total: {_fmt_hours(total_hours)}")
    print()
    print("Languages (all time):")
    for item in languages:
        print(
            f"  {item['language']:<12} {_fmt_hours(item['hours']):>10}  {item['pct']:5.1f}%"
        )
    print()
    print("Trend (last 7 days vs previous 7):")
    change = trend.change_pct
    change_text = "n/a" if change is None else f"{change:+.1f}%"
    print(
        f"  {_fmt_hours(trend.this_week_hours)} vs {_fmt_hours(trend.last_week_hours)}"
        f"  ({change_text}); daily avg "
        f"{_fmt_hours(trend.daily_avg_hours)} vs {_fmt_hours(trend.prev_daily_avg_hours)}"
    )
    return EXIT_OK


def _cmd_report(args: argparse.Namespace, settings: Settings) -> int:
    conn = connect(settings.db_path)
    try:
        if args.week:
            year, week = _parse_week(args.week)
            report = analytics.weekly_report(conn, iso_year=year, iso_week=week)
        else:
            report = analytics.weekly_report(conn)
    except (DevPulseError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()
    print(analytics.format_weekly_report(report))
    return EXIT_OK


def _cmd_import(args: argparse.Namespace, settings: Settings) -> int:
    conn = connect(settings.db_path)
    try:
        fmt, result = import_file(conn, args.file, args.fmt)
    except (FormatError, ValidationError, sqlite3.Error) as exc:
        print(f"Error: import failed: {exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()
    print(f"[{fmt}] {result.summary()}")
    for line, reason in result.failures:
        print(f"  line {line}: {reason}", file=sys.stderr)
    return EXIT_OK if result.ok or not result.failures else EXIT_ERROR


def _cmd_export(args: argparse.Namespace, settings: Settings) -> int:
    conn = connect(settings.db_path)
    try:
        fmt, count = export_file(conn, args.file, args.fmt, args.project)
    except (FormatError, OSError) as exc:
        print(f"Error: export failed: {exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()
    print(f"[{fmt}] exported {count} session(s) to {args.file}")
    return EXIT_OK


def _cmd_projects(args: argparse.Namespace, settings: Settings) -> int:
    conn = connect(settings.db_path)
    try:
        stats = analytics.project_stats(conn)
    finally:
        conn.close()
    rows = [
        [
            item["project"],
            _fmt_hours(item["hours"]),
            str(item["sessions"]),
            f"{item['pct']:.1f}%",
            item["top_language"] or "-",
            _fmt_dt(item["last_activity"]),
        ]
        for item in stats
    ]
    _print_table(
        ["project", "total", "sessions", "share", "top language", "last activity"],
        rows,
    )
    return EXIT_OK


def _cmd_rm(args: argparse.Namespace, settings: Settings) -> int:
    conn = connect(settings.db_path)
    try:
        existing = get_session(conn, args.id)
        if existing is None:
            print(f"Error: no session with id {args.id}", file=sys.stderr)
            return EXIT_ERROR
        delete_session(conn, args.id)
    finally:
        conn.close()
    print(f"Deleted session #{args.id} ({existing.project})")
    return EXIT_OK


def _cmd_edit(args: argparse.Namespace, settings: Settings) -> int:
    conn = connect(settings.db_path)
    try:
        updated = update_session(
            conn,
            args.id,
            project=args.project,
            language=args.language,
            start_time=parse_datetime(args.start) if args.start else None,
            duration_minutes=args.duration,
            notes=args.notes,
        )
    except DevPulseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        conn.close()
    if updated is None:
        print(f"Error: no session with id {args.id}", file=sys.stderr)
        return EXIT_ERROR
    print(f"Updated session #{args.id}:")
    print(f"  project: {updated.project}  language: {updated.language}")
    print(f"  start  : {_fmt_dt(format_utc(updated.start_time))}  duration: {updated.duration_minutes} min")
    return EXIT_OK


def _cmd_serve(args: argparse.Namespace, settings: Settings) -> int:
    from .dashboard.server import serve

    try:
        serve(
            db_path=settings.db_path,
            host=args.host or settings.host,
            port=args.port or settings.port,
        )
    except OSError as exc:
        print(f"Error: cannot start dashboard: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


COMMANDS = {
    "add": _cmd_add,
    "list": _cmd_list,
    "stats": _cmd_stats,
    "report": _cmd_report,
    "import": _cmd_import,
    "export": _cmd_export,
    "projects": _cmd_projects,
    "rm": _cmd_rm,
    "edit": _cmd_edit,
    "serve": _cmd_serve,
}


def main(argv: list[str] | None = None) -> int:
    """Run the DevPulse CLI. Returns a process exit code."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse uses SystemExit for errors/help
        code = exc.code
        return code if isinstance(code, int) and code else (2 if code else 0)
    try:
        settings = Settings.load(db_path=args.db)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    setup_logging(settings.log_level)
    try:
        return COMMANDS[args.command](args, settings)
    except sqlite3.Error as exc:
        log.exception("Database error")
        print(f"Error: database error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except DevPulseError as exc:
        log.exception("Domain error")
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
