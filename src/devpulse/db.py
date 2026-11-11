"""SQLite persistence layer: schema migrations and CRUD operations.

The schema is versioned. Each migration is a function that receives an open
connection and applies its changes inside a transaction; the applied version
is recorded in the ``schema_version`` table. Calling :func:`connect` always
brings the database up to the latest schema, on both fresh and existing
databases.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

from .models import Session, ValidationError, format_utc

log = logging.getLogger(__name__)

SCHEMA_VERSION = 2

MIGRATION_1_CREATE_SESSIONS = """
CREATE TABLE IF NOT EXISTS sessions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    project          TEXT    NOT NULL,
    language         TEXT    NOT NULL,
    start_time       TEXT    NOT NULL,
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes > 0),
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
)
"""

MIGRATION_2_ADD_NOTES = "ALTER TABLE sessions ADD COLUMN notes TEXT"


def _migration_1(conn: sqlite3.Connection) -> None:
    conn.execute(MIGRATION_1_CREATE_SESSIONS)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_sessions_project_start "
        "ON sessions (project, start_time)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS ix_sessions_start_time "
        "ON sessions (start_time)"
    )


def _migration_2(conn: sqlite3.Connection) -> None:
    columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(sessions)").fetchall()
    }
    if "notes" not in columns:
        conn.execute(MIGRATION_2_ADD_NOTES)


MIGRATIONS: dict[int, Any] = {
    1: _migration_1,
    2: _migration_2,
}


def connect(db_path: str | Path = ":memory:") -> sqlite3.Connection:
    """Open (and migrate) a DevPulse database.

    Args:
        db_path: File path of the SQLite database, or ``":memory:"``.

    Returns:
        An open connection with row access by column name, migrated to the
        latest schema version.

    Raises:
        sqlite3.Error: If the database cannot be opened or migrated.
    """
    if db_path != ":memory:":
        path = Path(db_path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
    else:
        conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    """Apply all pending schema migrations, idempotently.

    Raises:
        sqlite3.Error: If a migration fails (transaction is rolled back).
    """
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version ("
        "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL "
        "DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')))"
    )
    current = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS v FROM schema_version"
    ).fetchone()["v"]
    for version in sorted(MIGRATIONS):
        if version <= current:
            continue
        log.debug("Applying schema migration v%d", version)
        try:
            with conn:  # transactional scope
                MIGRATIONS[version](conn)
                conn.execute(
                    "INSERT INTO schema_version (version) VALUES (?)", (version,)
                )
        except sqlite3.Error:
            log.exception("Migration v%d failed", version)
            raise
    conn.commit()


def schema_version(conn: sqlite3.Connection) -> int:
    """Return the current schema version of the database."""
    row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS v FROM schema_version"
    ).fetchone()
    return int(row["v"])


def insert_session(conn: sqlite3.Connection, session: Session) -> tuple[str, int | None]:
    """Insert a session, detecting duplicates.

    A duplicate is an existing session with the same *project* and
    *start_time* (enforced by a unique index).

    Returns:
        ``(status, session_id)`` where status is ``"inserted"`` or
        ``"duplicate"``; ``session_id`` is ``None`` for duplicates.
    """
    row = conn.execute(
        "SELECT id FROM sessions WHERE project = ? AND start_time = ?",
        (session.project, format_utc(session.start_time)),
    ).fetchone()
    if row is not None:
        log.info(
            "Duplicate ignored: project=%r start=%s",
            session.project,
            format_utc(session.start_time),
        )
        return "duplicate", int(row["id"])
    cursor = conn.execute(
        "INSERT INTO sessions (project, language, start_time, duration_minutes, notes)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            session.project,
            session.language,
            format_utc(session.start_time),
            session.duration_minutes,
            session.notes,
        ),
    )
    conn.commit()
    return "inserted", int(cursor.lastrowid)


def get_session(conn: sqlite3.Connection, session_id: int) -> Session | None:
    """Fetch a single session by id, or ``None`` if it does not exist."""
    row = conn.execute(
        "SELECT * FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()
    return Session.from_row(row) if row is not None else None


def update_session(
    conn: sqlite3.Connection,
    session_id: int,
    *,
    project: str | None = None,
    language: str | None = None,
    start_time: Any = None,
    duration_minutes: int | None = None,
    notes: str | None = None,
) -> Session | None:
    """Update selected fields of a session; ``None`` leaves a field unchanged.

    Returns:
        The updated :class:`Session`, or ``None`` if the id does not exist.

    Raises:
        ValidationError: If a replacement value is invalid or would create
            a duplicate (same project + start_time).
        sqlite3.IntegrityError: If a uniqueness constraint is violated.
    """
    existing = get_session(conn, session_id)
    if existing is None:
        return None
    new_project = existing.project if project is None else project.strip()
    new_language = existing.language if language is None else language.strip()
    if start_time is None:
        new_start = existing.start_time
    else:
        from .models import parse_datetime

        new_start = parse_datetime(start_time)
    new_duration = (
        existing.duration_minutes if duration_minutes is None else int(duration_minutes)
    )
    new_notes = existing.notes if notes is None else notes
    replacement = Session(
        project=new_project,
        language=new_language,
        start_time=new_start,
        duration_minutes=new_duration,
        notes=new_notes,
        session_id=session_id,
    )
    if new_duration < 1:
        raise ValidationError("duration_minutes must be >= 1")
    if project is None and language is None and start_time is None and duration_minutes is None and notes is None:
        return existing
    clash = conn.execute(
        "SELECT id FROM sessions WHERE project = ? AND start_time = ? AND id != ?",
        (replacement.project, format_utc(replacement.start_time), session_id),
    ).fetchone()
    if clash is not None:
        raise ValidationError(
            f"Another session (id={clash['id']}) already has project="
            f"{replacement.project!r} at {format_utc(replacement.start_time)}"
        )
    conn.execute(
        "UPDATE sessions SET project = ?, language = ?, start_time = ?, "
        "duration_minutes = ?, notes = ?, updated_at = "
        "strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
        (
            replacement.project,
            replacement.language,
            format_utc(replacement.start_time),
            replacement.duration_minutes,
            replacement.notes,
            session_id,
        ),
    )
    conn.commit()
    return replacement


def delete_session(conn: sqlite3.Connection, session_id: int) -> bool:
    """Delete a session by id. Returns ``True`` if a row was removed."""
    cursor = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    conn.commit()
    return cursor.rowcount > 0


def list_sessions(
    conn: sqlite3.Connection,
    *,
    project: str | None = None,
    since: str | None = None,
    limit: int = 50,
    order_desc: bool = True,
) -> list[Session]:
    """List sessions with optional filters, newest first by default.

    Args:
        project: Exact project name filter.
        since: ISO date/datetime; only sessions starting at or after this
            moment (interpreted as local time when date-only) are returned.
        limit: Maximum number of rows (``<= 0`` means unlimited).
        order_desc: Sort by start time descending when ``True``.
    """
    clauses: list[str] = []
    params: list[Any] = []
    if project:
        clauses.append("project = ?")
        params.append(project)
    if since:
        from .models import parse_datetime

        params.append(format_utc(parse_datetime(since)))
        clauses.append("start_time >= ?")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    direction = "DESC" if order_desc else "ASC"
    limit_sql = f"LIMIT {int(limit)}" if limit and limit > 0 else ""
    rows = conn.execute(
        f"SELECT * FROM sessions {where} ORDER BY start_time {direction} {limit_sql}",
        params,
    ).fetchall()
    return [Session.from_row(row) for row in rows]


def all_sessions(conn: sqlite3.Connection) -> list[Session]:
    """Return every session ordered by start time (oldest first)."""
    return list_sessions(conn, limit=0, order_desc=False)
