"""CSV/JSON import and export for DevPulse sessions.

Import is row-based and defensive: each row is validated independently and
invalid rows are reported with their line number and reason instead of
aborting the whole import. Duplicates (same project + start_time) are
skipped and counted.
"""

from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from .db import all_sessions, insert_session
from .models import DevPulseError, Session, session_from_dict

log = logging.getLogger(__name__)

CSV_COLUMNS = ["project", "language", "start_time", "duration_minutes", "notes"]


class FormatError(DevPulseError):
    """Raised when a file cannot be interpreted as CSV or JSON."""


@dataclass
class ImportResult:
    """Summary of a single import run."""

    inserted: int = 0
    duplicates: int = 0
    failures: list[tuple[int, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when at least one row was inserted."""
        return self.inserted > 0

    def summary(self) -> str:
        """Human-readable one-line summary."""
        text = (
            f"Imported {self.inserted} session(s), "
            f"skipped {self.duplicates} duplicate(s), "
            f"{len(self.failures)} invalid row(s)"
        )
        return text


def detect_format(path: Path, explicit: str | None = None) -> str:
    """Detect the file format from the extension, falling back to sniffing.

    Raises:
        FormatError: If the format cannot be determined.
    """
    if explicit and explicit not in ("auto", "csv", "json"):
        raise FormatError(f"Unknown format {explicit!r}; expected csv, json or auto")
    if explicit in ("csv", "json"):
        return explicit
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".json":
        return "json"
    try:
        head = path.read_text(encoding="utf-8")[:1]
    except OSError as exc:
        raise FormatError(f"Cannot read {path}: {exc}") from exc
    if head.strip() in ("{", "["):
        return "json"
    if head.strip() == "" or head.isprintable():
        return "csv"
    raise FormatError(f"Cannot detect format of {path}")


def _import_rows(conn, rows: list[dict], *, first_line: int = 1) -> ImportResult:
    """Validate and insert a list of raw row dicts."""
    result = ImportResult()
    for offset, data in enumerate(rows):
        line = first_line + offset
        try:
            session = session_from_dict(data)
        except DevPulseError as exc:
            result.failures.append((line, str(exc)))
            log.warning("Row %s invalid: %s", line, exc)
            continue
        status, _ = insert_session(conn, session)
        if status == "inserted":
            result.inserted += 1
        else:
            result.duplicates += 1
    return result


def import_csv(conn, path: str | Path) -> ImportResult:
    """Import sessions from a CSV file with header ``project,language,...``.

    Raises:
        FormatError: If required columns are missing.
    """
    path = Path(path)
    if not path.is_file():
        raise FormatError(f"File not found: {path}")
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise FormatError(f"{path} is empty or has no header row")
        missing = [c for c in ("project", "language", "start_time", "duration_minutes") if c not in reader.fieldnames]
        if missing:
            raise FormatError(
                f"{path}: missing required column(s): {', '.join(missing)}"
            )
        result = ImportResult()
        for line, data in enumerate(reader, start=2):
            try:
                session = session_from_dict(data)
            except DevPulseError as exc:
                result.failures.append((line, str(exc)))
                log.warning("CSV row %s invalid: %s", line, exc)
                continue
            status, _ = insert_session(conn, session)
            if status == "inserted":
                result.inserted += 1
            else:
                result.duplicates += 1
    return result


def import_json(conn, path: str | Path) -> ImportResult:
    """Import sessions from a JSON file containing an array of objects.

    Raises:
        FormatError: If the file is missing, unreadable or not a JSON array.
    """
    path = Path(path)
    if not path.is_file():
        raise FormatError(f"File not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FormatError(f"Cannot parse JSON from {path}: {exc}") from exc
    if isinstance(payload, dict):
        payload = payload.get("sessions", [])
    if not isinstance(payload, list):
        raise FormatError(f"{path}: expected a JSON array of session objects")
    return _import_rows(conn, payload, first_line=1)


def import_file(
    conn, path: str | Path, fmt: str | None = None
) -> tuple[str, ImportResult]:
    """Import from ``path``, auto-detecting the format unless ``fmt`` is given.

    Returns:
        ``(format, ImportResult)``.

    Raises:
        FormatError: On unreadable files or unknown formats.
    """
    fmt = detect_format(Path(path), fmt)
    if fmt == "csv":
        return fmt, import_csv(conn, path)
    return fmt, import_json(conn, path)


def export_csv(conn, path: str | Path, project: str | None = None) -> int:
    """Write all (or one project's) sessions to ``path`` as CSV.

    Returns:
        Number of rows written.

    Raises:
        OSError: If the file cannot be written.
    """
    sessions: list[Session] = [
        s for s in all_sessions(conn) if project is None or s.project == project
    ]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for s in sessions:
            writer.writerow(
                {
                    "project": s.project,
                    "language": s.language,
                    "start_time": s.start_time.isoformat(),
                    "duration_minutes": s.duration_minutes,
                    "notes": s.notes or "",
                }
            )
    return len(sessions)


def export_json(conn, path: str | Path, project: str | None = None) -> int:
    """Write all (or one project's) sessions to ``path`` as a JSON array.

    Returns:
        Number of rows written.
    """
    sessions = [
        s for s in all_sessions(conn) if project is None or s.project == project
    ]
    payload = [
        {
            "project": s.project,
            "language": s.language,
            "start_time": s.start_time.isoformat(),
            "duration_minutes": s.duration_minutes,
            "notes": s.notes,
        }
        for s in sessions
    ]
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return len(payload)


def export_file(
    conn, path: str | Path, fmt: str | None = None, project: str | None = None
) -> tuple[str, int]:
    """Export to ``path`` with auto-detected format.

    Returns:
        ``(format, row_count)``.

    Raises:
        FormatError: If the format cannot be determined.
    """
    fmt = detect_format(Path(path), fmt)
    if fmt == "csv":
        return fmt, export_csv(conn, path, project)
    return fmt, export_json(conn, path, project)
