"""Tests for domain model parsing and validation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from devpulse.models import (
    Session,
    ValidationError,
    format_utc,
    parse_datetime,
    session_from_dict,
    validate_session,
)


class TestParseDatetime:
    def test_naive_treated_as_local(self) -> None:
        parsed = parse_datetime("2026-03-02 09:00")
        assert parsed.tzinfo is not None
        assert parsed.astimezone().hour == 9

    def test_aware_converted_to_utc(self) -> None:
        aware = datetime(2026, 3, 2, 14, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        parsed = parse_datetime(aware)
        assert parsed.utcoffset() == timedelta(0)
        assert parsed.hour == 9

    def test_z_suffix(self) -> None:
        parsed = parse_datetime("2026-03-02T09:00:00Z")
        assert parsed.utcoffset() == timedelta(0)
        assert parsed.hour == 9

    def test_iso_t_separator(self) -> None:
        parsed = parse_datetime("2026-03-02T09:00")
        assert parsed.astimezone().hour == 9

    def test_invalid_string_raises(self) -> None:
        with pytest.raises(ValidationError):
            parse_datetime("not-a-date")
        with pytest.raises(ValidationError):
            parse_datetime("2026-13-40 99:99")

    def test_empty_raises(self) -> None:
        with pytest.raises(ValidationError):
            parse_datetime("   ")
        with pytest.raises(ValidationError):
            parse_datetime(None)


class TestValidation:
    def test_valid_session(self) -> None:
        session = validate_session(" devpulse ", " Python ", "2026-03-02 09:00", 90)
        assert session.project == "devpulse"
        assert session.language == "Python"
        assert session.duration_minutes == 90
        assert session.notes is None

    def test_strips_whitespace(self) -> None:
        session = session_from_dict(
            {"project": "  x ", "language": " py ", "start_time": "2026-01-01 08:00", "duration_minutes": 15, "notes": "  hello  "}
        )
        assert session.notes == "hello"

    def test_duration_bounds(self) -> None:
        for bad in (0, -5, 1441, "abc", None, True):
            with pytest.raises(ValidationError):
                session_from_dict(
                    {"project": "p", "language": "l", "start_time": "2026-01-01 08:00", "duration_minutes": bad}
                )

    def test_float_duration_rounded(self) -> None:
        session = session_from_dict(
            {"project": "p", "language": "l", "start_time": "2026-01-01 08:00", "duration_minutes": 45.6}
        )
        assert session.duration_minutes == 46

    def test_empty_project_or_language(self) -> None:
        with pytest.raises(ValidationError) as exc:
            session_from_dict(
                {"project": "  ", "language": "l", "start_time": "2026-01-01 08:00", "duration_minutes": 30}
            )
        assert "project" in str(exc.value)
        with pytest.raises(ValidationError):
            session_from_dict(
                {"project": "p", "language": "", "start_time": "2026-01-01 08:00", "duration_minutes": 30}
            )

    def test_bad_start_time(self) -> None:
        with pytest.raises(ValidationError):
            session_from_dict(
                {"project": "p", "language": "l", "start_time": "yesterday", "duration_minutes": 30}
            )

    def test_missing_fields_reported(self) -> None:
        with pytest.raises(ValidationError) as exc:
            session_from_dict({"project": "p"})
        assert "language" in str(exc.value)
        assert "start_time" in str(exc.value)
        assert "duration_minutes" in str(exc.value)

    def test_non_dict_rejected(self) -> None:
        with pytest.raises(ValidationError):
            session_from_dict(["not", "a", "dict"])

    def test_alias_keys_accepted(self) -> None:
        session = session_from_dict(
            {"project": "p", "language": "l", "start": "2026-01-01 08:00", "duration": 30}
        )
        assert session.duration_minutes == 30

    def test_end_time_and_local_date(self) -> None:
        session = session_from_dict(
            {"project": "p", "language": "l", "start_time": "2026-01-01 08:00", "duration_minutes": 90}
        )
        assert session.end_time == session.start_time + timedelta(minutes=90)
        assert session.local_date == session.start_time.astimezone().date()


class TestSessionRowRoundtrip:
    def test_to_and_from_row(self) -> None:
        session = session_from_dict(
            {"project": "p", "language": "l", "start_time": "2026-01-01 08:00", "duration_minutes": 30, "notes": "n"}
        )
        row = session.to_row()
        rebuilt = Session.from_row(row)
        assert rebuilt.project == session.project
        assert rebuilt.start_time == session.start_time
        assert rebuilt.duration_minutes == session.duration_minutes
        assert rebuilt.notes == "n"

    def test_format_utc_normalises(self) -> None:
        dt = datetime(2026, 3, 2, 9, 0, tzinfo=timezone(timedelta(hours=-5)))
        assert format_utc(dt) == "2026-03-02T14:00:00+00:00"
