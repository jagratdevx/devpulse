"""Tests for the database layer: migrations, CRUD and duplicate handling."""

from __future__ import annotations

import sqlite3

import pytest

from devpulse.db import (
    all_sessions,
    connect,
    delete_session,
    get_session,
    insert_session,
    list_sessions,
    schema_version,
    update_session,
)
from devpulse.models import Session, ValidationError, session_from_dict

EXPECTED_SCHEMA_VERSION = 2


class TestMigrations:
    def test_fresh_db_reaches_latest_version(self, conn) -> None:
        assert schema_version(conn) == EXPECTED_SCHEMA_VERSION

    def test_schema_version_table_recorded(self, conn) -> None:
        versions = [
            row["version"] for row in conn.execute("SELECT version FROM schema_version")
        ]
        assert versions == [1, 2]

    def test_migrations_are_idempotent(self, conn) -> None:
        from devpulse.db import migrate

        migrate(conn)
        migrate(conn)
        assert schema_version(conn) == EXPECTED_SCHEMA_VERSION

    def test_sessions_table_columns(self, conn) -> None:
        columns = {
            row["name"]: row
            for row in conn.execute("PRAGMA table_info(sessions)").fetchall()
        }
        assert set(columns) == {
            "id",
            "project",
            "language",
            "start_time",
            "duration_minutes",
            "notes",
            "created_at",
            "updated_at",
        }
        assert columns["duration_minutes"]["notnull"] == 1

    def test_file_db_persists_across_connections(self, db_path) -> None:
        first = connect(db_path)
        session = session_from_dict(
            {"project": "p", "language": "py", "start_time": "2026-01-01 10:00", "duration_minutes": 30}
        )
        status, session_id = insert_session(first, session)
        first.close()
        assert status == "inserted"
        second = connect(db_path)
        fetched = get_session(second, session_id)
        second.close()
        assert fetched is not None
        assert fetched.project == "p"


class TestCrud:
    def _session(self, **overrides) -> Session:
        data = {
            "project": "devpulse",
            "language": "Python",
            "start_time": "2026-03-02 09:00",
            "duration_minutes": 60,
        }
        data.update(overrides)
        return session_from_dict(data)

    def test_insert_and_get_roundtrip(self, conn) -> None:
        status, session_id = insert_session(conn, self._session())
        assert status == "inserted"
        fetched = get_session(conn, session_id)
        assert fetched is not None
        assert fetched.project == "devpulse"
        assert fetched.duration_minutes == 60
        assert fetched.session_id == session_id

    def test_duplicate_insert_rejected(self, conn) -> None:
        session = self._session()
        insert_session(conn, session)
        status, session_id = insert_session(conn, self._session())
        assert status == "duplicate"
        assert session_id is not None

    def test_same_project_different_time_allowed(self, conn) -> None:
        insert_session(conn, self._session())
        status, _ = insert_session(conn, self._session(start_time="2026-03-02 11:00"))
        assert status == "inserted"

    def test_same_time_different_project_allowed(self, conn) -> None:
        insert_session(conn, self._session())
        status, _ = insert_session(conn, self._session(project="other"))
        assert status == "inserted"

    def test_get_missing_returns_none(self, conn) -> None:
        assert get_session(conn, 999) is None

    def test_update_changes_fields(self, conn) -> None:
        _, session_id = insert_session(conn, self._session())
        updated = update_session(
            conn, session_id, language="Go", duration_minutes=45, notes="review"
        )
        assert updated is not None
        assert updated.language == "Go"
        assert updated.duration_minutes == 45
        assert updated.notes == "review"
        assert updated.project == "devpulse"

    def test_update_missing_returns_none(self, conn) -> None:
        assert update_session(conn, 999, language="Go") is None

    def test_update_to_duplicate_rejected(self, conn) -> None:
        insert_session(conn, self._session())
        _, second_id = insert_session(
            conn, self._session(start_time="2026-03-03 09:00")
        )
        with pytest.raises(ValidationError):
            update_session(conn, second_id, start_time="2026-03-02 09:00")

    def test_update_invalid_duration_rejected(self, conn) -> None:
        _, session_id = insert_session(conn, self._session())
        with pytest.raises(ValidationError):
            update_session(conn, session_id, duration_minutes=0)

    def test_delete_existing_and_missing(self, conn) -> None:
        _, session_id = insert_session(conn, self._session())
        assert delete_session(conn, session_id) is True
        assert get_session(conn, session_id) is None
        assert delete_session(conn, session_id) is False

    def test_list_filters_and_limit(self, conn) -> None:
        insert_session(conn, self._session())
        insert_session(conn, self._session(start_time="2026-03-02 13:00"))
        insert_session(conn, self._session(project="webapp"))
        assert len(list_sessions(conn, limit=0)) == 3
        assert all(s.project == "webapp" for s in list_sessions(conn, project="webapp"))
        top = list_sessions(conn, limit=1)
        assert len(top) == 1
        assert top[0].start_time.hour == 13  # newest first
        oldest_first = list_sessions(conn, limit=10, order_desc=False)
        assert oldest_first[0].start_time.hour == 9

    def test_list_since_filter(self, conn) -> None:
        insert_session(conn, self._session(start_time="2026-03-02 09:00"))
        insert_session(conn, self._session(start_time="2026-03-09 09:00"))
        since = list_sessions(conn, since="2026-03-05", limit=0)
        assert [s.local_date.isoformat() for s in since] == ["2026-03-09"]

    def test_insert_invalid_duration_rejected(self, conn) -> None:
        with pytest.raises(ValidationError):
            insert_session(conn, self._session(duration_minutes=0))
        with pytest.raises(ValidationError):
            insert_session(conn, self._session(duration_minutes=2001))

    def test_all_sessions_ordered_oldest_first(self, conn) -> None:
        insert_session(conn, self._session(start_time="2026-03-02 09:00"))
        insert_session(conn, self._session(start_time="2026-03-01 09:00"))
        ordered = all_sessions(conn)
        assert [s.local_date for s in ordered] == [
            ordered[0].local_date,
            ordered[1].local_date,
        ]

    def test_database_error_bubbles_up(self, conn) -> None:
        with pytest.raises(sqlite3.Error):
            conn.execute("INSERT INTO missing_table VALUES (1)")
