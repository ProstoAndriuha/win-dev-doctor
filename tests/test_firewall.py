"""Tests for Windows Firewall dev rules check."""

from __future__ import annotations

import json
import subprocess

from win_dev_doctor.checks import firewall
from win_dev_doctor.models import Status


def test_skipped_on_non_windows(monkeypatch) -> None:
    monkeypatch.setattr(firewall.sys, "platform", "linux")
    result = firewall.FirewallCheck().run()
    assert result.status == Status.INFO
    assert "Windows-only" in result.summary


def test_ok_when_no_blocking_rules_match_dev_targets(monkeypatch) -> None:
    monkeypatch.setattr(firewall.sys, "platform", "win32")
    rules = [
        firewall.FirewallBlockRule(
            name="block-random-app",
            display_name="Block Random App",
            profile="Public",
            program=r"C:\Apps\random.exe",
            local_port="12345",
        )
    ]
    monkeypatch.setattr(firewall, "_read_blocking_rules", lambda: (rules, ""))

    result = firewall.FirewallCheck().run()
    assert result.status == Status.OK
    assert "No Windows Firewall rules found" in result.summary


def test_warns_on_blocked_dev_runtime_and_port_range(monkeypatch) -> None:
    monkeypatch.setattr(firewall.sys, "platform", "win32")
    rules = [
        firewall.FirewallBlockRule(
            name="block-node",
            display_name="Block Node.js",
            profile="Private",
            program=r"C:\Program Files\nodejs\node.exe",
            local_port="Any",
        ),
        firewall.FirewallBlockRule(
            name="block-dev-ports",
            display_name="Block Local Web Ports",
            profile="Domain, Private",
            program="Any",
            local_port="3000-3005, 8080",
        ),
    ]
    monkeypatch.setattr(firewall, "_read_blocking_rules", lambda: (rules, ""))

    result = firewall.FirewallCheck().run()
    assert result.status == Status.WARN
    assert "2 inbound Windows Firewall block rule(s)" in result.summary
    assert any("node.exe" in d for d in result.details)
    assert any("3000, 3001, 8080" in d for d in result.details)
    assert "Disable-NetFirewallRule" in result.fix_hint


def test_info_when_rules_cannot_be_read(monkeypatch) -> None:
    monkeypatch.setattr(firewall.sys, "platform", "win32")
    monkeypatch.setattr(
        firewall,
        "_read_blocking_rules",
        lambda: (None, "Run as Administrator to inspect Windows Firewall rules"),
    )

    result = firewall.FirewallCheck().run()
    assert result.status == Status.INFO
    assert "Administrator" in result.summary


def test_parse_rules_json_handles_single_object_and_list() -> None:
    single = json.dumps(
        {
            "Name": "rule-1",
            "DisplayName": "Block Python",
            "Profile": "Public",
            "Program": r"C:\Python312\python.exe",
            "LocalPort": "5173",
        }
    )
    parsed_single = firewall._parse_rules_json(single)
    assert parsed_single is not None
    assert len(parsed_single) == 1
    assert parsed_single[0].display_name == "Block Python"
    assert firewall._rule_blocking_reasons(parsed_single[0]) == ["runtime python.exe", "port(s) 5173"]

    assert firewall._parse_rules_json("") == []
    assert firewall._parse_rules_json("not-json") is None


def test_read_blocking_rules_handles_powershell_failure_and_timeout(monkeypatch) -> None:
    def _fail(*_args, **_kwargs):
        return subprocess.CompletedProcess(
            args=["powershell"],
            returncode=1,
            stdout=b"",
            stderr=b"Access is denied (0x80070005)",
        )

    monkeypatch.setattr(firewall.subprocess, "run", _fail)
    rules, reason = firewall._read_blocking_rules()
    assert rules is None
    assert "Administrator" in reason

    def _timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="powershell", timeout=20)

    monkeypatch.setattr(firewall.subprocess, "run", _timeout)
    rules, reason = firewall._read_blocking_rules()
    assert rules is None
    assert "timed out" in reason
