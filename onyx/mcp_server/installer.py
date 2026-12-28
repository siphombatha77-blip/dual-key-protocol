"""One-command MCP client config generators and installer for Onyx.

Implements the late-2026 MCP client configuration matrix for:

* Kilo Code: ``~/.config/kilo/kilo.jsonc`` (global) or ``.kilo/kilo.jsonc``
  (project); top-level ``"mcp"`` with a local stdio entry using
  ``"type": "local"``, a command list, ``"environment"`` and ``"timeout"``.
* Claude Code / Claude Desktop: ``~/.claude.json`` (user), ``.mcp.json``
  (project), ``%APPDATA%\\Claude\\claude_desktop_config.json`` (Windows
  desktop; reasonable macOS/Linux defaults elsewhere); top-level
  ``"mcpServers"`` with ``"command"`` (string), ``"args"`` and ``"env"``.
* Google Antigravity: ``~/.gemini/config/mcp_config.json`` (global) or
  ``.agents/mcp_config.json`` (workspace); top-level ``"mcpServers"`` with
  ``"command"``, ``"args"`` and ``"env"``. Remote ``"serverUrl"`` is out of
  scope for v1.0 (local stdio only).

The module is a pure config writer: it never imports the MCP server, never
opens the vault, never reads secrets, and never writes to a user's real home
unless the caller omits both ``home``/``project_dir`` and ``target``.
"""

from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SUPPORTED_CLIENTS: tuple[str, ...] = ("kilo", "claude", "antigravity")
SERVER_NAME = "onyx"
SERVER_MODULE = "onyx.mcp_server.server"
DEFAULT_TIMEOUT_MS = 30000

TOP_LEVEL_KEYS: dict[str, str] = {
    "kilo": "mcp",
    "claude": "mcpServers",
    "antigravity": "mcpServers",
}

_CLIENT_SCOPES: dict[str, tuple[str, ...]] = {
    "kilo": ("auto", "global", "project"),
    "claude": ("auto", "user", "project", "desktop"),
    "antigravity": ("auto", "global", "workspace"),
}

__all__ = [
    "SUPPORTED_CLIENTS",
    "SERVER_NAME",
    "SERVER_MODULE",
    "DEFAULT_TIMEOUT_MS",
    "TOP_LEVEL_KEYS",
    "InstallerError",
    "UnsupportedClientError",
    "InstallerConfigError",
    "build_server_entry",
    "config_path_for",
    "generate_server_config",
    "install_client_config",
    "registration_command",
    "claude_mcp_add_command",
    "agy_mcp_add_command",
    "format_install_summary",
]


class InstallerError(Exception):
    """Base error for MCP client installer failures."""


class UnsupportedClientError(InstallerError):
    """Raised when a client is not one of :data:`SUPPORTED_CLIENTS`."""


class InstallerConfigError(InstallerError):
    """Raised for invalid arguments, targets, scopes, or malformed configs."""


def _require_client(client: object) -> str:
    if not isinstance(client, str) or client not in SUPPORTED_CLIENTS:
        supported = ", ".join(SUPPORTED_CLIENTS)
        raise UnsupportedClientError(
            f"unsupported MCP client {client!r}; expected one of: {supported}"
        )
    return client


def _validate_timeout(timeout_ms: object) -> int:
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms <= 0:
        raise InstallerConfigError(
            "timeout_ms must be a positive integer number of milliseconds"
        )
    return timeout_ms


def _normalize_env(env: Mapping[str, str] | None) -> dict[str, str]:
    if env is None:
        return {}
    if not isinstance(env, Mapping):
        raise InstallerConfigError(
            "env must be a mapping of string keys to string values"
        )
    normalized: dict[str, str] = {}
    for key, value in env.items():
        if not isinstance(key, str) or not key:
            raise InstallerConfigError("env keys must be non-empty strings")
        if "\x00" in key:
            raise InstallerConfigError("env keys must not contain NUL characters")
        if not isinstance(value, str):
            raise InstallerConfigError(f"env value for {key!r} must be a string")
        if "\x00" in value:
            raise InstallerConfigError(
                f"env value for {key!r} must not contain NUL characters"
            )
        normalized[key] = value
    return {key: normalized[key] for key in sorted(normalized)}


