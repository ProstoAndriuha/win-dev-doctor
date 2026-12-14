"""Tests for the sqlite3 CLI check."""

from __future__ import annotations

import subprocess

from win_dev_doctor.checks import sqlite_cli
from win_dev_doctor.models import Status

VERSION = "3.49.1 2025-02-18 13:38:58"


def test_missing_sqlite3_is_information(monkeypatch) -> None:
    monkeypatch.setattr(sqlite_cli.shutil, "which", lambda binary: None)

    result = sqlite_cli.SqliteCliCheck().run()

    assert result.status is Status.INFO
    assert "not installed" in result.summary
    assert "SQLite.SQLite" in result.fix_hint


def test_installed_sqlite3_reports_version(monkeypatch) -> None:
    monkeypatch.setattr(sqlite_cli.shutil, "which", lambda binary: f"/usr/bin/{binary}")
    monkeypatch.setattr(sqlite_cli, "_sqlite3_version", lambda: VERSION)

    result = sqlite_cli.SqliteCliCheck().run()

    assert result.status is Status.OK
    assert VERSION in result.summary


def test_unreadable_version_warns(monkeypatch) -> None:
    monkeypatch.setattr(sqlite_cli.shutil, "which", lambda binary: f"/usr/bin/{binary}")
    monkeypatch.setattr(sqlite_cli, "_sqlite3_version", lambda: None)

    result = sqlite_cli.SqliteCliCheck().run()

    assert result.status is Status.WARN
    assert "could not be read" in result.summary


def test_version_reads_first_output_line(monkeypatch) -> None:
    calls = []

    class Proc:
        returncode = 0
        stdout = f"{VERSION}\n"
        stderr = ""

    def run(*args, **kwargs):
        calls.append(args[0])
        return Proc()

    monkeypatch.setattr(sqlite_cli.subprocess, "run", run)

    assert sqlite_cli._sqlite3_version() == VERSION
    assert calls == [["sqlite3", "--version"]]


def test_version_is_none_on_nonzero_exit(monkeypatch) -> None:
    class Proc:
        returncode = 1
        stdout = ""
        stderr = "error"

    monkeypatch.setattr(sqlite_cli.subprocess, "run", lambda *args, **kwargs: Proc())

    assert sqlite_cli._sqlite3_version() is None


def test_version_is_none_when_sqlite3_cannot_start(monkeypatch) -> None:
    def fail(*args, **kwargs):
        raise OSError("not found")

    monkeypatch.setattr(sqlite_cli.subprocess, "run", fail)

    assert sqlite_cli._sqlite3_version() is None


def test_version_is_none_on_timeout(monkeypatch) -> None:
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="sqlite3", timeout=3)

    monkeypatch.setattr(sqlite_cli.subprocess, "run", hang)

    assert sqlite_cli._sqlite3_version() is None


def test_check_is_discovered() -> None:
    from win_dev_doctor.registry import discover_checks

    assert "sqlite_cli" in {check.id for check in discover_checks()}
