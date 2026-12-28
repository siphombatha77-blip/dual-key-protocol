"""Onyx v1.0 local MCP stdio front door.

This module exposes exactly five typed tools over the official MCP v2
``MCPServer`` stdio transport: ``codex_status``, ``codex_seal_turn``,
``codex_render_view``, ``codex_mint_subseal``, and ``codex_revoke_seal``.

All unlock state comes from the out-of-band keyring bridge; no passphrase or
raw key parameter exists in any tool schema. Structured logging goes to the
standard error stream through a secret-scrubbing filter and formatter.

Sub-seal file formats written by :func:`create_server` and accepted by
``codex_render_view`` (strict JSON, version 1):

Biscuit mode::

    {
      "version": 1,
      "mode": "biscuit",
      "seal_id": "<root biscuit jti>",
      "session_id": "<sid>",
      "public_key_hex": "<64 hex>",
      "token_b64": "<biscuit token base64>",
      "claims": {
        "session_id": "<sid>",
        "allowed_compartments": ["summary_public", "redacted_diff"],
        "exp_utc": 1800000000,
        "max_turns": 3,
        "jti": "<root biscuit jti>"
      },
      "created_utc": 1799996400
    }

Offline-bundle mode::

    {
      "version": 1,
      "mode": "offline_bundle",
      "seal_id": "offline:<16 hex>",
      "session_id": "<sid>",
      "public_key_hex": "<64 hex>",
      "bundle": { "...signed offline bundle..." },
      "claims": {
        "session_id": "<sid>",
        "allowed_compartments": ["summary_public"],
        "turns": [1],
        "exp_utc": 1800000000,
        "max_turns": 1,
        "jti": "offline:<16 hex>",
        "seal_id": "offline:<16 hex>"
      },
      "created_utc": 1799996400
    }
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import logging
import os
import re
import secrets
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from mcp.server import MCPServer

from onyx.codex import anti_leak
from onyx.crypto import biscuit_policy, keytree
from onyx.mcp_server import keyring_bridge
from onyx.state.ledger import (
    ClockRollbackError,
    CompartmentDeniedError,
    Ledger,
    LedgerBusyError,
    LedgerError,
    LedgerFormatError,
    NonceReplayError,
    SealExistsError,
    SealExpiredError,
    SealNotFoundError,
    SealRevokedError,
    TurnCapError,
    TurnReplayError,
)
from onyx.state.turn_store import (
    TurnNotFoundError,
    TurnStore,
    TurnStoreError,
    TurnStoreFormatError,
)

PROTOCOL_VERSION = "1.0"
SERVER_NAME = "onyx"
DEFAULT_VAULT_FILENAME = "aegis_master.sealed.json"
ENV_VAULT = "ONYX_VAULT"
ENV_LEDGER = "ONYX_LEDGER"
ENV_TURNS = "ONYX_TURNS"
ENV_SUBSEALS = "ONYX_SUBSEALS"

LOCKED_OUT_OF_BAND = getattr(
    keyring_bridge, "LOCKED_OUT_OF_BAND", "LOCKED_OUT_OF_BAND"
)
UNLOCKED = getattr(keyring_bridge, "UNLOCKED", "UNLOCKED")
LOCKED_MESSAGE = (
    "Run 'onyx unlock --ttl 30m' in a local terminal. "
    "Passphrases are never accepted in chat."
)

PUBLIC_DEFAULT_COMPARTMENTS: tuple[str, ...] = (
    "meta_audit",
    "summary_public",
    "redacted_diff",
)
SENSITIVE_COMPARTMENTS: tuple[str, ...] = tuple(
    getattr(
        biscuit_policy,
        "SENSITIVE_COMPARTMENTS",
        ("full_reasoning", "raw_pii_vault"),
    )
)
MAX_SUBSEAL_TTL_MINUTES = 7 * 24 * 60
MAX_SUBSEAL_TURNS = 1000
SUBSEAL_FILE_VERSION = 1
MAX_SUBSEAL_FILE_BYTES = 4 * 1024 * 1024
MASTER_SEAL_PREFIX = "master:"

_BISCUIT_FILE_KEYS = frozenset(
    {
        "version",
        "mode",
        "seal_id",
        "session_id",
        "public_key_hex",
        "token_b64",
        "claims",
        "created_utc",
    }
)
_OFFLINE_FILE_KEYS = frozenset(
    {
        "version",
        "mode",
        "seal_id",
        "session_id",
        "public_key_hex",
        "bundle",
        "claims",
        "created_utc",
    }
)
_HEX64_RE = re.compile(r"[0-9a-fA-F]{64}")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.-]")

LOGGER = logging.getLogger("onyx.mcp_server.server")

_SECRET_KV_RE = re.compile(
    r"(?i)\b(passphrase|password|passwd|secret|k_master|k_session|k_epoch|"
    r"k_comp|token_b64|token|bundle|handle|private_key|share)\b"
    r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_LONG_HEX_RE = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{32,}(?![0-9a-fA-F])")
_LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_-]{48,}")


def _now_utc() -> int:
    """Return the current UTC epoch time as an integer (patchable in tests)."""

    return int(time.time())


def scrub_log_text(text: str) -> str:
    """Redact likely secret material from log text."""

    if not isinstance(text, str):
        text = str(text)
    scrubbed = _SECRET_KV_RE.sub(r"\1\2[REDACTED]", text)
    scrubbed = _LONG_HEX_RE.sub("[REDACTED]", scrubbed)
    scrubbed = _LONG_TOKEN_RE.sub("[REDACTED]", scrubbed)
    return scrubbed


class SecretScrubbingFilter(logging.Filter):
    """Logging filter that removes likely secrets before handlers render."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        record.msg = scrub_log_text(message)
        record.args = ()
        return True


class SecretScrubbingFormatter(logging.Formatter):
    """Formatter that applies a final secret-scrubbing pass."""

    def format(self, record: logging.LogRecord) -> str:
        return scrub_log_text(super().format(record))


def _handler_targets_standard_output(handler: logging.Handler) -> bool:
    stream = getattr(handler, "stream", None)
    if stream is None:
        return False
    if stream is getattr(sys, "__stdout__", None):
        return True
    return getattr(stream, "name", None) == "<stdout>"


