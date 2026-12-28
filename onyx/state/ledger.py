"""SQLite WAL replay, revocation, clock-rollback, and turn-cap ledger.

Contract (Onyx v1.0, ``onyx/state/ledger.py``):
- Every connection applies ``PRAGMA journal_mode=WAL``, ``PRAGMA
  synchronous=FULL``, ``PRAGMA foreign_keys=ON``, and ``PRAGMA
  busy_timeout=5000``. Schema version is tracked with ``PRAGMA user_version=1``.
- Tables are exactly ``clock_state``, ``seals``, ``consumed_nonces``, and
  ``revoked_seals`` as defined in ``docs/V1_ARCHITECTURE_AND_ROADMAP.md``.
- Every admission check, nonce consumption, turn increment, revocation, and
  clock high-water update runs inside one ``BEGIN IMMEDIATE`` transaction and
  commits or rolls back atomically. Busy/locked databases map to
  ``LedgerBusyError`` and never retry unsafely.
- Clock rollback fails closed with ``ERR_CLOCK_ROLLBACK`` when
  ``now_utc < high_water_utc - CLOCK_ROLLBACK_TOLERANCE_SECONDS`` (60s).
- File permissions: on POSIX the ledger file and WAL sidecars are best-effort
  chmodded to ``0o600`` (and the main file is pre-created with mode ``0o600``).
  Windows does not enforce POSIX mode bits through ``os.chmod``; Windows ACLs
  are not modified here. On Windows the database relies on the per-user
  profile directory ACL, and deployments must keep the ledger in an
  owner-only directory (or apply a restricted ACL via ``icacls``) because a
  POSIX-style ``0o600`` guarantee does not exist on Windows.
- ``max_turns`` caps the number of authorized consumptions (``turns_used``),
  while ``turn_index`` is a strictly increasing (monotonic) positive turn
  identifier; it is not required to be contiguous or bounded by ``max_turns``.
- ``jti`` is optional per call; when supplied it is redeemed once globally in
  ``consumed_nonces`` (single-use across all seals). Callers that authorize
  multi-turn token streams without per-turn ``jti`` rely on the seal's
  monotonic ``last_turn_index`` and ``turns_used``/``max_turns`` counters.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "BUSY_TIMEOUT_MS",
    "CLOCK_ROLLBACK_TOLERANCE_SECONDS",
    "LEGACY_EXP_UTC",
    "MODES",
    "SCHEMA_VERSION",
    "ClockRollbackError",
    "CompartmentDeniedError",
    "Ledger",
    "LedgerBusyError",
    "LedgerDecision",
    "LedgerError",
    "LedgerFormatError",
    "NonceReplayError",
    "ReplayError",
    "SealExistsError",
    "SealExpiredError",
    "SealNotFoundError",
    "SealRevokedError",
    "TurnCapError",
    "TurnReplayError",
]

CLOCK_ROLLBACK_TOLERANCE_SECONDS = 60
BUSY_TIMEOUT_MS = 5000
SCHEMA_VERSION = 1
MODES = ("master", "biscuit", "offline_bundle")
LEGACY_EXP_UTC = 2**63 - 1


class LedgerError(Exception):
    """Base class for fail-closed ledger errors."""


class ClockRollbackError(LedgerError):
    """Wall clock moved backward past the tolerance; message has ERR_CLOCK_ROLLBACK."""


class SealNotFoundError(LedgerError):
    """No seal row exists for the requested seal_id."""


class SealExistsError(LedgerError):
    """A seal row with the requested seal_id already exists."""


class SealExpiredError(LedgerError):
    """Seal expiry time has been reached (now_utc >= exp_utc)."""


class SealRevokedError(LedgerError):
    """Seal has a revocation row and cannot be authorized."""


class TurnReplayError(LedgerError):
    """Turn index is non-positive or not strictly greater than last_turn_index."""


ReplayError = TurnReplayError


class TurnCapError(LedgerError):
    """Seal has consumed its maximum number of authorized turns."""


class CompartmentDeniedError(LedgerError):
    """Requested compartments are not a subset of the seal's allowed compartments."""


