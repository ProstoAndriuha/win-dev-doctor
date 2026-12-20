"""Tests for the Windows paging file (virtual memory) check."""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

from win_dev_doctor.checks import paging_file
from win_dev_doctor.models import Status


def test_skips_cleanly_off_windows(monkeypatch) -> None:
    monkeypatch.setattr(paging_file.sys, "platform", "linux")

    result = paging_file.PagingFileCheck().run()

    assert result.status is Status.INFO
    assert result.summary == "Skipped (Windows-only)"


def test_warns_when_paging_file_disabled(monkeypatch) -> None:
    monkeypatch.setattr(paging_file.sys, "platform", "win32")
    monkeypatch.setattr(
        paging_file.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )

    result = paging_file.PagingFileCheck().run()

    assert result.status is Status.WARN
    assert "disabled" in result.summary
    assert result.fix_hint


def test_warns_when_paging_file_critically_small(monkeypatch) -> None:
    monkeypatch.setattr(paging_file.sys, "platform", "win32")
    payload = json.dumps(
        {
            "Name": r"C:\pagefile.sys",
            "AllocatedBaseSize": 1024,
            "CurrentUsage": 512,
            "PeakUsage": 900,
        }
    )
    monkeypatch.setattr(
        paging_file.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=payload, stderr=""),
    )

    result = paging_file.PagingFileCheck().run()

    assert result.status is Status.WARN
    assert "1024 MB" in result.summary
    assert any("C:\\pagefile.sys" in line for line in result.details)
    assert result.fix_hint


def test_ok_when_paging_file_sufficient(monkeypatch) -> None:
    monkeypatch.setattr(paging_file.sys, "platform", "win32")
    payload = json.dumps(
        [
            {
                "Name": r"C:\pagefile.sys",
                "AllocatedBaseSize": 4096,
                "CurrentUsage": 800,
                "PeakUsage": 1600,
            },
            {
                "Name": r"D:\pagefile.sys",
                "AllocatedBaseSize": 4096,
                "CurrentUsage": 100,
                "PeakUsage": 200,
            },
        ]
    )
    monkeypatch.setattr(
        paging_file.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=payload, stderr=""),
    )

    result = paging_file.PagingFileCheck().run()

    assert result.status is Status.OK
    assert "8192 MB" in result.summary
    assert len(result.details) == 2


def test_info_on_subprocess_error_or_invalid_json(monkeypatch) -> None:
    monkeypatch.setattr(paging_file.sys, "platform", "win32")

    def raise_err(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="powershell", timeout=10)

    monkeypatch.setattr(paging_file.subprocess, "run", raise_err)
    result = paging_file.PagingFileCheck().run()
    assert result.status is Status.INFO

    monkeypatch.setattr(
        paging_file.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="not-json", stderr=""),
    )
    result = paging_file.PagingFileCheck().run()
    assert result.status is Status.INFO


def test_paging_file_check_is_discovered() -> None:
    from win_dev_doctor.registry import discover_checks

    checks = {check.id: check for check in discover_checks()}
    assert "paging-file" in checks
