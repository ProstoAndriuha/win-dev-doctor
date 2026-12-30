"""Look for plaintext secret assignments without recording their values."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterator
from pathlib import Path

from win_dev_doctor.models import BaseCheck, CheckResult, Status
from win_dev_doctor.user_paths import user_home

_PROFILES = (".bashrc", ".zshrc", ".profile", ".bash_profile", ".config/fish/config.fish")
_MAX_ENV_FILES = 100
_MAX_BYTES = 256 * 1024
_MAX_DETAILS = 50

_ASSIGNMENT = re.compile(r"\s*(?:export\s+)?([a-zA-Z_][a-zA-Z0-9_]*)\s*=(?!=)(.*)")
_NEXT_ASSIGNMENT = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*\s*=(?!=)")
_FISH_SET = re.compile(
    r"set\s+(?:(?:-[glUx]+|--(?:global|local|universal|export))\s+)*([a-zA-Z_][a-zA-Z0-9_]*)\s+(.+)"
)
_SECRET_NAME = re.compile(
    r"(?:^|_)(?:API_?KEY|ACCESS_KEY|PRIVATE_KEY|SECRET_KEY|SECRET|TOKEN|PASSWORD)$", re.IGNORECASE
)
_NON_LITERAL = re.compile(
    r"""(?P<quote>["']?)"""
    r"(?:\s+|true|false|null|your_\w+_here|\$\w+|\$\{\w+\}|%\w+%|\$\(.*\)|`.*`)?"
    r"(?P=quote)\s*(?:;\s*)?(?:#.*)?",
    re.IGNORECASE,
)


def _git(*args: str) -> str | None:
    try:
        # Decode here so Windows reader threads never decode paths or localized error messages.
        proc = subprocess.run(
            ["git", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, check=False
        )
        return proc.stdout.decode("utf-8") if proc.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None


def _tracked_env_files() -> list[tuple[Path, str]] | None:
    # Use root-relative, NUL-separated names even when invoked from a subdirectory.
    listed = _git("ls-files", "-z", "--full-name", "--", ":(top,glob)**/.env", ":(top,glob)**/.env.*")
    if listed is None:
        return None
    if not listed:
        return []
    root = _git("rev-parse", "--show-toplevel")
    if not root:
        return None
    try:
        base = Path(root.rstrip("\r\n")).resolve()
    except (OSError, RuntimeError):
        return None
    files = []
    for name in listed.split("\0"):
        relative = Path(name)
        if relative.anchor or ".." in relative.parts:
            continue
        if relative.name == ".env" or relative.name.startswith(".env."):
            files.append((base / relative, name))
            if len(files) > _MAX_ENV_FILES:
                break
    return files


def _shell_parts(line: str) -> Iterator[str]:
    """Split top-level shell assignments, preserving quotes and command substitutions."""
    start = depth = 0
    quote = ""
    escaped = False
    for i, char in enumerate(line):
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = ""
        elif char in "'\"`":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")" and depth:
            depth -= 1
        elif depth:
            continue
        elif char == "#" and (i == start or line[i - 1].isspace()):
            yield line[start:i]
            return
        elif char in ";&|" or (
            char.isspace() and _NEXT_ASSIGNMENT.match(line, i + 1) and _ASSIGNMENT.match(line, start, i)
        ):
            yield line[start:i]
            start = i + 1
    yield line[start:]


def _secret_name(line: str) -> str | None:
    """Return only the variable name, never the assignment or its value."""
    line = line.strip()
    match = _ASSIGNMENT.fullmatch(line)
    if not match:
        match = _FISH_SET.fullmatch(line)
        if not match or match[2].startswith("("):
            return None
    name, value = match.groups()
    if not _SECRET_NAME.search(name) or _NON_LITERAL.fullmatch(value.strip()):
        return None
    return name


class EnvSecretsCheck(BaseCheck):
    id = "env-secrets"
    name = "Environment Secrets"
    category = "security"
    description = "Detect plaintext API keys, tokens, and passwords in tracked .env files and shell profiles."
    order = 97
    slow = True

    def run(self) -> CheckResult:
        tracked = _tracked_env_files()
        files = [(path, name, False) for path, name in (tracked or [])[:_MAX_ENV_FILES]]
        incomplete = tracked is not None and len(tracked) > _MAX_ENV_FILES
        try:
            home = user_home().resolve()
        except (OSError, RuntimeError):
            incomplete = True
        else:
            files.extend((home / name, f"~/{name}", True) for name in _PROFILES)

        checked = 0
        count = 0
        details: list[str] = []
        for path, label, profile in files:
            try:
                # Profiles often link to dotfiles. Tracked paths must not lead to untracked files.
                if not path.is_file() or (not profile and path.resolve() != path):
                    continue
                with path.open("rb") as stream:
                    data = stream.read(_MAX_BYTES + 1)
            except (OSError, RuntimeError):
                incomplete = True
                continue
            if len(data) > _MAX_BYTES:
                incomplete = True
                continue
            checked += 1
            for number, line in enumerate(data.decode("utf-8-sig", errors="replace").splitlines(), 1):
                for part in _shell_parts(line) if profile else (line,):
                    if name := _secret_name(part):
                        count += 1
                        if len(details) < _MAX_DETAILS:
                            details.append(f"{label}:{number}: {name}")

        if count:
            return CheckResult(
                self.id,
                self.name,
                self.category,
                Status.WARN,
                f"Found {count} possible plaintext secret assignment(s)",
                details=details,
                fix_hint=(
                    "Move credentials to a secret manager, untrack private .env files and add them "
                    "to .gitignore. Rotate any exposed credentials."
                ),
            )
        if tracked is None:
            return CheckResult(
                self.id,
                self.name,
                self.category,
                Status.INFO,
                "Could not list tracked .env files with Git in the current directory",
            )
        if incomplete or not checked:
            summary = (
                "Some files could not be checked or exceeded scan limits"
                if incomplete
                else "No tracked .env files or shell profiles found"
            )
            return CheckResult(self.id, self.name, self.category, Status.INFO, summary)
        return CheckResult(
            self.id,
            self.name,
            self.category,
            Status.OK,
            f"Checked {checked} file(s) and found no plaintext secret assignments",
        )
