import json
import sys
from pathlib import Path

import pytest

from onyx.mcp_server import installer
from onyx.mcp_server.installer import (
    InstallerConfigError,
    InstallerError,
    UnsupportedClientError,
    agy_mcp_add_command,
    build_server_entry,
    claude_mcp_add_command,
    config_path_for,
    format_install_summary,
    generate_server_config,
    install_client_config,
    registration_command,
)


def abs_command(tmp_path: Path, name: str = "uv.exe") -> list[str]:
    return [str(tmp_path / name), "run", "onyx-mcp"]


def docs_env() -> dict[str, str]:
    return {
        "ONYX_VAULT": "C:/onyx/vault.json",
        "ONYX_LEDGER": "C:/onyx/ledger.db",
    }


def test_constants_and_exception_hierarchy():
    assert installer.SUPPORTED_CLIENTS == ("kilo", "claude", "antigravity")
    assert issubclass(InstallerError, Exception)
    assert issubclass(UnsupportedClientError, InstallerError)
    assert issubclass(InstallerConfigError, InstallerError)
    assert installer.SERVER_MODULE == "onyx.mcp_server.server"
    assert installer.SERVER_NAME == "onyx"


def test_default_command_uses_absolute_python_and_server_module():
    expected_python = str(Path(sys.executable).resolve())
    entry = build_server_entry(client="kilo")
    assert entry["command"] == [expected_python, "-m", "onyx.mcp_server.server"]
    assert Path(entry["command"][0]).is_absolute()


def test_kilo_entry_and_top_level_shape_exact(tmp_path):
    cmd = abs_command(tmp_path)
    cfg = generate_server_config(
        "kilo", command=cmd, env=docs_env(), timeout_ms=30000
    )
    assert list(cfg) == ["mcp"]
    assert "mcpServers" not in cfg
    assert cfg == {
        "mcp": {
            "onyx": {
                "type": "local",
                "command": cmd,
                "environment": docs_env(),
                "timeout": 30000,
            }
        }
    }
    entry = cfg["mcp"]["onyx"]
    assert list(entry) == ["type", "command", "environment", "timeout"]
    assert list(entry["environment"]) == ["ONYX_LEDGER", "ONYX_VAULT"]
    assert entry["timeout"] == 30000
    assert entry["type"] == "local"


def test_claude_entry_and_top_level_shape_exact(tmp_path):
    cmd = abs_command(tmp_path)
    env = {"ONYX_VAULT": str(tmp_path / "vault.json")}
    cfg = generate_server_config("claude", command=cmd, env=env, timeout_ms=123)
    assert list(cfg) == ["mcpServers"]
    assert "mcp" not in cfg
    entry = cfg["mcpServers"]["onyx"]
    assert entry == {"command": cmd[0], "args": cmd[1:], "env": env}
    assert set(entry) == {"command", "args", "env"}
    assert isinstance(entry["command"], str)
    assert Path(entry["command"]).is_absolute()
    assert isinstance(entry["args"], list)
    assert "timeout" not in entry


def test_antigravity_entry_and_top_level_shape_exact(tmp_path):
    cmd = abs_command(tmp_path)
    env = {"ONYX_VAULT": str(tmp_path / "vault.json")}
    cfg = generate_server_config("antigravity", command=cmd, env=env, timeout_ms=5000)
    assert list(cfg) == ["mcpServers"]
    entry = cfg["mcpServers"]["onyx"]
    assert entry == {"command": cmd[0], "args": cmd[1:], "env": env}
    assert set(entry) == {"command", "args", "env"}
    for forbidden in ("serverUrl", "url", "timeout", "type"):
        assert forbidden not in entry


@pytest.mark.parametrize(
    ("client", "top_key"),
    [("kilo", "mcp"), ("claude", "mcpServers"), ("antigravity", "mcpServers")],
)
def test_default_config_shape_for_every_client(client, top_key):
    cfg = generate_server_config(client)
    assert list(cfg) == [top_key]
    entry = cfg[top_key]["onyx"]
    expected_python = str(Path(sys.executable).resolve())
    if client == "kilo":
        assert entry == {
            "type": "local",
            "command": [expected_python, "-m", "onyx.mcp_server.server"],
            "environment": {},
            "timeout": 30000,
        }
    else:
        assert entry == {
            "command": expected_python,
            "args": ["-m", "onyx.mcp_server.server"],
            "env": {},
        }


