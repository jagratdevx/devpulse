"""Shared pytest fixtures for the DevPulse test suite."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

os.environ["TZ"] = "UTC"
if hasattr(time, "tzset"):
    time.tzset()  # make local-time bucketing deterministic on POSIX hosts

from devpulse.db import connect, insert_session  # noqa: E402
from devpulse.models import Session, session_from_dict  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_logging():
    """Remove handlers configured by the CLI's logging setup between tests."""
    yield
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    """A temporary file-backed database path (exercises migrations on disk)."""
    return tmp_path / "test.db"


@pytest.fixture()
def conn(db_path: Path) -> Iterator:
    """An open, migrated connection to a temporary database."""
    connection = connect(db_path)
    yield connection
    connection.close()


@pytest.fixture()
def seed(conn) -> list[Session]:
    """Insert a small deterministic dataset and return it.

    Uses naive local datetimes so that local-day bucketing in analytics is
    deterministic regardless of the host timezone.
    """
    sessions = [
        session_from_dict(
            {
                "project": "devpulse",
                "language": "Python",
                "start_time": "2026-03-02 09:00",  # Monday
                "duration_minutes": 120,
            }
        ),
        session_from_dict(
            {
                "project": "devpulse",
                "language": "Python",
                "start_time": "2026-03-03 10:00",
                "duration_minutes": 60,
            }
        ),
        session_from_dict(
            {
                "project": "webapp",
                "language": "TypeScript",
                "start_time": "2026-03-03 15:00",
                "duration_minutes": 90,
            }
        ),
        session_from_dict(
            {
                "project": "webapp",
                "language": "TypeScript",
                "start_time": "2026-03-05 11:00",  # Thursday
                "duration_minutes": 45,
            }
        ),
        session_from_dict(
            {
                "project": "legacy",
                "language": "Go",
                "start_time": "2026-02-10 08:00",
                "duration_minutes": 200,
            }
        ),
    ]
    for session in sessions:
        status, _ = insert_session(conn, session)
        assert status == "inserted"
    return sessions
