"""End-to-end tests for the CLI, run through :func:`devpulse.cli.main`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from devpulse.cli import main


@pytest.fixture()
def run(capsys, tmp_path: Path):
    """Invoke the CLI in-process with an isolated temp DB and return (code, stdout, stderr)."""

    def _run(*argv: str, db: Path | None = None) -> tuple[int, str, str]:
        resolved_db = Path(db) if db else tmp_path / "cli.db"
        code = main(["--db", str(resolved_db), *argv])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return _run


class TestAdd:
    def test_add_and_list(self, run) -> None:
        code, out, err = run(
            "add", "-p", "devpulse", "-l", "Python", "-d", "90", "-s", "2026-03-02 09:00"
        )
        assert code == 0
        assert "Added session #1" in out
        code, out, _ = run("list")
        assert code == 0
        assert "devpulse" in out and "Python" in out

    def test_add_defaults_to_now(self, run) -> None:
        code, out, _ = run("add", "-p", "x", "-l", "py", "-d", "10")
        assert code == 0

    def test_add_duplicate_fails(self, run) -> None:
        run("add", "-p", "p", "-l", "py", "-d", "30", "-s", "2026-03-02 09:00")
        code, _, err = run("add", "-p", "p", "-l", "py", "-d", "30", "-s", "2026-03-02 09:00")
        assert code == 1
        assert "duplicate" in err.lower()

    def test_add_invalid_duration(self, run) -> None:
        code, _, err = run("add", "-p", "p", "-l", "py", "-d", "0", "-s", "2026-03-02 09:00")
        assert code == 2
        assert "duration" in err.lower()

    def test_add_invalid_start(self, run) -> None:
        code, _, err = run("add", "-p", "p", "-l", "py", "-d", "30", "-s", "garbage")
        assert code == 1
        assert "Error" in err

    def test_add_missing_required(self, run) -> None:
        code, _, err = run("add", "-l", "py", "-d", "30")
        assert code == 2


class TestListAndEdit:
    def test_list_empty(self, run) -> None:
        code, out, _ = run("list")
        assert code == 0
        assert "no rows" in out.lower()

    def test_list_filters(self, run) -> None:
        run("add", "-p", "alpha", "-l", "py", "-d", "30", "-s", "2026-03-02 09:00")
        run("add", "-p", "beta", "-l", "go", "-d", "30", "-s", "2026-03-03 09:00")
        code, out, _ = run("list", "-p", "alpha")
        assert code == 0
        data_rows = [line for line in out.splitlines() if line[:1].isdigit()]
        assert len(data_rows) == 1 and "alpha" in data_rows[0]
        code, out, _ = run("list", "--since", "2026-03-03")
        data_rows = [line for line in out.splitlines() if line[:1].isdigit()]
        assert len(data_rows) == 1 and "beta" in data_rows[0]

    def test_list_limit(self, run) -> None:
        for i in range(1, 4):
            run("add", "-p", f"p{i}", "-l", "py", "-d", "10", "-s", f"2026-03-0{i} 09:00")
        code, out, _ = run("list", "--limit", "2")
        assert "p1" not in out
        assert "p3" in out

    def test_edit_updates_session(self, run) -> None:
        run("add", "-p", "a", "-l", "py", "-d", "30", "-s", "2026-03-02 09:00")
        code, out, _ = run("edit", "1", "-d", "45", "-l", "Go")
        assert code == 0 and "Updated" in out
        code, out, _ = run("list")
        assert "Go" in out and "45 min" in out

    def test_edit_missing(self, run) -> None:
        code, _, err = run("edit", "42", "-d", "45")
        assert code == 1

    def test_rm_deletes(self, run) -> None:
        run("add", "-p", "a", "-l", "py", "-d", "30", "-s", "2026-03-02 09:00")
        code, out, _ = run("rm", "1")
        assert code == 0
        code, out, _ = run("list")
        assert "no rows" in out.lower()

    def test_rm_missing(self, run) -> None:
        code, _, err = run("rm", "7")
        assert code == 1
        assert "no session" in err.lower()


class TestStatsAndReport:
    def test_stats_output(self, run) -> None:
        run("add", "-p", "a", "-l", "py", "-d", "60", "-s", "2026-03-02 09:00")
        code, out, _ = run("stats", "--days", "5")
        assert code == 0
        assert "DevPulse statistics" in out
        assert "Streaks" in out
        assert "Languages" in out

    def test_stats_bad_days(self, run) -> None:
        code, _, err = run("stats", "--days", "0")
        assert code == 1

    def test_report_current_week(self, run) -> None:
        run("add", "-p", "a", "-l", "py", "-d", "60", "-s", "2026-03-02 09:00")
        code, out, _ = run("report", "--week", "2026-W10")
        assert code == 0
        assert "Weekly Report" in out
        assert "1.00 h" in out

    def test_report_bad_week(self, run) -> None:
        code, _, err = run("report", "--week", "2026-W99")
        assert code == 1

    def test_report_malformed_week(self, run) -> None:
        code, _, err = run("report", "--week", "sometime")
        assert code == 1


class TestImportExport:
    def test_import_csv(self, run, tmp_path: Path) -> None:
        path = tmp_path / "in.csv"
        path.write_text(
            "project,language,start_time,duration_minutes,notes\n"
            "devpulse,Python,2026-03-02T09:00:00,120,\n"
            "webapp,Go,2026-03-02T13:00:00,30,bad\n",
            encoding="utf-8",
        )
        code, out, _ = run("import", str(path))
        assert code == 0
        assert "Imported 2 session(s)" in out

    def test_import_csv_with_bad_rows(self, run, tmp_path: Path) -> None:
        path = tmp_path / "in.csv"
        path.write_text(
            "project,language,start_time,duration_minutes,notes\n"
            "devpulse,Python,2026-03-02T09:00:00,120,\n"
            "webapp,Go,garbage,30,\n",
            encoding="utf-8",
        )
        code, out, err = run("import", str(path))
        assert code == 0
        assert "Imported 1 session(s)" in out
        assert "line 3" in err

    def test_import_duplicates_are_ok(self, run, tmp_path: Path) -> None:
        path = tmp_path / "in.csv"
        content = "project,language,start_time,duration_minutes,notes\ndevpulse,Python,2026-03-02T09:00:00,120,\n"
        path.write_text(content, encoding="utf-8")
        run("import", str(path))
        code, out, _ = run("import", str(path))
        assert code == 0
        assert "skipped 1 duplicate(s)" in out

    def test_import_missing_file(self, run, tmp_path: Path) -> None:
        code, _, err = run("import", str(tmp_path / "nope.csv"))
        assert code == 1

    def test_export_and_reimport(self, run, tmp_path: Path) -> None:
        run("add", "-p", "a", "-l", "py", "-d", "30", "-s", "2026-03-02 09:00")
        out_path = tmp_path / "out.json"
        code, out, _ = run("export", str(out_path))
        assert code == 0
        assert "exported 1 session(s)" in out
        payload = json.loads(out_path.read_text(encoding="utf-8"))
        assert payload[0]["project"] == "a"
        code, out, _ = run("export", str(tmp_path / "out.csv"), "-p", "a")
        assert code == 0
        assert (tmp_path / "out.csv").exists()

    def test_export_bad_format(self, run, tmp_path: Path) -> None:
        code, _, err = run("export", str(tmp_path / "out.txt"), "--format", "bogus")
        assert code == 2  # argparse rejects invalid choice


class TestProjects:
    def test_projects_table(self, run) -> None:
        run("add", "-p", "alpha", "-l", "py", "-d", "60", "-s", "2026-03-02 09:00")
        run("add", "-p", "beta", "-l", "go", "-d", "30", "-s", "2026-03-02 10:00")
        code, out, _ = run("projects")
        assert code == 0
        assert "alpha" in out and "beta" in out
        assert "top language" in out


class TestGlobalBehaviour:
    def test_help_lists_commands(self) -> None:
        assert main(["--help"]) == 0

    def test_no_command_is_error(self) -> None:
        assert main([]) == 2

    def test_unknown_command_is_error(self) -> None:
        assert main(["frobnicate"]) == 2

    def test_db_env_variable_used(self, monkeypatch, tmp_path: Path) -> None:
        from devpulse import cli

        monkeypatch.setenv("DEVPULSE_DB", str(tmp_path / "env.db"))
        code = cli.main(["add", "-p", "envproj", "-l", "py", "-d", "15", "-s", "2026-03-02 09:00"])
        assert code == 0
        assert (tmp_path / "env.db").exists()
