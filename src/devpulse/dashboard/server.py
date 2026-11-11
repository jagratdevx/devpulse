"""Local web dashboard for DevPulse.

A dependency-free dashboard built on :class:`http.server.ThreadingHTTPServer`
that renders activity charts from the DevPulse database. It binds to
localhost by default and never leaves the machine.

Routes:

- ``GET /``          dashboard HTML page
- ``GET /api/stats`` the underlying stats payload as JSON
- ``GET /health``    liveness probe (plain text)
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from .. import analytics
from ..config import DEFAULT_HOST, DEFAULT_PORT
from ..db import connect
from ..models import DevPulseError
from .templates import render_dashboard

log = logging.getLogger(__name__)


def build_dashboard_data(conn: sqlite3.Connection) -> dict[str, Any]:
    """Collect every statistic the dashboard displays into one payload."""
    projects = analytics.project_stats(conn)
    languages = analytics.language_usage(conn)
    trend = analytics.productivity_trend(conn)
    streak = analytics.streaks(conn)
    daily = analytics.last_n_days(conn, 14)
    weekly = analytics.weekly_hours(conn, weeks=8)
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "totals": {
            "sessions": sum(p["sessions"] for p in projects),
            "projects": len(projects),
            "languages": len(languages),
        },
        "streaks": {"current": streak.current, "longest": streak.longest},
        "daily": [
            {"date": day.isoformat(), "hours": hours} for day, hours in daily
        ],
        "weekly": [
            {"label": f"{iso_year}-W{iso_week:02d}", "hours": hours}
            for iso_year, iso_week, hours in weekly
        ],
        "projects": [
            {
                "name": p["project"],
                "hours": p["hours"],
                "sessions": p["sessions"],
                "pct": p["pct"],
            }
            for p in projects
        ],
        "languages": [
            {
                "name": item["language"],
                "hours": item["hours"],
                "pct": item["pct"],
            }
            for item in languages
        ],
        "trend": {
            "this_week_hours": trend.this_week_hours,
            "last_week_hours": trend.last_week_hours,
            "change_pct": trend.change_pct,
            "daily_avg": trend.daily_avg_hours,
            "prev_daily_avg": trend.prev_daily_avg_hours,
        },
    }


class DevPulseHandler(BaseHTTPRequestHandler):
    """HTTP handler serving the dashboard and its JSON API."""

    db_path: str | None = None

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A002
        """Route standard request logging through :mod:`logging`."""
        log.debug("%s - %s", self.address_string(), fmt % args)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _dispatch_get(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            conn = connect(self.db_path or ":memory:")
            try:
                data = build_dashboard_data(conn)
            finally:
                conn.close()
            self._send(200, render_dashboard(data), "text/html; charset=utf-8")
        elif path == "/api/stats":
            conn = connect(self.db_path or ":memory:")
            try:
                data = build_dashboard_data(conn)
            finally:
                conn.close()
            self._send(
                200, json.dumps(data, default=str).encode(), "application/json"
            )
        elif path == "/health":
            self._send(200, b"ok", "text/plain; charset=utf-8")
        else:
            self._send(
                404, b'{"error": "not found"}', "application/json"
            )

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        """Handle GET requests."""
        try:
            self._dispatch_get()
        except DevPulseError as exc:
            log.exception("Dashboard data error")
            payload = json.dumps({"error": str(exc)}).encode()
            self._send(500, payload, "application/json")
        except sqlite3.Error as exc:
            log.exception("Dashboard database error")
            payload = json.dumps({"error": f"database error: {exc}"}).encode()
            self._send(500, payload, "application/json")
        except BrokenPipeError:
            log.debug("Client disconnected before response completed")


def make_server(
    db_path: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT
) -> ThreadingHTTPServer:
    """Create (but do not start) a dashboard server bound to ``host:port``.

    Raises:
        OSError: If the address/port cannot be bound.
    """
    handler_class = type(
        "BoundDevPulseHandler", (DevPulseHandler,), {"db_path": db_path}
    )
    server = ThreadingHTTPServer((host, port), handler_class)
    return server


def serve(db_path: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Run the dashboard until interrupted (Ctrl+C)."""
    server = make_server(db_path, host=host, port=port)
    actual_host, actual_port = server.server_address[:2]
    print(f"DevPulse dashboard running at http://{actual_host}:{actual_port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("Dashboard stopped by user")
    finally:
        server.server_close()
