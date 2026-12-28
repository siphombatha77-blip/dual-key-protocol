"""Onyx Phase 1 operator CLI (local-first, fail-closed)."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

import sealing
from onyx import __version__
from onyx.crypto import biscuit_policy, recovery, vault
from onyx.crypto.keytree import COMPARTMENTS
from onyx.mcp_server import installer, keyring_bridge
from onyx.state.ledger import Ledger, LedgerError, SealNotFoundError

DEFAULT_VAULT = "aegis_master.sealed.json"
DEFAULT_MAX_TURNS = 200
DEFAULT_VALID_DAYS = 365

SUBSEAL_FILE_VERSION = 1
MAX_SUBSEAL_TTL_MINUTES = 7 * 24 * 60
MAX_SUBSEAL_TURNS = 1000
SENSITIVE_COMPARTMENTS = tuple(
    getattr(
        biscuit_policy,
        "SENSITIVE_COMPARTMENTS",
        ("full_reasoning", "raw_pii_vault"),
    )
)
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.-]")
_HEX64_RE = re.compile(r"[0-9a-fA-F]{64}")

_ONSETS = (
    "b", "br", "c", "ch", "d", "dr", "f", "fl", "g", "gl", "h", "j", "k",
    "kr", "l", "m", "n", "p", "pl", "pr", "r", "s", "sh", "st", "t", "tr",
    "v", "w", "z",
)
_VOWELS = ("a", "e", "i", "o", "u", "ai", "ea", "oo")
_CODAS = (
    "b", "d", "f", "g", "k", "l", "m", "n", "p", "r", "s", "t", "v", "x",
    "z", "ch", "nd", "ng", "nt", "rd", "rk", "sh", "st", "th", "ld", "lm",
    "mp",
)


class CliError(Exception):
    """Non-secret operator CLI failure."""


class CliTtyError(CliError):
    """A local interactive TTY was required but unavailable."""


def estimate_memorable_passphrase_entropy_bits(token_count: int) -> float:
    syllables = len(_ONSETS) * len(_VOWELS) * len(_CODAS)
    per_token = 2 * math.log2(syllables)
    return float(token_count) * per_token


def _syllable() -> str:
    return (
        secrets.choice(_ONSETS)
        + secrets.choice(_VOWELS)
        + secrets.choice(_CODAS)
    )


def _token() -> str:
    return _syllable() + _syllable()


def generate_memorable_passphrase() -> str:
    token_count = 4 + secrets.randbelow(2)
    tokens: list[str] = []
    seen: set[str] = set()
    while len(tokens) < token_count:
        candidate = _token()
        if candidate in seen:
            continue
        seen.add(candidate)
        tokens.append(candidate)
    return " ".join(tokens)


def format_passphrase_confirmation_box(
    passphrase: str, *, source: str = "generated"
) -> str:
    if not isinstance(passphrase, str) or not passphrase:
        raise ValueError("passphrase must be a non-empty string")
    if "\n" in passphrase or "\r" in passphrase:
        raise ValueError(
            "passphrase must not contain newline or carriage return characters"
        )
    source_text = source if isinstance(source, str) and source else "unknown"
    content = [
        "ONYX LOCAL TERMINAL CONFIRMATION BOX",
        f"Source: {source_text}",
        "LOCAL TERMINAL ONLY: never copy into chat, MCP, logs, files, or telemetry.",
    ]
    if source == "generated":
        content.extend(["", f"Passphrase: {passphrase}"])
    content.append(f"Character count: {len(passphrase)}")
    if passphrase != passphrase.strip():
        content.append(
            "WARNING: leading/trailing whitespace detected -- PRESERVE EXACTLY "
            "(including every space)."
        )
    inner = max(len(line) for line in content)
    border = "+" + "-" * (inner + 2) + "+"
    lines = [border]
    for line in content:
        lines.append("| " + line.ljust(inner) + " |")
    lines.append(border)
    return "\x1b[1m" + "\n".join(lines) + "\x1b[0m"


def print_passphrase_confirmation_box(
    passphrase: str, *, source: str = "generated", stream=None
) -> None:
    stream_obj = sys.stdout if stream is None else stream
    if not _is_tty(stream_obj):
        raise CliTtyError(
            "refusing to display passphrase confirmation box to non-TTY/piped "
            "output; run in a local interactive terminal"
        )
    box = format_passphrase_confirmation_box(passphrase, source=source)
    stream_obj.write(box + "\n")
    flush = getattr(stream_obj, "flush", None)
    if callable(flush):
        try:
            flush()
        except Exception:
            pass


def _is_tty(stream) -> bool:
    try:
        isatty = getattr(stream, "isatty", None)
        if not callable(isatty):
            return False
        return bool(isatty())
    except Exception:
        return False


def _stdin_is_tty() -> bool:
    return _is_tty(sys.stdin)


def _stdout_is_tty() -> bool:
    return _is_tty(sys.stdout)


def _read_password_file(path) -> str:
    return sealing.resolve_password(password_file=path, allow_prompt=False)


def _require_stdin_tty(message: str) -> None:
    if not _stdin_is_tty():
        raise CliTtyError(message)


def _require_stdout_tty(message: str) -> None:
    if not _stdout_is_tty():
        raise CliTtyError(message)


def _prompt_secret(prompt: str, confirm_prompt: str | None = None) -> str:
    _require_stdin_tty(
        "interactive passphrase entry requires a local TTY; use a password "
        "file or --generate-passphrase on a local TTY"
    )
    first = getpass.getpass(prompt)
    if confirm_prompt is not None:
        second = getpass.getpass(confirm_prompt)
        if first != second:
            raise CliError("passphrases do not match")
    if not isinstance(first, str) or not first:
        raise CliError("a non-empty passphrase is required")
    return first


def acquire_existing_passphrase(password_file=None, *, label: str = "Passphrase") -> str:
    if password_file is not None:
        return _read_password_file(password_file)
    _require_stdin_tty(
        "non-interactive input: provide a password file for the existing "
        "passphrase"
    )
    return _prompt_secret(f"{label}: ")


def acquire_new_passphrase(
    *,
    password_file=None,
    generate_passphrase: bool = False,
    file_flag_name: str = "--password-file",
) -> tuple[str, str]:
    if password_file is not None:
        return _read_password_file(password_file), "password-file"
    if generate_passphrase:
        _require_stdout_tty(
            "generated passphrase requires a local interactive TTY to reveal "
            "it; refusing non-TTY/piped output"
        )
        return generate_memorable_passphrase(), "generated"
    _require_stdin_tty(
        "non-interactive input: provide "
        f"{file_flag_name} or use --generate-passphrase on a local TTY"
    )
    choice = input(
        "Passphrase: press Enter to generate a memorable passphrase, or type "
        "'manual' to enter your own: "
    )
    normalized = choice.strip().lower() if isinstance(choice, str) else ""
    if normalized in ("", "g", "generate", "generated", "y", "yes"):
        _require_stdout_tty(
            "generated passphrase requires a local interactive TTY to reveal "
            "it; refusing non-TTY/piped output"
        )
        return generate_memorable_passphrase(), "generated"
    if normalized in ("m", "manual", "n", "no"):
        return _prompt_secret("Passphrase: ", "Confirm passphrase: "), "interactive"
    raise CliError(
        "unrecognized passphrase choice; leave blank to generate or type 'manual'"
    )


def _show_confirmation_box(passphrase: str, source: str) -> None:
    if _stdout_is_tty():
        print_passphrase_confirmation_box(passphrase, source=source)
        return
    if source == "generated":
        raise CliTtyError(
            "generated passphrase requires a local interactive TTY to reveal "
            "it; refusing non-TTY/piped output"
        )


def _default_ledger(vault_path: str) -> str:
    return f"{vault_path}.ledger.sqlite3"


def _format_utc(epoch: int) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _register_master_seal(
    ledger_path: str,
    sid: str,
    *,
    max_turns: int,
    valid_days: int,
) -> tuple[str, int]:
    now = int(time.time())
    exp_utc = now + int(valid_days) * 86400
    seal_id = f"master:{sid}"
    with Ledger(ledger_path, now_utc=now) as ledger:
        ledger.register_seal(
            seal_id,
            sid,
            "master",
            COMPARTMENTS,
            int(max_turns),
            exp_utc,
            created_utc=now,
            now_utc=now,
        )
    return seal_id, exp_utc


def _emit_recovery_cards(k_master_buffer: bytearray, sid: str) -> None:
    recovery.require_local_tty()
    cards = recovery.split_master_key(k_master_buffer, vault_id=sid)
    recovery.print_recovery_cards(cards)


def _confirm_recovery_choice(recovery_flag: bool | None) -> bool:
    if recovery_flag is False:
        return False
    if recovery_flag is True:
        recovery.require_local_tty()
        return True
    if not (_stdin_is_tty() and _stdout_is_tty()):
        return False
    answer = input("Create local recovery cards now? [Y/n]: ")
    normalized = answer.strip().lower() if isinstance(answer, str) else ""
    return normalized in ("", "y", "yes")


def _print_master_summary(
    *,
    label: str,
    vault_path: str,
    ledger_path: str,
    sid: str,
    seal_id: str,
    exp_utc: int,
    max_turns: int,
) -> None:
    print(f"{label}: {vault_path}")
    print(f"Ledger: {ledger_path}")
    print(f"Session ID: {sid}")
    print(f"Master seal ID: {seal_id}")
    print(f"Expires (UTC): {_format_utc(exp_utc)}")
    print(f"Max turns: {int(max_turns)}")


def _cmd_init(args: argparse.Namespace) -> None:
    if args.recovery is True:
        recovery.require_local_tty()
    passphrase, source = acquire_new_passphrase(
        password_file=args.password_file,
        generate_passphrase=args.generate_passphrase,
        file_flag_name="--password-file",
    )
    ledger_path = args.ledger if args.ledger is not None else _default_ledger(args.vault)
    km_buf: bytearray | None = None
    try:
        contents = vault.create_vault(args.vault, passphrase)
        km_buf = bytearray(contents.k_master)
        _show_confirmation_box(passphrase, source)
        seal_id, exp_utc = _register_master_seal(
            ledger_path,
            contents.sid,
            max_turns=args.max_turns,
            valid_days=args.valid_days,
        )
        if _confirm_recovery_choice(args.recovery):
            _emit_recovery_cards(km_buf, contents.sid)
        _print_master_summary(
            label="Vault created",
            vault_path=args.vault,
            ledger_path=ledger_path,
            sid=contents.sid,
            seal_id=seal_id,
            exp_utc=exp_utc,
            max_turns=args.max_turns,
        )
    finally:
        recovery.wipe_buffer(km_buf)


def _cmd_reseal(args: argparse.Namespace) -> None:
    old_passphrase = acquire_existing_passphrase(
        args.old_password_file, label="Current passphrase"
    )
    contents = vault.open_vault(args.vault, old_passphrase)
    new_passphrase, source = acquire_new_passphrase(
        password_file=args.new_password_file,
        generate_passphrase=args.generate_passphrase,
        file_flag_name="--new-password-file",
    )
    km_buf: bytearray | None = None
    try:
        km_buf = bytearray(contents.k_master)
        vault.write_vault(args.vault, contents, new_passphrase)
        _show_confirmation_box(new_passphrase, source)
        print(f"Vault resealed: {args.vault}")
        print(f"Session ID: {contents.sid}")
        print(f"Master seal ID: master:{contents.sid}")
    finally:
        recovery.wipe_buffer(km_buf)


def _cmd_rotate(args: argparse.Namespace) -> None:
    if args.recovery:
        recovery.require_local_tty()
    old_passphrase = acquire_existing_passphrase(
        args.old_password_file, label="Current passphrase"
    )
    contents = vault.open_vault(args.vault, old_passphrase)
    new_passphrase, source = acquire_new_passphrase(
        password_file=args.new_password_file,
        generate_passphrase=args.generate_passphrase,
        file_flag_name="--new-password-file",
    )
    km_buf: bytearray | None = None
    try:
        km_buf = bytearray(contents.k_master)
        vault.write_vault(args.vault, contents, new_passphrase)
        _show_confirmation_box(new_passphrase, source)
        if args.recovery:
            _emit_recovery_cards(km_buf, contents.sid)
        print(f"Vault rotated: {args.vault}")
        print(f"Session ID: {contents.sid}")
        print(f"Master seal ID: master:{contents.sid}")
        print("Note: existing recovery cards still correspond to the same K_master.")
    finally:
        recovery.wipe_buffer(km_buf)


def _cmd_migrate_legacy(args: argparse.Namespace) -> None:
    fallback_file = args.password_file
    old_file = args.old_password_file if args.old_password_file is not None else fallback_file
    if old_file is not None:
        old_passphrase = _read_password_file(old_file)
    else:
        _require_stdin_tty(
            "non-interactive input: provide --old-password-file or --password-file"
        )
        old_passphrase = _prompt_secret("Legacy passphrase: ")
    rotated = False
    if args.new_password_file is not None:
        new_passphrase = _read_password_file(args.new_password_file)
        rotated = True
    elif fallback_file is not None:
        new_passphrase = old_passphrase
    elif _stdin_is_tty():
        entered = getpass.getpass(
            "New v2 passphrase (leave blank to keep the legacy passphrase): "
        )
        if entered:
            confirm = getpass.getpass("Confirm new v2 passphrase: ")
            if entered != confirm:
                raise CliError("passphrases do not match")
            new_passphrase = entered
            rotated = True
        else:
            new_passphrase = old_passphrase
    else:
        new_passphrase = old_passphrase
    result = vault.migrate_legacy_v1_file(
        args.source,
        args.dest,
        old_passphrase,
        new_passphrase=new_passphrase if rotated else None,
    )
    print(f"Migrated legacy v1 envelope: {result['source']} -> {result['dest']}")
    print(
        f"Legacy scheme: {result['legacy_scheme']} "
        f"(version {result['legacy_version']})"
    )
    print(f"Payload bytes: {result['payload_length']}")
    print(f"Passphrase rotated: {'yes' if result['passphrase_rotated'] else 'no'}")


def _cmd_recovery_split(args: argparse.Namespace) -> None:
    recovery.require_local_tty()
    password = acquire_existing_passphrase(
        args.password_file, label="Vault passphrase"
    )
    contents = vault.open_vault(args.vault, password)
    km_buf: bytearray | None = None
    try:
        km_buf = bytearray(contents.k_master)
        cards = recovery.split_master_key(km_buf, vault_id=contents.sid)
        recovery.print_recovery_cards(cards)
    finally:
        recovery.wipe_buffer(km_buf)


def _cmd_recovery_restore(args: argparse.Namespace) -> None:
    _require_stdin_tty(
        "recovery restore requires a local interactive TTY on stdin for "
        "mnemonic entry"
    )
    mnemonics: list[str] = []
    km_buf: bytearray | None = None
    try:
        first = input("Recovery share 1 mnemonic: ")
        second = input("Recovery share 2 mnemonic: ")
        third = input(
            "Recovery share 3 mnemonic (optional, press Enter to skip): "
        )
        mnemonics.append(first)
        mnemonics.append(second)
        if isinstance(third, str) and third.strip():
            mnemonics.append(third)
        restored = recovery.restore_master_key(mnemonics)
        km_buf = bytearray(restored)
        source_sid = (
            vault.read_vault_sid(args.source_vault)
            if args.source_vault is not None
            else None
        )
        new_passphrase, source = acquire_new_passphrase(
            password_file=args.new_password_file,
            generate_passphrase=args.generate_passphrase,
            file_flag_name="--new-password-file",
        )
        contents = vault.create_vault(
            args.out_vault,
            new_passphrase,
            k_master=bytes(km_buf),
            sid=source_sid,
        )
        _show_confirmation_box(new_passphrase, source)
        ledger_path = (
            args.ledger
            if args.ledger is not None
            else _default_ledger(args.out_vault)
        )
        seal_id, exp_utc = _register_master_seal(
            ledger_path,
            contents.sid,
            max_turns=DEFAULT_MAX_TURNS,
            valid_days=DEFAULT_VALID_DAYS,
        )
        _print_master_summary(
            label="Vault restored",
            vault_path=args.out_vault,
            ledger_path=ledger_path,
            sid=contents.sid,
            seal_id=seal_id,
            exp_utc=exp_utc,
            max_turns=DEFAULT_MAX_TURNS,
        )
    finally:
        recovery.wipe_buffer(km_buf)
        mnemonics.clear()





def _cmd_unlock(args: argparse.Namespace) -> None:
    ttl_seconds = keyring_bridge.parse_ttl_seconds(args.ttl)
    passphrase = acquire_existing_passphrase(
        args.password_file, label="Vault passphrase"
    )
    result = keyring_bridge.create_unlock_session(
        args.vault, passphrase, ttl_seconds=ttl_seconds
    )
    print(f"State: {result['state']}")
    print(f"Vault: {result['vault']}")
    print(f"Session ID: {result['sid']}")
    print(f"Expires (UTC): {_format_utc(int(result['expires_utc']))}")
    print(f"TTL seconds: {int(result['ttl_seconds'])}")
    print(f"Unlock cache: {result['cache_path']}")


def _cmd_lock(args: argparse.Namespace) -> None:
    result = keyring_bridge.clear_unlock_session(args.vault)
    print(f"State: {result.get('state', keyring_bridge.LOCKED_OUT_OF_BAND)}")
    print(f"Vault: {result.get('vault') or args.vault}")
    removed = "yes" if result.get("cache_removed") else "no"
    print(f"Unlock cache removed: {removed}")


def _cmd_status(args: argparse.Namespace) -> None:
    status = keyring_bridge.get_lock_status(args.vault)
    if args.json:
        print(json.dumps(status, ensure_ascii=False, sort_keys=True, indent=2))
        return
    print(f"State: {status.get('state')}")
    print(f"Vault: {status.get('vault', args.vault)}")
    if status.get("sid") is not None:
        print(f"Session ID: {status.get('sid')}")
    expires = status.get("expires_utc")
    if expires is not None:
        print(f"Expires (UTC): {_format_utc(int(expires))}")
    remaining = status.get("remaining_seconds")
    if remaining is not None:
        print(f"Remaining seconds: {int(remaining)}")
    message = status.get("message")
    if message:
        print(f"Message: {message}")
    print(
        "Credentials: out-of-band keyring handle only; passphrases are never "
        "accepted in chat."
    )


def _parse_compartment_csv(value: str) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        raise CliError("compartments must be a non-empty comma-separated list")
    parts = [part.strip() for part in value.split(",")]
    if any(not part for part in parts):
        raise CliError("compartments must not contain empty entries")
    seen: set[str] = set()
    for name in parts:
        if name not in COMPARTMENTS:
            raise CliError(f"unknown compartment: {name}")
        if name in seen:
            raise CliError("compartments must not contain duplicates")
        seen.add(name)
    return [name for name in COMPARTMENTS if name in seen]


def _validate_lens_request(
    compartments: str, ttl_minutes: int, max_turns: int, mode: str
) -> list[str]:
    allowed = _parse_compartment_csv(compartments)
    if (
        isinstance(ttl_minutes, bool)
        or not isinstance(ttl_minutes, int)
        or ttl_minutes <= 0
    ):
        raise CliError("ttl_minutes must be a positive integer")
    if ttl_minutes > MAX_SUBSEAL_TTL_MINUTES:
        raise CliError(
            f"ttl_minutes must not exceed {MAX_SUBSEAL_TTL_MINUTES}"
        )
    if (
        isinstance(max_turns, bool)
        or not isinstance(max_turns, int)
        or max_turns <= 0
    ):
        raise CliError("max_turns must be a positive integer")
    if max_turns > MAX_SUBSEAL_TURNS:
        raise CliError(f"max_turns must not exceed {MAX_SUBSEAL_TURNS}")
    if not isinstance(mode, str) or mode not in ("biscuit", "offline_bundle"):
        raise CliError("mode must be 'biscuit' or 'offline_bundle'")
    if mode == "offline_bundle":
        sensitive = [
            name for name in allowed if name in SENSITIVE_COMPARTMENTS
        ]
        if sensitive:
            raise CliError(
                "sensitive compartments are forbidden in offline_bundle mode: "
                + ", ".join(sensitive)
            )
    return allowed


def _require_vault_sid(vault_path: str) -> str:
    path = Path(vault_path)
    if not path.exists():
        raise CliError(f"vault not found: {vault_path}")
    if not path.is_file():
        raise CliError(f"vault path is not a file: {vault_path}")
    return vault.read_vault_sid(vault_path)


def _cmd_lens_preview(args: argparse.Namespace) -> None:
    allowed = _validate_lens_request(
        args.compartments, args.ttl_minutes, args.max_turns, args.mode
    )
    sid = _require_vault_sid(args.vault)
    now = int(time.time())
    exp_utc = now + int(args.ttl_minutes) * 60
    withheld = [name for name in COMPARTMENTS if name not in set(allowed)]
    if args.mode == "biscuit":
        enforcement = (
            "gatekeeper-enforced expiry, turn cap, and revocation; signed "
            "token contains no raw keys"
        )
        expiry_enforcement = "gatekeeper-enforced"
        turn_cap_enforcement = "gatekeeper-enforced"
        revocation = "gatekeeper-enforced (online SQLite ledger)"
        key_semantics = (
            "Ed25519-signed Biscuit policy token; no raw compartment keys"
        )
        warnings: list[str] = []
        sensitive = [name for name in allowed if name in SENSITIVE_COMPARTMENTS]
        if sensitive:
            warnings.append(
                "includes sensitive compartments: " + ", ".join(sensitive)
            )
    else:
        enforcement = (
            "offline keys for allowed compartments/turns; expiry and turn caps "
            "are advisory only; no online revocation; sensitive compartments "
            "(full_reasoning, raw_pii_vault) forbidden"
        )
        expiry_enforcement = "advisory only"
        turn_cap_enforcement = "advisory only"
        revocation = "none (offline bundles cannot be revoked online)"
        key_semantics = (
            "signed offline view-key bundle with derived per-turn compartment "
            "keys for allowed compartments and turns"
        )
        warnings = [
            "offline bundle expiry and turn caps are advisory only",
            "offline bundles cannot be revoked online; recipients can copy "
            "decrypted plaintext",
            "sensitive compartments (full_reasoning, raw_pii_vault) are "
            "forbidden in offline bundles",
        ]
    report = {
        "vault": str(args.vault),
        "session_id": sid,
        "compartments": allowed,
        "withheld": withheld,
        "ttl_minutes": int(args.ttl_minutes),
        "expires_utc": exp_utc,
        "expires_utc_iso": _format_utc(exp_utc),
        "max_turns": int(args.max_turns),
        "mode": args.mode,
        "enforcement": enforcement,
        "expiry_enforcement": expiry_enforcement,
        "turn_cap_enforcement": turn_cap_enforcement,
        "revocation": revocation,
        "key_semantics": key_semantics,
        "warnings": warnings,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
        return
    print("Lens blast-radius preview")
    print(f"Vault: {args.vault}")
    print(f"Session ID: {sid}")
    print(f"Mode: {args.mode}")
    print(f"Compartments: {', '.join(allowed)}")
    withheld_text = ", ".join(withheld) if withheld else "(none)"
    print(f"Withheld compartments: {withheld_text}")
    print(f"Estimated expiry (UTC): {_format_utc(exp_utc)}")
    print(f"TTL minutes: {int(args.ttl_minutes)}")
    print(f"Max turns: {int(args.max_turns)}")
    print(f"Enforcement: {enforcement}")
    print(f"Revocation: {revocation}")
    print(f"Token/keys: {key_semantics}")
    if warnings:
        print("Warnings:")
        for warning in warnings:
            print(f"- {warning}")
    else:
        print("Warnings: none")


def _resolve_lens_master(
    vault_path: str, sid: str, password_file
) -> bytearray:
    unlocked = None
    try:
        unlocked = keyring_bridge.load_unlocked_master(vault_path)
    except Exception:
        unlocked = None
    if unlocked is not None:
        try:
            unlocked_sid = unlocked.sid
            unlocked_key = unlocked.k_master
        except Exception:
            unlocked_sid = None
            unlocked_key = None
        if (
            unlocked_sid == sid
            and isinstance(unlocked_key, (bytes, bytearray))
            and len(unlocked_key) == 32
        ):
            return bytearray(unlocked_key)
    passphrase = acquire_existing_passphrase(
        password_file, label="Vault passphrase"
    )
    contents = vault.open_vault(vault_path, passphrase)
    if contents.sid != sid:
        raise CliError("vault session ID does not match the sealed payload")
    return bytearray(contents.k_master)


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


def _write_subseal_atomic(destination: Path, record: dict) -> None:
    if destination.exists():
        raise CliError("subseal file already exists")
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
            raise CliError("subseal file already exists")
        os.replace(tmp_path, destination)
        tmp_path = None
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
    except CliError:
        raise
    except OSError:
        raise CliError("cannot write subseal file") from None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _cmd_lens_mint(args: argparse.Namespace) -> None:
    allowed = _validate_lens_request(
        args.compartments, args.ttl_minutes, args.max_turns, args.mode
    )
    sid = _require_vault_sid(args.vault)
    if args.out_dir is not None:
        out_dir = Path(args.out_dir)
    else:
        out_dir = Path(f"{args.vault}.lenses")
    out_dir = out_dir.expanduser().resolve(strict=False)
    ledger_path = (
        args.ledger if args.ledger is not None else _default_ledger(args.vault)
    )
    now = int(time.time())
    exp_utc = now + int(args.ttl_minutes) * 60
    km_buf: bytearray | None = None
    try:
        km_buf = _resolve_lens_master(args.vault, sid, args.password_file)
        if args.mode == "biscuit":
            try:
                minted = biscuit_policy.mint_subseal(
                    km_buf,
                    session_id=sid,
                    allowed_compartments=allowed,
                    exp_utc=exp_utc,
                    max_turns=int(args.max_turns),
                )
            except biscuit_policy.PolicyError:
                raise CliError("failed to mint biscuit lens") from None
            seal_id = minted.seal_id
            canonical_allowed = list(minted.claims.allowed_compartments)
            claims_dict = {
                "session_id": minted.claims.session_id,
                "allowed_compartments": canonical_allowed,
                "exp_utc": minted.claims.exp_utc,
                "max_turns": minted.claims.max_turns,
                "jti": minted.claims.jti,
            }
            record = {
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
            turns = list(range(1, int(args.max_turns) + 1))
            try:
                bundle = biscuit_policy.mint_offline_bundle(
                    km_buf,
                    session_id=sid,
                    allowed_compartments=allowed,
                    turns=turns,
                    exp_utc=exp_utc,
                    include_sensitive=False,
                )
            except biscuit_policy.PolicyError:
                raise CliError("failed to mint offline bundle lens") from None
            if not isinstance(bundle, dict):
                raise CliError("failed to mint offline bundle lens")
            public_key_hex = bundle.get("public_key_hex")
            if (
                not isinstance(public_key_hex, str)
                or _HEX64_RE.fullmatch(public_key_hex) is None
            ):
                public_key_hex = biscuit_policy.root_public_key_hex(km_buf)
            seal_id = "offline:" + secrets.token_hex(8)
            canonical_allowed = [
                name for name in COMPARTMENTS if name in set(allowed)
            ]
            claims_dict = {
                "session_id": sid,
                "allowed_compartments": canonical_allowed,
                "turns": turns,
                "exp_utc": exp_utc,
                "max_turns": int(args.max_turns),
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
        destination = out_dir / _safe_subseal_filename(seal_id)
        _write_subseal_atomic(destination, record)
        try:
            with Ledger(ledger_path, now_utc=now) as ledger:
                ledger.register_seal(
                    seal_id=seal_id,
                    session_id=sid,
                    mode=args.mode,
                    allowed_compartments=canonical_allowed,
                    max_turns=int(args.max_turns),
                    exp_utc=exp_utc,
                    created_utc=now,
                    now_utc=now,
                )
        except Exception:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            raise CliError("failed to register lens in ledger") from None
    finally:
        recovery.wipe_buffer(km_buf)
    print("Lens minted")
    print(f"Path: {destination}")
    print(f"Seal ID: {seal_id}")
    print(f"Mode: {args.mode}")
    print(f"Session ID: {sid}")
    print(f"Compartments: {', '.join(canonical_allowed)}")
    print(f"Expires (UTC): {_format_utc(exp_utc)}")
    print(f"Max turns: {int(args.max_turns)}")


def _cmd_revoke(args: argparse.Namespace) -> None:
    if not isinstance(args.seal_id, str) or not args.seal_id:
        raise CliError("seal_id must be a non-empty string")
    if args.ledger is not None:
        ledger_path = args.ledger
    elif args.vault is not None:
        ledger_path = _default_ledger(args.vault)
    else:
        ledger_path = _default_ledger(DEFAULT_VAULT)
    if not Path(ledger_path).exists():
        raise CliError(f"ledger not found: {ledger_path}")
    now = int(time.time())
    try:
        with Ledger(ledger_path, now_utc=now) as ledger:
            revoked_utc = ledger.revoke_seal(
                args.seal_id, args.reason, now_utc=now
            )
    except SealNotFoundError:
        raise CliError(f"seal not found: {args.seal_id}") from None
    print("Seal revoked")
    print(f"Seal ID: {args.seal_id}")
    print(f"Revoked (UTC): {_format_utc(revoked_utc)}")
    print(f"Ledger: {ledger_path}")
    if args.reason:
        print(f"Reason: {args.reason}")


def _cmd_mcp_install(args: argparse.Namespace) -> None:
    vault_path = args.vault if args.vault is not None else DEFAULT_VAULT
    ledger_path = (
        args.ledger
        if args.ledger is not None
        else _default_ledger(vault_path)
    )
    env = {
        "ONYX_VAULT": str(Path(vault_path).resolve()),
        "ONYX_LEDGER": str(Path(ledger_path).resolve()),
    }
    target = Path(args.target) if args.target is not None else None
    receipt = installer.install_client_config(
        client=args.client,
        target=target,
        scope=args.scope,
        env=env,
        dry_run=args.dry_run,
    )
    print(installer.format_install_summary(receipt))
    if args.client in ("claude", "antigravity"):
        command = installer.registration_command(args.client)
        print("Registration command: " + " ".join(command))


def _doctor_result(name: str, status: str, message: str) -> dict:
    return {"name": name, "status": status, "message": message}


def _run_doctor(vault_path_str: str, ledger_path_str: str) -> dict:
    now = int(time.time())
    checks: list[dict] = []
    vault_path = Path(vault_path_str)
    ledger_path = Path(ledger_path_str)
    vault_meta = None
    if not vault_path.is_file():
        checks.append(
            _doctor_result(
                "vault_exists", "fail", f"vault file not found: {vault_path}"
            )
        )
    else:
        checks.append(_doctor_result("vault_exists", "ok", str(vault_path)))
        try:
            meta = vault.read_envelope_metadata(vault_path)
        except Exception as exc:
            checks.append(
                _doctor_result(
                    "vault_format",
                    "fail",
                    f"vault metadata invalid: {exc}",
                )
            )
        else:
            vault_meta = meta
            format_ok = (
                meta.get("version") == vault.VAULT_VERSION
                and meta.get("type") == vault.VAULT_TYPE
                and meta.get("seal") == vault.VAULT_SEAL
                and isinstance(meta.get("sid"), str)
                and bool(meta.get("sid"))
            )
            if format_ok:
                checks.append(
                    _doctor_result(
                        "vault_format",
                        "ok",
                        f"Aegis Seal v{meta.get('version')} envelope; sid present",
                    )
                )
            else:
                checks.append(
                    _doctor_result(
                        "vault_format",
                        "fail",
                        "vault envelope metadata does not match v2 with sid",
                    )
                )
        if vault_meta is not None:
            kdf = vault_meta.get("kdf") or {}
            expected = {
                "name": "argon2id",
                "time_cost": vault.ARGON2_TIME_COST,
                "memory_cost": vault.ARGON2_MEMORY_COST,
                "parallelism": vault.ARGON2_PARALLELISM,
                "hash_len": vault.ARGON2_HASH_LEN,
                "type": vault.ARGON2_TYPE,
                "version": vault.ARGON2_VERSION,
            }
            mismatches = [
                key for key, value in expected.items() if kdf.get(key) != value
            ]
            if not mismatches and kdf.get("salt_bytes") == vault.SALT_BYTES:
                checks.append(
                    _doctor_result(
                        "vault_kdf",
                        "ok",
                        "argon2id m=65536 KiB, t=3, p=4, salt=16 bytes",
                    )
                )
            else:
                checks.append(
                    _doctor_result(
                        "vault_kdf",
                        "fail",
                        "argon2id parameters do not match required "
                        "m=65536, t=3, p=4",
                    )
                )
        else:
            checks.append(
                _doctor_result(
                    "vault_kdf", "fail", "vault metadata unavailable"
                )
            )

    if not ledger_path.is_file():
        checks.append(
            _doctor_result(
                "ledger_exists", "fail", f"ledger file not found: {ledger_path}"
            )
        )
    else:
        checks.append(_doctor_result("ledger_exists", "ok", str(ledger_path)))
        try:
            uri = ledger_path.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        except sqlite3.Error:
            checks.append(
                _doctor_result(
                    "ledger_integrity", "fail", "cannot open ledger read-only"
                )
            )
        else:
            try:
                try:
                    rows = conn.execute("PRAGMA integrity_check").fetchall()
                    values = [str(row[0]).lower() for row in rows]
                    if values == ["ok"]:
                        checks.append(
                            _doctor_result(
                                "ledger_integrity", "ok", "integrity_check=ok"
                            )
                        )
                    else:
                        checks.append(
                            _doctor_result(
                                "ledger_integrity",
                                "fail",
                                "integrity_check did not return ok",
                            )
                        )
                except sqlite3.Error:
                    checks.append(
                        _doctor_result(
                            "ledger_integrity",
                            "fail",
                            "cannot run integrity_check",
                        )
                    )
                try:
                    rows = conn.execute("PRAGMA foreign_key_check").fetchall()
                    if not rows:
                        checks.append(
                            _doctor_result(
                                "ledger_foreign_keys",
                                "ok",
                                "foreign_key_check returned no violations",
                            )
                        )
                    else:
                        checks.append(
                            _doctor_result(
                                "ledger_foreign_keys",
                                "fail",
                                "foreign_key_check reported "
                                f"{len(rows)} violation(s)",
                            )
                        )
                except sqlite3.Error:
                    checks.append(
                        _doctor_result(
                            "ledger_foreign_keys",
                            "fail",
                            "cannot run foreign_key_check",
                        )
                    )
                try:
                    jm_row = conn.execute("PRAGMA journal_mode").fetchone()
                    jm = str(jm_row[0]).lower() if jm_row else ""
                    sync = None
                    fk = None
                    bt = None
                    try:
                        conn.execute("PRAGMA synchronous=FULL")
                        row = conn.execute("PRAGMA synchronous").fetchone()
                        sync = int(row[0]) if row else None
                    except sqlite3.Error:
                        sync = None
                    try:
                        conn.execute("PRAGMA foreign_keys=ON")
                        row = conn.execute("PRAGMA foreign_keys").fetchone()
                        fk = int(row[0]) if row else None
                    except sqlite3.Error:
                        fk = None
                    try:
                        conn.execute("PRAGMA busy_timeout=5000")
                        row = conn.execute("PRAGMA busy_timeout").fetchone()
                        bt = int(row[0]) if row else None
                    except sqlite3.Error:
                        bt = None
                    if jm == "wal" and sync == 2 and fk == 1 and bt == 5000:
                        checks.append(
                            _doctor_result(
                                "ledger_pragmas",
                                "ok",
                                "journal_mode=wal, synchronous=2 (FULL), "
                                "foreign_keys=1, busy_timeout=5000",
                            )
                        )
                    else:
                        checks.append(
                            _doctor_result(
                                "ledger_pragmas",
                                "fail",
                                f"journal_mode={jm}; synchronous={sync}; "
                                f"foreign_keys={fk}; busy_timeout={bt}",
                            )
                        )
                except sqlite3.Error:
                    checks.append(
                        _doctor_result(
                            "ledger_pragmas", "fail", "cannot read PRAGMAs"
                        )
                    )


                try:
                    uv_row = conn.execute("PRAGMA user_version").fetchone()
                    uv = int(uv_row[0]) if uv_row else None
                    table_rows = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                    tables = {str(row[0]) for row in table_rows}
                    required = {
                        "clock_state",
                        "seals",
                        "consumed_nonces",
                        "revoked_seals",
                    }
                    missing = sorted(required - tables)
                    if uv == 1 and not missing:
                        checks.append(
                            _doctor_result(
                                "ledger_schema", "ok", "schema version 1 present"
                            )
                        )
                    else:
                        checks.append(
                            _doctor_result(
                                "ledger_schema",
                                "fail",
                                f"schema check failed (user_version={uv}, "
                                f"missing tables: {', '.join(missing) or 'none'})",
                            )
                        )
                except sqlite3.Error:
                    checks.append(
                        _doctor_result(
                            "ledger_schema",
                            "fail",
                            "cannot inspect ledger schema",
                        )
                    )
                try:
                    rows = conn.execute(
                        "SELECT id, high_water_utc FROM clock_state"
                    ).fetchall()
                    if (
                        len(rows) != 1
                        or rows[0][0] != 1
                        or isinstance(rows[0][1], bool)
                        or not isinstance(rows[0][1], int)
                    ):
                        checks.append(
                            _doctor_result(
                                "ledger_clock",
                                "fail",
                                "clock_state is malformed or missing row id=1",
                            )
                        )
                    else:
                        high_water = rows[0][1]
                        if high_water < 0:
                            checks.append(
                                _doctor_result(
                                    "ledger_clock",
                                    "fail",
                                    "clock high-water is negative",
                                )
                            )
                        elif high_water > now + 300:
                            checks.append(
                                _doctor_result(
                                    "ledger_clock",
                                    "fail",
                                    "clock high-water is more than 300s in "
                                    "the future",
                                )
                            )
                        else:
                            checks.append(
                                _doctor_result(
                                    "ledger_clock",
                                    "ok",
                                    f"high_water_utc={high_water} "
                                    f"(wall_clock={now})",
                                )
                            )
                except sqlite3.Error:
                    checks.append(
                        _doctor_result(
                            "ledger_clock", "fail", "cannot read clock_state"
                        )
                    )
                try:
                    rows = conn.execute(
                        "SELECT seal_id, session_id, mode FROM seals"
                    ).fetchall()
                    if not rows:
                        checks.append(
                            _doctor_result(
                                "ledger_seals",
                                "warn",
                                "no seals registered in ledger",
                            )
                        )
                    else:
                        master_rows = [
                            row for row in rows if row[2] == "master"
                        ]
                        if not master_rows:
                            checks.append(
                                _doctor_result(
                                    "ledger_seals",
                                    "warn",
                                    f"{len(rows)} seal(s); no master seal "
                                    "registered",
                                )
                            )
                        elif (
                            vault_meta is not None
                            and isinstance(vault_meta.get("sid"), str)
                        ):
                            sid = vault_meta["sid"]
                            if any(row[1] == sid for row in master_rows):
                                checks.append(
                                    _doctor_result(
                                        "ledger_seals",
                                        "ok",
                                        f"{len(rows)} seal(s); master seal "
                                        "registered for vault session",
                                    )
                                )
                            else:
                                checks.append(
                                    _doctor_result(
                                        "ledger_seals",
                                        "warn",
                                        f"{len(rows)} seal(s); master seal "
                                        "does not match vault session",
                                    )
                                )
                        else:
                            checks.append(
                                _doctor_result(
                                    "ledger_seals",
                                    "ok",
                                    f"{len(rows)} seal(s); master seal "
                                    "registered",
                                )
                            )
                except sqlite3.Error:
                    checks.append(
                        _doctor_result(
                            "ledger_seals",
                            "fail",
                            "cannot inspect seals table",
                        )
                    )
            finally:
                conn.close()

    legacy_paths = [
        Path("attachments/attachment_a.md"),
        Path("attachments/attachment_b.json"),
    ]
    present = [str(path) for path in legacy_paths if path.exists()]
    if present:
        checks.append(
            _doctor_result(
                "legacy_plaintext",
                "fail",
                "legacy plaintext file(s) present: " + ", ".join(present),
            )
        )
    else:
        checks.append(
            _doctor_result(
                "legacy_plaintext",
                "ok",
                "no legacy plaintext attachment files in working directory",
            )
        )
    parent = vault_path.parent
    tmp_files: list[str] = []
    try:
        if parent.exists() and parent.is_dir():
            tmp_files = sorted(
                entry.name
                for entry in parent.iterdir()
                if entry.is_file() and entry.name.endswith(".tmp")
            )
    except OSError:
        tmp_files = []
    if tmp_files:
        checks.append(
            _doctor_result(
                "temp_files",
                "fail",
                "temporary files next to vault: " + ", ".join(tmp_files),
            )
        )
    else:
        checks.append(
            _doctor_result(
                "temp_files", "ok", "no *.tmp files next to vault"
            )
        )
    ok_count = sum(1 for check in checks if check["status"] == "ok")
    warn_count = sum(1 for check in checks if check["status"] == "warn")
    fail_count = sum(1 for check in checks if check["status"] == "fail")
    return {
        "ok": fail_count == 0,
        "vault": str(vault_path),
        "ledger": str(ledger_path),
        "checks": checks,
        "summary": {
            "ok": ok_count,
            "warn": warn_count,
            "fail": fail_count,
        },
    }


def _cmd_doctor(args: argparse.Namespace) -> int:
    ledger_path = (
        args.ledger if args.ledger is not None else _default_ledger(args.vault)
    )
    report = _run_doctor(args.vault, ledger_path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print("Onyx doctor")
        print(f"Vault: {report['vault']}")
        print(f"Ledger: {report['ledger']}")
        for check in report["checks"]:
            print(
                f"[{check['status'].upper()}] {check['name']}: "
                f"{check['message']}"
            )
        summary = report["summary"]
        print(
            f"Summary: {summary['ok']} ok, {summary['warn']} warn, "
            f"{summary['fail']} fail"
        )
    return 0 if report["ok"] else 1


class _OnyxArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(
            2,
            f"{self.prog}: error: invalid or unknown arguments; "
            "run 'onyx --help' for usage\n",
        )


def _add_split_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--vault", required=True, metavar="PATH")
    parser.add_argument("--password-file", metavar="PATH")
    parser.set_defaults(handler=_cmd_recovery_split)


def _add_restore_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("out_vault", nargs="?", default=DEFAULT_VAULT, metavar="OUT_VAULT")
    parser.add_argument("--new-password-file", metavar="PATH")
    parser.add_argument("--generate-passphrase", action="store_true")
    parser.add_argument("--source-vault", metavar="PATH")
    parser.add_argument("--ledger", metavar="PATH")
    parser.set_defaults(handler=_cmd_recovery_restore)


def build_parser() -> argparse.ArgumentParser:
    parser = _OnyxArgumentParser(
        prog="onyx",
        description="Onyx v1.0 operator CLI â€” Aegis Seal vaults, recovery, and safe terminal UX.",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print version and exit",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    init_parser = subparsers.add_parser(
        "init", help="Create a new Aegis Seal v2 vault and master ledger seal"
    )
    init_parser.add_argument(
        "vault", nargs="?", default=DEFAULT_VAULT, metavar="VAULT"
    )
    init_parser.add_argument("--password-file", metavar="PATH")
    init_parser.add_argument("--generate-passphrase", action="store_true")
    init_parser.add_argument(
        "--recovery",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Create local recovery cards (asks by default on a local TTY)",
    )
    init_parser.add_argument(
        "--max-turns", type=int, default=DEFAULT_MAX_TURNS, metavar="N"
    )
    init_parser.add_argument(
        "--valid-days", type=int, default=DEFAULT_VALID_DAYS, metavar="N"
    )
    init_parser.add_argument("--ledger", metavar="PATH")
    init_parser.set_defaults(handler=_cmd_init)

    reseal_parser = subparsers.add_parser(
        "reseal", help="Rewrap an existing vault with a fresh passphrase"
    )
    reseal_parser.add_argument("vault", metavar="VAULT")
    reseal_parser.add_argument("--old-password-file", metavar="PATH")
    reseal_parser.add_argument("--new-password-file", metavar="PATH")
    reseal_parser.add_argument("--generate-passphrase", action="store_true")
    reseal_parser.set_defaults(handler=_cmd_reseal)

    rotate_parser = subparsers.add_parser(
        "rotate", help="Rotate vault passphrase and optionally reprint recovery cards"
    )
    rotate_parser.add_argument("vault", metavar="VAULT")
    rotate_parser.add_argument("--old-password-file", metavar="PATH")
    rotate_parser.add_argument("--new-password-file", metavar="PATH")
    rotate_parser.add_argument("--generate-passphrase", action="store_true")
    rotate_parser.add_argument("--recovery", action="store_true")
    rotate_parser.set_defaults(handler=_cmd_rotate)

    migrate_parser = subparsers.add_parser(
        "migrate-legacy", help="Explicitly migrate a legacy v1 scrypt envelope to v2"
    )
    migrate_parser.add_argument("source", metavar="SOURCE")
    migrate_parser.add_argument("dest", metavar="DEST")
    migrate_parser.add_argument("--old-password-file", metavar="PATH")
    migrate_parser.add_argument("--new-password-file", metavar="PATH")
    migrate_parser.add_argument("--password-file", metavar="PATH")
    migrate_parser.set_defaults(handler=_cmd_migrate_legacy)

    recovery_parser = subparsers.add_parser(
        "recovery", help="Offline SLIP-0039 recovery operations (local TTY only)"
    )
    recovery_sub = recovery_parser.add_subparsers(
        dest="recovery_command", metavar="SUBCOMMAND"
    )
    split_parser = recovery_sub.add_parser(
        "split", help="Print local recovery cards for an existing vault"
    )
    _add_split_options(split_parser)
    restore_parser = recovery_sub.add_parser(
        "restore", help="Restore a vault from 2-of-3 recovery card mnemonics"
    )
    _add_restore_options(restore_parser)

    split_alias = subparsers.add_parser(
        "recovery-split", help="Alias for 'recovery split'"
    )
    _add_split_options(split_alias)
    restore_alias = subparsers.add_parser(
        "recovery-restore", help="Alias for 'recovery restore'"
    )
    _add_restore_options(restore_alias)

    unlock_parser = subparsers.add_parser(
        "unlock", help="Create an out-of-band unlock session in the OS keyring"
    )
    unlock_parser.add_argument(
        "--vault", default=DEFAULT_VAULT, metavar="PATH"
    )
    unlock_parser.add_argument("--ttl", default="30m", metavar="TTL")
    unlock_parser.add_argument("--password-file", metavar="PATH")
    unlock_parser.set_defaults(handler=_cmd_unlock)

    lock_parser = subparsers.add_parser(
        "lock", help="Clear the out-of-band unlock session and cache"
    )
    lock_parser.add_argument("--vault", default=DEFAULT_VAULT, metavar="PATH")
    lock_parser.set_defaults(handler=_cmd_lock)

    status_parser = subparsers.add_parser(
        "status", help="Show out-of-band lock status without secrets"
    )
    status_parser.add_argument(
        "--vault", default=DEFAULT_VAULT, metavar="PATH"
    )
    status_parser.add_argument("--json", action="store_true")
    status_parser.set_defaults(handler=_cmd_status)

    lens_parser = subparsers.add_parser(
        "lens", help="Preview and mint attenuated view lenses"
    )
    lens_sub = lens_parser.add_subparsers(
        dest="lens_command", metavar="SUBCOMMAND"
    )
    preview_parser = lens_sub.add_parser(
        "preview", help="Preview lens blast radius before minting"
    )
    preview_parser.add_argument(
        "--vault", default=DEFAULT_VAULT, metavar="PATH"
    )
    preview_parser.add_argument("--compartments", required=True, metavar="C1,C2")
    preview_parser.add_argument(
        "--ttl-minutes", required=True, type=int, metavar="N"
    )
    preview_parser.add_argument(
        "--max-turns", required=True, type=int, metavar="N"
    )
    preview_parser.add_argument(
        "--mode", default="biscuit", metavar="biscuit|offline_bundle"
    )
    preview_parser.add_argument("--json", action="store_true")
    preview_parser.set_defaults(handler=_cmd_lens_preview)

    mint_parser = lens_sub.add_parser(
        "mint", help="Mint an attenuated sub-seal lens file"
    )
    mint_parser.add_argument(
        "--vault", default=DEFAULT_VAULT, metavar="PATH"
    )
    mint_parser.add_argument("--compartments", required=True, metavar="C1,C2")
    mint_parser.add_argument(
        "--ttl-minutes", required=True, type=int, metavar="N"
    )
    mint_parser.add_argument(
        "--max-turns", required=True, type=int, metavar="N"
    )
    mint_parser.add_argument(
        "--mode", default="biscuit", metavar="biscuit|offline_bundle"
    )
    mint_parser.add_argument("--out-dir", metavar="PATH")
    mint_parser.add_argument("--password-file", metavar="PATH")
    mint_parser.add_argument("--ledger", metavar="PATH")
    mint_parser.set_defaults(handler=_cmd_lens_mint)

    revoke_parser = subparsers.add_parser(
        "revoke", help="Revoke a seal in the local SQLite ledger"
    )
    revoke_parser.add_argument("seal_id", metavar="SEAL_ID")
    revoke_parser.add_argument("--vault", metavar="PATH")
    revoke_parser.add_argument("--ledger", metavar="PATH")
    revoke_parser.add_argument("--reason", default="", metavar="TEXT")
    revoke_parser.set_defaults(handler=_cmd_revoke)

    install_parser = subparsers.add_parser(
        "mcp-install", help="Install Onyx MCP server config for a client"
    )
    install_parser.add_argument(
        "--client",
        required=True,
        metavar="CLIENT",
        help="One of: kilo, claude, antigravity",
    )
    install_parser.add_argument(
        "--scope", default="auto", metavar="SCOPE"
    )
    install_parser.add_argument("--target", metavar="PATH")
    install_parser.add_argument(
        "--vault", default=DEFAULT_VAULT, metavar="PATH"
    )
    install_parser.add_argument("--ledger", metavar="PATH")
    install_parser.add_argument("--dry-run", action="store_true")
    install_parser.set_defaults(handler=_cmd_mcp_install)

    doctor_parser = subparsers.add_parser(
        "doctor", help="Run offline health checks on vault and ledger"
    )
    doctor_parser.add_argument(
        "--vault", default=DEFAULT_VAULT, metavar="PATH"
    )
    doctor_parser.add_argument("--ledger", metavar="PATH")
    doctor_parser.add_argument("--json", action="store_true")
    doctor_parser.set_defaults(handler=_cmd_doctor)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(str(code), file=sys.stderr)
        return 2
    if getattr(args, "version", False):
        print(f"onyx {__version__}")
        return 0
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help(sys.stderr)
        return 2
    try:
        result = handler(args)
        if isinstance(result, int):
            return result
        return 0
    except (
        CliError,
        vault.VaultError,
        recovery.RecoveryError,
        sealing.SealError,
        LedgerError,
        keyring_bridge.KeyringBridgeError,
        installer.InstallerError,
        biscuit_policy.PolicyError,
        OSError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"error: operation failed ({type(exc).__name__})", file=sys.stderr)
        return 1


__all__ = [
    "CliError",
    "CliTtyError",
    "acquire_existing_passphrase",
    "acquire_new_passphrase",
    "estimate_memorable_passphrase_entropy_bits",
    "format_passphrase_confirmation_box",
    "generate_memorable_passphrase",
    "main",
    "print_passphrase_confirmation_box",
]
