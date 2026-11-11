"""Configuration management for DevPulse.

All runtime settings can be provided via environment variables, with
sensible local-first defaults:

- ``DEVPULSE_DB``        : path to the SQLite database file.
- ``DEVPULSE_HOST``      : dashboard bind address (default ``127.0.0.1``).
- ``DEVPULSE_PORT``      : dashboard port (default ``8765``).
- ``DEVPULSE_LOG_LEVEL``: logging level name (default ``INFO``).
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

ENV_DB = "DEVPULSE_DB"
ENV_HOST = "DEVPULSE_HOST"
ENV_PORT = "DEVPULSE_PORT"
ENV_LOG_LEVEL = "DEVPULSE_LOG_LEVEL"

DEFAULT_PORT = 8765
DEFAULT_HOST = "127.0.0.1"

_PACKAGE_DIR = Path(__file__).resolve().parent
_PROJECT_DIR = _PACKAGE_DIR.parents[1]


def default_db_path() -> Path:
    """Return the default database path.

    Preference order:

    1. ``DEVPULSE_DB`` environment variable.
    2. ``<project>/data/devpulse.db`` when the project ``data`` directory
       exists (i.e. running from a source checkout).
    3. ``~/.devpulse/devpulse.db`` otherwise (installed usage).
    """
    env = os.environ.get(ENV_DB)
    if env:
        return Path(env).expanduser()
    project_data = _PROJECT_DIR / "data"
    if project_data.is_dir():
        return project_data / "devpulse.db"
    home_dir = Path.home() / ".devpulse"
    return home_dir / "devpulse.db"


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings for DevPulse."""

    db_path: Path
    host: str
    port: int
    log_level: str

    @classmethod
    def load(
        cls,
        *,
        db_path: str | os.PathLike[str] | None = None,
        host: str | None = None,
        port: int | None = None,
        log_level: str | None = None,
    ) -> "Settings":
        """Load settings from arguments, falling back to environment and defaults.

        Raises:
            ValueError: If ``port`` cannot be parsed as an integer.
        """
        env_port = os.environ.get(ENV_PORT)
        resolved_port = port if port is not None else (
            int(env_port) if env_port else DEFAULT_PORT
        )
        if not 1 <= resolved_port <= 65535:
            raise ValueError(f"Port must be in [1, 65535], got {resolved_port}")
        return cls(
            db_path=Path(
                db_path if db_path is not None else default_db_path()
            ).expanduser(),
            host=host or os.environ.get(ENV_HOST, DEFAULT_HOST),
            port=resolved_port,
            log_level=(
                log_level
                or os.environ.get(ENV_LOG_LEVEL, "INFO")
            ).upper(),
        )


def setup_logging(level: str = "INFO") -> None:
    """Configure root logging with a concise console format."""
    numeric = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stderr,
        force=True,
    )