def _configure_logging() -> None:
    """Configure secret-scrubbed standard-error-only logging."""

    LOGGER.setLevel(logging.ERROR)
    LOGGER.propagate = False
    for existing in list(LOGGER.handlers):
        LOGGER.removeHandler(existing)
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(logging.ERROR)
    handler.addFilter(SecretScrubbingFilter())
    handler.setFormatter(
        SecretScrubbingFormatter("%(levelname)s %(name)s: %(message)s")
    )
    LOGGER.addHandler(handler)

    for logger_name in ("", "onyx", "onyx.mcp_server", "mcp", "mcp.server"):
        logger = logging.getLogger(logger_name)
        for existing in list(logger.handlers):
            if _handler_targets_standard_output(existing):
                try:
                    existing.setStream(sys.stderr)
                except Exception:
                    logger.removeHandler(existing)
                    continue
            if not any(
                isinstance(item, SecretScrubbingFilter)
                for item in existing.filters
            ):
                existing.addFilter(SecretScrubbingFilter())


def _coerce_path(value: str | os.PathLike[str]) -> Path:
    if not isinstance(value, (str, os.PathLike)):
        raise ValueError("path must be a string or path-like value")
    text = os.fspath(value)
    if not isinstance(text, str) or not text or "\x00" in text:
        raise ValueError("path must be a non-empty string")
    return Path(text).expanduser().resolve(strict=False)


def resolve_paths(
    vault_path: str | os.PathLike[str] | None = None,
    ledger_path: str | os.PathLike[str] | None = None,
    turn_dir: str | os.PathLike[str] | None = None,
    subseal_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Path]:
    """Resolve vault, ledger, turn store, and sub-seal paths absolutely."""

    env_vault = os.environ.get(ENV_VAULT)
    raw_vault = vault_path
    if raw_vault is None:
        raw_vault = env_vault if env_vault else DEFAULT_VAULT_FILENAME
    vault = _coerce_path(raw_vault)

    env_ledger = os.environ.get(ENV_LEDGER)
    raw_ledger = ledger_path
    if raw_ledger is None:
        raw_ledger = env_ledger if env_ledger else str(vault) + ".ledger.sqlite3"
    ledger = _coerce_path(raw_ledger)

    env_turns = os.environ.get(ENV_TURNS)
    raw_turns = turn_dir
    if raw_turns is None:
        raw_turns = env_turns if env_turns else str(vault) + ".turns"
    turns = _coerce_path(raw_turns)

    env_subseals = os.environ.get(ENV_SUBSEALS)
    raw_subseals = subseal_dir
    if raw_subseals is None:
        raw_subseals = (
            env_subseals if env_subseals else str(vault) + ".lenses"
        )
    subseals = _coerce_path(raw_subseals)

    return {
        "vault": vault,
        "ledger": ledger,
        "turn_dir": turns,
        "subseal_dir": subseals,
    }


def _error(code: str, message: str) -> dict[str, Any]:
    return {"error": code, "message": message}


def _locked_response() -> dict[str, Any]:
    return {
        "status": LOCKED_OUT_OF_BAND,
        "error": LOCKED_OUT_OF_BAND,
        "message": LOCKED_MESSAGE,
    }


def _internal_error() -> dict[str, Any]:
    return _error("INTERNAL_ERROR", "internal error")


def _is_exact_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _wipe(buf: bytearray) -> None:
    for index in range(len(buf)):
        buf[index] = 0


