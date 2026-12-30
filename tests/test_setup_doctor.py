"""Read-only validation for MCP client configs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from win_dev_doctor import cli, mcp_setup

runner = CliRunner()


@pytest.fixture
def configs(monkeypatch):
    paths: dict[str, Path] = {}
    monkeypatch.setattr(cli, "detect_installed_clients", lambda: list(paths))
    monkeypatch.setattr(mcp_setup, "resolve_client_path", paths.__getitem__)
    monkeypatch.setattr(cli, "console", Console(width=320, color_system=None))
    monkeypatch.setattr(cli, "configure_client", lambda *a, **kw: pytest.fail("Unexpected setup edit"))
    return paths


def test_doctor_checks_all_detected_configs_without_writing(configs, tmp_path):
    configs["cursor"] = tmp_path / "mcp.json"
    configs["claude-code"] = tmp_path / ".mcp.json"
    configs["cursor"].write_text('{"mcpServers": {"one": {"env": {"API_KEY": "private"}}},}', "utf-8")
    configs["claude-code"].write_text('{"mcpServers": {"other": {"command": "missing"}}}', "utf-8-sig")
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.iterdir()}

    result = runner.invoke(cli.app, ["setup", "--doctor", "--yes"])

    assert result.exit_code == 1
    assert "Cursor" in result.stdout and "Invalid JSON at line 1" in result.stdout
    assert "Claude Code" in result.stdout and "Valid JSON" in result.stdout
    for path in configs.values():
        assert str(path) in result.stdout
    assert "private" not in result.output
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.iterdir()} == before


def test_doctor_json_filters_clients_and_accepts_zed_jsonc(configs, tmp_path):
    configs["cursor"] = tmp_path / "invalid.json"
    configs["cursor"].write_text("{", "utf-8")
    configs["zed"] = tmp_path / "settings.json"
    configs["zed"].write_text(
        """{
            // User preferences
            "context_servers": {
                "demo": {"url": "https://example.invalid/*private*/", "args": ["x",],},
            }, /* trailing comma */
        }""",
        "utf-8",
    )

    result = runner.invoke(cli.app, ["setup", "--doctor", "--client", "zed", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == [
        {"id": "zed", "name": "Zed", "path": str(configs["zed"]), "status": "ok", "detail": "Valid JSON"}
    ]


@pytest.mark.parametrize("client", ["cursor", "vscode", "zed"])
def test_doctor_flags_duplicate_servers_and_nested_keys_without_values(configs, tmp_path, client):
    spec = mcp_setup.CLIENTS[client]
    configs[client] = tmp_path / "config.json"
    configs[client].write_text(
        '{"' + spec.root_key + '": {'
        '"demo": {"env": {"KEY": "private-1", "KEY": "private-2"}}, '
        '"de\\u006do": {"command": "private"}}}',
        "utf-8",
    )

    result = runner.invoke(cli.app, ["setup", "--doctor", "--json"])

    assert result.exit_code == 1
    (row,) = json.loads(result.stdout)
    assert row["name"] == spec.name and row["path"] == str(configs[client])
    assert row["status"] == "fail"
    assert "Duplicate" in row["detail"] and "demo" in row["detail"] and "KEY" in row["detail"]
    assert "private" not in result.output


@pytest.mark.parametrize("raw", ["", '{"n": NaN}', '{"mcpServers": []}', "[]"])
def test_doctor_rejects_invalid_json_configs(configs, tmp_path, raw):
    configs["cursor"] = tmp_path / "mcp.json"
    configs["cursor"].write_text(raw, "utf-8")
    result = runner.invoke(cli.app, ["setup", "--doctor"])
    assert result.exit_code == 1
    assert "Invalid JSON" in result.stdout


@pytest.mark.parametrize(
    ("raw", "exit_code", "detail"),
    [
        ('[mcp_servers.demo]\ncommand = "private"', 0, "Valid TOML"),
        ('[mcp_servers.demo]\ncommand = "private', 1, "Invalid TOML"),
        ('[mcp_servers.demo]\ncommand = "private"\n[mcp_servers.demo]', 1, "Duplicate TOML table"),
        ('[mcp_servers]\ndemo = {}\ndemo = {command = "private"}', 1, "Duplicate TOML key"),
        ('mcp_servers.demo = {}\nmcp_servers.demo = {command = "private"}\n', 1, "Duplicate TOML key"),
        ('token = ""\ntoken = """\nprivate = 1 #"""', 1, "Duplicate TOML key"),
    ],
)
def test_doctor_validates_toml(configs, tmp_path, monkeypatch, raw, exit_code, detail):
    spec = mcp_setup.ClientSpec("example", "Example", "mcp_servers")
    monkeypatch.setitem(mcp_setup.CLIENTS, spec.id, spec)
    configs[spec.id] = tmp_path / "config.toml"
    configs[spec.id].write_text(raw, "utf-8")

    result = runner.invoke(cli.app, ["setup", "--doctor"])

    assert result.exit_code == exit_code
    assert detail in result.stdout and "private" not in result.output
    if "Duplicate" in detail and "demo" in raw:
        assert "demo" in result.stdout


def test_doctor_skips_missing_and_unreadable_configs(configs, tmp_path, monkeypatch):
    configs["cursor"] = tmp_path / "missing.json"
    configs["zed"] = tmp_path / "settings.json"
    original = Path.read_text

    def read_text(path, *args, **kwargs):
        if path == configs["zed"]:
            raise PermissionError("private")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)
    result = runner.invoke(cli.app, ["setup", "--doctor"])
    assert result.exit_code == 0
    assert result.stdout.count("INFO") == 2
    assert "missing config" in result.stdout and "unreadable config" in result.stdout
    assert "private" not in result.output
    assert not list(tmp_path.iterdir())


def test_doctor_no_detected_clients(configs):
    result = runner.invoke(cli.app, ["setup", "--doctor"])
    assert result.exit_code == 0
    assert "No existing AI client configs detected" in result.stdout
    result = runner.invoke(cli.app, ["setup", "--doctor", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == []


@pytest.mark.parametrize("flags", [["--doctor", "--remove"], ["--doctor", "--status"], ["--json"]])
def test_doctor_rejects_conflicting_modes(configs, flags):
    result = runner.invoke(cli.app, ["setup", *flags])
    assert result.exit_code == 2
