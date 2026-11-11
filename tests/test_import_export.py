"""Tests for CSV/JSON import and export, including round trips."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from devpulse.importexport import (
    FormatError,
    detect_format,
    export_csv,
    export_file,
    export_json,
    import_csv,
    import_file,
    import_json,
)
from devpulse.models import ValidationError
from devpulse.db import all_sessions

SAMPLE_CSV = """project,language,start_time,duration_minutes,notes
devpulse,Python,2026-03-02T09:00:00,120,morning focus
webapp,TypeScript,2026-03-02T14:00:00,90,
devpulse,Python,2026-03-03 10:00,60,bugfix
"""

SAMPLE_JSON = [
    {"project": "devpulse", "language": "Python", "start_time": "2026-03-02T09:00:00", "duration_minutes": 120},
    {"project": "webapp", "language": "TypeScript", "start_time": "2026-03-02T14:00:00", "duration_minutes": 90},
]


def _write(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


class TestDetectFormat:
    def test_by_extension(self, tmp_path: Path) -> None:
        assert detect_format(tmp_path / "a.csv") == "csv"
        assert detect_format(tmp_path / "a.json") == "json"

    def test_explicit(self, tmp_path: Path) -> None:
        assert detect_format(tmp_path / "a.txt", "json") == "json"
        sniffed = tmp_path / "plain.txt"
        sniffed.write_text("a,b,c", encoding="utf-8")
        assert detect_format(sniffed, "auto") == "csv"

    def test_unknown_explicit_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(FormatError):
            detect_format(tmp_path / "a.txt", "yaml")

    def test_sniffing_json(self, tmp_path: Path) -> None:
        path = _write(tmp_path, "data", "[{}]")
        assert detect_format(path) == "json"


class TestCsvImport:
    def test_imports_valid_rows(self, conn, tmp_path: Path) -> None:
        path = _write(tmp_path, "sample.csv", SAMPLE_CSV)
        result = import_csv(conn, path)
        assert result.inserted == 3
        assert result.duplicates == 0
        assert result.failures == []
        assert len(all_sessions(conn)) == 3

    def test_duplicate_rows_skipped(self, conn, tmp_path: Path) -> None:
        path = _write(tmp_path, "sample.csv", SAMPLE_CSV + "devpulse,Python,2026-03-02T09:00:00,120,dupe\n")
        result = import_csv(conn, path)
        assert result.inserted == 3
        assert result.duplicates == 1

    def test_invalid_rows_reported(self, conn, tmp_path: Path) -> None:
        bad = (
            SAMPLE_CSV
            + "devpulse,Python,2026-03-04T09:00:00,0,bad duration\n"
            + "webapp,TypeScript,not-a-date,30,bad time\n"
            + "webapp,TypeScript,2026-03-04T10:00:00,-5,negative\n"
        )
        path = _write(tmp_path, "bad.csv", bad)
        result = import_csv(conn, path)
        assert result.inserted == 3
        assert len(result.failures) == 3
        assert [line for line, _ in result.failures] == [5, 6, 7]

    def test_missing_columns_rejected(self, conn, tmp_path: Path) -> None:
        path = _write(tmp_path, "missing.csv", "project,language\nx,py\n")
        with pytest.raises(FormatError) as exc:
            import_csv(conn, path)
        assert "start_time" in str(exc.value)

    def test_missing_file_rejected(self, conn, tmp_path: Path) -> None:
        with pytest.raises(FormatError):
            import_csv(conn, tmp_path / "nope.csv")


class TestJsonImport:
    def test_imports_array(self, conn, tmp_path: Path) -> None:
        path = _write(tmp_path, "sample.json", json.dumps(SAMPLE_JSON))
        result = import_json(conn, path)
        assert result.inserted == 2
        assert len(all_sessions(conn)) == 2

    def test_wrapped_object_accepted(self, conn, tmp_path: Path) -> None:
        path = _write(tmp_path, "wrapped.json", json.dumps({"sessions": SAMPLE_JSON}))
        assert import_json(conn, path).inserted == 2

    def test_invalid_json_rejected(self, conn, tmp_path: Path) -> None:
        path = _write(tmp_path, "broken.json", "{not json")
        with pytest.raises(FormatError):
            import_json(conn, path)

    def test_non_array_rejected(self, conn, tmp_path: Path) -> None:
        path = _write(tmp_path, "scalar.json", json.dumps("hello"))
        with pytest.raises(FormatError):
            import_json(conn, path)

    def test_invalid_row_reported(self, conn, tmp_path: Path) -> None:
        rows = SAMPLE_JSON + [{"project": "x", "language": "y", "start_time": "2026-03-03T09:00:00", "duration_minutes": -1}]
        path = _write(tmp_path, "rows.json", json.dumps(rows))
        result = import_json(conn, path)
        assert result.inserted == 2
        assert len(result.failures) == 1
        assert "duration_minutes" in result.failures[0][1]


class TestImportFile:
    def test_auto_detect(self, conn, tmp_path: Path) -> None:
        csv_path = _write(tmp_path, "auto.csv", SAMPLE_CSV)
        json_path = _write(tmp_path, "auto.json", json.dumps(SAMPLE_JSON))
        assert import_file(conn, csv_path)[0] == "csv"
        assert import_file(conn, json_path)[0] == "json"

    def test_format_mismatch_detected_by_parser(self, conn, tmp_path: Path) -> None:
        path = _write(tmp_path, "data.json", "project,language,start_time,duration_minutes\n")
        with pytest.raises(FormatError):
            import_file(conn, path, "json")


class TestExport:
    def test_csv_export_content(self, conn, seed, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        assert export_csv(conn, path) == 5
        with path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == 5
        assert {r["project"] for r in rows} == {"devpulse", "webapp", "legacy"}
        assert rows[0]["duration_minutes"] == "200"

    def test_csv_export_project_filter(self, conn, seed, tmp_path: Path) -> None:
        path = tmp_path / "devpulse.csv"
        assert export_csv(conn, path, project="devpulse") == 2
        with path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert {r["project"] for r in rows} == {"devpulse"}

    def test_json_export_content(self, conn, seed, tmp_path: Path) -> None:
        path = tmp_path / "out.json"
        assert export_json(conn, path) == 5
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert len(payload) == 5
        assert all({"project", "language", "start_time", "duration_minutes"} <= set(row) for row in payload)

    def test_round_trip_csv(self, conn, seed, tmp_path: Path, second_conn) -> None:
        path = tmp_path / "trip.csv"
        export_csv(conn, path)
        result = import_csv(second_conn, path)
        assert result.inserted == 5
        assert result.failures == []
        original = sorted((s.project, s.start_time.isoformat(), s.duration_minutes) for s in all_sessions(conn))
        copied = sorted((s.project, s.start_time.isoformat(), s.duration_minutes) for s in all_sessions(second_conn))
        assert original == copied

    def test_round_trip_json(self, conn, seed, tmp_path: Path, second_conn) -> None:
        path = tmp_path / "trip.json"
        export_json(conn, path)
        result = import_json(second_conn, path)
        assert result.inserted == 5
        original = sorted((s.project, s.start_time.isoformat()) for s in all_sessions(conn))
        copied = sorted((s.project, s.start_time.isoformat()) for s in all_sessions(second_conn))
        assert original == copied

    def test_export_file_auto_format(self, conn, seed, tmp_path: Path) -> None:
        assert export_file(conn, tmp_path / "x.csv")[0] == "csv"
        assert export_file(conn, tmp_path / "x.json")[0] == "json"
        with pytest.raises(FormatError):
            export_file(conn, tmp_path / "x.txt", "bogus")


@pytest.fixture()
def second_conn(tmp_path):
    """A second connection to a *different* file database (for round trips)."""
    from devpulse.db import connect

    connection = connect(tmp_path / "second.db")
    yield connection
    connection.close()
