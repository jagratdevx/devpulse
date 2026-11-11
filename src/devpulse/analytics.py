"""Analytics engine: aggregations, trends and streaks for DevPulse.

All date bucketing uses the *local* calendar of the machine running
DevPulse, because sessions are stored in UTC but users think in local
days. Weeks follow ISO-8601 (Monday starts the week).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from .models import Session, format_utc, parse_datetime

HOURS_PER_MINUTE = 1.0 / 60.0


def _minutes_to_hours(minutes: float) -> float:
    return round(minutes * HOURS_PER_MINUTE, 2)


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    """UTC datetime range [start, end) covering one local calendar day."""
    start_local = datetime.combine(day, time.min).astimezone()
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(), end_local.astimezone()


def _sessions_in_range(
    conn: sqlite3.Connection, start_local: datetime, end_local: datetime
) -> list[Session]:
    rows = conn.execute(
        "SELECT * FROM sessions WHERE start_time >= ? AND start_time < ?",
        (format_utc(start_local), format_utc(end_local)),
    ).fetchall()
    return [Session.from_row(row) for row in rows]


def active_dates(conn: sqlite3.Connection) -> set[date]:
    """Set of local dates on which at least one session started."""
    sessions = [
        Session.from_row(row)
        for row in conn.execute("SELECT * FROM sessions").fetchall()
    ]
    return {s.local_date for s in sessions}


def daily_hours(
    conn: sqlite3.Connection, start: date, end: date
) -> list[tuple[date, float]]:
    """Hours coded per local day for the inclusive date range [start, end].

    Days with no activity are included with ``0.0`` so charts stay aligned.

    Raises:
        ValueError: If ``end`` precedes ``start``.
    """
    if end < start:
        raise ValueError(f"end date {end} precedes start date {start}")
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    totals: dict[date, float] = {day: 0.0 for day in days}
    rows = conn.execute(
        "SELECT start_time, duration_minutes FROM sessions "
        "WHERE start_time >= ? AND start_time < ?",
        (
            format_utc(datetime.combine(start, time.min).astimezone()),
            format_utc(datetime.combine(end, time.min).astimezone() + timedelta(days=1)),
        ),
    ).fetchall()
    for row in rows:
        session_date = parse_datetime(row["start_time"]).astimezone().date()
        if session_date in totals:
            totals[session_date] += float(row["duration_minutes"])
    return [(day, _minutes_to_hours(minutes)) for day, minutes in sorted(totals.items())]


def last_n_days(
    conn: sqlite3.Connection, n: int, today: date | None = None
) -> list[tuple[date, float]]:
    """Daily hours for the last ``n`` days ending today (inclusive)."""
    if n < 1:
        raise ValueError("n must be >= 1")
    today = today or date.today()
    return daily_hours(conn, today - timedelta(days=n - 1), today)


def weekly_hours(
    conn: sqlite3.Connection, weeks: int = 8, today: date | None = None
) -> list[tuple[int, int, float]]:
    """Total hours per ISO week for the last ``weeks`` weeks.

    Returns ``(iso_year, iso_week, hours)`` tuples oldest first, including
    weeks with zero activity. Weeks are ISO-8601 (Monday-Sunday).
    """
    if weeks < 1:
        raise ValueError("weeks must be >= 1")
    today = today or date.today()
    iso_year, iso_week, _ = today.isocalendar()
    start_day = date.fromisocalendar(iso_year, iso_week, 1) - timedelta(weeks=weeks - 1)
    totals: dict[tuple[int, int], float] = {}
    for day, hours in daily_hours(conn, start_day, today):
        key = day.isocalendar()[:2]
        totals[key] = totals.get(key, 0.0) + hours
    result: list[tuple[int, int, float]] = []
    week_start = start_day
    while week_start <= today:
        key = week_start.isocalendar()[:2]
        result.append((key[0], key[1], round(totals.get(key, 0.0), 2)))
        week_start += timedelta(days=7)
    return result


def language_usage(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Total hours per language, most-used first."""
    rows = conn.execute(
        "SELECT language, SUM(duration_minutes) AS mins, COUNT(*) AS n "
        "FROM sessions GROUP BY language ORDER BY mins DESC, language ASC"
    ).fetchall()
    grand = sum(float(r["mins"]) for r in rows) or 1.0
    return [
        {
            "language": r["language"],
            "hours": _minutes_to_hours(float(r["mins"])),
            "sessions": int(r["n"]),
            "pct": round(100.0 * float(r["mins"]) / grand, 1),
        }
        for r in rows
    ]