def test_single_element_and_tuple_commands(tmp_path):
    exe = str(tmp_path / "onyx-mcp.exe")
    claude = generate_server_config("claude", command=[exe])
    assert claude["mcpServers"]["onyx"] == {
        "command": exe,
        "args": [],
        "env": {},
    }
    kilo = generate_server_config("kilo", command=[exe])
    assert kilo["mcp"]["onyx"]["command"] == [exe]
    agy = generate_server_config("antigravity", command=(exe, "-m", "x"))
    assert agy["mcpServers"]["onyx"]["args"] == ["-m", "x"]


def test_generate_server_config_returns_fresh_dicts_and_does_not_mutate_inputs(tmp_path):
    cmd = abs_command(tmp_path)
    env = {"ONYX_VAULT": str(tmp_path / "vault.json")}
    first = generate_server_config("kilo", command=cmd, env=env)
    first["mcp"]["onyx"]["command"].append("mutated")
    first["mcp"]["onyx"]["environment"]["ONYX_VAULT"] = "changed"
    first["mcp"]["other"] = {}
    second = generate_server_config("kilo", command=cmd, env=env)
    assert second["mcp"]["onyx"]["command"] == cmd
    assert second["mcp"]["onyx"]["environment"] == env
    assert "other" not in second["mcp"]
    assert env == {"ONYX_VAULT": str(tmp_path / "vault.json")}

    entry = build_server_entry(client="claude", env=env)
    entry["env"]["NEW"] = "value"
    assert env == {"ONYX_VAULT": str(tmp_path / "vault.json")}


@pytest.mark.parametrize(
    "bad_timeout",
    [0, -1, -30000, True, False, 1.5, "30000", None, [30000]],
)
def test_timeout_validation_for_all_clients(bad_timeout):
    with pytest.raises(InstallerConfigError):
        build_server_entry(client="kilo", timeout_ms=bad_timeout)
    for client in ("claude", "antigravity"):
        with pytest.raises(InstallerConfigError):
            generate_server_config(client, timeout_ms=bad_timeout)


@pytest.mark.parametrize(
    "client",
    ["cursor", "gemini", "KILO", "Claude", "", None, 123, ["kilo"]],
)
def test_unsupported_client_errors(client):
    with pytest.raises(UnsupportedClientError):
        build_server_entry(client=client)
    with pytest.raises(UnsupportedClientError):
        generate_server_config(client)
    with pytest.raises(UnsupportedClientError):
        config_path_for(client)
    with pytest.raises(UnsupportedClientError):
        install_client_config(
            client, target=Path("unused-installer-test.json"), dry_run=True
        )
    with pytest.raises(UnsupportedClientError):
        registration_command(client)


@pytest.mark.parametrize(
    "command",
    [
        [],
        "python -m onyx.mcp_server.server",
        b"/usr/bin/python",
        ["python", "-m", "onyx.mcp_server.server"],
        ["python"],
        ["relative/uv.exe", "run"],
        ["", "-m", "x"],
        ["/abs/python", 123],
        ["/abs/python", ""],
        ["/abs/python", "bad\x00arg"],
        123,
        {"python": "-m"},
    ],
)
def test_invalid_command_overrides_rejected(command):
    with pytest.raises(InstallerConfigError):
        build_server_entry(client="claude", command=command)


@pytest.mark.parametrize(
    "env",
    [
        "not-a-mapping",
        ["ONYX_VAULT"],
        {"": "x"},
        {1: "x"},
        {"ONYX_VAULT": 123},
        {"ONYX_VAULT": None},
        {"ONYX_VAULT": b"bytes"},
        {"ONYX_VAULT": "x\x00y"},
        {"ONYX\x00VAULT": "x"},
    ],
)
def test_invalid_env_rejected(env):
    with pytest.raises(InstallerConfigError):
        build_server_entry(client="kilo", env=env)


def test_env_validation_error_does_not_leak_values():
    marker = "sk-secret-marker-never-echo"
    with pytest.raises(InstallerConfigError) as excinfo:
        build_server_entry(client="claude", env={"TOKEN": {"nested": marker}})
    assert marker not in str(excinfo.value)