class NonceReplayError(LedgerError):
    """Single-use jti has already been consumed."""


class LedgerBusyError(LedgerError):
    """SQLite database is locked/busy; admission fails closed."""


class LedgerFormatError(LedgerError):
    """Ledger file, schema, row data, or legacy import file is malformed."""


@dataclass(frozen=True)
class LedgerDecision:
    seal_id: str
    session_id: str
    mode: str
    allowed_compartments: tuple[str, ...]
    max_turns: int
    turns_used: int
    last_turn_index: int
    exp_utc: int
    high_water_utc: int

_SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS clock_state (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        high_water_utc INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS seals (
        seal_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        mode TEXT NOT NULL CHECK (mode IN ('master', 'biscuit', 'offline_bundle')),
        allowed_compartments TEXT NOT NULL,
        max_turns INTEGER NOT NULL,
        turns_used INTEGER NOT NULL DEFAULT 0,
        last_turn_index INTEGER NOT NULL DEFAULT -1,
        exp_utc INTEGER NOT NULL,
        created_utc INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS consumed_nonces (
        jti TEXT PRIMARY KEY,
        seal_id TEXT NOT NULL REFERENCES seals(seal_id),
        consumed_utc INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS revoked_seals (
        seal_id TEXT PRIMARY KEY,
        revoked_utc INTEGER NOT NULL,
        reason TEXT NOT NULL DEFAULT ''
    )
    """,
)

_EXPECTED_COLUMNS: dict[str, tuple[tuple[str, str, int, int], ...]] = {
    "clock_state": (
        ("id", "INTEGER", 0, 1),
        ("high_water_utc", "INTEGER", 1, 0),
    ),
    "seals": (
        ("seal_id", "TEXT", 0, 1),
        ("session_id", "TEXT", 1, 0),
        ("mode", "TEXT", 1, 0),
        ("allowed_compartments", "TEXT", 1, 0),
        ("max_turns", "INTEGER", 1, 0),
        ("turns_used", "INTEGER", 1, 0),
        ("last_turn_index", "INTEGER", 1, 0),
        ("exp_utc", "INTEGER", 1, 0),
        ("created_utc", "INTEGER", 1, 0),
    ),
    "consumed_nonces": (
        ("jti", "TEXT", 0, 1),
        ("seal_id", "TEXT", 1, 0),
        ("consumed_utc", "INTEGER", 1, 0),
    ),
    "revoked_seals": (
        ("seal_id", "TEXT", 0, 1),
        ("revoked_utc", "INTEGER", 1, 0),
        ("reason", "TEXT", 1, 0),
    ),
}

_EXPECTED_DEFAULTS = {
    ("seals", "turns_used"): "0",
    ("seals", "last_turn_index"): "-1",
    ("revoked_seals", "reason"): "''",
}

_SELECT_SEAL = (
    "SELECT seal_id, session_id, mode, allowed_compartments, max_turns, "
    "turns_used, last_turn_index, exp_utc, created_utc FROM seals "
    "WHERE seal_id = ?"
)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if not _is_strict_int(value):
        raise ValueError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return int(value)


def _require_nonempty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _resolve_now(now_utc: Any) -> int:
    if now_utc is None:
        return int(time.time())
    return _require_int(now_utc, "now_utc")


def _normalize_compartments(
    value: Any, *, field_name: str, allow_empty: bool = False
) -> tuple[str, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(
        value, Sequence
    ):
        raise ValueError(f"{field_name} must be a sequence of compartment names")
    seen: set[str] = set()
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ValueError(f"{field_name} entries must be non-empty strings")
        if item in seen:
            raise ValueError(f"{field_name} must not contain duplicate compartments")
        seen.add(item)
        items.append(item)
    if not items and not allow_empty:
        raise ValueError(f"{field_name} must not be empty")
    return tuple(sorted(seen))


def _canonical_compartments_json(compartments: Sequence[str]) -> str:
    return json.dumps(
        list(compartments), separators=(",", ":"), ensure_ascii=False
    )


def _parse_allowed_compartments(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, str):
        raise LedgerFormatError("seal allowed_compartments must be TEXT")
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise LedgerFormatError(
            "seal allowed_compartments is not valid JSON"
        ) from exc
    if not isinstance(parsed, list):
        raise LedgerFormatError("seal allowed_compartments must be a JSON list")
    seen: set[str] = set()
    for item in parsed:
        if not isinstance(item, str) or not item:
            raise LedgerFormatError(
                "seal allowed_compartments entries must be non-empty strings"
            )
        if item in seen:
            raise LedgerFormatError(
                "seal allowed_compartments must not contain duplicates"
            )
        seen.add(item)
    return tuple(sorted(seen))


def _require_stored_int(value: Any, name: str, minimum: int | None = None) -> int:
    if not _is_strict_int(value):
        raise LedgerFormatError(f"{name} is not an integer")
    if minimum is not None and value < minimum:
        raise LedgerFormatError(f"{name} must be >= {minimum}")
    return int(value)


def _row_to_seal(row: sqlite3.Row) -> dict[str, Any]:
    seal_id = row["seal_id"]
    session_id = row["session_id"]
    mode = row["mode"]
    if not isinstance(seal_id, str) or not seal_id:
        raise LedgerFormatError("seal row has invalid seal_id")
    if not isinstance(session_id, str) or not session_id:
        raise LedgerFormatError("seal row has invalid session_id")
    if not isinstance(mode, str) or mode not in MODES:
        raise LedgerFormatError("seal row has invalid mode")
    allowed = _parse_allowed_compartments(row["allowed_compartments"])
    max_turns = _require_stored_int(row["max_turns"], "seals.max_turns", 0)
    turns_used = _require_stored_int(row["turns_used"], "seals.turns_used", 0)
    last_turn_index = _require_stored_int(
        row["last_turn_index"], "seals.last_turn_index", -1
    )
    if last_turn_index < -1:
        raise LedgerFormatError("seal row has invalid last_turn_index")
    exp_utc = _require_stored_int(row["exp_utc"], "seals.exp_utc")
    created_utc = _require_stored_int(row["created_utc"], "seals.created_utc")
    return {
        "seal_id": seal_id,
        "session_id": session_id,
        "mode": mode,
        "allowed_compartments": list(allowed),
        "max_turns": max_turns,
        "turns_used": turns_used,
        "last_turn_index": last_turn_index,
        "exp_utc": exp_utc,
        "created_utc": created_utc,
    }


def _map_sqlite_error(exc: sqlite3.Error) -> LedgerError:
    message = str(exc)
    lowered = message.lower()
    if isinstance(exc, sqlite3.OperationalError):
        if "locked" in lowered or "busy" in lowered:
            return LedgerBusyError(f"ledger is busy: {message}")
        if "unable to open" in lowered:
            return LedgerFormatError(f"cannot open ledger: {message}")
        return LedgerError(f"ledger operational error: {message}")
    if isinstance(exc, sqlite3.IntegrityError):
        return LedgerError(f"ledger integrity error: {message}")
    if isinstance(exc, sqlite3.DatabaseError):
        return LedgerFormatError(f"ledger database error: {message}")
    return LedgerError(f"ledger sqlite error: {message}")


def _parse_legacy_ledger_file(path: Any) -> list[tuple[str, tuple[int, ...]]]:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, TypeError) as exc:
        raise LedgerFormatError(
            f"cannot read legacy session ledger: {exc}"
        ) from exc
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError) as exc:
        raise LedgerFormatError(
            f"legacy session ledger is not valid JSON: {exc}"
        ) from exc
    if not isinstance(data, dict):
        raise LedgerFormatError("legacy session ledger must be a JSON object")
    version = data.get("version")
    if not _is_strict_int(version) or version != 1:
        raise LedgerFormatError("legacy session ledger version must be 1")
    nonces = data.get("nonces")
    if not isinstance(nonces, dict):
        raise LedgerFormatError("legacy session ledger nonces must be an object")
    parsed: list[tuple[str, tuple[int, ...]]] = []
    for nonce in sorted(nonces):
        turns = nonces[nonce]
        if not isinstance(nonce, str) or not nonce:
            raise LedgerFormatError(
                "legacy session ledger nonce keys must be non-empty strings"
            )
        if not isinstance(turns, list):
            raise LedgerFormatError(
                f"legacy session ledger turns for nonce {nonce!r} must be a list"
            )
        validated: list[int] = []
        for index, turn in enumerate(turns):
            if not _is_strict_int(turn) or turn <= 0:
                raise LedgerFormatError(
                    "legacy session ledger turns must be positive integers"
                )
            if turn != index + 1:
                raise LedgerFormatError(
                    "legacy session ledger turns must be sequential from 1 "
                    "without duplicates"
                )
            validated.append(int(turn))
        parsed.append((nonce, tuple(validated)))
    return parsed


class Ledger:
    """Hardened SQLite ledger for seal admission, replay, and revocation."""

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        now_utc: int | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._closed = False
        self._path = Path(path)
        initial_now = _resolve_now(now_utc)
        try:
            if self._path.exists() and self._path.is_dir():
                raise LedgerFormatError(
                    f"ledger path is a directory: {self._path}"
                )
            self._path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise LedgerFormatError(
                f"cannot prepare ledger location: {exc}"
            ) from exc
        self._precreate_posix_file()
        try:
            self._conn = sqlite3.connect(
                str(self._path),
                timeout=5.0,
                isolation_level=None,
                check_same_thread=False,
            )
        except sqlite3.Error as exc:
            self._closed = True
            raise _map_sqlite_error(exc) from exc
        self._conn.row_factory = sqlite3.Row
        try:
            self._init_db(initial_now)
            self._restrict_permissions()
        except BaseException:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
            self._closed = True
            raise

    def _precreate_posix_file(self) -> None:
        if os.name == "nt":
            return
        try:
            fd = os.open(
                str(self._path), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600
            )
        except FileExistsError:
            return
        except OSError as exc:
            raise LedgerFormatError(
                f"cannot create ledger file: {exc}"
            ) from exc
        try:
            os.close(fd)
        except OSError:
            pass

    def _restrict_permissions(self) -> None:
        if os.name == "nt":
            return
        candidates = (
            self._path,
            Path(str(self._path) + "-wal"),
            Path(str(self._path) + "-shm"),
        )
        for candidate in candidates:
            try:
                if candidate.exists():
                    os.chmod(candidate, 0o600)
            except OSError:
                pass

    def _ensure_open(self) -> None:
        if self._closed:
            raise LedgerError("ledger is closed")

    def __enter__(self) -> "Ledger":
        self._ensure_open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
        return None

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
            finally:
                self._closed = True

    def _apply_pragmas(self) -> None:
        try:
            row = self._conn.execute("PRAGMA journal_mode=WAL").fetchone()
            if row is None or str(row[0]).lower() != "wal":
                raise LedgerError("ledger requires journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=FULL")
            sync_row = self._conn.execute("PRAGMA synchronous").fetchone()
            if sync_row is None or int(sync_row[0]) != 2:
                raise LedgerError("ledger requires synchronous=FULL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            fk_row = self._conn.execute("PRAGMA foreign_keys").fetchone()
            if fk_row is None or int(fk_row[0]) != 1:
                raise LedgerError("ledger requires foreign_keys=ON")
            self._conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            bt_row = self._conn.execute("PRAGMA busy_timeout").fetchone()
            if bt_row is None or int(bt_row[0]) != BUSY_TIMEOUT_MS:
                raise LedgerError("ledger requires busy_timeout=5000")
        except sqlite3.Error as exc:
            raise _map_sqlite_error(exc) from exc

    def _validate_schema(self) -> None:
        for table, expected_columns in _EXPECTED_COLUMNS.items():
            rows = self._conn.execute(f"PRAGMA table_info({table})").fetchall()
            actual: list[tuple[str, str, int, int]] = []
            defaults: dict[str, Any] = {}
            for row in rows:
                actual.append(
                    (
                        row["name"],
                        str(row["type"]).upper(),
                        int(row["notnull"]),
                        int(row["pk"]),
                    )
                )
                defaults[row["name"]] = row["dflt_value"]
            if tuple(actual) != expected_columns:
                raise LedgerFormatError(
                    f"ledger table {table!r} does not match schema version 1"
                )
            for (default_table, column), expected_default in (
                _EXPECTED_DEFAULTS.items()
            ):
                if (
                    default_table == table
                    and str(defaults.get(column)) != expected_default
                ):
                    raise LedgerFormatError(
                        f"ledger table {table!r} column {column!r} has a "
                        "different default"
                    )
        fk_rows = self._conn.execute(
            "PRAGMA foreign_key_list(consumed_nonces)"
        ).fetchall()
        if len(fk_rows) != 1:
            raise LedgerFormatError(
                "consumed_nonces must have exactly one foreign key"
            )
        fk = fk_rows[0]
        if (
            fk["table"] != "seals"
            or fk["from"] != "seal_id"
            or fk["to"] != "seal_id"
        ):
            raise LedgerFormatError(
                "consumed_nonces must reference seals(seal_id)"
            )

    def _init_db(self, initial_now: int) -> None:
        self._apply_pragmas()
        with self._immediate_transaction():
            version_row = self._conn.execute("PRAGMA user_version").fetchone()
            version = int(version_row[0]) if version_row is not None else -1
            if version not in (0, SCHEMA_VERSION):
                raise LedgerFormatError(
                    f"unsupported ledger schema version: {version}"
                )
            for statement in _SCHEMA_STATEMENTS:
                self._conn.execute(statement)
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self._validate_schema()
            rows = self._conn.execute(
                "SELECT id, high_water_utc FROM clock_state"
            ).fetchall()
            if not rows:
                self._conn.execute(
                    "INSERT INTO clock_state (id, high_water_utc) VALUES (1, ?)",
                    (initial_now,),
                )
            else:
                if len(rows) != 1 or rows[0]["id"] != 1:
                    raise LedgerFormatError("clock_state table is malformed")
                if not _is_strict_int(rows[0]["high_water_utc"]):
                    raise LedgerFormatError(
                        "clock_state.high_water_utc must be an integer"
                    )

    @contextmanager
    def _immediate_transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._ensure_open()
            try:
                self._conn.execute("BEGIN IMMEDIATE")
            except sqlite3.Error as exc:
                raise _map_sqlite_error(exc) from exc
            try:
                yield self._conn
            except BaseException as exc:
                try:
                    self._conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                if isinstance(exc, sqlite3.Error):
                    raise _map_sqlite_error(exc) from exc
                raise
            else:
                try:
                    self._conn.execute("COMMIT")
                except sqlite3.Error as exc:
                    try:
                        self._conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                    raise _map_sqlite_error(exc) from exc

    def _check_and_bump_clock(
        self, conn: sqlite3.Connection, now_utc: int
    ) -> int:
        row = conn.execute(
            "SELECT high_water_utc FROM clock_state WHERE id = 1"
        ).fetchone()
        if row is None or not _is_strict_int(row["high_water_utc"]):
            raise LedgerFormatError(
                "clock_state is malformed or missing row id=1"
            )
        high_water = row["high_water_utc"]
        if now_utc < high_water - CLOCK_ROLLBACK_TOLERANCE_SECONDS:
            raise ClockRollbackError(
                f"ERR_CLOCK_ROLLBACK: now_utc={now_utc} is more than "
                f"{CLOCK_ROLLBACK_TOLERANCE_SECONDS}s behind high-water "
                f"{high_water}"
            )
        new_high_water = max(high_water, now_utc)
        if new_high_water != high_water:
            conn.execute(
                "UPDATE clock_state SET high_water_utc = ? WHERE id = 1",
                (new_high_water,),
            )
        return new_high_water

    def register_seal(
        self,
        seal_id: str,
        session_id: str,
        mode: str,
        allowed_compartments: Sequence[str],
        max_turns: int,
        exp_utc: int,
        *,
        created_utc: int | None = None,
        now_utc: int | None = None,
    ) -> dict[str, Any]:
        seal_id = _require_nonempty_str(seal_id, "seal_id")
        session_id = _require_nonempty_str(session_id, "session_id")
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        allowed = _normalize_compartments(
            allowed_compartments, field_name="allowed_compartments"
        )
        max_turns = _require_int(max_turns, "max_turns", minimum=1)
        exp_utc = _require_int(exp_utc, "exp_utc")
        now = _resolve_now(now_utc)
        created = (
            now
            if created_utc is None
            else _require_int(created_utc, "created_utc")
        )
        canonical_allowed = _canonical_compartments_json(allowed)
        with self._immediate_transaction() as conn:
            self._check_and_bump_clock(conn, now)
            try:
                conn.execute(
                    "INSERT INTO seals (seal_id, session_id, mode, "
                    "allowed_compartments, max_turns, turns_used, "
                    "last_turn_index, exp_utc, created_utc) "
                    "VALUES (?, ?, ?, ?, ?, 0, -1, ?, ?)",
                    (
                        seal_id,
                        session_id,
                        mode,
                        canonical_allowed,
                        max_turns,
                        exp_utc,
                        created,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                existing = conn.execute(
                    "SELECT 1 FROM seals WHERE seal_id = ?", (seal_id,)
                ).fetchone()
                if existing is not None:
                    raise SealExistsError(
                        f"seal already exists: {seal_id}"
                    ) from exc
                raise LedgerError(
                    f"failed to register seal: {seal_id}"
                ) from exc
            row = conn.execute(_SELECT_SEAL, (seal_id,)).fetchone()
        if row is None:
            raise LedgerError(f"seal registration disappeared: {seal_id}")
        return _row_to_seal(row)

    def revoke_seal(
        self,
        seal_id: str,
        reason: str = "",
        *,
        now_utc: int | None = None,
    ) -> int:
        seal_id = _require_nonempty_str(seal_id, "seal_id")
        if not isinstance(reason, str):
            raise ValueError("reason must be a string")
        now = _resolve_now(now_utc)
        revoked_utc: int
        with self._immediate_transaction() as conn:
            self._check_and_bump_clock(conn, now)
            seal_row = conn.execute(
                "SELECT 1 FROM seals WHERE seal_id = ?", (seal_id,)
            ).fetchone()
            if seal_row is None:
                raise SealNotFoundError(f"seal not found: {seal_id}")
            existing = conn.execute(
                "SELECT revoked_utc, reason FROM revoked_seals "
                "WHERE seal_id = ?",
                (seal_id,),
            ).fetchone()
            if existing is not None:
                revoked_utc = _require_stored_int(
                    existing["revoked_utc"], "revoked_seals.revoked_utc"
                )
            else:
                try:
                    conn.execute(
                        "INSERT INTO revoked_seals "
                        "(seal_id, revoked_utc, reason) VALUES (?, ?, ?)",
                        (seal_id, now, reason),
                    )
                except sqlite3.IntegrityError as exc:
                    raise LedgerError(
                        f"failed to revoke seal: {seal_id}"
                    ) from exc
                revoked_utc = now
        return revoked_utc

    def is_revoked(self, seal_id: str) -> bool:
        seal_id = _require_nonempty_str(seal_id, "seal_id")
        with self._lock:
            self._ensure_open()
            try:
                row = self._conn.execute(
                    "SELECT 1 FROM revoked_seals WHERE seal_id = ?",
                    (seal_id,),
                ).fetchone()
            except sqlite3.Error as exc:
                raise _map_sqlite_error(exc) from exc
        return row is not None

    def authorize_turn(
        self,
        seal_id: str,
        *,
        turn_index: int,
        requested_compartments: Sequence[str],
        now_utc: int | None = None,
        jti: str | None = None,
    ) -> LedgerDecision:
        seal_id = _require_nonempty_str(seal_id, "seal_id")
        turn_index = _require_int(turn_index, "turn_index")
        requested = _normalize_compartments(
            requested_compartments, field_name="requested_compartments"
        )
        now = _resolve_now(now_utc)
        if jti is not None and (not isinstance(jti, str) or not jti):
            raise ValueError("jti must be a non-empty string when provided")
        with self._immediate_transaction() as conn:
            high_water = self._check_and_bump_clock(conn, now)
            row = conn.execute(_SELECT_SEAL, (seal_id,)).fetchone()
            if row is None:
                raise SealNotFoundError(f"seal not found: {seal_id}")
            seal = _row_to_seal(row)
            revoked = conn.execute(
                "SELECT 1 FROM revoked_seals WHERE seal_id = ?", (seal_id,)
            ).fetchone()
            if revoked is not None:
                raise SealRevokedError(f"seal is revoked: {seal_id}")
            if now >= seal["exp_utc"]:
                raise SealExpiredError(f"seal is expired: {seal_id}")
            if seal["turns_used"] >= seal["max_turns"]:
                raise TurnCapError(
                    f"turn cap reached for seal {seal_id}: "
                    f"{seal['turns_used']}/{seal['max_turns']}"
                )
            if turn_index < 1 or turn_index <= seal["last_turn_index"]:
                raise TurnReplayError(
                    f"turn replay for seal {seal_id}: turn_index={turn_index} "
                    f"last_turn_index={seal['last_turn_index']}"
                )
            allowed = tuple(seal["allowed_compartments"])
            denied = sorted(set(requested) - set(allowed))
            if denied:
                raise CompartmentDeniedError(
                    f"compartment(s) not allowed for seal {seal_id}: "
                    f"{', '.join(denied)}"
                )
            if jti is not None:
                existing = conn.execute(
                    "SELECT 1 FROM consumed_nonces WHERE jti = ?", (jti,)
                ).fetchone()
                if existing is not None:
                    raise NonceReplayError(f"jti already consumed: {jti}")
                try:
                    conn.execute(
                        "INSERT INTO consumed_nonces "
                        "(jti, seal_id, consumed_utc) VALUES (?, ?, ?)",
                        (jti, seal_id, now),
                    )
                except sqlite3.IntegrityError as exc:
                    if (
                        conn.execute(
                            "SELECT 1 FROM consumed_nonces WHERE jti = ?",
                            (jti,),
                        ).fetchone()
                        is not None
                    ):
                        raise NonceReplayError(
                            f"jti already consumed: {jti}"
                        ) from exc
                    raise LedgerError(
                        f"failed to consume nonce for seal: {seal_id}"
                    ) from exc
            new_turns_used = seal["turns_used"] + 1
            conn.execute(
                "UPDATE seals SET turns_used = ?, last_turn_index = ? "
                "WHERE seal_id = ?",
                (new_turns_used, turn_index, seal_id),
            )
        return LedgerDecision(
            seal_id=seal["seal_id"],
            session_id=seal["session_id"],
            mode=seal["mode"],
            allowed_compartments=allowed,
            max_turns=seal["max_turns"],
            turns_used=new_turns_used,
            last_turn_index=turn_index,
            exp_utc=seal["exp_utc"],
            high_water_utc=high_water,
        )

    def get_seal(self, seal_id: str) -> dict[str, Any]:
        seal_id = _require_nonempty_str(seal_id, "seal_id")
        with self._lock:
            self._ensure_open()
            try:
                row = self._conn.execute(_SELECT_SEAL, (seal_id,)).fetchone()
            except sqlite3.Error as exc:
                raise _map_sqlite_error(exc) from exc
        if row is None:
            raise SealNotFoundError(f"seal not found: {seal_id}")
        return _row_to_seal(row)

    def clock_high_water(self) -> int:
        with self._lock:
            self._ensure_open()
            try:
                row = self._conn.execute(
                    "SELECT high_water_utc FROM clock_state WHERE id = 1"
                ).fetchone()
            except sqlite3.Error as exc:
                raise _map_sqlite_error(exc) from exc
        if row is None or not _is_strict_int(row["high_water_utc"]):
            raise LedgerFormatError(
                "clock_state is malformed or missing row id=1"
            )
        return int(row["high_water_utc"])

    def count_consumed_nonces(self) -> int:
        with self._lock:
            self._ensure_open()
            try:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS count FROM consumed_nonces"
                ).fetchone()
            except sqlite3.Error as exc:
                raise _map_sqlite_error(exc) from exc
        if row is None:
            raise LedgerFormatError("cannot count consumed nonces")
        return int(row["count"])

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._ensure_open()
            try:
                clock_rows = self._conn.execute(
                    "SELECT id, high_water_utc FROM clock_state ORDER BY id"
                ).fetchall()
                seal_rows = self._conn.execute(
                    "SELECT seal_id, session_id, mode, allowed_compartments, "
                    "max_turns, turns_used, last_turn_index, exp_utc, "
                    "created_utc FROM seals ORDER BY seal_id"
                ).fetchall()
                nonce_rows = self._conn.execute(
                    "SELECT jti, seal_id, consumed_utc FROM consumed_nonces "
                    "ORDER BY jti"
                ).fetchall()
                revoked_rows = self._conn.execute(
                    "SELECT seal_id, revoked_utc, reason FROM revoked_seals "
                    "ORDER BY seal_id"
                ).fetchall()
            except sqlite3.Error as exc:
                raise _map_sqlite_error(exc) from exc
        clock_state = [
            {
                "id": _require_stored_int(row["id"], "clock_state.id"),
                "high_water_utc": _require_stored_int(
                    row["high_water_utc"], "clock_state.high_water_utc"
                ),
            }
            for row in clock_rows
        ]
        seals = [_row_to_seal(row) for row in seal_rows]
        consumed_nonces = []
        for row in nonce_rows:
            jti = row["jti"]
            seal_id = row["seal_id"]
            if not isinstance(jti, str) or not jti:
                raise LedgerFormatError("consumed_nonces row has invalid jti")
            if not isinstance(seal_id, str) or not seal_id:
                raise LedgerFormatError(
                    "consumed_nonces row has invalid seal_id"
                )
            consumed_nonces.append(
                {
                    "jti": jti,
                    "seal_id": seal_id,
                    "consumed_utc": _require_stored_int(
                        row["consumed_utc"], "consumed_nonces.consumed_utc"
                    ),
                }
            )
        revoked_seals = []
        for row in revoked_rows:
            seal_id = row["seal_id"]
            reason = row["reason"]
            if not isinstance(seal_id, str) or not seal_id:
                raise LedgerFormatError("revoked_seals row has invalid seal_id")
            if not isinstance(reason, str):
                raise LedgerFormatError("revoked_seals row has invalid reason")
            revoked_seals.append(
                {
                    "seal_id": seal_id,
                    "revoked_utc": _require_stored_int(
                        row["revoked_utc"], "revoked_seals.revoked_utc"
                    ),
                    "reason": reason,
                }
            )
        return {
            "clock_state": clock_state,
            "seals": seals,
            "consumed_nonces": consumed_nonces,
            "revoked_seals": revoked_seals,
        }

    def import_legacy_json(
        self,
        path: str | os.PathLike[str],
        *,
        now_utc: int | None = None,
    ) -> int:
        entries = _parse_legacy_ledger_file(path)
        now = _resolve_now(now_utc)
        with self._immediate_transaction() as conn:
            self._check_and_bump_clock(conn, now)
            for nonce, turns in entries:
                seal_id = f"legacy:{nonce}"
                max_turns = len(turns)
                turns_used = len(turns)
                last_turn_index = max(turns) if turns else -1
                try:
                    conn.execute(
                        "INSERT INTO seals (seal_id, session_id, mode, "
                        "allowed_compartments, max_turns, turns_used, "
                        "last_turn_index, exp_utc, created_utc) "
                        "VALUES (?, ?, 'master', '[]', ?, ?, ?, ?, ?)",
                        (
                            seal_id,
                            nonce,
                            max_turns,
                            turns_used,
                            last_turn_index,
                            LEGACY_EXP_UTC,
                            now,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    if (
                        conn.execute(
                            "SELECT 1 FROM seals WHERE seal_id = ?", (seal_id,)
                        ).fetchone()
                        is not None
                    ):
                        raise SealExistsError(
                            f"seal already exists: {seal_id}"
                        ) from exc
                    raise LedgerError(
                        f"failed to import legacy seal: {seal_id}"
                    ) from exc
        return len(entries)

    def import_legacy_session_ledger(
        self,
        path: str | os.PathLike[str],
        *,
        now_utc: int | None = None,
    ) -> int:
        return self.import_legacy_json(path, now_utc=now_utc)
