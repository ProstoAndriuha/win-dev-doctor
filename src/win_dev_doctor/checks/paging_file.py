"""Check Windows paging file (virtual memory) status."""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

from win_dev_doctor.models import BaseCheck, CheckResult, Status

MIN_PAGEFILE_MB = 4096

_PS_COMMAND = (
    "Get-CimInstance Win32_PageFileUsage | "
    "Select-Object Name, AllocatedBaseSize, CurrentUsage, PeakUsage | "
    "ConvertTo-Json -Compress"
)


def _parse_pagefiles(raw_output: str) -> list[dict[str, Any]] | None:
    text = raw_output.strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    return None


def _to_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


class PagingFileCheck(BaseCheck):
    id = "paging-file"
    name = "Windows Paging File"
    category = "windows"
    description = (
        "Check whether the Windows paging file (virtual memory) is enabled and adequately sized."
    )
    order = 47

    def run(self) -> CheckResult:
        if sys.platform != "win32":
            return CheckResult(
                self.id, self.name, self.category, Status.INFO, "Skipped (Windows-only)"
            )

        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_COMMAND],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return CheckResult(
                self.id,
                self.name,
                self.category,
                Status.INFO,
                f"Could not query Windows paging file status: {exc}",
            )

        if proc.returncode != 0:
            return CheckResult(
                self.id,
                self.name,
                self.category,
                Status.INFO,
                "Could not query Windows paging file status.",
            )

        entries = _parse_pagefiles(proc.stdout or "")
        if entries is None:
            return CheckResult(
                self.id,
                self.name,
                self.category,
                Status.INFO,
                "Could not parse Windows paging file output.",
            )

        total_mb = 0
        details: list[str] = []
        for entry in entries:
            name = str(entry.get("Name") or "pagefile.sys")
            allocated = _to_int(entry.get("AllocatedBaseSize"))
            current = _to_int(entry.get("CurrentUsage"))
            peak = _to_int(entry.get("PeakUsage"))
            total_mb += allocated
            details.append(
                f"{name}: {allocated} MB allocated ({current} MB used, {peak} MB peak)"
            )

        if not entries or total_mb == 0:
            return CheckResult(
                self.id,
                self.name,
                self.category,
                Status.WARN,
                "Windows paging file is disabled (0 MB allocated)",
                details=details,
                fix_hint=(
                    "Enable a system-managed paging file in System Properties (`sysdm.cpl` -> "
                    "Advanced -> Performance Settings -> Virtual Memory) to prevent OOM crashes "
                    "during heavy builds or Docker runs."
                ),
            )

        if total_mb < MIN_PAGEFILE_MB:
            return CheckResult(
                self.id,
                self.name,
                self.category,
                Status.WARN,
                (
                    f"Windows paging file is small ({total_mb} MB allocated; "
                    f"recommended >= {MIN_PAGEFILE_MB} MB)"
                ),
                details=details,
                fix_hint=(
                    "Switch Virtual Memory to 'System managed size' or allocate at least "
                    f"{MIN_PAGEFILE_MB} MB in `sysdm.cpl` for heavy builds and Docker workloads."
                ),
            )

        return CheckResult(
            self.id,
            self.name,
            self.category,
            Status.OK,
            f"Windows paging file enabled ({total_mb} MB allocated)",
            details=details,
        )
