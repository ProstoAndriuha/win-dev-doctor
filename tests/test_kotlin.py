"""Tests for the Kotlin (`kotlinc`) compiler check."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

from win_dev_doctor.checks import kotlin
from win_dev_doctor.models import Status, check_tags


def test_missing_kotlinc_is_info(monkeypatch) -> None:
    monkeypatch.setattr(kotlin.shutil, "which", lambda _name: None)

    result = kotlin.KotlinCheck().run()

    assert result.status is Status.INFO
    assert "not installed" in result.summary
    assert result.fix_hint


def test_kotlinc_reports_version_from_stderr(monkeypatch) -> None:
    monkeypatch.setattr(kotlin.shutil, "which", lambda _name: "C:/tools/kotlinc.bat")
    monkeypatch.setattr(
        kotlin.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout="",
            stderr="info: kotlinc-jvm 2.1.0 (JRE 21.0.5+11)\n",
        ),
    )

    result = kotlin.KotlinCheck().run()

    assert result.status is Status.OK
    assert "kotlinc-jvm 2.1.0" in result.summary
    assert "kotlinc: C:/tools/kotlinc.bat" in result.details


def test_kotlinc_reports_version_from_stdout(monkeypatch) -> None:
    monkeypatch.setattr(kotlin.shutil, "which", lambda _name: "/usr/bin/kotlinc")
    monkeypatch.setattr(
        kotlin.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout="info: kotlinc-jvm 2.0.21 (JRE 17.0.12)\n",
            stderr="",
        ),
    )

    result = kotlin.KotlinCheck().run()

    assert result.status is Status.OK
    assert "kotlinc-jvm 2.0.21" in result.summary


def test_kotlinc_nonzero_or_timeout_warns(monkeypatch) -> None:
    monkeypatch.setattr(kotlin.shutil, "which", lambda _name: "C:/tools/kotlinc.bat")

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="kotlinc", timeout=10)

    monkeypatch.setattr(kotlin.subprocess, "run", raise_timeout)

    result = kotlin.KotlinCheck().run()

    assert result.status is Status.WARN
    assert "could not be read" in result.summary
    assert result.fix_hint


def test_kotlin_check_is_discovered_and_tagged_java() -> None:
    from win_dev_doctor.registry import discover_checks

    checks = {check.id: check for check in discover_checks()}
    assert "kotlin" in checks
    assert "java" in check_tags(checks["kotlin"])
