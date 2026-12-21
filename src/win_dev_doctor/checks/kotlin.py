"""Check that the Kotlin compiler (`kotlinc`) is on PATH and report its version."""

from __future__ import annotations

import shutil
import subprocess

from win_dev_doctor.models import BaseCheck, CheckResult, Status

_INSTALL_HINT = (
    "Install Kotlin via `winget install JetBrains.Kotlin.Compiler`, Scoop (`scoop install kotlin`), "
    "or SDKMAN (`sdk install kotlin`) if you build Kotlin projects."
)


def _kotlinc_version(executable: str) -> str | None:
    try:
        proc = subprocess.run(
            [executable, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    output = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    for line in output.splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned
    return None


class KotlinCheck(BaseCheck):
    id = "kotlin"
    name = "Kotlin"
    category = "toolchain"
    description = "Check whether kotlinc is on PATH and report its version."
    order = 66

    def run(self) -> CheckResult:
        kotlinc_path = shutil.which("kotlinc")
        if kotlinc_path is None:
            return CheckResult(
                check_id=self.id,
                name=self.name,
                category=self.category,
                status=Status.INFO,
                summary="kotlinc is not installed or not on PATH (skipped)",
                fix_hint=_INSTALL_HINT,
            )

        version = _kotlinc_version(kotlinc_path)
        if version is None:
            return CheckResult(
                check_id=self.id,
                name=self.name,
                category=self.category,
                status=Status.WARN,
                summary="kotlinc was found on PATH but its version could not be read",
                details=[f"kotlinc: {kotlinc_path}"],
                fix_hint="Run `kotlinc -version` in a terminal to verify your Kotlin and JDK setup.",
            )

        return CheckResult(
            check_id=self.id,
            name=self.name,
            category=self.category,
            status=Status.OK,
            summary=version,
            details=[version, f"kotlinc: {kotlinc_path}"],
        )