def _b64decode_strict(value: Any, label: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty base64 string")
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise ValueError(f"{label} is not valid base64") from None
    if base64.b64encode(raw).decode("ascii") != value:
        raise ValueError(f"{label} is not canonical base64")
    return raw


def _ledger_error(exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, SealRevokedError):
        return _error("SEAL_REVOKED", "seal has been revoked")
    if isinstance(exc, SealExpiredError):
        return _error("SEAL_EXPIRED", "seal has expired")
    if isinstance(exc, TurnCapError):
        return _error("TURN_CAP_EXCEEDED", "seal turn limit reached")
    if isinstance(exc, (TurnReplayError, NonceReplayError)):
        return _error("TURN_REPLAY", "turn replay denied")
    if isinstance(exc, CompartmentDeniedError):
        return _error(
            "COMPARTMENT_DENIED", "requested compartment is not allowed"
        )
    if isinstance(exc, SealNotFoundError):
        return _error("SEAL_NOT_FOUND", "seal not found")
    if isinstance(exc, SealExistsError):
        return _error("SEAL_ALREADY_EXISTS", "seal already exists")
    if isinstance(exc, ClockRollbackError):
        return _error("CLOCK_ROLLBACK", "ledger clock rollback detected")
    if isinstance(exc, LedgerBusyError):
        return _error("LEDGER_BUSY", "ledger is busy")
    if isinstance(exc, LedgerFormatError):
        return _error("LEDGER_ERROR", "ledger operation failed")
    if isinstance(exc, LedgerError):
        return _error("LEDGER_ERROR", "ledger operation failed")
    if isinstance(exc, ValueError):
        return _error("INVALID_ARGUMENT", "invalid argument")
    return _error("LEDGER_ERROR", "ledger operation failed")


def _get_unlocked(vault: Path, now: int) -> Any:
    try:
        unlocked = keyring_bridge.load_unlocked_master(
            vault, now_utc=now
        )
    except Exception:
        return None
    if unlocked is None:
        return None
    try:
        k_master = unlocked.k_master
        sid = unlocked.sid
        expires_utc = unlocked.expires_utc
    except Exception:
        return None
    if not isinstance(k_master, (bytes, bytearray)) or len(k_master) != 32:
        return None
    if not isinstance(sid, str) or not sid:
        return None
    if not _is_exact_int(expires_utc):
        return None
    if now >= expires_utc:
        return None
    return unlocked


def _validate_session(
    unlocked: Any, session_id: Any
) -> dict[str, Any] | None:
    if not isinstance(session_id, str) or not session_id:
        return _error(
            "INVALID_SESSION_ID", "session_id must be a non-empty string"
        )
    if session_id != unlocked.sid:
        return _error(
            "SESSION_MISMATCH",
            "session_id does not match the unlocked session",
        )
    return None


def _normalize_compartment_list(
    compartments: Any,
) -> tuple[list[str] | None, dict[str, Any] | None]:
    if isinstance(compartments, (str, bytes, bytearray)) or not isinstance(
        compartments, (list, tuple)
    ):
        return None, _error(
            "INVALID_COMPARTMENTS",
            "compartments must be a non-empty list of compartment names",
        )
    if not compartments:
        return None, _error(
            "INVALID_COMPARTMENTS", "compartments must be non-empty"
        )
    seen: set[str] = set()
    for name in compartments:
        if not isinstance(name, str) or name not in keytree.COMPARTMENTS:
            return None, _error(
                "INVALID_COMPARTMENTS", "unknown compartment name"
            )
        if name in seen:
            return None, _error(
                "INVALID_COMPARTMENTS",
                "compartments must not contain duplicates",
            )
        seen.add(name)
    ordered = [name for name in keytree.COMPARTMENTS if name in seen]
    return ordered, None


def _validate_compartments_dict(
    compartments: Any,
) -> tuple[dict[str, str] | None, dict[str, Any] | None]:
    if not isinstance(compartments, dict) or not compartments:
        return None, _error(
            "INVALID_COMPARTMENTS",
            "compartments must be a non-empty mapping",
        )
    validated: dict[str, str] = {}
    for name, value in compartments.items():
        if not isinstance(name, str) or name not in keytree.COMPARTMENTS:
            return None, _error(
                "INVALID_COMPARTMENTS", "unknown compartment name"
            )
        if not isinstance(value, str):
            return None, _error(
                "INVALID_COMPARTMENTS",
                "compartment values must be strings",
            )
        validated[name] = value
    return validated, None

def _get_master_seal(
    ledger: Ledger, master_seal_id: str, session_id: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    try:
        row = ledger.get_seal(master_seal_id)
    except SealNotFoundError:
        return None, _error(
            "MASTER_SEAL_NOT_REGISTERED",
            "master seal is not registered in the ledger",
        )
    except LedgerError as exc:
        return None, _ledger_error(exc)
    except ValueError:
        return None, _error(
            "MASTER_SEAL_NOT_REGISTERED",
            "master seal is not registered in the ledger",
        )
    if row.get("session_id") != session_id or row.get("mode") != "master":
        return None, _error(
            "MASTER_SEAL_NOT_REGISTERED",
            "master seal is not registered in the ledger",
        )
    return row, None


def _authorize_master_claim(
    ledger: Ledger,
    master_seal_id: str,
    *,
    session_id: str,
    turn_index: int,
    requested: list[str],
    now: int,
    jti: str | None = None,
) -> tuple[Any, dict[str, Any] | None]:
    # Master sealing and viewing share one ledger row. Admission uses a
    # strictly increasing stream index so sealing turn N does not block the
    # first render of content turn N; a per-view jti blocks repeat renders.
    attempts = 0
    while True:
        try:
            seal_row = ledger.get_seal(master_seal_id)
        except SealNotFoundError:
            return None, _error(
                "MASTER_SEAL_NOT_REGISTERED",
                "master seal is not registered in the ledger",
            )
        except LedgerError as exc:
            return None, _ledger_error(exc)
        except ValueError:
            return None, _error("INVALID_ARGUMENT", "invalid argument")
        if (
            seal_row.get("session_id") != session_id
            or seal_row.get("mode") != "master"
        ):
            return None, _error(
                "MASTER_SEAL_NOT_REGISTERED",
                "master seal is not registered in the ledger",
            )
        admission_index = seal_row["last_turn_index"] + 1
        if admission_index < 1:
            admission_index = 1
        if admission_index < turn_index:
            admission_index = turn_index
        try:
            decision = ledger.authorize_turn(
                master_seal_id,
                turn_index=admission_index,
                requested_compartments=requested,
                now_utc=now,
                jti=jti,
            )
            return decision, None
        except TurnReplayError:
            attempts += 1
            if attempts >= 4:
                return None, _ledger_error(
                    TurnReplayError("turn replay denied")
                )
            continue
        except LedgerError as exc:
            return None, _ledger_error(exc)
        except ValueError:
            return None, _error("INVALID_ARGUMENT", "invalid argument")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(token: str) -> Any:
    raise ValueError("non-standard JSON constant")


def _read_subseal_file(
    ref: Any,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if not isinstance(ref, str) or not ref or "\x00" in ref:
        return None, _error(
            "INVALID_SUBSEAL_REF", "subseal_ref must be a valid file path"
        )
    path = Path(ref)
    try:
        if not path.exists() or not path.is_file():
            return None, _error(
                "SUBSEAL_NOT_FOUND", "subseal file not found"
            )
        size = path.stat().st_size
        if size <= 0 or size > MAX_SUBSEAL_FILE_BYTES:
            return None, _error("POLICY_INVALID", "subseal file is invalid")
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None, _error("SUBSEAL_NOT_FOUND", "subseal file cannot be read")
    except UnicodeDecodeError:
        return None, _error("POLICY_INVALID", "subseal file is invalid")
    try:
        data = json.loads(
            raw,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except (json.JSONDecodeError, ValueError, RecursionError):
        return None, _error(
            "POLICY_INVALID", "subseal file is not valid JSON"
        )
    if not isinstance(data, dict):
        return None, _error(
            "POLICY_INVALID", "subseal file must be a JSON object"
        )
    version = data.get("version")
    if not _is_exact_int(version) or version != SUBSEAL_FILE_VERSION:
        return None, _error(
            "POLICY_INVALID", "unsupported subseal file version"
        )
    mode = data.get("mode")
    if mode == "biscuit":
        expected_keys = _BISCUIT_FILE_KEYS
    elif mode == "offline_bundle":
        expected_keys = _OFFLINE_FILE_KEYS
    else:
        return None, _error(
            "POLICY_INVALID", "unsupported subseal file mode"
        )
    if set(data.keys()) != set(expected_keys):
        return None, _error("POLICY_INVALID", "subseal file has invalid fields")
    if not isinstance(data.get("seal_id"), str) or not data["seal_id"]:
        return None, _error("POLICY_INVALID", "subseal seal_id is invalid")
    if not isinstance(data.get("session_id"), str) or not data["session_id"]:
        return None, _error("POLICY_INVALID", "subseal session_id is invalid")
    public_key_hex = data.get("public_key_hex")
    if (
        not isinstance(public_key_hex, str)
        or _HEX64_RE.fullmatch(public_key_hex) is None
    ):
        return None, _error(
            "POLICY_INVALID", "subseal public_key_hex is invalid"
        )
    created = data.get("created_utc")
    if not (
        (_is_exact_int(created) and created >= 0)
        or (isinstance(created, str) and created)
    ):
        return None, _error("POLICY_INVALID", "subseal created_utc is invalid")
    claims = data.get("claims")
    if not isinstance(claims, dict):
        return None, _error("POLICY_INVALID", "subseal claims are invalid")
    if mode == "biscuit":
        token_b64 = data.get("token_b64")
        if not isinstance(token_b64, str) or not token_b64:
            return None, _error("POLICY_INVALID", "subseal token is invalid")
    else:
        if not isinstance(data.get("bundle"), dict):
            return None, _error("POLICY_INVALID", "offline bundle is invalid")
    return data, None


def _validate_biscuit_claims(
    claims: dict[str, Any], session_id: str
) -> tuple[list[str] | None, dict[str, Any] | None]:
    allowed, err = _normalize_compartment_list(
        claims.get("allowed_compartments")
    )
    if err is not None:
        return None, _error("POLICY_INVALID", "subseal claims are invalid")
    if "session_id" in claims and claims["session_id"] != session_id:
        return None, _error("POLICY_INVALID", "subseal claims are invalid")
    if "exp_utc" in claims:
        exp_utc = claims["exp_utc"]
        if not _is_exact_int(exp_utc) or exp_utc < 1:
            return None, _error("POLICY_INVALID", "subseal claims are invalid")
    if "max_turns" in claims:
        max_turns = claims["max_turns"]
        if not _is_exact_int(max_turns) or max_turns < 1:
            return None, _error("POLICY_INVALID", "subseal claims are invalid")
    if "jti" in claims:
        jti = claims["jti"]
        if not isinstance(jti, str) or not jti:
            return None, _error("POLICY_INVALID", "subseal claims are invalid")
    return list(allowed or []), None


def _render_open_compartments(
    *,
    k_master: bytes,
    session_id: str,
    turn_index: int,
    turn: dict[str, Any],
    requested: list[str],
) -> tuple[dict[str, str] | None, dict[str, Any] | None]:
    present = [name for name in requested if name in turn["compartments"]]
    try:
        opened = keytree.open_turn(
            k_master=k_master,
            sid=session_id,
            turn=turn_index,
            sym_sha256=turn["sym_sha256"],
            compartments=turn["compartments"],
            requested=present,
        )
    except keytree.KeyTreeError:
        return None, _error(
            "DECRYPT_FAILED", "compartment authentication failed"
        )
    wrapped: dict[str, str] = {}
    for comp in present:
        try:
            text = opened[comp].decode("utf-8")
        except (KeyError, UnicodeDecodeError):
            return None, _error("DECRYPT_FAILED", "compartment text is invalid")
        try:
            wrapped[comp] = anti_leak.wrap_untrusted_data(text)
        except anti_leak.LeakGuardError:
            return None, _error(
                "WRAP_FAILED", "unable to wrap untrusted compartment text"
            )
    return wrapped, None


def _render_success(
    *,
    session_id: str,
    turn_index: int,
    seal_id: str,
    sym_sha256: str,
    compartments: dict[str, str],
    now: int,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": "OK",
        "session_id": session_id,
        "turn_index": turn_index,
        "seal_id": seal_id,
        "sym_sha256": sym_sha256,
        "compartments": compartments,
        "rendered_utc": now,
    }
    if extra:
        result.update(extra)
    return result


def _safe_subseal_filename(seal_id: str) -> str:
    safe = _SAFE_FILENAME_RE.sub("_", seal_id)
    while ".." in safe:
        safe = safe.replace("..", "_")
    safe = safe.strip("._")
    if not safe:
        safe = "seal_" + secrets.token_hex(8)
    if len(safe) > 120:
        safe = (
            safe[:100]
            + "_"
            + hashlib.sha256(seal_id.encode("utf-8")).hexdigest()[:16]
        )
    return f"{safe}.json"


class _SubsealWriteError(Exception):
    pass


def _write_subseal_atomic(destination: Path, record: dict[str, Any]) -> None:
    text = (
        json.dumps(
            record,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )
    tmp_path: Path | None = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=str(destination.parent),
        )
        tmp_path = Path(tmp_name)
        try:
            handle = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
        except OSError:
            os.close(fd)
            raise
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        if destination.exists():
            raise FileExistsError("subseal file already exists")
        os.replace(tmp_path, destination)
        tmp_path = None
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
    except OSError as exc:
        raise _SubsealWriteError("cannot write subseal file") from exc
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

def create_server(
    vault_path: str | os.PathLike[str] | None = None,
    ledger_path: str | os.PathLike[str] | None = None,
    turn_dir: str | os.PathLike[str] | None = None,
    subseal_dir: str | os.PathLike[str] | None = None,
) -> MCPServer:
    """Create the Onyx MCP server with exactly five tools."""

    paths = resolve_paths(
        vault_path=vault_path,
        ledger_path=ledger_path,
        turn_dir=turn_dir,
        subseal_dir=subseal_dir,
    )
    vault_abs = paths["vault"]
    ledger_abs = paths["ledger"]
    turns_abs = paths["turn_dir"]
    subseals_abs = paths["subseal_dir"]

    server = MCPServer(SERVER_NAME, log_level="ERROR")
    _configure_logging()

    def _codex_status() -> dict[str, Any]:
        now = _now_utc()
        try:
            status = keyring_bridge.get_lock_status(vault_abs, now_utc=now)
        except Exception:
            return _error("STATUS_FAILED", "cannot determine lock status")
        if not isinstance(status, dict):
            return _error("STATUS_FAILED", "cannot determine lock status")
        state = status.get("state", LOCKED_OUT_OF_BAND)
        result: dict[str, Any] = {
            "state": state,
            "remaining_seconds": status.get("remaining_seconds"),
            "session_id": status.get("sid"),
            "compartments": list(keytree.COMPARTMENTS),
            "protocol_version": PROTOCOL_VERSION,
            "vault": status.get("vault", str(vault_abs)),
        }
        message = status.get("message")
        if isinstance(message, str) and message:
            result["message"] = message
        elif state == LOCKED_OUT_OF_BAND:
            result["message"] = LOCKED_MESSAGE
        return result

    def _codex_seal_turn(
        session_id: Any, symbolic_payload: Any, compartments: Any
    ) -> dict[str, Any]:
        now = _now_utc()
        unlocked = _get_unlocked(vault_abs, now)
        if unlocked is None:
            return _locked_response()
        err = _validate_session(unlocked, session_id)
        if err is not None:
            return err
        sid = session_id
        if not isinstance(symbolic_payload, str):
            return _error(
                "SYMBOLIC_PAYLOAD_INVALID",
                "symbolic_payload must be a string",
            )
        try:
            anti_leak.validate_symbolic_payload(symbolic_payload)
        except anti_leak.LexiconComplianceError:
            return _error(
                "SYMBOLIC_PAYLOAD_INVALID",
                "symbolic_payload violates the Plane-0 lexicon",
            )
        except (ValueError, TypeError):
            return _error(
                "SYMBOLIC_PAYLOAD_INVALID",
                "symbolic_payload is invalid",
            )
        validated_compartments, err = _validate_compartments_dict(compartments)
        if err is not None:
            return err
        assert validated_compartments is not None
        master_seal_id = MASTER_SEAL_PREFIX + sid
        sorted_compartments = sorted(validated_compartments)

        turn_store = TurnStore(turns_abs)
        try:
            with Ledger(ledger_abs, now_utc=now) as ledger:
                seal_row, err = _get_master_seal(
                    ledger, master_seal_id, sid
                )
                if err is not None:
                    return err
                assert seal_row is not None
                try:
                    latest = turn_store.latest_turn(sid)
                except TurnStoreFormatError:
                    return _error(
                        "INVALID_SESSION_ID", "session_id is invalid"
                    )
                except TurnStoreError:
                    return _error(
                        "TURN_STORE_ERROR", "failed to inspect turn store"
                    )
                if latest is None:
                    next_turn = max(1, seal_row["last_turn_index"] + 1)
                else:
                    next_turn = latest + 1
                try:
                    sealed = keytree.seal_turn(
                        k_master=unlocked.k_master,
                        sid=sid,
                        turn=next_turn,
                        symbolic_payload=symbolic_payload,
                        compartments=validated_compartments,
                    )
                except keytree.KeyTreeError:
                    return _error(
                        "SEAL_FAILED", "failed to seal turn compartments"
                    )
                _decision, err = _authorize_master_claim(
                    ledger,
                    master_seal_id,
                    session_id=sid,
                    turn_index=next_turn,
                    requested=sorted_compartments,
                    now=now,
                )
                if err is not None:
                    return err
                try:
                    turn_store.save_turn(
                        sid,
                        next_turn,
                        sym_sha256=sealed["sym_sha256"],
                        compartments=sealed["compartments"],
                        recorded_utc=now,
                        overwrite=False,
                    )
                except TurnStoreError:
                    return _error(
                        "TURN_STORE_ERROR", "failed to persist sealed turn"
                    )
        except LedgerError as exc:
            return _ledger_error(exc)
        except ValueError:
            return _error("INVALID_ARGUMENT", "invalid argument")

        digests: dict[str, str] = {}
        for comp in sorted_compartments:
            ct_b64 = sealed["compartments"][comp]["ct"]
            digests[comp] = hashlib.sha256(
                ct_b64.encode("ascii")
            ).hexdigest()
        return {
            "status": "OK",
            "session_id": sid,
            "turn_index": next_turn,
            "sym_sha256": sealed["sym_sha256"],
            "compartments": sorted_compartments,
            "compartment_digests": digests,
            "recorded_utc": now,
        }

    def _render_master(
        *,
        unlocked: Any,
        session_id: str,
        turn_index: int,
        turn: dict[str, Any],
        now: int,
    ) -> dict[str, Any]:
        master_seal_id = MASTER_SEAL_PREFIX + session_id
        present = [
            name
            for name in PUBLIC_DEFAULT_COMPARTMENTS
            if name in turn["compartments"]
        ]
        ledger_requested = (
            present if present else list(PUBLIC_DEFAULT_COMPARTMENTS)
        )
        try:
            with Ledger(ledger_abs, now_utc=now) as ledger:
                _decision, err = _authorize_master_claim(
                    ledger,
                    master_seal_id,
                    session_id=session_id,
                    turn_index=turn_index,
                    requested=ledger_requested,
                    now=now,
                    jti=f"onyx:view:master:{session_id}:{turn_index}",
                )
                if err is not None:
                    return err
        except LedgerError as exc:
            return _ledger_error(exc)
        except ValueError:
            return _error("INVALID_ARGUMENT", "invalid argument")
        wrapped, err = _render_open_compartments(
            k_master=unlocked.k_master,
            session_id=session_id,
            turn_index=turn_index,
            turn=turn,
            requested=present,
        )
        if err is not None:
            return err
        assert wrapped is not None
        return _render_success(
            session_id=session_id,
            turn_index=turn_index,
            seal_id=master_seal_id,
            sym_sha256=turn["sym_sha256"],
            compartments=wrapped,
            now=now,
        )

    def _render_biscuit(
        *,
        unlocked: Any,
        session_id: str,
        turn_index: int,
        turn: dict[str, Any],
        data: dict[str, Any],
        now: int,
    ) -> dict[str, Any]:
        if data.get("session_id") != session_id:
            return _error("POLICY_INVALID", "subseal session does not match")
        claims_allowed, err = _validate_biscuit_claims(
            data["claims"], session_id
        )
        if err is not None:
            return err
        assert claims_allowed is not None
        try:
            expected_pub = biscuit_policy.root_public_key_hex(
                unlocked.k_master
            )
        except Exception:
            return _error("POLICY_INVALID", "cannot verify subseal identity")
        if data["public_key_hex"].lower() != expected_pub.lower():
            return _error(
                "POLICY_INVALID", "subseal public key does not match"
            )
        try:
            verified = biscuit_policy.verify_subseal(
                data["token_b64"],
                expected_pub,
                session_id=session_id,
                requested_compartments=claims_allowed,
                now_utc=now,
                turn=turn_index,
            )
        except biscuit_policy.PolicyValidationError as exc:
            lowered = str(exc).lower()
            if "expired" in lowered:
                return _error("SEAL_EXPIRED", "seal has expired")
            if "turn exceeds" in lowered or "turn limit" in lowered:
                return _error("TURN_CAP_EXCEEDED", "seal turn limit reached")
            return _error(
                "POLICY_INVALID",
                "subseal token is invalid or not authorized",
            )
        except Exception:
            return _error(
                "POLICY_INVALID",
                "subseal token is invalid or not authorized",
            )
        seal_id = data["seal_id"]
        if verified.jti != seal_id or verified.session_id != session_id:
            return _error("POLICY_INVALID", "subseal identity does not match")
        claims_set = set(claims_allowed)
        authorized = [
            comp
            for comp in verified.allowed_compartments
            if comp in claims_set
        ]
        if not authorized:
            return _error(
                "POLICY_INVALID",
                "subseal does not authorize any compartment",
            )
        try:
            with Ledger(ledger_abs, now_utc=now) as ledger:
                ledger.authorize_turn(
                    seal_id,
                    turn_index=turn_index,
                    requested_compartments=authorized,
                    now_utc=now,
                )
        except LedgerError as exc:
            return _ledger_error(exc)
        except ValueError:
            return _error("INVALID_ARGUMENT", "invalid argument")
        wrapped, err = _render_open_compartments(
            k_master=unlocked.k_master,
            session_id=session_id,
            turn_index=turn_index,
            turn=turn,
            requested=authorized,
        )
        if err is not None:
            return err
        assert wrapped is not None
        extra: dict[str, Any] = {}
        if verified.attenuated_jti is not None:
            extra["attenuated_jti"] = verified.attenuated_jti
        return _render_success(
            session_id=session_id,
            turn_index=turn_index,
            seal_id=seal_id,
            sym_sha256=turn["sym_sha256"],
            compartments=wrapped,
            now=now,
            extra=extra,
        )

    def _render_offline_bundle(
        *,
        unlocked: Any,
        session_id: str,
        turn_index: int,
        turn: dict[str, Any],
        data: dict[str, Any],
        now: int,
    ) -> dict[str, Any]:
        if data.get("session_id") != session_id:
            return _error("POLICY_INVALID", "subseal session does not match")
        claims = data["claims"]
        if not isinstance(claims, dict):
            return _error("POLICY_INVALID", "subseal claims are invalid")
        try:
            expected_pub = biscuit_policy.root_public_key_hex(
                unlocked.k_master
            )
        except Exception:
            return _error("POLICY_INVALID", "cannot verify subseal identity")
        if data["public_key_hex"].lower() != expected_pub.lower():
            return _error(
                "POLICY_INVALID", "subseal public key does not match"
            )
        try:
            bundle_obj = biscuit_policy.verify_offline_bundle(
                data["bundle"], public_key_hex=expected_pub
            )
        except Exception:
            return _error("POLICY_INVALID", "offline bundle is invalid")
        if bundle_obj.session_id != session_id:
            return _error(
                "POLICY_INVALID", "offline bundle session does not match"
            )
        if data["public_key_hex"].lower() != bundle_obj.public_key_hex.lower():
            return _error(
                "POLICY_INVALID", "offline bundle public key does not match"
            )
        bundle_allowed = list(bundle_obj.allowed_compartments)
        if any(comp in SENSITIVE_COMPARTMENTS for comp in bundle_allowed):
            return _error(
                "SENSITIVE_COMPARTMENT_FORBIDDEN",
                "sensitive compartments are not allowed in offline bundles",
            )
        claims_allowed, err = _normalize_compartment_list(
            claims.get("allowed_compartments")
        )
        if err is not None or set(claims_allowed or []) != set(bundle_allowed):
            return _error("POLICY_INVALID", "subseal claims are invalid")
        if claims.get("session_id") != session_id:
            return _error("POLICY_INVALID", "subseal claims are invalid")
        claims_turns = claims.get("turns")
        if (
            not isinstance(claims_turns, list)
            or any(
                not _is_exact_int(item) or item < 1 for item in claims_turns
            )
            or list(claims_turns) != list(bundle_obj.turns)
        ):
            return _error("POLICY_INVALID", "subseal claims are invalid")
        claims_exp = claims.get("exp_utc")
        if not _is_exact_int(claims_exp) or claims_exp != bundle_obj.exp_utc:
            return _error("POLICY_INVALID", "subseal claims are invalid")
        claims_max = claims.get("max_turns")
        if not _is_exact_int(claims_max) or claims_max < 1:
            return _error("POLICY_INVALID", "subseal claims are invalid")
        for key in ("jti", "seal_id"):
            if key in claims and claims[key] != data["seal_id"]:
                return _error("POLICY_INVALID", "subseal claims are invalid")
        if turn_index not in bundle_obj.turns:
            return _error(
                "TURN_NOT_ALLOWED",
                "turn is not included in this offline bundle",
            )
        seal_id = data["seal_id"]
        try:
            with Ledger(ledger_abs, now_utc=now) as ledger:
                ledger.authorize_turn(
                    seal_id,
                    turn_index=turn_index,
                    requested_compartments=bundle_allowed,
                    now_utc=now,
                )
        except LedgerError as exc:
            return _ledger_error(exc)
        except ValueError:
            return _error("INVALID_ARGUMENT", "invalid argument")
        present = [
            comp for comp in bundle_allowed if comp in turn["compartments"]
        ]
        wrapped: dict[str, str] = {}
        for comp in present:
            try:
                raw_key = biscuit_policy.get_offline_key(
                    bundle_obj,
                    turn=turn_index,
                    compartment=comp,
                    now_utc=now,
                )
            except biscuit_policy.OfflineBundleError:
                return _error(
                    "POLICY_INVALID", "offline bundle key is not available"
                )
            try:
                envelope = turn["compartments"][comp]
                nonce = _b64decode_strict(envelope["nonce"], "nonce")
                ciphertext = _b64decode_strict(envelope["ct"], "ct")
                if len(nonce) != keytree.NONCE_BYTES or len(
                    ciphertext
                ) < keytree.TAG_BYTES:
                    raise ValueError("invalid compartment envelope")
                aad = keytree.canonical_aad(
                    v=keytree.AAD_VERSION,
                    sid=session_id,
                    turn=turn_index,
                    comp=comp,
                    sym_sha256=turn["sym_sha256"],
                )
                key_buf = bytearray(raw_key)
                try:
                    plaintext = AESGCM(bytes(key_buf)).decrypt(
                        nonce, ciphertext, aad
                    )
                finally:
                    _wipe(key_buf)
                text = plaintext.decode("utf-8")
                wrapped[comp] = anti_leak.wrap_untrusted_data(text)
            except (
                InvalidTag,
                ValueError,
                KeyError,
                TypeError,
                UnicodeDecodeError,
            ):
                return _error(
                    "DECRYPT_FAILED", "compartment authentication failed"
                )
            except anti_leak.LeakGuardError:
                return _error(
                    "WRAP_FAILED",
                    "unable to wrap untrusted compartment text",
                )
        return _render_success(
            session_id=session_id,
            turn_index=turn_index,
            seal_id=seal_id,
            sym_sha256=turn["sym_sha256"],
            compartments=wrapped,
            now=now,
        )

    def _codex_render_view(
        session_id: Any, turn_index: Any, subseal_ref: Any = None
    ) -> dict[str, Any]:
        now = _now_utc()
        unlocked = _get_unlocked(vault_abs, now)
        if unlocked is None:
            return _locked_response()
        err = _validate_session(unlocked, session_id)
        if err is not None:
            return err
        sid = session_id
        if not _is_exact_int(turn_index) or turn_index < 1:
            return _error(
                "INVALID_TURN_INDEX", "turn_index must be a positive integer"
            )
        try:
            turn = TurnStore(turns_abs).load_turn(sid, turn_index)
        except TurnNotFoundError:
            return _error("TURN_NOT_FOUND", "turn artifact not found")
        except TurnStoreFormatError:
            return _error("TURN_INVALID", "turn artifact is invalid")
        except TurnStoreError:
            return _error("TURN_STORE_ERROR", "failed to read turn artifact")
        if subseal_ref is None:
            return _render_master(
                unlocked=unlocked,
                session_id=sid,
                turn_index=turn_index,
                turn=turn,
                now=now,
            )
        data, err = _read_subseal_file(subseal_ref)
        if err is not None:
            return err
        assert data is not None
        if data["mode"] == "biscuit":
            return _render_biscuit(
                unlocked=unlocked,
                session_id=sid,
                turn_index=turn_index,
                turn=turn,
                data=data,
                now=now,
            )
        return _render_offline_bundle(
            unlocked=unlocked,
            session_id=sid,
            turn_index=turn_index,
            turn=turn,
            data=data,
            now=now,
        )

    def _codex_mint_subseal(
        session_id: Any,
        compartments: Any,
        ttl_minutes: Any,
        max_turns: Any,
        mode: Any = "biscuit",
    ) -> dict[str, Any]:
        now = _now_utc()
        unlocked = _get_unlocked(vault_abs, now)
        if unlocked is None:
            return _locked_response()
        err = _validate_session(unlocked, session_id)
        if err is not None:
            return err
        sid = session_id
        allowed, err = _normalize_compartment_list(compartments)
        if err is not None:
            return err
        assert allowed is not None
        if (
            not _is_exact_int(ttl_minutes)
            or ttl_minutes <= 0
            or ttl_minutes > MAX_SUBSEAL_TTL_MINUTES
        ):
            return _error(
                "INVALID_TTL",
                "ttl_minutes must be a positive integer up to 7 days",
            )
        if (
            not _is_exact_int(max_turns)
            or max_turns <= 0
            or max_turns > MAX_SUBSEAL_TURNS
        ):
            return _error(
                "INVALID_MAX_TURNS",
                "max_turns must be a positive integer up to 1000",
            )
        if not isinstance(mode, str) or mode not in (
            "biscuit",
            "offline_bundle",
        ):
            return _error(
                "INVALID_MODE", "mode must be 'biscuit' or 'offline_bundle'"
            )
        if mode == "offline_bundle" and any(
            comp in SENSITIVE_COMPARTMENTS for comp in allowed
        ):
            return _error(
                "SENSITIVE_COMPARTMENT_FORBIDDEN",
                "sensitive compartments are not allowed in offline bundles",
            )
        exp_utc = now + ttl_minutes * 60
        try:
            if mode == "biscuit":
                minted = biscuit_policy.mint_subseal(
                    unlocked.k_master,
                    session_id=sid,
                    allowed_compartments=allowed,
                    exp_utc=exp_utc,
                    max_turns=max_turns,
                )
                seal_id = minted.seal_id
                canonical_allowed = list(minted.claims.allowed_compartments)
                claims_dict: dict[str, Any] = {
                    "session_id": minted.claims.session_id,
                    "allowed_compartments": canonical_allowed,
                    "exp_utc": minted.claims.exp_utc,
                    "max_turns": minted.claims.max_turns,
                    "jti": minted.claims.jti,
                }
                record: dict[str, Any] = {
                    "version": SUBSEAL_FILE_VERSION,
                    "mode": "biscuit",
                    "seal_id": seal_id,
                    "session_id": sid,
                    "public_key_hex": minted.public_key_hex,
                    "token_b64": minted.token_b64,
                    "claims": claims_dict,
                    "created_utc": now,
                }
            else:
                turns = list(range(1, max_turns + 1))
                bundle = biscuit_policy.mint_offline_bundle(
                    unlocked.k_master,
                    session_id=sid,
                    allowed_compartments=allowed,
                    turns=turns,
                    exp_utc=exp_utc,
                    include_sensitive=False,
                )
                if not isinstance(bundle, dict):
                    raise biscuit_policy.OfflineBundleError(
                        "offline bundle mint failed"
                    )
                public_key_hex = bundle.get("public_key_hex")
                if (
                    not isinstance(public_key_hex, str)
                    or _HEX64_RE.fullmatch(public_key_hex) is None
                ):
                    public_key_hex = biscuit_policy.root_public_key_hex(
                        unlocked.k_master
                    )
                seal_id = "offline:" + secrets.token_hex(8)
                canonical_allowed = [
                    name
                    for name in keytree.COMPARTMENTS
                    if name in set(allowed)
                ]
                claims_dict = {
                    "session_id": sid,
                    "allowed_compartments": canonical_allowed,
                    "turns": turns,
                    "exp_utc": exp_utc,
                    "max_turns": max_turns,
                    "jti": seal_id,
                    "seal_id": seal_id,
                }
                record = {
                    "version": SUBSEAL_FILE_VERSION,
                    "mode": "offline_bundle",
                    "seal_id": seal_id,
                    "session_id": sid,
                    "public_key_hex": public_key_hex,
                    "bundle": bundle,
                    "claims": claims_dict,
                    "created_utc": now,
                }
        except Exception:
            return _error("POLICY_INVALID", "failed to mint subseal")
        destination = subseals_abs / _safe_subseal_filename(seal_id)
        if destination.exists():
            return _error("SUBSEAL_EXISTS", "subseal file already exists")
        try:
            _write_subseal_atomic(destination, record)
        except _SubsealWriteError:
            return _error("SUBSEAL_WRITE_ERROR", "cannot write subseal file")
        try:
            with Ledger(ledger_abs, now_utc=now) as ledger:
                ledger.register_seal(
                    seal_id=seal_id,
                    session_id=sid,
                    mode=mode,
                    allowed_compartments=canonical_allowed,
                    max_turns=max_turns,
                    exp_utc=exp_utc,
                    created_utc=now,
                    now_utc=now,
                )
        except (LedgerError, ValueError) as exc:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            if isinstance(exc, LedgerError):
                return _ledger_error(exc)
            return _error("LEDGER_ERROR", "failed to register subseal")
        return {
            "status": "OK",
            "seal_id": seal_id,
            "path": str(destination),
            "mode": mode,
            "session_id": sid,
            "allowed_compartments": canonical_allowed,
            "exp_utc": exp_utc,
            "max_turns": max_turns,
            "ttl_minutes": ttl_minutes,
            "created_utc": now,
        }

    def _codex_revoke_seal(seal_id: Any, reason: Any = "") -> dict[str, Any]:
        now = _now_utc()
        if not isinstance(seal_id, str) or not seal_id:
            return _error(
                "INVALID_SEAL_ID", "seal_id must be a non-empty string"
            )
        if not isinstance(reason, str):
            return _error("INVALID_ARGUMENT", "reason must be a string")
        try:
            with Ledger(ledger_abs, now_utc=now) as ledger:
                revoked_utc = ledger.revoke_seal(seal_id, reason, now_utc=now)
        except SealNotFoundError:
            return _error("SEAL_NOT_FOUND", "seal not found")
        except LedgerError as exc:
            return _ledger_error(exc)
        except ValueError:
            return _error("INVALID_ARGUMENT", "invalid argument")
        return {
            "status": "OK",
            "seal_id": seal_id,
            "revoked": True,
            "revoked_utc": revoked_utc,
        }

    @server.tool()
    def codex_status() -> dict:
        """Return lock state, remaining unlock TTL, session, compartments, and protocol version."""
        try:
            return _codex_status()
        except Exception as exc:
            LOGGER.error("codex_status internal failure: %s", type(exc).__name__)
            return _internal_error()

    @server.tool()
    def codex_seal_turn(
        session_id: str,
        symbolic_payload: str,
        compartments: dict[str, str],
    ) -> dict:
        """Validate a symbolic turn and seal authorized compartments into the local store."""
        try:
            return _codex_seal_turn(session_id, symbolic_payload, compartments)
        except Exception as exc:
            LOGGER.error(
                "codex_seal_turn internal failure: %s", type(exc).__name__
            )
            return _internal_error()

    @server.tool()
    def codex_render_view(
        session_id: str,
        turn_index: int,
        subseal_ref: str | None = None,
    ) -> dict:
        """Render authorized compartments for a sealed turn as wrapped untrusted data."""
        try:
            return _codex_render_view(session_id, turn_index, subseal_ref)
        except Exception as exc:
            LOGGER.error(
                "codex_render_view internal failure: %s", type(exc).__name__
            )
            return _internal_error()

    @server.tool()
    def codex_mint_subseal(
        session_id: str,
        compartments: list[str],
        ttl_minutes: int,
        max_turns: int,
        mode: str = "biscuit",
    ) -> dict:
        """Mint an attenuated sub-seal file and return only non-secret receipt metadata."""
        try:
            return _codex_mint_subseal(
                session_id, compartments, ttl_minutes, max_turns, mode
            )
        except Exception as exc:
            LOGGER.error(
                "codex_mint_subseal internal failure: %s", type(exc).__name__
            )
            return _internal_error()

    @server.tool()
    def codex_revoke_seal(seal_id: str, reason: str = "") -> dict:
        """Atomically revoke a seal in the local ledger (works while locked)."""
        try:
            return _codex_revoke_seal(seal_id, reason)
        except Exception as exc:
            LOGGER.error(
                "codex_revoke_seal internal failure: %s", type(exc).__name__
            )
            return _internal_error()

    server._onyx_paths = {  # type: ignore[attr-defined]
        "vault": str(vault_abs),
        "ledger": str(ledger_abs),
        "turn_dir": str(turns_abs),
        "subseal_dir": str(subseals_abs),
    }
    return server


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="onyx-mcp",
        description="Onyx v1.0 local MCP stdio front door.",
    )
    parser.add_argument("--vault", default=None)
    parser.add_argument("--ledger", default=None)
    parser.add_argument("--turn-dir", default=None)
    parser.add_argument("--subseal-dir", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the Onyx MCP server over the local stdio transport."""

    try:
        args = _build_parser().parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if isinstance(code, int):
            return code
        return 1
    try:
        server = create_server(
            vault_path=args.vault,
            ledger_path=args.ledger,
            turn_dir=args.turn_dir,
            subseal_dir=args.subseal_dir,
        )
        server.run(transport="stdio")
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        LOGGER.error("server terminated with error: %s", type(exc).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