def _resolve_command(command: Sequence[str] | None) -> list[str]:
    if command is None:
        if not sys.executable:
            raise InstallerError(
                "cannot resolve an absolute Python executable for the Onyx MCP server"
            )
        python_path = Path(sys.executable).resolve()
        if not python_path.is_absolute():
            raise InstallerError(
                "cannot resolve an absolute Python executable for the Onyx MCP server"
            )
        package_dir = Path(__file__).resolve().parent
        if not package_dir.is_dir():
            raise InstallerError("cannot resolve the Onyx MCP server package path")
        resolved = [str(python_path), "-m", SERVER_MODULE]
    else:
        if isinstance(command, (str, bytes)) or not isinstance(command, Sequence):
            raise InstallerConfigError(
                "command must be a non-empty sequence of strings"
            )
        resolved = list(command)
        if not resolved:
            raise InstallerConfigError(
                "command must contain at least one executable path"
            )
        for part in resolved:
            if not isinstance(part, str) or not part:
                raise InstallerConfigError(
                    "command entries must be non-empty strings"
                )
            if "\x00" in part:
                raise InstallerConfigError(
                    "command entries must not contain NUL characters"
                )

    if not Path(resolved[0]).is_absolute():
        raise InstallerConfigError("command executable must be an absolute path")
    return resolved


def _validate_server_name(name: object) -> str:
    if (
        not isinstance(name, str)
        or not name
        or name.startswith("-")
        or "\x00" in name
        or any(ch.isspace() for ch in name)
    ):
        raise InstallerConfigError(
            "server name must be a non-empty string without whitespace or a leading '-'"
        )
    return name


