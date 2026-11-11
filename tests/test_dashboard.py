"""Tests for the dashboard: data builder, rendering and live HTTP server."""

from __future__ import annotations

import json
import threading
import urllib.request
from datetime import date

import pytest

from devpulse import analytics
from devpulse.dashboard.server import build_dashboard_data, make_server
from devpulse.db import insert_session
from devpulse.models import session_from_dict


def _add(conn, project, language, start, minutes):
    session = session_from_dict(
        {"project": project, "language": language, "start_time": start, "duration_minutes": minutes}
    )
    insert_session(conn, session)


class TestDashboardData:
    def test_empty_database_shape(self, conn) -> None:
        data = build_dashboard_data(conn)
        assert set(data) == {
            "generated_at",
            "totals",
            "streaks",
            "daily",
            "weekly",
            "projects",
            "languages",
            "trend",
        }
        assert data["totals"] == {"sessions": 0, "projects": 0, "languages": 0}
        assert len(data["daily"]) == 14  # zero-filled window

    def test_with_data(self, conn, seed) -> None:
        data = build_dashboard_data(conn)
        assert data["totals"]["sessions"] == 5
        assert data["totals"]["projects"] == 3
        assert data["totals"]["languages"] == 3
        assert data["projects"][0]["name"] == "legacy"
        assert data["languages"][0]["name"] == "Go"
        assert data["streaks"]["longest"] == 2  # Mar 2-3
        today = date.today()
        assert data["daily"][-1]["date"] == today.isoformat()

    def test_trend_in_payload(self, conn) -> None:
        _add(conn, "p", "py", "2026-03-02 09:00", 60)
        data = build_dashboard_data(conn)
        assert {"this_week_hours", "last_week_hours", "change_pct"} <= set(data["trend"])


class TestRender:
    def test_render_contains_data_and_structure(self, conn, seed) -> None:
        from devpulse.dashboard.templates import render_dashboard

        html = render_dashboard(build_dashboard_data(conn)).decode("utf-8")
        assert "DevPulse Dashboard" in html
        assert "__DATA_JSON__" not in html
        assert '"projects"' in html
        assert "legacy" in html

    def test_render_escapes_closing_script(self, conn) -> None:
        _add(conn, "</script>alert(1)", "py", "2026-03-02 09:00", 30)
        from devpulse.dashboard.templates import render_dashboard

        html = render_dashboard(build_dashboard_data(conn)).decode("utf-8")
        data_block = html.split('id="devpulse-data">')[1].split("</script>")[0]
        assert "<\\/script>" in data_block
        assert "</script>" not in data_block


@pytest.fixture()
def server(tmp_path, seed_db):
    """A live dashboard server on an ephemeral port."""
    srv = make_server(str(tmp_path / "dash.db"), host="127.0.0.1", port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture()
def seed_db(tmp_path):
    """Seed a file database for the live server."""
    from devpulse.db import connect

    conn = connect(tmp_path / "dash.db")
    _add(conn, "devpulse", "Python", "2026-03-02 09:00", 120)
    conn.close()


class TestLiveServer:
    def _get(self, server, path: str) -> tuple[int, bytes]:
        port = server.server_address[1]
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:  # 4xx/5xx raise in urllib
            return exc.code, exc.read()

    def test_index_serves_html(self, server) -> None:
        status, body = self._get(server, "/")
        assert status == 200
        assert b"DevPulse" in body
        assert b"devpulse-data" in body

    def test_api_stats_json(self, server) -> None:
        status, body = self._get(server, "/api/stats")
        assert status == 200
        payload = json.loads(body.decode("utf-8"))
        assert payload["totals"]["projects"] == 1
        assert payload["projects"][0]["name"] == "devpulse"

    def test_health_and_404(self, server) -> None:
        assert self._get(server, "/health") == (200, b"ok")
        status, body = self._get(server, "/nope")
        assert status == 404
        assert b"not found" in body
