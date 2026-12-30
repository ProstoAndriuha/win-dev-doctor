"""Tests for the tracked .env and shell profile secret check."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest

from win_dev_doctor.checks import env_secrets
from win_dev_doctor.models import Status


@pytest.fixture
def files(monkeypatch):
    contents: dict[str, str | OSError] = {}

    def fake_open(path, mode):
        assert mode == "rb"
        value = contents[path.as_posix()]
        if isinstance(value, OSError):
            raise value
        return io.BytesIO(value.encode("utf-8"))

    monkeypatch.setattr(env_secrets, "user_home", lambda: Path("home"))
    monkeypatch.setattr(Path, "resolve", lambda path: path)
    monkeypatch.setattr(Path, "is_file", lambda path: path.as_posix() in contents)
    monkeypatch.setattr(Path, "open", fake_open)
    return contents


def _mock_git(monkeypatch, *tracked, outside=False, error=None):
    def run(args, **kwargs):
        assert args[0] == "git"
        assert 0 < kwargs["timeout"] <= 5
        if error:
            raise error
        if outside:
            return subprocess.CompletedProcess(args, 128, b"")
        if args[1] == "ls-files":
            assert "-z" in args and "--full-name" in args
            return subprocess.CompletedProcess(args, 0, b"".join(name.encode() + b"\0" for name in tracked))
        assert args[1:] == ["rev-parse", "--show-toplevel"]
        return subprocess.CompletedProcess(args, 0, b"repo\n")

    monkeypatch.setattr(env_secrets.subprocess, "run", run)


def test_tracked_env_warns_without_disclosing_values(monkeypatch, files, capsys):
    _mock_git(monkeypatch, ".env", "web app/.env.local")
    files["repo/.env"] = "\ufeffOPENAI_API_KEY='first-canary'\r\n# comment\r\nDB_PASSWORD=second-canary"
    files["repo/web app/.env.local"] = 'export ANTHROPIC_API_KEY = "third-canary" # private comment'
    files["repo/.env.local"] = "TOKEN=untracked"

    result = env_secrets.EnvSecretsCheck().run()

    assert result.status is Status.WARN
    assert result.details == [
        ".env:1: OPENAI_API_KEY",
        ".env:3: DB_PASSWORD",
        "web app/.env.local:1: ANTHROPIC_API_KEY",
    ]
    assert result.fix_hint and ".gitignore" in result.fix_hint and "rotate" in result.fix_hint.lower()
    assert "canary" not in str(result.to_dict())
    assert "private comment" not in str(result.to_dict())
    assert capsys.readouterr() == ("", "")


def test_empty_values_references_and_comments_are_clean(monkeypatch, files):
    _mock_git(monkeypatch, ".env")
    files["repo/.env"] = """
        # GITHUB_TOKEN=ignored
        ; SECRET=ignored
        API_KEY=
        TOKEN=''  # intentionally empty
        SECRET="   "
        API_KEY=your_api_key_here
        PASSWORD=  # fill at runtime
        export OPENAI_API_KEY="${OPENAI_API_KEY}"  # injected
        ANTHROPIC_API_KEY=$OTHER_KEY
        GITHUB_TOKEN='%GH_TOKEN%'
        SECRET=true
        DB_PASSWORD=False
        TOKEN_COUNT=42
        NOTATOKEN=ordinary
        NAME=value
    """
    files["home/.bashrc"] = 'export API_KEY="$(read-key)"\nexport SECRET=$VALUE; # comment'
    files["home/.config/fish/config.fish"] = "set -gx GITHUB_TOKEN $GH_TOKEN"

    result = env_secrets.EnvSecretsCheck().run()

    assert result.status is Status.OK
    assert not result.details


@pytest.mark.parametrize(
    ("profile", "assignment", "name"),
    [
        (".bashrc", "export GITHUB_TOKEN=canary", "GITHUB_TOKEN"),
        (".zshrc", "  export API_KEY='canary'", "API_KEY"),
        (".profile", "SECRET=canary", "SECRET"),
        (".bash_profile", 'PASSWORD="canary"', "PASSWORD"),
        (".config/fish/config.fish", "set -gx TOKEN canary", "TOKEN"),
    ],
)
def test_profile_warns_outside_git(monkeypatch, files, profile, assignment, name):
    _mock_git(monkeypatch, outside=True)
    files[f"home/{profile}"] = f"# comment\n{assignment}\n"

    result = env_secrets.EnvSecretsCheck().run()

    assert result.status is Status.WARN
    assert result.details == [f"~/{profile}:2: {name}"]
    assert "canary" not in str(result.to_dict())


@pytest.mark.parametrize("outside", [True, False])
def test_no_applicable_files_skips_untracked_env(monkeypatch, files, outside):
    _mock_git(monkeypatch, outside=outside)
    files["repo/.env"] = "SECRET=untracked"
    monkeypatch.setattr(Path, "open", lambda *args: pytest.fail("opened an untracked file"))

    assert env_secrets.EnvSecretsCheck().run().status is Status.INFO


@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("git", 3)])
def test_git_failure_does_not_prevent_profile_check(monkeypatch, files, error):
    _mock_git(monkeypatch, error=error)
    assert env_secrets.EnvSecretsCheck().run().status is Status.INFO
    files["home/.profile"] = "export PASSWORD=canary"
    assert env_secrets.EnvSecretsCheck().run().status is Status.WARN


def test_git_timeout_with_clean_profile_is_incomplete(monkeypatch, files):
    files["home/.profile"] = "export TOKEN=$VALUE"
    _mock_git(monkeypatch, error=subprocess.TimeoutExpired("git", 3))
    result = env_secrets.EnvSecretsCheck().run()
    assert result.status is Status.INFO
    assert "Git" in result.summary

    _mock_git(monkeypatch)
    assert env_secrets.EnvSecretsCheck().run().status is Status.OK


def test_multiple_shell_assignments_respect_quotes_and_comments(monkeypatch, files):
    _mock_git(monkeypatch)
    files["home/.bashrc"] = (
        'export TOKEN="canary; PASSWORD=hidden" API_KEY=canary; export GITHUB_TOKEN=canary # SECRET=ignored\n'
        "export SECRET=$REF; PASSWORD='canary # text' && export ANTHROPIC_API_KEY=canary"
    )

    result = env_secrets.EnvSecretsCheck().run()

    assert result.status is Status.WARN
    assert result.details == [
        "~/.bashrc:1: TOKEN",
        "~/.bashrc:1: API_KEY",
        "~/.bashrc:1: GITHUB_TOKEN",
        "~/.bashrc:2: PASSWORD",
        "~/.bashrc:2: ANTHROPIC_API_KEY",
    ]
    assert "canary" not in str(result.to_dict())


def test_fish_substitutions_are_not_plaintext(monkeypatch, files):
    _mock_git(monkeypatch)
    profile = "home/.config/fish/config.fish"
    files[profile] = "set -gx GITHUB_TOKEN (gh auth token | string trim); set -x TOKEN (read-key)"
    assert env_secrets.EnvSecretsCheck().run().status is Status.OK

    files[profile] += "; set -gx API_KEY canary"
    result = env_secrets.EnvSecretsCheck().run()
    assert result.details == ["~/.config/fish/config.fish:1: API_KEY"]


def test_symlinked_profile_is_scanned_under_its_profile_name(monkeypatch, files):
    _mock_git(monkeypatch)
    files["home/.zshrc"] = "export SECRET=canary"
    monkeypatch.setattr(Path, "resolve", lambda p: Path("dotfiles/zshrc") if p.name == ".zshrc" else p)

    result = env_secrets.EnvSecretsCheck().run()

    assert result.status is Status.WARN
    assert result.details == ["~/.zshrc:1: SECRET"]
    assert "canary" not in str(result.to_dict())


def test_undecodable_git_path_does_not_open_a_different_file(monkeypatch, files):
    def run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, b"\xff/.env\0" if args[1] == "ls-files" else b"repo\n")

    monkeypatch.setattr(env_secrets.subprocess, "run", run)
    files["repo/\ufffd/.env"] = "SECRET=untracked"
    assert env_secrets.EnvSecretsCheck().run().status is Status.INFO


def test_unreadable_or_oversized_files_do_not_hide_findings(monkeypatch, files):
    _mock_git(monkeypatch, ".env", ".env.local")
    files["repo/.env"] = PermissionError("private error")
    files["repo/.env.local"] = "x" * (env_secrets._MAX_BYTES + 1)
    assert env_secrets.EnvSecretsCheck().run().status is Status.INFO
    files["home/.zshrc"] = "export GITHUB_TOKEN=canary"

    result = env_secrets.EnvSecretsCheck().run()

    assert result.status is Status.WARN
    assert result.details == ["~/.zshrc:1: GITHUB_TOKEN"]
    assert "private error" not in str(result.to_dict())


def test_link_to_untracked_file_is_never_opened(monkeypatch, files):
    _mock_git(monkeypatch, "sub/.env")
    files["repo/sub/.env"] = "SECRET=untracked"
    monkeypatch.setattr(Path, "resolve", lambda path: Path("elsewhere") if path.name == ".env" else path)
    monkeypatch.setattr(Path, "open", lambda *args: pytest.fail("followed a link"))

    assert env_secrets.EnvSecretsCheck().run().status is Status.INFO


def test_scan_limits_still_allow_profile_checks(monkeypatch, files):
    monkeypatch.setattr(env_secrets, "_MAX_ENV_FILES", 1)
    monkeypatch.setattr(env_secrets, "_MAX_DETAILS", 2)
    _mock_git(monkeypatch, ".env", ".env.local")
    files["repo/.env"] = "NAME=demo"
    files["repo/.env.local"] = "TOKEN=skipped"
    assert env_secrets.EnvSecretsCheck().run().status is Status.INFO
    files["home/.bashrc"] = "TOKEN=one\nTOKEN=two\nTOKEN=three"

    result = env_secrets.EnvSecretsCheck().run()

    assert result.status is Status.WARN
    assert "3" in result.summary
    assert result.details == ["~/.bashrc:1: TOKEN", "~/.bashrc:2: TOKEN"]


def test_check_is_discovered():
    from win_dev_doctor.registry import discover_checks

    checks = discover_checks(["env-secrets"])
    assert len(checks) == 1
    assert checks[0].category == "security"