def test_kilo_config_paths(tmp_path):
    home = tmp_path / "home"
    project = tmp_path / "project"
    global_path = home / ".config" / "kilo" / "kilo.jsonc"
    project_path = project / ".kilo" / "kilo.jsonc"

    assert config_path_for("kilo", home=home) == global_path
    assert config_path_for("kilo", scope="auto", home=home) == global_path
    assert config_path_for("kilo", scope="global", home=home, project_dir=project) == global_path
    assert config_path_for("kilo", scope="project", home=home, project_dir=project) == project_path
    assert config_path_for("kilo", home=home, project_dir=project) == project_path


def test_claude_config_paths_all_scopes(tmp_path, monkeypatch):
    home = tmp_path / "home"
    project = tmp_path / "project"
    appdata = tmp_path / "appdata"
    monkeypatch.setenv("APPDATA", str(appdata))

    assert config_path_for("claude", home=home) == home / ".claude.json"
    assert config_path_for("claude", scope="auto", home=home, project_dir=project) == home / ".claude.json"
    assert config_path_for("claude", scope="user", home=home, project_dir=project) == home / ".claude.json"
    assert config_path_for("claude", scope="project", home=home, project_dir=project) == project / ".mcp.json"
    assert (
        config_path_for("claude", scope="desktop", home=home, platform="win32")
        == appdata / "Claude" / "claude_desktop_config.json"
    )
    assert (
        config_path_for("claude", scope="desktop", home=home, platform="windows")
        == appdata / "Claude" / "claude_desktop_config.json"
    )
    assert (
        config_path_for("claude", scope="desktop", home=home, platform="darwin")
        == home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    )
    assert (
        config_path_for("claude", scope="desktop", home=home, platform="macos")
        == home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    )
    assert (
        config_path_for("claude", scope="desktop", home=home, platform="linux")
        == home / ".config" / "Claude" / "claude_desktop_config.json"
    )


