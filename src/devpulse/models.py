"""Domain model and validation for developer coding sessions."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Self

UTC = timezone.utc
MAX_SESSION_MINUTES = 24 * 60


class DevPulseError(Exception):
    """Base class for all DevPulse domain errors."""


class ValidationError(DevPulseError):
    """Raised when user-supplied session data fails validation."""


@dataclass(frozen=True)
class Session:
    """A single coding session for one project and language.

    ``start_time`` is always normalised to UTC. Naive datetimes supplied by
    the user are interpreted as *local* time so that daily statistics match
    the user's wall clock.
    """

    project: str
    language: str
    start_time: datetime
    duration_minutes: int
    notes: str | None = None
    session_id: int | None = field(default=None)

    def __post_init__(self) -> None:
        if self.start_time.tzinfo is None:
            object.__setattr__(self, "start_time", self.start_time.astimezone())

    @property
    def local_date(self) -> date:
        """Local calendar date on which this session started."""
        return self.start_time.astimezone().date()

    @property
    def end_time(self) -> datetime:
        """UTC datetime at which the session ends."""
        return self.start_time + timedelta(minutes=self.duration_minutes)

    def to_row(self) -> dict[str, Any]:
        """Convert to a dict matching the ``sessions`` table columns."""
        return {
            "id": self.session_id,
            "project": self.project,
            "language": self.language,
            "start_time": format_utc(self.start_time),
            "duration_minutes": self.duration_minutes,
            "notes": self.notes,
        }

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> Self:
        """Rebuild a :class:`Session` from a database row."""
        start = parse_datetime(row["start_time"])
        return cls(
            project=row["project"],
            language=row["language"],
            start_time=start,
            duration_minutes=int(row["duration_minutes"]),
            notes=row["notes"],
            session_id=row["id"],
        )


class date_like:  # noqa: N801 - kept lowercase for annotation brevity
    """Type alias placeholder; real annotation is :class:`datetime.date`."""


def format_utc(dt: datetime) -> str:
    """Format a datetime as a canonical UTC ISO-8601 string."""
    return dt.astimezone(UTC).isoformat()


def parse_datetime(value: Any) -> datetime:
    """Parse a datetime from a user string, dict value or datetime.

    Naive values are interpreted as local time; aware values are converted
    to UTC. ``Z`` suffixes are accepted.

    Raises:
        ValidationError: If the value cannot be parsed as a datetime.
    """
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.astimezone()
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"Invalid datetime value: {value!r}")
    text = value.strip().replace("Z", "+00:00") if value.strip().endswith("Z") else value.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError(
            f"Invalid datetime {value!r}; use ISO-8601 like '2026-11-12 09:30' "
            "or '2026-11-12T09:30:00+05:30'"
        ) from exc
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.astimezone()


def validate_session(
    project: Any,
    language: Any,
    start_time: Any,
    duration_minutes: Any,
    notes: Any = None,
) -> Session:
    """Validate raw session inputs and return a normalised :class:`Session`.

    Raises:
        ValidationError: If any field is missing, malformed or out of range.
    """
    errors: list[str] = []

    if not isinstance(project, str) or not project.strip():
        errors.append("project must be a non-empty string")
    if not isinstance(language, str) or not language.strip():
        errors.append("language must be a non-empty string")

    start = None
    try:
        start = parse_datetime(start_time)
    except ValidationError as exc:
        errors.append(str(exc))

    minutes: int | None = None
    if isinstance(duration_minutes, str):
        try:
            duration_minutes = float(duration_minutes.strip())
        except ValueError:
            duration_minutes = None  # falls through to the error below
    if isinstance(duration_minutes, bool) or not isinstance(
        duration_minutes, (int, float)
    ):
        errors.append("duration_minutes must be a number of minutes")
    else:
        minutes = int(round(float(duration_minutes)))
        if minutes < 1 or minutes > MAX_SESSION_MINUTES:
            errors.append(
                f"duration_minutes must be between 1 and {MAX_SESSION_MINUTES}"
            )

    if notes is not None and not isinstance(notes, str):
        errors.append("notes must be a string or null")

    if errors:
        raise ValidationError("; ".join(errors))

    assert start is not None and minutes is not None  # for type narrowing
    return Session(
        project=project.strip(),
        language=language.strip(),
        start_time=start,
        duration_minutes=minutes,
        notes=(notes.strip() if isinstance(notes, str) and notes.strip() else None),
    )


def session_from_dict(data: dict[str, Any]) -> Session:
    """Build a :class:`Session` from a dict (CSV/JSON row).

    Accepts the keys ``project``, ``language``, ``start_time`` and
    ``duration_minutes`` (aliases: ``start``, ``duration``, ``duration_mins``),
    plus optional ``notes``. Unknown keys are ignored.

    Raises:
        ValidationError: If required keys are missing or values are invalid.
    """
    if not isinstance(data, dict):
        raise ValidationError(f"Expected a JSON object, got {type(data).__name__}")
    aliases = {
        "start_time": ("start_time", "start", "started_at"),
        "duration_minutes": ("duration_minutes", "duration", "duration_mins", "minutes"),
    }
    resolved: dict[str, Any] = {"notes": data.get("notes")}
    for key in ("project", "language"):
        if key in data:
            resolved[key] = data[key]
    for target, candidates in aliases.items():
        for key in candidates:
            if key in data and data[key] not in (None, ""):
                resolved[target] = data[key]
                break
    missing = [
        name
        for name in ("project", "language", "start_time", "duration_minutes")
        if name not in resolved
    ]
    if missing:
        raise ValidationError(f"missing required field(s): {', '.join(missing)}")
    return validate_session(
        project=resolved.get("project"),
        language=resolved.get("language"),
        start_time=resolved.get("start_time"),
        duration_minutes=resolved.get("duration_minutes"),
        notes=resolved.get("notes"),
    )
