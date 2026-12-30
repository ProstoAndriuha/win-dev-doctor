"""Check for Windows Firewall rules blocking common local dev runtimes or ports."""

from __future__ import annotations

import json
import ntpath
import subprocess
import sys
from dataclasses import dataclass

from win_dev_doctor.command_output import decode_command_output
from win_dev_doctor.models import BaseCheck, CheckResult, Status

_DEV_RUNTIMES: frozenset[str] = frozenset(
    {
        "node.exe",
        "python.exe",
        "pythonw.exe",
        "docker.exe",
        "dockerd.exe",
        "com.docker.backend.exe",
        "deno.exe",
        "bun.exe",
        "go.exe",
        "java.exe",
        "ruby.exe",
        "dotnet.exe",
        "uvicorn.exe",
    }
)

_DEV_PORTS: frozenset[int] = frozenset(
    {
        3000,
        3001,
        4200,
        5000,
        5173,
        8000,
        8080,
        8081,
        8443,
        8888,
        9000,
        9229,
    }
)

_PS_COMMAND = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "$rules = @(Get-NetFirewallRule -Direction Inbound -Action Block -Enabled True -ErrorAction Stop | "
    "ForEach-Object { "
    "$app = $_ | Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue; "
    "$port = $_ | Get-NetFirewallPortFilter -ErrorAction SilentlyContinue; "
    "[PSCustomObject]@{ "
    "Name = $_.Name; "
    "DisplayName = $_.DisplayName; "
    "Profile = [string]$_.Profile; "
    "Program = if ($app) { [string]$app.Program } else { '' }; "
    "LocalPort = if ($port) { @($port.LocalPort) -join ',' } else { '' } "
    "} }); "
    "ConvertTo-Json -InputObject $rules -Compress"
)


@dataclass(frozen=True)
class FirewallBlockRule:
    name: str
    display_name: str
    profile: str
    program: str
    local_port: str


def _classify_failure(stderr: str) -> str:
    text = stderr.lower()
    if "access is denied" in text or "0x80070005" in text or "unauthorizedaccessexception" in text:
        return "Run as Administrator to inspect Windows Firewall rules"
    if "commandnotfoundexception" in text or "not recognized" in text or "cannot find" in text:
        return "NetSecurity PowerShell module not available"
    if "mpssvc" in text or "service is not running" in text or "0x800706d9" in text:
        return "Windows Firewall service is not running"
    return "Could not read Windows Firewall rules"


def _parse_rules_json(raw: str) -> list[FirewallBlockRule] | None:
    text = raw.strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(data, dict):
        items = [data]
    elif isinstance(data, list):
        items = data
    else:
        return None

    rules: list[FirewallBlockRule] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        rules.append(
            FirewallBlockRule(
                name=str(item.get("Name") or "").strip(),
                display_name=str(item.get("DisplayName") or item.get("Name") or "").strip(),
                profile=str(item.get("Profile") or "").strip(),
                program=str(item.get("Program") or "").strip(),
                local_port=str(item.get("LocalPort") or "").strip(),
            )
        )
    return rules


def _read_blocking_rules() -> tuple[list[FirewallBlockRule] | None, str]:
    """Return (rules, reason). rules is None when firewall rules cannot be read."""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_COMMAND],
            capture_output=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, "PowerShell not found or timed out"
    if proc.returncode != 0:
        return None, _classify_failure(decode_command_output(proc.stderr or proc.stdout))
    parsed = _parse_rules_json(decode_command_output(proc.stdout))
    if parsed is None:
        return None, "Could not parse Windows Firewall rule output"
    return parsed, ""


def _matched_runtime(program: str) -> str | None:
    cleaned = program.strip().strip('"')
    if not cleaned or cleaned.lower() == "any":
        return None
    basename = ntpath.basename(cleaned.replace("/", "\\")).lower()
    return basename if basename in _DEV_RUNTIMES else None


def _matched_dev_ports(local_port: str) -> list[int]:
    if not local_port:
        return []
    matched: set[int] = set()
    for token in local_port.split(","):
        part = token.strip()
        if not part or part.lower() == "any":
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            try:
                low, high = int(bounds[0].strip()), int(bounds[1].strip())
            except ValueError:
                continue
            if low > high:
                low, high = high, low
            for port in _DEV_PORTS:
                if low <= port <= high:
                    matched.add(port)
        else:
            try:
                port = int(part)
            except ValueError:
                continue
            if port in _DEV_PORTS:
                matched.add(port)
    return sorted(matched)


def _rule_blocking_reasons(rule: FirewallBlockRule) -> list[str]:
    reasons: list[str] = []
    runtime = _matched_runtime(rule.program)
    if runtime:
        reasons.append(f"runtime {runtime}")
    ports = _matched_dev_ports(rule.local_port)
    if ports:
        port_list = ", ".join(str(p) for p in ports)
        reasons.append(f"port(s) {port_list}")
    return reasons


class FirewallCheck(BaseCheck):
    id = "firewall"
    name = "Windows Firewall Dev Rules"
    category = "runtime"
    description = "Check for Windows Firewall rules blocking common local dev runtimes or ports."
    order = 45

    def run(self) -> CheckResult:
        if sys.platform != "win32":
            return CheckResult(
                check_id=self.id,
                name=self.name,
                category=self.category,
                status=Status.INFO,
                summary="Skipped (Windows-only)",
            )

        rules, reason = _read_blocking_rules()
        if rules is None:
            return CheckResult(
                check_id=self.id,
                name=self.name,
                category=self.category,
                status=Status.INFO,
                summary=reason,
                details=[
                    "Inspecting Windows Firewall rules requires PowerShell with the NetSecurity module."
                ],
            )

        findings: list[tuple[FirewallBlockRule, list[str]]] = []
        for rule in rules:
            reasons = _rule_blocking_reasons(rule)
            if reasons:
                findings.append((rule, reasons))

        if not findings:
            return CheckResult(
                check_id=self.id,
                name=self.name,
                category=self.category,
                status=Status.OK,
                summary="No Windows Firewall rules found blocking common dev runtimes or ports",
            )

        details = [
            f"{rule.display_name or rule.name} [{rule.profile or 'Any'}]: blocks {'; '.join(reasons)}"
            for rule, reasons in findings
        ]
        sample_names = [rule.name or rule.display_name for rule, _ in findings[:3]]
        disable_hint = "; ".join(f'Disable-NetFirewallRule -Name "{name}"' for name in sample_names if name)
        return CheckResult(
            check_id=self.id,
            name=self.name,
            category=self.category,
            status=Status.WARN,
            summary=(
                f"{len(findings)} inbound Windows Firewall block rule(s) affect common dev runtimes or ports"
            ),
            details=details,
            fix_hint=(
                f"Review blocking rules in Admin PowerShell (e.g. {disable_hint}) "
                "or add an explicit allow rule for your local dev server."
            ),
        )