def test_claude_desktop_windows_fallback_without_appdata(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.delenv("APPDATA", raising=False)
    assert (
        config_path_for("claude", scope="desktop", home=home, platform="win32")
        == home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
    )


def test_antigravity_config_paths(tmp_path):
    home = tmp_path / "home"
    project = tmp_path / "project"
    global_path = home / ".gemini" / "config" / "mcp_config.json"
    workspace_path = project / ".agents" / "mcp_config.json"

    assert config_path_for("antigravity", home=home) == global_path
    assert config_path_for("antigravity", home=home, project_dir=project) == global_path
    assert config_path_for("antigravity", scope="global", home=home, project_dir=project) == global_path
    assert config_path_for("antigravity", scope="workspace", home=home, project_dir=project) == workspace_path


def test_default_home_paths_match_documented_locations():
    real_home = Path.home()
    assert config_path_for("kilo") == real_home / ".config" / "kilo" / "kilo.jsonc"
    assert config_path_for("claude") == real_home / ".claude.json"
    assert config_path_for("antigravity") == real_home / ".gemini" / "config" / "mcp_config.json"


@pytest.mark.parametrize(
    ("client", "scope"),
    [
        ("kilo", "user"),
        ("kilo", "desktop"),
        ("kilo", "workspace"),
        ("kilo", ""),
        ("claude", "global"),
        ("claude", "workspace"),
        ("claude", None),
        ("antigravity", "project"),
        ("antigravity", "user"),
        ("antigravity", ""),
    ],
)
def test_unsupported_scope_errors(tmp_path, client, scope):
    with pytest.raises(InstallerConfigError):
        config_path_for(client, scope=scope, home=tmp_path / "home", project_dir=tmp_path / "project")


def test_project_and_workspace_scopes_require_project_dir(tmp_path):
    for client, scope in (
        ("kilo", "project"),
        ("claude", "project"),
        ("antigravity", "workspace"),
    ):
        with pytest.raises(InstallerConfigError):
            config_path_for(client, scope=scope, home=tmp_path / "home")


def test_install_new_file_creates_parents_and_receipt(tmp_path):
    target = tmp_path / "nested" / "config" / "kilo.jsonc"
    cmd = abs_command(tmp_path)
    env = {"ONYX_VAULT": str(tmp_path / "vault.json")}
    receipt = install_client_config(
        "kilo", target=target, command=cmd, env=env, timeout_ms=45000
    )
    assert target.is_file()
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data == {"mcp": {"onyx": receipt["entry"]}}
    assert receipt["client"] == "kilo"
    assert receipt["path"] == str(target)
    assert receipt["created"] is True
    assert receipt["changed"] is True
    assert receipt["dry_run"] is False
    assert receipt["top_level_key"] == "mcp"
    assert receipt["config"] == data
    assert receipt["entry"]["timeout"] == 45000
    assert receipt["entry"]["environment"] == env
    assert target.read_bytes().endswith(b"\n")
    assert [p.name for p in target.parent.iterdir()] == [target.name]


def test_install_accepts_string_target(tmp_path):
    target = tmp_path / "claude.json"
    receipt = install_client_config(
        "claude", target=str(target), command=abs_command(tmp_path)
    )
    assert receipt["path"] == str(target)
    assert target.is_file()


@pytest.mark.parametrize(
    ("client", "top_key"),
    [("kilo", "mcp"), ("claude", "mcpServers"), ("antigravity", "mcpServers")],
)
def test_install_merges_and_preserves_unrelated_fields(tmp_path, client, top_key):
    target = tmp_path / "configs" / f"{client}.json"
    target.parent.mkdir(parents=True)
    existing = {
        "theme": "dark",
        "window": {"zoom": 1.25, "tabs": ["a", "b"]},
        top_key: {
            "keep-me": {"command": "/abs/keep", "args": ["--flag"], "env": {"K": "V"}},
            "onyx": {"command": "stale", "args": [], "env": {"OLD": "stale"}},
        },
    }
    if top_key == "mcp":
        existing["mcpServers"] = {
            "unrelated": {"command": "/abs/unrelated", "args": []}
        }
    target.write_text(json.dumps(existing), encoding="utf-8")

    cmd = abs_command(tmp_path)
    env = {"ONYX_VAULT": str(tmp_path / "vault.json")}
    receipt = install_client_config(client, target=target, command=cmd, env=env)
    data = json.loads(target.read_text(encoding="utf-8"))

    assert data["theme"] == "dark"
    assert data["window"] == existing["window"]
    assert data[top_key]["keep-me"] == existing[top_key]["keep-me"]
    assert data[top_key]["onyx"] == receipt["entry"]
    assert data[top_key]["onyx"]["command"] == receipt["entry"]["command"]
    assert "OLD" not in data[top_key]["onyx"].get("env", {})
    if top_key == "mcp":
        assert data["mcpServers"] == existing["mcpServers"]
        assert "onyx" not in data["mcpServers"]
    assert data == receipt["config"]
    assert receipt["created"] is False
    assert receipt["changed"] is True
    assert receipt["dry_run"] is False
    assert receipt["top_level_key"] == top_key
    assert receipt["path"] == str(target)
    assert [p.name for p in target.parent.iterdir()] == [target.name]


def test_install_adds_top_level_key_when_absent(tmp_path):
    target = tmp_path / "claude.json"
    target.write_text(json.dumps({"numStartups": 7}), encoding="utf-8")
    receipt = install_client_config(
        "claude", target=target, command=abs_command(tmp_path)
    )
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["numStartups"] == 7
    assert list(data) == ["numStartups", "mcpServers"]
    assert data["mcpServers"]["onyx"] == receipt["entry"]


@pytest.mark.parametrize("client", ["kilo", "claude", "antigravity"])
def test_second_install_is_unchanged_and_not_rewritten(tmp_path, monkeypatch, client):
    target = tmp_path / "cfg" / f"{client}.json"
    cmd = abs_command(tmp_path)
    env = {"ONYX_VAULT": str(tmp_path / "vault.json")}
    first = install_client_config(client, target=target, command=cmd, env=env)
    assert first["created"] is True
    assert first["changed"] is True
    raw = target.read_bytes()

    def fail_if_written(*args, **kwargs):
        raise AssertionError("unchanged config must not be rewritten")

    monkeypatch.setattr(installer, "_atomic_write_json", fail_if_written)
    second = install_client_config(client, target=target, command=cmd, env=env)
    assert second["created"] is False
    assert second["changed"] is False
    assert second["dry_run"] is False
    assert target.read_bytes() == raw
    assert [p.name for p in target.parent.iterdir()] == [target.name]


def test_dry_run_new_config_creates_no_directories_or_file(tmp_path):
    home = tmp_path / "home"
    receipt = install_client_config("kilo", home=home, dry_run=True)
    expected = home / ".config" / "kilo" / "kilo.jsonc"
    assert receipt["path"] == str(expected)
    assert receipt["created"] is True
    assert receipt["changed"] is True
    assert receipt["dry_run"] is True
    assert receipt["client"] == "kilo"
    assert receipt["top_level_key"] == "mcp"
    assert receipt["config"] == {"mcp": {"onyx": receipt["entry"]}}
    assert not home.exists()


def test_dry_run_existing_config_reports_change_and_writes_nothing(tmp_path):
    target = tmp_path / "claude.json"
    existing = {
        "mcpServers": {"keep": {"command": "/abs/keep", "args": []}},
        "other": 1,
    }
    original = json.dumps(existing, indent=4) + "\n"
    target.write_text(original, encoding="utf-8")
    receipt = install_client_config(
        "claude", target=target, command=abs_command(tmp_path), dry_run=True
    )
    assert receipt["created"] is False
    assert receipt["changed"] is True
    assert receipt["dry_run"] is True
    assert "onyx" in receipt["config"]["mcpServers"]
    assert receipt["config"]["mcpServers"]["keep"] == existing["mcpServers"]["keep"]
    assert target.read_text(encoding="utf-8") == original
    assert [p.name for p in tmp_path.iterdir()] == [target.name]


def test_dry_run_existing_already_installed_reports_unchanged(tmp_path):
    target = tmp_path / "claude.json"
    cmd = abs_command(tmp_path)
    env = {"ONYX_VAULT": str(tmp_path / "vault.json")}
    install_client_config("claude", target=target, command=cmd, env=env)
    raw = target.read_bytes()
    receipt = install_client_config(
        "claude", target=target, command=cmd, env=env, dry_run=True
    )
    assert receipt["created"] is False
    assert receipt["changed"] is False
    assert receipt["dry_run"] is True
    assert target.read_bytes() == raw


@pytest.mark.parametrize("client", ["kilo", "claude", "antigravity"])
@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   \n",
        "{",
        '{"mcp": ',
        "not json at all",
        '{"a": 1,}',
        '{// comment\n"mcp": {}}',
        "[]",
        '"text"',
        "123",
        "null",
    ],
)
def test_malformed_existing_config_fails_closed_without_changes(tmp_path, client, raw):
    target = tmp_path / "config.json"
    target.write_text(raw, encoding="utf-8")
    before = target.read_bytes()
    with pytest.raises(InstallerConfigError):
        install_client_config(client, target=target, command=abs_command(tmp_path))
    assert target.read_bytes() == before
    with pytest.raises(InstallerConfigError):
        install_client_config(
            client, target=target, command=abs_command(tmp_path), dry_run=True
        )
    assert target.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == [target.name]


