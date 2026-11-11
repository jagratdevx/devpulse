"""Tests for the analytics engine, including date-boundary handling."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from devpulse import analytics
from devpulse.db import insert_session
from devpulse.models import session_from_dict


def _add(conn, project, language, start, minutes):
    session = session_from_dict(
        {"project": project, "language": language, "start_time": start, "duration_minutes": minutes}
    )
    status, _ = insert_session(conn, session)
    assert status == "inserted"


class TestDailyHours:
    def test_aggregates_by_day_with_zero_fill(self, conn, seed) -> None:
        rows = analytics.daily_hours(conn, date(2026, 3, 1), date(2026, 3, 7))
        by_day = dict(rows)
        assert by_day[date(2026, 3, 2)] == 2.0  # devpulse 120min
        assert by_day[date(2026, 3, 3)] == 2.5  # 60 + 90
        assert by_day[date(2026, 3, 5)] == 0.75
        assert by_day[date(2026, 3, 1)] == 0.0  # zero-filled
        assert by_day[date(2026, 3, 7)] == 0.0

    def test_single_day_range(self, conn, seed) -> None:
        rows = analytics.daily_hours(conn, date(2026, 3, 3), date(2026, 3, 3))
        assert rows == [(date(2026, 3, 3), 2.5)]

    def test_empty_range_reversed(self, conn) -> None:
        with pytest.raises(ValueError):
            analytics.daily_hours(conn, date(2026, 3, 7), date(2026, 3, 1))

    def test_midnight_boundaries(self, conn) -> None:
        _add(conn, "p", "py", "2026-01-15 23:59", 30)
        _add(conn, "p", "py", "2026-01-16 00:01", 30)
        by_day = dict(analytics.daily_hours(conn, date(2026, 1, 15), date(2026, 1, 16)))
        assert by_day[date(2026, 1, 15)] == 0.5
        assert by_day[date(2026, 1, 16)] == 0.5

    def test_last_n_days(self, conn) -> None:
        today = date(2026, 3, 10)
        _add(conn, "p", "py", "2026-03-08 10:00", 60)
        rows = analytics.last_n_days(conn, 3, today=today)
        assert [d for d, _ in rows] == [
            date(2026, 3, 8),
            date(2026, 3, 9),
            date(2026, 3, 10),
        ]
        assert rows[0][1] == 1.0
        with pytest.raises(ValueError):
            analytics.last_n_days(conn, 0)


class TestWeeklyHours:
    def test_iso_week_bucketing_monday_start(self, conn) -> None:
        # Sunday evening belongs to W09 (Feb 23 - Mar 1)...
        _add(conn, "p", "py", "2026-03-01 22:00", 60)
        # ...while Monday morning starts W10 (Mar 2 - Mar 8).
        _add(conn, "p", "py", "2026-03-02 08:00", 60)
        weekly = analytics.weekly_hours(conn, weeks=2, today=date(2026, 3, 8))
        assert weekly == [(2026, 9, 1.0), (2026, 10, 1.0)]

    def test_zero_weeks_included(self, conn) -> None:
        _add(conn, "p", "py", "2026-03-04 08:00", 30)
        weekly = analytics.weekly_hours(conn, weeks=3, today=date(2026, 3, 20))
        assert weekly == [(2026, 10, 0.5), (2026, 11, 0.0), (2026, 12, 0.0)]

    def test_year_rollover(self, conn) -> None:
        # Jan 1 2026 (Thursday) is inside ISO week 2026-W01 (Dec 29 - Jan 4).
        _add(conn, "p", "py", "2026-01-01 08:00", 60)
        weekly = analytics.weekly_hours(conn, weeks=2, today=date(2026, 1, 4))
        assert weekly == [(2025, 52, 0.0), (2026, 1, 1.0)]


class TestDistributions:
    def test_language_usage_ranking(self, conn, seed) -> None:
        langs = analytics.language_usage(conn)
        # Go 200min, Python 180min, TypeScript 135min
        assert [item["language"] for item in langs] == ["Go", "Python", "TypeScript"]
        python = next(l for l in langs if l["language"] == "Python")
        assert python["hours"] == 3.0
        assert python["sessions"] == 2
        total_pct = round(sum(item["pct"] for item in langs), 1)
        assert total_pct == 100.0

    def test_language_usage_empty(self, conn) -> None:
        assert analytics.language_usage(conn) == []

    def test_project_stats(self, conn, seed) -> None:
        stats = analytics.project_stats(conn)
        top = stats[0]
        assert top["project"] == "legacy"
        assert top["hours"] == 3.33  # 200 minutes, rounded
        assert top["sessions"] == 1
        assert top["top_language"] == "Go"
        devpulse = next(p for p in stats if p["project"] == "devpulse")
        assert devpulse["hours"] == 3.0
        assert devpulse["top_language"] == "Python"
        shares = round(sum(p["pct"] for p in stats), 1)
        assert shares == 100.0


class TestStreaks:
    def test_empty_database(self, conn) -> None:
        assert analytics.streaks(conn) == analytics.Streaks(current=0, longest=0, active_days=0)

    def test_current_and_longest(self, conn) -> None:
        today = date(2026, 3, 10)
        _add(conn, "p", "py", "2026-03-08 09:00", 30)
        _add(conn, "p", "py", "2026-03-09 09:00", 30)
        _add(conn, "p", "py", "2026-03-10 09:00", 30)  # today
        streak = analytics.streaks(conn, today=today)
        assert streak.current == 3
        assert streak.longest == 3

    def test_gap_breaks_streak(self, conn) -> None:
        today = date(2026, 3, 10)
        _add(conn, "p", "py", "2026-03-05 09:00", 30)
        _add(conn, "p", "py", "2026-03-06 09:00", 30)
        _add(conn, "p", "py", "2026-03-08 09:00", 30)
        _add(conn, "p", "py", "2026-03-09 09:00", 30)
        streak = analytics.streaks(conn, today=today)
        assert streak.current == 2  # 9th and 8th; 10th inactive, 8th keeps it
        assert streak.longest == 2

    def test_today_inactive_yesterday_active(self, conn) -> None:
        today = date(2026, 3, 10)
        _add(conn, "p", "py", "2026-03-09 09:00", 30)
        streak = analytics.streaks(conn, today=today)
        assert streak.current == 1

    def test_stale_streak_is_zero(self, conn) -> None:
        today = date(2026, 3, 10)
        _add(conn, "p", "py", "2026-03-07 09:00", 30)
        streak = analytics.streaks(conn, today=today)
        assert streak.current == 0
        assert streak.longest == 1

    def test_longest_ignores_current(self, conn) -> None:
        today = date(2026, 3, 10)
        for offset, day in enumerate(("2026-02-01", "2026-02-02", "2026-02-03")):
            _add(conn, "p", "py", f"{day} 09:00", 30)
        streak = analytics.streaks(conn, today=today)
        assert streak.longest == 3
        assert streak.current == 0


class TestTrend:
    def test_trend_with_activity(self, conn) -> None:
        today = date(2026, 3, 10)
        _add(conn, "p", "py", "2026-03-09 09:00", 120)
        _add(conn, "p", "py", "2026-03-02 09:00", 60)
        trend = analytics.productivity_trend(conn, today=today)
        assert trend.this_week_hours == 2.0
        assert trend.last_week_hours == 1.0
        assert trend.change_pct == 100.0
        assert trend.daily_avg_hours == round(2.0 / 7, 2)

    def test_trend_no_previous_activity(self, conn) -> None:
        today = date(2026, 3, 10)
        _add(conn, "p", "py", "2026-03-09 09:00", 120)
        trend = analytics.productivity_trend(conn, today=today)
        assert trend.change_pct is None

    def test_trend_all_quiet(self, conn) -> None:
        trend = analytics.productivity_trend(conn, today=date(2026, 3, 10))
        assert trend.this_week_hours == 0.0
        assert trend.change_pct == 0.0


class TestWeeklyReport:
    def test_report_numbers(self, conn, seed) -> None:
        report = analytics.weekly_report(conn, iso_year=2026, iso_week=10)
        assert report.start_date == date(2026, 3, 2)
        assert report.end_date == date(2026, 3, 8)
        assert report.total_hours == 5.25
        assert report.sessions == 4
        assert report.active_days == 3
        assert report.top_project == "devpulse"  # 3.0h vs 1.5h webapp
        assert report.top_language == "Python"

    def test_report_previous_week(self, conn, seed) -> None:
        report = analytics.weekly_report(conn, iso_year=2026, iso_week=10)
        prev = analytics.weekly_report(conn, iso_year=2026, iso_week=9)
        assert prev.total_hours == 0.0
        assert report.prev_week_hours == 0.0
        assert report.change_pct is None

    def test_report_change_vs_active_prev_week(self, conn) -> None:
        _add(conn, "p", "py", "2026-02-26 09:00", 60)   # previous week (W09)
        _add(conn, "p", "py", "2026-03-02 09:00", 60)   # W10
        _add(conn, "p", "py", "2026-03-03 09:00", 60)   # W10
        report = analytics.weekly_report(conn, iso_year=2026, iso_week=10)
        assert report.prev_week_hours == 1.0
        assert report.total_hours == 2.0
        assert report.change_pct == 100.0

    def test_invalid_week_raises(self, conn) -> None:
        with pytest.raises(ValueError):
            analytics.weekly_report(conn, iso_year=2026, iso_week=99)

    def test_format_contains_sections(self, conn, seed) -> None:
        text = analytics.format_weekly_report(
            analytics.weekly_report(conn, iso_year=2026, iso_week=10)
        )
        assert "2026-W10" in text
        assert "Total coded" in text
        assert "2026-03-02" in text
        assert "####" in text  # bar rendering


class TestDateBoundaryEdge:
    def test_week_boundary_sunday_monday(self, conn) -> None:
        _add(conn, "p", "py", "2026-03-08 20:00", 30)  # Sunday evening W10
        _add(conn, "p", "py", "2026-03-09 07:00", 30)  # Monday morning W11
        weekly = analytics.weekly_hours(conn, weeks=2, today=date(2026, 3, 15))
        assert (2026, 10, 0.5) in weekly
        assert (2026, 11, 0.5) in weekly

    def test_month_boundary(self, conn) -> None:
        _add(conn, "p", "py", "2026-02-28 09:00", 60)
        _add(conn, "p", "py", "2026-03-01 09:00", 60)
        rows = analytics.daily_hours(conn, date(2026, 2, 27), date(2026, 3, 2))
        assert dict(rows)[date(2026, 2, 28)] == 1.0
        assert dict(rows)[date(2026, 3, 1)] == 1.0
        assert dict(rows)[date(2026, 2, 27)] == 0.0

    def test_leap_day(self, conn) -> None:
        _add(conn, "p", "py", "2028-02-29 09:00", 60)
        rows = analytics.daily_hours(conn, date(2028, 2, 28), date(2028, 3, 1))
        assert dict(rows)[date(2028, 2, 29)] == 1.0

    def test_long_session_spans_midnight_counted_on_start_day(self, conn) -> None:
        _add(conn, "p", "py", "2026-01-15 23:30", 60)
        by_day = dict(analytics.daily_hours(conn, date(2026, 1, 15), date(2026, 1, 16)))
        assert by_day[date(2026, 1, 15)] == 1.0
        assert by_day[date(2026, 1, 16)] == 0.0