def project_stats(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Per-project statistics: hours, sessions, languages and last activity."""
    rows = conn.execute(
        "SELECT project, SUM(duration_minutes) AS mins, COUNT(*) AS n, "
        "MAX(start_time) AS last_start "
        "FROM sessions GROUP BY project ORDER BY mins DESC"
    ).fetchall()
    grand = sum(float(r["mins"]) for r in rows) or 1.0
    stats: list[dict[str, Any]] = []
    for r in rows:
        lang_rows = conn.execute(
            "SELECT language, SUM(duration_minutes) AS mins FROM sessions "
            "WHERE project = ? GROUP BY language ORDER BY mins DESC",
            (r["project"],),
        ).fetchall()
        languages = {
            lr["language"]: _minutes_to_hours(float(lr["mins"])) for lr in lang_rows
        }
        top_language = max(languages, key=lambda k: languages[k]) if languages else None
        stats.append(
            {
                "project": r["project"],
                "hours": _minutes_to_hours(float(r["mins"])),
                "sessions": int(r["n"]),
                "pct": round(100.0 * float(r["mins"]) / grand, 1),
                "languages": languages,
                "top_language": top_language,
                "last_activity": r["last_start"],
            }
        )
    return stats


@dataclass(frozen=True)
class Streaks:
    """Coding streak statistics (local calendar days with >= 1 session)."""

    current: int
    longest: int
    active_days: int


def streaks(conn: sqlite3.Connection, today: date | None = None) -> Streaks:
    """Compute current and longest daily coding streaks.

    The current streak counts back from today; if today has no session yet,
    yesterday still keeps the streak alive (common tracker convention).
    """
    today = today or date.today()
    dates = active_dates(conn)
    if not dates:
        return Streaks(current=0, longest=0, active_days=0)
    ordered = sorted(dates)
    longest = 1
    run = 1
    for prev, curr in zip(ordered, ordered[1:]):
        run = run + 1 if (curr - prev).days == 1 else 1
        longest = max(longest, run)
    anchor = today if today in dates else today - timedelta(days=1)
    current = 0
    probe = anchor
    while probe in dates:
        current += 1
        probe -= timedelta(days=1)
    return Streaks(current=current, longest=longest, active_days=len(dates))


@dataclass(frozen=True)
class Trend:
    """Productivity trend over rolling 7-day windows."""

    this_week_hours: float
    last_week_hours: float
    change_pct: float | None
    daily_avg_hours: float
    prev_daily_avg_hours: float


def _pct_change(current: float, previous: float) -> float | None:
    """Percentage change; ``None`` when the previous total is zero."""
    if previous == 0.0 and current == 0.0:
        return 0.0
    if previous == 0.0:
        return None
    return round(100.0 * (current - previous) / previous, 1)


def productivity_trend(
    conn: sqlite3.Connection, today: date | None = None
) -> Trend:
    """Compare the trailing 7 days with the 7 days before them."""
    today = today or date.today()
    this_start = today - timedelta(days=6)
    prev_end = this_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=6)
    this_total = round(sum(h for _, h in daily_hours(conn, this_start, today)), 2)
    prev_total = round(sum(h for _, h in daily_hours(conn, prev_start, prev_end)), 2)
    return Trend(
        this_week_hours=this_total,
        last_week_hours=prev_total,
        change_pct=_pct_change(this_total, prev_total),
        daily_avg_hours=round(this_total / 7, 2),
        prev_daily_avg_hours=round(prev_total / 7, 2),
    )


@dataclass(frozen=True)
class WeeklyReport:
    """Structured weekly report for one ISO week."""

    iso_year: int
    iso_week: int
    start_date: date
    end_date: date
    total_hours: float
    sessions: int
    active_days: int
    top_project: str | None
    top_language: str | None
    prev_week_hours: float
    change_pct: float | None
    daily: list[tuple[date, float]]


def weekly_report(
    conn: sqlite3.Connection,
    iso_year: int | None = None,
    iso_week: int | None = None,
    today: date | None = None,
) -> WeeklyReport:
    """Build a :class:`WeeklyReport` for an ISO week (defaults to the current week).

    Raises:
        ValueError: If the week number is invalid for the given year.
    """
    today = today or date.today()
    if iso_year is None or iso_week is None:
        iso_year, iso_week, _ = today.isocalendar()
    start = date.fromisocalendar(iso_year, iso_week, 1)
    end = date.fromisocalendar(iso_year, iso_week, 7)
    day_rows = daily_hours(conn, start, end)
    total_hours = round(sum(h for _, h in day_rows), 2)
    week_sessions = _sessions_in_range(conn, _day_bounds(start)[0], _day_bounds(end)[1])
    by_project: dict[str, float] = {}
    by_language: dict[str, float] = {}
    for s in week_sessions:
        by_project[s.project] = by_project.get(s.project, 0.0) + s.duration_minutes
        by_language[s.language] = by_language.get(s.language, 0.0) + s.duration_minutes
    top_project = max(by_project, key=lambda k: by_project[k]) if by_project else None
    top_language = max(by_language, key=lambda k: by_language[k]) if by_language else None
    prev_start = start - timedelta(days=7)
    prev_total = round(
        sum(h for _, h in daily_hours(conn, prev_start, start - timedelta(days=1))), 2
    )
    active_days = sum(1 for _, h in day_rows if h > 0)
    return WeeklyReport(
        iso_year=iso_year,
        iso_week=iso_week,
        start_date=start,
        end_date=end,
        total_hours=total_hours,
        sessions=len(week_sessions),
        active_days=active_days,
        top_project=top_project,
        top_language=top_language,
        prev_week_hours=prev_total,
        change_pct=_pct_change(total_hours, prev_total),
        daily=day_rows,
    )


def format_weekly_report(report: WeeklyReport) -> str:
    """Render a :class:`WeeklyReport` as human-readable text."""
    lines = [
        f"Weekly Report  {report.iso_year}-W{report.iso_week:02d} "
        f"({report.start_date} to {report.end_date})",
        "=" * 60,
        f"Total coded   : {report.total_hours:.2f} h",
        f"Sessions      : {report.sessions}",
        f"Active days   : {report.active_days}/7",
        f"Top project   : {report.top_project or '-'}",
        f"Top language  : {report.top_language or '-'}",
        f"Previous week : {report.prev_week_hours:.2f} h",
    ]
    if report.change_pct is None:
        lines.append("Change        : n/a (previous week had no activity)")
    else:
        sign = "+" if report.change_pct >= 0 else ""
        lines.append(f"Change        : {sign}{report.change_pct}%")
    lines.append("")
    lines.append("Daily breakdown:")
    for day, hours in report.daily:
        bar = "#" * max(0, int(hours * 2))
        lines.append(f"  {day}  {hours:5.2f} h  {bar}")
    return "\n".join(lines)