@pytest.mark.parametrize(
    ("client", "top_key"),
    [("kilo", "mcp"), ("claude", "mcpServers"), ("antigravity", "mcpServers")],
)
@pytest.mark.parametrize("bad_value", [[], "string", 0, None, True])
def test_existing_top_level_key_must_be_object(tmp_path, client, top_key, bad_value):
    target = tmp_path / "config.json"
    target.write_text(
        json.dumps({top_key: bad_value, "keep": 1}), encoding="utf-8"
    )
    before = target.read_bytes()
    with pytest.raises(InstallerConfigError):
        install_client_config(client, target=target, command=abs_command(tmp_path))
    assert target.read_bytes() == before


def test_existing_config_with_nonstandard_json_constant_rejected(tmp_path):
    target = tmp_path / "claude.json"
    target.write_text('{"mcpServers": {}, "bad": NaN}', encoding="utf-8")
    before = target.read_bytes()
    with pytest.raises(InstallerConfigError):
        install_client_config("claude", target=target, command=abs_command(tmp_path))
    assert target.read_bytes() == before


def test_existing_config_invalid_utf8_rejected(tmp_path):
    target = tmp_path / "claude.json"
    raw = b"\xff\xfe{\x00"
    target.write_bytes(raw)
    with pytest.raises(InstallerConfigError):
        install_client_config("claude", target=target, command=abs_command(tmp_path))
    assert target.read_bytes() == raw