def build_server_entry(
    *,
    client: str,
    command: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict[str, Any]:
    """Build one client-specific MCP server entry.

    ``command`` defaults to the absolute current Python interpreter invoking
    ``-m onyx.mcp_server.server``. Any override must start with an absolute
    executable path. ``env`` is copied (sorted by key) and never mutated; the
    caller supplies any ``ONYX_VAULT``/``ONYX_LEDGER`` values. ``timeout_ms``
    must be a positive integer for every client, but only Kilo Code's schema
    includes a ``"timeout"`` field (Claude and Antigravity ignore it).
    """

    client_name = _require_client(client)
    timeout = _validate_timeout(timeout_ms)
    resolved_command = _resolve_command(command)
    normalized_env = _normalize_env(env)

    if client_name == "kilo":
        return {
            "type": "local",
            "command": resolved_command,
            "environment": dict(normalized_env),
            "timeout": timeout,
        }

    return {
        "command": resolved_command[0],
        "args": resolved_command[1:],
        "env": dict(normalized_env),
    }


def _resolve_home(home: Path | None) -> Path:
    path = Path(home).expanduser() if home is not None else Path.home()
    return path if path.is_absolute() else path.absolute()


def _resolve_project_dir(project_dir: Path | None) -> Path:
    if project_dir is None:
        raise InstallerConfigError(
            "project_dir is required for project/workspace scope"
        )
    path = Path(project_dir).expanduser()
    return path if path.is_absolute() else path.absolute()


def _normalize_platform(platform: str | None) -> str:
    raw = platform if platform is not None else sys.platform
    value = str(raw).lower()
    if value.startswith("win"):
        return "windows"
    if value.startswith("darwin") or value in {"mac", "macos", "osx"}:
        return "darwin"
    return "linux"


def config_path_for(
    client: str,
    *,
    scope: str = "auto",
    home: Path | None = None,
    project_dir: Path | None = None,
    platform: str | None = None,
) -> Path:
    """Resolve the exact config file path for a supported client and scope.

    Scope defaults (``scope="auto"``): Kilo Code prefers the project config
    when ``project_dir`` is given, otherwise global; Claude defaults to user
    scope (``~/.claude.json``); Antigravity defaults to global per the matrix.
    ``home`` overrides the user home for tests; ``platform`` overrides
    ``sys.platform`` for Claude Desktop path selection.
    """

    client_name = _require_client(client)
    if not isinstance(scope, str) or scope not in _CLIENT_SCOPES[client_name]:
        allowed = ", ".join(_CLIENT_SCOPES[client_name])
        raise InstallerConfigError(
            f"unsupported scope {scope!r} for client {client_name!r}; expected one of: {allowed}"
        )

    resolved_home = _resolve_home(home)

    if client_name == "kilo":
        use_project = scope == "project" or (
            scope == "auto" and project_dir is not None
        )
        if use_project:
            project = _resolve_project_dir(project_dir)
            return project / ".kilo" / "kilo.jsonc"
        return resolved_home / ".config" / "kilo" / "kilo.jsonc"

    if client_name == "claude":
        effective = "user" if scope == "auto" else scope
        if effective == "user":
            return resolved_home / ".claude.json"
        if effective == "project":
            project = _resolve_project_dir(project_dir)
            return project / ".mcp.json"

        plat = _normalize_platform(platform)
        if plat == "windows":
            appdata = os.environ.get("APPDATA", "")
            if appdata:
                base = Path(appdata).expanduser()
                if not base.is_absolute():
                    base = base.absolute()
            else:
                base = resolved_home / "AppData" / "Roaming"
            return base / "Claude" / "claude_desktop_config.json"
        if plat == "darwin":
            return (
                resolved_home
                / "Library"
                / "Application Support"
                / "Claude"
                / "claude_desktop_config.json"
            )
        return (
            resolved_home / ".config" / "Claude" / "claude_desktop_config.json"
        )

    # Antigravity: default global (workspace files are blocked by Workspace
    # Trust until trusted and have known project-local discovery bugs).
    if scope == "workspace":
        project = _resolve_project_dir(project_dir)
        return project / ".agents" / "mcp_config.json"
    return resolved_home / ".gemini" / "config" / "mcp_config.json"


def generate_server_config(
    client: str,
    *,
    command: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict[str, Any]:
    """Return a fresh, standalone config dict for one client."""

    client_name = _require_client(client)
    entry = build_server_entry(
        client=client_name, command=command, env=env, timeout_ms=timeout_ms
    )
    return {TOP_LEVEL_KEYS[client_name]: {SERVER_NAME: entry}}


def _reject_nonfinite_constant(token: str) -> Any:
    raise InstallerConfigError(
        f"existing config contains non-standard JSON constant {token!r}"
    )


def _load_existing_config(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InstallerConfigError(
            f"unable to read existing config at {path}"
        ) from exc
    try:
        parsed = json.loads(raw, parse_constant=_reject_nonfinite_constant)
    except json.JSONDecodeError as exc:
        raise InstallerConfigError(
            f"existing config at {path} is not valid JSON"
        ) from exc
    if not isinstance(parsed, dict):
        raise InstallerConfigError(
            f"existing config at {path} must be a JSON object"
        )
    return parsed


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _atomic_write_json(path: Path, payload: str) -> None:
    tmp_path: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
        tmp_path = Path(tmp_name)
        try:
            handle = os.fdopen(fd, "wb")
        except OSError:
            os.close(fd)
            raise
        with handle:
            handle.write(payload.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    except OSError as exc:
        if tmp_path is not None:
            _safe_unlink(tmp_path)
        raise InstallerError(f"failed to write config at {path}") from exc
    except BaseException:
        if tmp_path is not None:
            _safe_unlink(tmp_path)
        raise


def install_client_config(
    client: str,
    *,
    target: Path | None = None,
    scope: str = "auto",
    home: Path | None = None,
    project_dir: Path | None = None,
    command: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Merge the Onyx MCP entry into a client config, optionally dry-run.

    Existing JSON is parsed strictly (no JSONC comments/trailing commas) and
    must be an object; unrelated top-level keys, other MCP servers, and all
    non-Onyx fields are preserved. Malformed existing configs fail closed with
    :class:`InstallerConfigError` and are left untouched. Writes are atomic
    (same-directory temp file + ``os.replace``) and skipped when unchanged or
    when ``dry_run`` is true.

    Returns a receipt with ``client``, ``path``, ``created`` (target did not
    exist before the call; for dry runs this means it would be created),
    ``changed``, ``dry_run``, ``top_level_key``, ``entry`` and ``config``.
    """

    client_name = _require_client(client)
    timeout = _validate_timeout(timeout_ms)
    entry = build_server_entry(
        client=client_name, command=command, env=env, timeout_ms=timeout
    )

    if target is not None:
        target_path = Path(target).expanduser()
    else:
        target_path = config_path_for(
            client_name, scope=scope, home=home, project_dir=project_dir
        )

    if target_path.exists() and target_path.is_dir():
        raise InstallerConfigError(f"config target is a directory: {target_path}")

    top_key = TOP_LEVEL_KEYS[client_name]
    created = not target_path.exists()
    if created:
        existing: dict[str, Any] = {}
    else:
        existing = _load_existing_config(target_path)
        if top_key in existing and not isinstance(existing[top_key], dict):
            raise InstallerConfigError(
                f"existing config at {target_path} has non-object top-level key {top_key!r}"
            )

    merged = copy.deepcopy(existing)
    servers = merged.get(top_key)
    if servers is None:
        servers = {}
        merged[top_key] = servers
    servers[SERVER_NAME] = copy.deepcopy(entry)

    changed = True if created else merged != existing
    if changed and not dry_run:
        payload = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
        _atomic_write_json(target_path, payload)

    return {
        "client": client_name,
        "path": str(target_path),
        "created": created,
        "changed": changed,
        "dry_run": bool(dry_run),
        "top_level_key": top_key,
        "entry": copy.deepcopy(entry),
        "config": copy.deepcopy(merged),
    }


def _registration_command_for(
    client_name: str, command: Sequence[str] | None, name: str
) -> list[str]:
    server_name = _validate_server_name(name)
    resolved = _resolve_command(command)
    if client_name == "claude":
        return [
            "claude",
            "mcp",
            "add",
            "--transport",
            "stdio",
            server_name,
            "--",
            *resolved,
        ]
    if client_name == "antigravity":
        return ["agy", "mcp", "add", server_name, "--", *resolved]
    raise InstallerError(
        "Kilo Code has no MCP registration CLI; install writes kilo.jsonc directly"
    )


def claude_mcp_add_command(
    client: str = "claude",
    command_seq: Sequence[str] | None = None,
    name: str = SERVER_NAME,
) -> list[str]:
    """Build ``claude mcp add --transport stdio <name> -- <abs command>``."""

    if not isinstance(client, str) and command_seq is None:
        command_seq = client
        client = "claude"
    client_name = _require_client(client)
    if client_name != "claude":
        raise UnsupportedClientError(
            f"claude_mcp_add_command only supports client 'claude', got {client!r}"
        )
    return _registration_command_for("claude", command_seq, name)


def agy_mcp_add_command(
    command_seq: Sequence[str] | None = None,
    name: str = SERVER_NAME,
) -> list[str]:
    """Build ``agy mcp add <name> -- <abs command>`` for Antigravity."""

    return _registration_command_for("antigravity", command_seq, name)


def registration_command(
    client: str,
    command_seq: Sequence[str] | None = None,
    name: str = SERVER_NAME,
) -> list[str]:
    """Return the optional CLI registration command for Claude or Antigravity."""

    client_name = _require_client(client)
    if client_name == "kilo":
        raise InstallerError(
            "Kilo Code has no MCP registration CLI; install writes kilo.jsonc directly"
        )
    return _registration_command_for(client_name, command_seq, name)


def format_install_summary(receipt: Mapping[str, Any]) -> str:
    """Format a concise, secret-free one-line install summary."""

    if not isinstance(receipt, Mapping):
        raise InstallerConfigError("receipt must be a mapping")
    client = receipt.get("client", "unknown")
    path = receipt.get("path", "unknown")
    top_key = receipt.get("top_level_key", "unknown")
    dry_run = bool(receipt.get("dry_run", False))
    created = bool(receipt.get("created", False))
    changed = bool(receipt.get("changed", False))

    if dry_run:
        if created:
            action = "would create"
        elif changed:
            action = "would update"
        else:
            action = "would leave unchanged"
        prefix = "[dry-run] "
    elif created:
        action = "created"
        prefix = ""
    elif changed:
        action = "updated"
        prefix = ""
    else:
        action = "unchanged"
        prefix = ""

    return (
        f"{prefix}Onyx MCP config for {client}: {action} {path} "
        f"(top-level key: {top_key})"
    )