def test_target_directory_rejected(tmp_path):
    target_dir = tmp_path / "config-dir"
    target_dir.mkdir()
    with pytest.raises(InstallerConfigError):
        install_client_config(
            "claude", target=target_dir, command=abs_command(tmp_path)
        )
    with pytest.raises(InstallerConfigError):
        install_client_config("kilo", target=target_dir, dry_run=True)
    assert list(target_dir.iterdir()) == []


def test_install_invalid_scope_or_missing_project_dir(tmp_path):
    home = tmp_path / "home"
    with pytest.raises(InstallerConfigError):
        install_client_config("kilo", scope="bogus", home=home)
    with pytest.raises(InstallerConfigError):
        install_client_config("claude", scope="project", home=home)
    with pytest.raises(InstallerConfigError):
        install_client_config("antigravity", scope="workspace", home=home)
    assert not home.exists()


def test_install_kilo_auto_uses_project_when_project_dir_given(tmp_path):
    home = tmp_path / "home"
    project = tmp_path / "project"
    receipt = install_client_config("kilo", home=home, project_dir=project)
    expected = project / ".kilo" / "kilo.jsonc"
    assert receipt["path"] == str(expected)
    assert expected.is_file()
    assert not home.exists()
    assert receipt["config"]["mcp"]["onyx"]["timeout"] == 30000


def test_install_kilo_global_without_project_dir(tmp_path):
    home = tmp_path / "home"
    receipt = install_client_config("kilo", home=home)
    expected = home / ".config" / "kilo" / "kilo.jsonc"
    assert receipt["path"] == str(expected)
    assert expected.is_file()
    assert receipt["config"]["mcp"]["onyx"]["type"] == "local"


def test_install_claude_user_default(tmp_path):
    home = tmp_path / "home"
    project = tmp_path / "project"
    receipt = install_client_config("claude", home=home, project_dir=project)
    expected = home / ".claude.json"
    assert receipt["path"] == str(expected)
    assert expected.is_file()
    assert not project.exists()


def test_install_claude_project_scope(tmp_path):
    home = tmp_path / "home"
    project = tmp_path / "project"
    receipt = install_client_config(
        "claude", scope="project", home=home, project_dir=project
    )
    expected = project / ".mcp.json"
    assert receipt["path"] == str(expected)
    assert expected.is_file()
    assert not home.exists()


def test_install_claude_desktop_uses_isolated_appdata_or_platform_path(tmp_path, monkeypatch):
    home = tmp_path / "home"
    appdata = tmp_path / "appdata"
    monkeypatch.setenv("APPDATA", str(appdata))
    if sys.platform.startswith("win"):
        expected = appdata / "Claude" / "claude_desktop_config.json"
    elif sys.platform == "darwin":
        expected = home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    else:
        expected = home / ".config" / "Claude" / "claude_desktop_config.json"
    receipt = install_client_config("claude", scope="desktop", home=home)
    assert receipt["path"] == str(expected)
    assert expected.is_file()


def test_install_antigravity_defaults_global_even_with_project_dir(tmp_path):
    home = tmp_path / "home"
    project = tmp_path / "project"
    receipt = install_client_config(
        "antigravity", home=home, project_dir=project
    )
    expected = home / ".gemini" / "config" / "mcp_config.json"
    assert receipt["path"] == str(expected)
    assert expected.is_file()
    assert not project.exists()


def test_install_antigravity_workspace_scope(tmp_path):
    home = tmp_path / "home"
    project = tmp_path / "project"
    receipt = install_client_config(
        "antigravity", scope="workspace", home=home, project_dir=project
    )
    expected = project / ".agents" / "mcp_config.json"
    assert receipt["path"] == str(expected)
    assert expected.is_file()
    assert not home.exists()


def test_installed_claude_and_antigravity_shapes_on_disk(tmp_path):
    cmd = abs_command(tmp_path)
    env = {
        "ONYX_LEDGER": str(tmp_path / "ledger.db"),
        "ONYX_VAULT": str(tmp_path / "vault.json"),
    }
    for client in ("claude", "antigravity"):
        target = tmp_path / f"{client}.json"
        receipt = install_client_config(
            client, target=target, command=cmd, env=env
        )
        payload = json.loads(target.read_text(encoding="utf-8"))
        assert list(payload) == ["mcpServers"]
        entry = payload["mcpServers"]["onyx"]
        assert entry == {"command": cmd[0], "args": cmd[1:], "env": env}
        assert set(entry) == {"command", "args", "env"}
        assert Path(entry["command"]).is_absolute()
        assert receipt["entry"] == entry
        assert receipt["config"] == payload
        for forbidden in ("serverUrl", "url", "timeout"):
            assert forbidden not in entry


def test_atomic_replace_failure_cleans_temp_and_preserves_existing(tmp_path, monkeypatch):
    target = tmp_path / "claude.json"
    original = {
        "mcpServers": {"keep": {"command": "/abs/keep", "args": []}}
    }
    target.write_text(json.dumps(original), encoding="utf-8")
    before = target.read_bytes()

    def boom(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(installer.os, "replace", boom)
    with pytest.raises(InstallerError) as excinfo:
        install_client_config(
            "claude", target=target, command=abs_command(tmp_path)
        )
    assert "simulated replace failure" not in str(excinfo.value)
    assert target.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == [target.name]


def test_atomic_write_failure_on_new_file_leaves_no_target_or_temp(tmp_path, monkeypatch):
    target = tmp_path / "new" / "kilo.jsonc"

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(installer.os, "replace", boom)
    with pytest.raises(InstallerError):
        install_client_config(
            "kilo", target=target, command=abs_command(tmp_path)
        )
    assert not target.exists()
    assert list(target.parent.iterdir()) == []


def test_no_secret_values_in_output_summary_or_errors(tmp_path, capsys):
    target = tmp_path / "claude.json"
    secret = "sk-test-DO-NOT-LEAK-9f8e7d6c5b4a"
    env = {
        "ONYX_VAULT": str(tmp_path / "vault.json"),
        "ONYX_LEDGER": str(tmp_path / "ledger.db"),
        "TEST_API_TOKEN": secret,
    }
    receipt = install_client_config(
        "claude", target=target, command=abs_command(tmp_path), env=env
    )
    out, err = capsys.readouterr()
    assert out == ""
    assert err == ""

    summary = format_install_summary(receipt)
    assert secret not in summary
    assert "claude" in summary
    assert str(target) in summary
    assert "top-level key: mcpServers" in summary

    dry_target = tmp_path / "dry.json"
    dry_receipt = install_client_config(
        "claude", target=dry_target, command=abs_command(tmp_path), env=env, dry_run=True
    )
    dry_summary = format_install_summary(dry_receipt)
    assert secret not in dry_summary
    assert "dry-run" in dry_summary
    assert str(dry_target) in dry_summary
    assert not dry_target.exists()
    out, err = capsys.readouterr()
    assert out == ""
    assert err == ""

    with pytest.raises(InstallerConfigError) as excinfo:
        install_client_config(
            "claude",
            target=tmp_path / "other.json",
            command=abs_command(tmp_path),
            env=env,
            timeout_ms=0,
        )
    assert secret not in str(excinfo.value)


@pytest.mark.parametrize(
    ("receipt", "expected_fragment"),
    [
        (
            {
                "client": "kilo",
                "path": "C:/x.json",
                "top_level_key": "mcp",
                "dry_run": True,
                "created": True,
                "changed": True,
            },
            "would create",
        ),
        (
            {
                "client": "kilo",
                "path": "C:/x.json",
                "top_level_key": "mcp",
                "dry_run": True,
                "created": False,
                "changed": True,
            },
            "would update",
        ),
        (
            {
                "client": "kilo",
                "path": "C:/x.json",
                "top_level_key": "mcp",
                "dry_run": True,
                "created": False,
                "changed": False,
            },
            "would leave unchanged",
        ),
        (
            {
                "client": "kilo",
                "path": "C:/x.json",
                "top_level_key": "mcp",
                "dry_run": False,
                "created": True,
                "changed": True,
            },
            "created",
        ),
        (
            {
                "client": "kilo",
                "path": "C:/x.json",
                "top_level_key": "mcp",
                "dry_run": False,
                "created": False,
                "changed": True,
            },
            "updated",
        ),
        (
            {
                "client": "kilo",
                "path": "C:/x.json",
                "top_level_key": "mcp",
                "dry_run": False,
                "created": False,
                "changed": False,
            },
            "unchanged",
        ),
    ],
)
def test_format_install_summary_variants(receipt, expected_fragment):
    text = format_install_summary(receipt)
    assert expected_fragment in text
    assert "kilo" in text
    assert "C:/x.json" in text
    assert "mcp" in text
    assert "\n" not in text


def test_format_install_summary_rejects_non_mapping():
    with pytest.raises(InstallerConfigError):
        format_install_summary(["not", "a", "mapping"])


def test_claude_mcp_add_command(tmp_path):
    cmd = abs_command(tmp_path)
    expected = [
        "claude",
        "mcp",
        "add",
        "--transport",
        "stdio",
        "onyx",
        "--",
        *cmd,
    ]
    assert claude_mcp_add_command(client="claude", command_seq=cmd) == expected
    assert claude_mcp_add_command(command_seq=cmd) == expected
    assert claude_mcp_add_command(cmd) == expected
    assert claude_mcp_add_command("claude", cmd) == expected
    assert claude_mcp_add_command(
        client="claude", command_seq=cmd, name="custom"
    ) == [
        "claude",
        "mcp",
        "add",
        "--transport",
        "stdio",
        "custom",
        "--",
        *cmd,
    ]
    assert registration_command("claude", cmd) == expected


def test_claude_mcp_add_command_default_command():
    result = claude_mcp_add_command()
    assert result[:7] == [
        "claude",
        "mcp",
        "add",
        "--transport",
        "stdio",
        "onyx",
        "--",
    ]
    assert result[7] == str(Path(sys.executable).resolve())
    assert Path(result[7]).is_absolute()
    assert result[8:] == ["-m", "onyx.mcp_server.server"]
    assert registration_command("claude") == result


def test_antigravity_command_builders(tmp_path):
    cmd = abs_command(tmp_path)
    expected = ["agy", "mcp", "add", "onyx", "--", *cmd]
    assert registration_command("antigravity", cmd) == expected
    assert registration_command("antigravity", command_seq=cmd) == expected
    assert agy_mcp_add_command(cmd) == expected
    assert agy_mcp_add_command(cmd, name="custom") == [
        "agy",
        "mcp",
        "add",
        "custom",
        "--",
        *cmd,
    ]
    default_cmd = registration_command("antigravity")
    assert default_cmd[:5] == ["agy", "mcp", "add", "onyx", "--"]
    assert default_cmd[5] == str(Path(sys.executable).resolve())
    assert default_cmd[6:] == ["-m", "onyx.mcp_server.server"]


def test_registration_command_errors(tmp_path):
    cmd = abs_command(tmp_path)
    with pytest.raises(InstallerError) as excinfo:
        registration_command("kilo", cmd)
    assert not isinstance(excinfo.value, UnsupportedClientError)
    with pytest.raises(UnsupportedClientError):
        registration_command("bogus", cmd)
    with pytest.raises(UnsupportedClientError):
        claude_mcp_add_command(client="antigravity", command_seq=cmd)
    with pytest.raises(UnsupportedClientError):
        claude_mcp_add_command(client="kilo", command_seq=cmd)
    with pytest.raises(UnsupportedClientError):
        claude_mcp_add_command(client="cursor", command_seq=cmd)
    with pytest.raises(InstallerConfigError):
        registration_command("claude", ["relative/python", "-m", "x"])
    with pytest.raises(InstallerConfigError):
        registration_command("antigravity", [])
    with pytest.raises(InstallerConfigError):
        agy_mcp_add_command(["relative/tool"])
    with pytest.raises(InstallerConfigError):
        registration_command("claude", cmd, name="")
    with pytest.raises(InstallerConfigError):
        registration_command("claude", cmd, name="-bad")
    with pytest.raises(InstallerConfigError):
        registration_command("claude", cmd, name="bad name")
    with pytest.raises(InstallerConfigError):
        registration_command("claude", cmd, name=123)
