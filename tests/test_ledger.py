import json
import os
import sqlite3
import stat
import threading
import time
from pathlib import Path

import pytest

from onyx.state.ledger import (
    CLOCK_ROLLBACK_TOLERANCE_SECONDS,
    LEGACY_EXP_UTC,
    ClockRollbackError,
    CompartmentDeniedError,
    Ledger,
    LedgerBusyError,
    LedgerDecision,
    LedgerError,
    LedgerFormatError,
    NonceReplayError,
    ReplayError,
    SealExistsError,
    SealExpiredError,
    SealNotFoundError,
    SealRevokedError,
    TurnCapError,
    TurnReplayError,
)

NOW = 1_700_000_000
EXP = NOW + 3600
ALLOWED = ["meta_audit", "summary_public", "redacted_diff"]


def register(
    ledger: Ledger,
    seal_id: str = "seal-1",
    *,
    session_id: str = "session-1",
    mode: str = "biscuit",
    allowed: list[str] | None = None,
    max_turns: int = 5,
    exp_utc: int = EXP,
    now_utc: int = NOW,
    created_utc: int | None = None,
) -> dict:
    return ledger.register_seal(
        seal_id,
        session_id,
        mode,
        ALLOWED if allowed is None else allowed,
        max_turns,
        exp_utc,
        created_utc=created_utc,
        now_utc=now_utc,
    )


def write_legacy(path: Path, payload: object) -> Path:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return path


@pytest.fixture
def ledger_path(tmp_path):
    return tmp_path / "state" / "ledger.sqlite3"


@pytest.fixture
def ledger(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as instance:
        yield instance


def test_pragmas_exact_schema_and_constraints(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as led:
        conn = led._conn
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert led.clock_high_water() == NOW

        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        assert tables == [
            "clock_state",
            "consumed_nonces",
            "revoked_seals",
            "seals",
        ]
        columns = {
            table: [
                tuple(row)[1:6]
                for row in conn.execute(f"PRAGMA table_info({table})")
            ]
            for table in tables
        }
        assert columns["clock_state"] == [
            ("id", "INTEGER", 0, None, 1),
            ("high_water_utc", "INTEGER", 1, None, 0),
        ]
        assert columns["seals"] == [
            ("seal_id", "TEXT", 0, None, 1),
            ("session_id", "TEXT", 1, None, 0),
            ("mode", "TEXT", 1, None, 0),
            ("allowed_compartments", "TEXT", 1, None, 0),
            ("max_turns", "INTEGER", 1, None, 0),
            ("turns_used", "INTEGER", 1, "0", 0),
            ("last_turn_index", "INTEGER", 1, "-1", 0),
            ("exp_utc", "INTEGER", 1, None, 0),
            ("created_utc", "INTEGER", 1, None, 0),
        ]
        assert columns["consumed_nonces"] == [
            ("jti", "TEXT", 0, None, 1),
            ("seal_id", "TEXT", 1, None, 0),
            ("consumed_utc", "INTEGER", 1, None, 0),
        ]
        assert columns["revoked_seals"] == [
            ("seal_id", "TEXT", 0, None, 1),
            ("revoked_utc", "INTEGER", 1, None, 0),
            ("reason", "TEXT", 1, "''", 0),
        ]

        fk_rows = conn.execute(
            "PRAGMA foreign_key_list(consumed_nonces)"
        ).fetchall()
        assert len(fk_rows) == 1
        assert fk_rows[0]["table"] == "seals"
        assert fk_rows[0]["from"] == "seal_id"
        assert fk_rows[0]["to"] == "seal_id"

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO consumed_nonces (jti, seal_id, consumed_utc) "
                "VALUES ('orphan', 'missing-seal', ?)",
                (NOW,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO seals (seal_id, session_id, mode, "
                "allowed_compartments, max_turns, exp_utc, created_utc) "
                "VALUES ('bad-mode', 's', 'invalid', '[]', 1, ?, ?)",
                (EXP, NOW),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO clock_state (id, high_water_utc) VALUES (2, ?)",
                (NOW,),
            )

    raw = sqlite3.connect(str(ledger_path))
    try:
        assert raw.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 1
        assert [
            row[0]
            for row in raw.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "ORDER BY name"
            )
            if not row[0].startswith("sqlite_")
        ] == ["clock_state", "consumed_nonces", "revoked_seals", "seals"]
    finally:
        raw.close()


@pytest.mark.skipif(
    os.name == "nt",
    reason="POSIX mode bits only; Windows ACL limitation is documented",
)
def test_posix_file_permissions_are_0600(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as led:
        register(led)
        candidates = [
            ledger_path,
            Path(str(ledger_path) + "-wal"),
            Path(str(ledger_path) + "-shm"),
        ]
        seen = 0
        for candidate in candidates:
            if candidate.exists():
                seen += 1
                assert stat.S_IMODE(candidate.stat().st_mode) == 0o600
        assert seen >= 1


def test_windows_acl_limitation_is_documented():
    import onyx.state.ledger as ledger_module

    doc = ledger_module.__doc__ or ""
    assert "0o600" in doc
    assert "Windows" in doc
    assert "ACL" in doc
    if os.name == "nt":
        assert "os.chmod" in doc


def test_invalid_database_and_schema_rejected(tmp_path):
    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"this is definitely not a sqlite database file")
    with pytest.raises(LedgerFormatError):
        Ledger(garbage, now_utc=NOW)

    future = tmp_path / "future.db"
    conn = sqlite3.connect(str(future))
    conn.execute("PRAGMA user_version = 2")
    conn.close()
    with pytest.raises(LedgerFormatError):
        Ledger(future, now_utc=NOW)

    wrong_schema = tmp_path / "wrong.db"
    conn = sqlite3.connect(str(wrong_schema))
    conn.execute(
        "CREATE TABLE clock_state (id INTEGER PRIMARY KEY, high_water_utc TEXT)"
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    with pytest.raises(LedgerFormatError):
        Ledger(wrong_schema, now_utc=NOW)

    with pytest.raises(LedgerFormatError):
        Ledger(tmp_path, now_utc=NOW)

    with pytest.raises(ValueError):
        Ledger(tmp_path / "bad-now.db", now_utc=True)
    with pytest.raises(ValueError):
        Ledger(tmp_path / "bad-now.db", now_utc=1.5)
    assert not (tmp_path / "bad-now.db").exists()


def test_corrupt_rows_raise_format_errors(tmp_path):
    db = tmp_path / "corrupt-rows.db"
    with Ledger(db, now_utc=NOW) as led:
        register(led)
        led._conn.execute(
            "UPDATE seals SET allowed_compartments = 'not-json' "
            "WHERE seal_id = 'seal-1'"
        )
        with pytest.raises(LedgerFormatError):
            led.get_seal("seal-1")
        with pytest.raises(LedgerFormatError):
            led.authorize_turn(
                "seal-1",
                turn_index=1,
                requested_compartments=["meta_audit"],
                now_utc=NOW,
            )
        with pytest.raises(LedgerFormatError):
            led.snapshot()
        led._conn.execute("DELETE FROM clock_state")
        with pytest.raises(LedgerFormatError):
            led.clock_high_water()


def test_context_manager_close_and_exception_propagation(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as led:
        assert isinstance(led, Ledger)
        register(led)
    with pytest.raises(LedgerError):
        led.get_seal("seal-1")
    with pytest.raises(LedgerError):
        led.clock_high_water()
    with pytest.raises(LedgerError):
        led.snapshot()
    with pytest.raises(LedgerError):
        led.authorize_turn(
            "seal-1",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=NOW,
        )
    led.close()
    led.close()

    with pytest.raises(RuntimeError, match="boom"):
        with Ledger(ledger_path, now_utc=NOW) as other:
            raise RuntimeError("boom")
    with pytest.raises(LedgerError):
        other.get_seal("seal-1")

    with Ledger(ledger_path, now_utc=NOW) as reopened:
        assert reopened.get_seal("seal-1")["turns_used"] == 0


def test_state_persists_across_reopen(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as first:
        register(first, max_turns=2)
        decision = first.authorize_turn(
            "seal-1",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 5,
        )
        assert decision.turns_used == 1
    with Ledger(ledger_path, now_utc=NOW + 100) as second:
        assert second.clock_high_water() == NOW + 5
        seal = second.get_seal("seal-1")
        assert seal["turns_used"] == 1
        assert seal["last_turn_index"] == 1
        with pytest.raises(TurnReplayError):
            second.authorize_turn(
                "seal-1",
                turn_index=1,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 5,
            )
        with pytest.raises(ClockRollbackError):
            second.authorize_turn(
                "seal-1",
                turn_index=2,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 5 - 61,
            )
        assert second.clock_high_water() == NOW + 5
        ok = second.authorize_turn(
            "seal-1",
            turn_index=2,
            requested_compartments=["summary_public"],
            now_utc=NOW + 6,
        )
        assert ok.turns_used == 2
        assert ok.high_water_utc == NOW + 6
        assert second.clock_high_water() == NOW + 6


def test_register_and_get_seal_canonical_storage(ledger):
    result = ledger.register_seal(
        "seal-1",
        "session-1",
        "biscuit",
        ["summary_public", "meta_audit"],
        4,
        NOW + 500,
        created_utc=NOW - 10,
        now_utc=NOW,
    )
    assert result == {
        "seal_id": "seal-1",
        "session_id": "session-1",
        "mode": "biscuit",
        "allowed_compartments": ["meta_audit", "summary_public"],
        "max_turns": 4,
        "turns_used": 0,
        "last_turn_index": -1,
        "exp_utc": NOW + 500,
        "created_utc": NOW - 10,
    }
    assert ledger.get_seal("seal-1") == result
    raw = ledger._conn.execute(
        "SELECT allowed_compartments, turns_used, last_turn_index "
        "FROM seals WHERE seal_id = 'seal-1'"
    ).fetchone()
    assert raw["allowed_compartments"] == '["meta_audit","summary_public"]'
    assert raw["turns_used"] == 0
    assert raw["last_turn_index"] == -1
    copy = ledger.get_seal("seal-1")
    copy["allowed_compartments"].append("raw_pii_vault")
    assert ledger.get_seal("seal-1")["allowed_compartments"] == [
        "meta_audit",
        "summary_public",
    ]
    with pytest.raises(SealNotFoundError):
        ledger.get_seal("missing")
    with pytest.raises(ValueError):
        ledger.get_seal("")
    assert ledger.clock_high_water() == NOW


@pytest.mark.parametrize("mode", ["master", "biscuit", "offline_bundle"])
def test_register_accepts_all_modes(ledger, mode):
    seal = register(ledger, seal_id=f"seal-{mode}", mode=mode)
    assert seal["mode"] == mode
    assert seal["session_id"] == "session-1"
    assert seal["allowed_compartments"] == [
        "meta_audit",
        "redacted_diff",
        "summary_public",
    ]


def test_register_validation_duplicate_and_rollback(ledger):
    register(ledger)
    before = ledger.snapshot()
    with pytest.raises(SealExistsError):
        register(ledger, now_utc=NOW + 500)
    assert ledger.snapshot() == before
    assert ledger.clock_high_water() == NOW

    invalid_cases = [
        {"seal_id": ""},
        {"seal_id": 123},
        {"session_id": ""},
        {"session_id": 5},
        {"mode": "unknown"},
        {"mode": None},
        {"allowed": []},
        {"allowed": "meta_audit"},
        {"allowed": ["meta_audit", "meta_audit"]},
        {"allowed": [""]},
        {"allowed": [1]},
        {"allowed": ["meta_audit", 2]},
        {"max_turns": 0},
        {"max_turns": -1},
        {"max_turns": True},
        {"max_turns": 1.0},
        {"exp_utc": True},
        {"exp_utc": 1.5},
        {"created_utc": True},
        {"now_utc": True},
        {"now_utc": 1.5},
    ]
    for case in invalid_cases:
        kwargs = dict(case)
        seal_id = kwargs.pop("seal_id", "seal-new")
        with pytest.raises(ValueError):
            register(ledger, seal_id=seal_id, **kwargs)
        assert ledger.snapshot() == before
        assert ledger.clock_high_water() == NOW


def test_authorize_sequential_and_monotonic_turns(ledger):
    register(ledger, max_turns=5, allowed=ALLOWED)
    first = ledger.authorize_turn(
        "seal-1",
        turn_index=1,
        requested_compartments=["summary_public"],
        now_utc=NOW + 1,
    )
    assert isinstance(first, LedgerDecision)
    assert first == LedgerDecision(
        seal_id="seal-1",
        session_id="session-1",
        mode="biscuit",
        allowed_compartments=("meta_audit", "redacted_diff", "summary_public"),
        max_turns=5,
        turns_used=1,
        last_turn_index=1,
        exp_utc=EXP,
        high_water_utc=NOW + 1,
    )
    second = ledger.authorize_turn(
        "seal-1",
        turn_index=2,
        requested_compartments=["meta_audit", "summary_public"],
        now_utc=NOW + 2,
    )
    assert second.turns_used == 2
    assert second.last_turn_index == 2
    assert second.allowed_compartments == (
        "meta_audit",
        "redacted_diff",
        "summary_public",
    )
    gap = ledger.authorize_turn(
        "seal-1",
        turn_index=5,
        requested_compartments=["redacted_diff"],
        now_utc=NOW + 3,
    )
    assert gap.turns_used == 3
    assert gap.last_turn_index == 5
    assert gap.high_water_utc == NOW + 3
    seal = ledger.get_seal("seal-1")
    assert seal["turns_used"] == 3
    assert seal["last_turn_index"] == 5
    assert ledger.clock_high_water() == NOW + 3


def test_turn_replay_rejected_and_state_unchanged(ledger):
    assert ReplayError is TurnReplayError
    register(ledger, max_turns=5)
    ledger.authorize_turn(
        "seal-1",
        turn_index=3,
        requested_compartments=["meta_audit"],
        now_utc=NOW + 10,
    )
    before = ledger.snapshot()
    for bad_turn in (3, 2, 0, -1):
        with pytest.raises(TurnReplayError):
            ledger.authorize_turn(
                "seal-1",
                turn_index=bad_turn,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 500,
                jti="must-not-consume",
            )
        assert ledger.snapshot() == before
        assert ledger.clock_high_water() == NOW + 10
        assert ledger.count_consumed_nonces() == 0
    higher = ledger.authorize_turn(
        "seal-1",
        turn_index=4,
        requested_compartments=["meta_audit"],
        now_utc=NOW + 11,
    )
    assert higher.last_turn_index == 4
    assert higher.turns_used == 2


def test_turn_cap_and_precedence(ledger):
    register(ledger, max_turns=2)
    ledger.authorize_turn(
        "seal-1",
        turn_index=1,
        requested_compartments=["meta_audit"],
        now_utc=NOW,
    )
    ledger.authorize_turn(
        "seal-1",
        turn_index=2,
        requested_compartments=["meta_audit"],
        now_utc=NOW,
    )
    before = ledger.snapshot()
    for bad_turn in (3, 2, 0, 100):
        with pytest.raises(TurnCapError):
            ledger.authorize_turn(
                "seal-1",
                turn_index=bad_turn,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 60,
                jti="cap-jti",
            )
        assert ledger.snapshot() == before
        assert ledger.count_consumed_nonces() == 0


def test_expiry_boundary(ledger):
    register(ledger, seal_id="expiring", exp_utc=NOW + 10)
    ok = ledger.authorize_turn(
        "expiring",
        turn_index=1,
        requested_compartments=["meta_audit"],
        now_utc=NOW + 9,
    )
    assert ok.turns_used == 1
    before = ledger.snapshot()
    with pytest.raises(SealExpiredError):
        ledger.authorize_turn(
            "expiring",
            turn_index=2,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 10,
            jti="expired-jti",
        )
    assert ledger.snapshot() == before
    assert ledger.clock_high_water() == NOW + 9
    assert ledger.count_consumed_nonces() == 0


def test_authorize_unknown_seal(ledger):
    before = ledger.snapshot()
    with pytest.raises(SealNotFoundError):
        ledger.authorize_turn(
            "missing",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=NOW,
            jti="unknown-jti",
        )
    assert ledger.snapshot() == before
    assert ledger.count_consumed_nonces() == 0


def test_authorize_argument_validation(ledger):
    register(ledger)
    before = ledger.snapshot()
    bad_calls = [
        {"seal_id": "", "turn_index": 1, "requested_compartments": ["meta_audit"]},
        {"seal_id": 5, "turn_index": 1, "requested_compartments": ["meta_audit"]},
        {"seal_id": "seal-1", "turn_index": True, "requested_compartments": ["meta_audit"]},
        {"seal_id": "seal-1", "turn_index": 1.0, "requested_compartments": ["meta_audit"]},
        {"seal_id": "seal-1", "turn_index": "1", "requested_compartments": ["meta_audit"]},
        {"seal_id": "seal-1", "turn_index": 1, "requested_compartments": []},
        {"seal_id": "seal-1", "turn_index": 1, "requested_compartments": "meta_audit"},
        {
            "seal_id": "seal-1",
            "turn_index": 1,
            "requested_compartments": ["meta_audit", "meta_audit"],
        },
        {"seal_id": "seal-1", "turn_index": 1, "requested_compartments": [""]},
        {"seal_id": "seal-1", "turn_index": 1, "requested_compartments": [1]},
        {
            "seal_id": "seal-1",
            "turn_index": 1,
            "requested_compartments": ["meta_audit"],
            "now_utc": True,
        },
        {
            "seal_id": "seal-1",
            "turn_index": 1,
            "requested_compartments": ["meta_audit"],
            "now_utc": 1.5,
        },
        {
            "seal_id": "seal-1",
            "turn_index": 1,
            "requested_compartments": ["meta_audit"],
            "jti": "",
        },
        {
            "seal_id": "seal-1",
            "turn_index": 1,
            "requested_compartments": ["meta_audit"],
            "jti": 123,
        },
    ]
    for kwargs in bad_calls:
        with pytest.raises(ValueError):
            ledger.authorize_turn(**kwargs)
        assert ledger.snapshot() == before


def test_compartment_subset_allowed_and_denied(ledger):
    register(ledger, allowed=["summary_public", "meta_audit"])
    subset = ledger.authorize_turn(
        "seal-1",
        turn_index=1,
        requested_compartments=["meta_audit"],
        now_utc=NOW,
    )
    assert subset.turns_used == 1
    assert subset.allowed_compartments == ("meta_audit", "summary_public")
    both = ledger.authorize_turn(
        "seal-1",
        turn_index=2,
        requested_compartments=["summary_public", "meta_audit"],
        now_utc=NOW,
    )
    assert both.turns_used == 2
    before = ledger.snapshot()
    with pytest.raises(CompartmentDeniedError):
        ledger.authorize_turn(
            "seal-1",
            turn_index=3,
            requested_compartments=["raw_pii_vault"],
            now_utc=NOW + 50,
            jti="never-consumed",
        )
    assert ledger.snapshot() == before
    with pytest.raises(CompartmentDeniedError):
        ledger.authorize_turn(
            "seal-1",
            turn_index=3,
            requested_compartments=["meta_audit", "full_reasoning"],
            now_utc=NOW + 50,
        )
    assert ledger.snapshot() == before
    assert ledger.count_consumed_nonces() == 0
    assert ledger.clock_high_water() == NOW
    valid = ledger.authorize_turn(
        "seal-1",
        turn_index=3,
        requested_compartments=["summary_public"],
        now_utc=NOW,
        jti="never-consumed",
    )
    assert valid.turns_used == 3
    assert ledger.count_consumed_nonces() == 1


def test_revocation_unknown_idempotent_and_authorize_blocked(ledger):
    before = ledger.snapshot()
    with pytest.raises(SealNotFoundError):
        ledger.revoke_seal("missing", "no such seal", now_utc=NOW + 50)
    assert ledger.snapshot() == before
    with pytest.raises(ValueError):
        ledger.revoke_seal("", now_utc=NOW)
    with pytest.raises(ValueError):
        ledger.revoke_seal("seal-1", reason=5, now_utc=NOW)

    register(ledger, "seal-1", max_turns=5)
    assert ledger.is_revoked("seal-1") is False
    assert ledger.is_revoked("missing") is False
    with pytest.raises(ValueError):
        ledger.is_revoked("")

    stamp = ledger.revoke_seal("seal-1", "compromised", now_utc=NOW + 10)
    assert stamp == NOW + 10
    assert ledger.is_revoked("seal-1") is True
    assert ledger.clock_high_water() == NOW + 10
    assert ledger.snapshot()["revoked_seals"] == [
        {
            "seal_id": "seal-1",
            "revoked_utc": NOW + 10,
            "reason": "compromised",
        }
    ]
    again = ledger.revoke_seal("seal-1", "different reason", now_utc=NOW + 20)
    assert again == NOW + 10
    assert ledger.snapshot()["revoked_seals"] == [
        {
            "seal_id": "seal-1",
            "revoked_utc": NOW + 10,
            "reason": "compromised",
        }
    ]
    assert ledger.clock_high_water() == NOW + 20
    before_authorize = ledger.snapshot()
    with pytest.raises(SealRevokedError):
        ledger.authorize_turn(
            "seal-1",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 30,
            jti="revoked-jti",
        )
    assert ledger.snapshot() == before_authorize
    assert ledger.count_consumed_nonces() == 0
    assert ledger.get_seal("seal-1")["turns_used"] == 0


def test_revocation_precedes_expiry_and_turn_cap(ledger):
    register(ledger, "seal-rev", max_turns=1, exp_utc=NOW + 1)
    ledger.revoke_seal("seal-rev", "revoked", now_utc=NOW)
    with pytest.raises(SealRevokedError):
        ledger.authorize_turn(
            "seal-rev",
            turn_index=2,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 1000,
        )


def test_clock_rollback_tolerance_boundary_and_high_water(ledger_path):
    assert CLOCK_ROLLBACK_TOLERANCE_SECONDS == 60
    with Ledger(ledger_path, now_utc=1000) as led:
        register(led, allowed=ALLOWED, max_turns=10, exp_utc=100_000, now_utc=1000)
        first = led.authorize_turn(
            "seal-1",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=1000,
        )
        assert first.high_water_utc == 1000
        within = led.authorize_turn(
            "seal-1",
            turn_index=2,
            requested_compartments=["meta_audit"],
            now_utc=950,
        )
        assert within.high_water_utc == 1000
        assert led.clock_high_water() == 1000
        before = led.snapshot()
        for bad_now in (939, 940 - 1, 0, -1000):
            with pytest.raises(ClockRollbackError) as excinfo:
                led.authorize_turn(
                    "seal-1",
                    turn_index=3,
                    requested_compartments=["meta_audit"],
                    now_utc=bad_now,
                    jti="rollback-jti",
                )
            assert "ERR_CLOCK_ROLLBACK" in str(excinfo.value)
            assert led.snapshot() == before
            assert led.clock_high_water() == 1000
            assert led.count_consumed_nonces() == 0
        boundary = led.authorize_turn(
            "seal-1",
            turn_index=3,
            requested_compartments=["meta_audit"],
            now_utc=940,
        )
        assert boundary.high_water_utc == 1000
        assert boundary.turns_used == 3
        later = led.authorize_turn(
            "seal-1",
            turn_index=4,
            requested_compartments=["meta_audit"],
            now_utc=1061,
        )
        assert later.high_water_utc == 1061
        before_rollback = led.snapshot()
        with pytest.raises(ClockRollbackError):
            led.authorize_turn(
                "seal-1",
                turn_index=5,
                requested_compartments=["meta_audit"],
                now_utc=1000,
            )
        assert led.snapshot() == before_rollback
        assert led.clock_high_water() == 1061
        new_boundary = led.authorize_turn(
            "seal-1",
            turn_index=5,
            requested_compartments=["meta_audit"],
            now_utc=1001,
        )
        assert new_boundary.turns_used == 5
        assert new_boundary.high_water_utc == 1061


def test_clock_rollback_checks_register_revoke_and_unknown_seal(ledger):
    register(ledger, "seal-1", max_turns=3)
    ledger.authorize_turn(
        "seal-1",
        turn_index=1,
        requested_compartments=["meta_audit"],
        now_utc=NOW + 500,
    )
    before = ledger.snapshot()
    with pytest.raises(ClockRollbackError):
        register(ledger, "seal-new", now_utc=NOW + 439)
    assert ledger.snapshot() == before
    with pytest.raises(ClockRollbackError):
        ledger.revoke_seal("seal-1", "too early", now_utc=NOW + 439)
    assert ledger.snapshot() == before
    with pytest.raises(ClockRollbackError) as excinfo:
        ledger.authorize_turn(
            "unknown-seal",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 439,
        )
    assert "ERR_CLOCK_ROLLBACK" in str(excinfo.value)
    assert ledger.snapshot() == before
    boundary = register(ledger, "seal-boundary", now_utc=NOW + 440)
    assert boundary["created_utc"] == NOW + 440
    assert ledger.clock_high_water() == NOW + 500


def test_jti_single_use_global_and_atomic(ledger):
    register(ledger, "seal-a", max_turns=5)
    register(ledger, "seal-b", max_turns=5)
    assert ledger.count_consumed_nonces() == 0
    first = ledger.authorize_turn(
        "seal-a",
        turn_index=1,
        requested_compartments=["meta_audit"],
        now_utc=NOW + 1,
        jti="jti-1",
    )
    assert first.turns_used == 1
    assert ledger.count_consumed_nonces() == 1
    assert ledger.snapshot()["consumed_nonces"] == [
        {"jti": "jti-1", "seal_id": "seal-a", "consumed_utc": NOW + 1}
    ]
    before = ledger.snapshot()
    with pytest.raises(NonceReplayError):
        ledger.authorize_turn(
            "seal-a",
            turn_index=2,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 10,
            jti="jti-1",
        )
    assert ledger.snapshot() == before
    assert ledger.get_seal("seal-a")["turns_used"] == 1
    assert ledger.get_seal("seal-a")["last_turn_index"] == 1
    assert ledger.clock_high_water() == NOW + 1
    with pytest.raises(NonceReplayError):
        ledger.authorize_turn(
            "seal-b",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 10,
            jti="jti-1",
        )
    assert ledger.snapshot() == before
    assert ledger.get_seal("seal-b")["turns_used"] == 0
    assert ledger.get_seal("seal-b")["last_turn_index"] == -1
    second = ledger.authorize_turn(
        "seal-b",
        turn_index=1,
        requested_compartments=["meta_audit"],
        now_utc=NOW + 10,
        jti="jti-2",
    )
    assert second.turns_used == 1
    assert ledger.count_consumed_nonces() == 2
    no_jti = ledger.authorize_turn(
        "seal-a",
        turn_index=2,
        requested_compartments=["meta_audit"],
        now_utc=NOW + 10,
    )
    assert no_jti.turns_used == 2
    assert ledger.count_consumed_nonces() == 2
    assert ledger.snapshot()["consumed_nonces"] == [
        {"jti": "jti-1", "seal_id": "seal-a", "consumed_utc": NOW + 1},
        {"jti": "jti-2", "seal_id": "seal-b", "consumed_utc": NOW + 10},
    ]


def test_snapshot_sorted_json_safe_and_isolated(ledger):
    register(ledger, "seal-b", max_turns=2)
    register(ledger, "seal-a", max_turns=2)
    ledger.revoke_seal("seal-b", "done", now_utc=NOW + 1)
    ledger.authorize_turn(
        "seal-a",
        turn_index=1,
        requested_compartments=["meta_audit"],
        now_utc=NOW + 2,
        jti="jti-a",
    )
    snap = ledger.snapshot()
    assert [seal["seal_id"] for seal in snap["seals"]] == ["seal-a", "seal-b"]
    assert snap["clock_state"] == [{"id": 1, "high_water_utc": NOW + 2}]
    assert snap["consumed_nonces"] == [
        {"jti": "jti-a", "seal_id": "seal-a", "consumed_utc": NOW + 2}
    ]
    assert snap["revoked_seals"] == [
        {"seal_id": "seal-b", "revoked_utc": NOW + 1, "reason": "done"}
    ]
    assert json.loads(json.dumps(snap, sort_keys=True)) == snap
    snap["seals"][0]["allowed_compartments"].append("raw_pii_vault")
    assert "raw_pii_vault" not in ledger.get_seal("seal-a")["allowed_compartments"]
    assert ledger.count_consumed_nonces() == 1


def test_concurrent_same_seal_turn_exactly_one_wins(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as setup:
        register(setup, "seal-race", max_turns=10, exp_utc=NOW + 3600)
    ledger_a = Ledger(ledger_path, now_utc=NOW)
    ledger_b = Ledger(ledger_path, now_utc=NOW)
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, object]] = []
    outcomes_lock = threading.Lock()

    def worker(instance: Ledger) -> None:
        barrier.wait()
        try:
            decision = instance.authorize_turn(
                "seal-race",
                turn_index=1,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 1,
                jti="race-jti",
            )
            result: tuple[str, object] = ("ok", decision)
        except LedgerError as exc:
            result = ("err", exc)
        with outcomes_lock:
            outcomes.append(result)

    threads = [
        threading.Thread(target=worker, args=(ledger_a,)),
        threading.Thread(target=worker, args=(ledger_b,)),
    ]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert not any(thread.is_alive() for thread in threads)
        assert len(outcomes) == 2
        successes = [value for status, value in outcomes if status == "ok"]
        failures = [value for status, value in outcomes if status == "err"]
        assert len(successes) == 1
        assert len(failures) == 1
        assert isinstance(
            failures[0],
            (
                TurnReplayError,
                NonceReplayError,
                TurnCapError,
                SealExpiredError,
                LedgerBusyError,
            ),
        )
        seal = ledger_a.get_seal("seal-race")
        assert seal["turns_used"] == 1
        assert seal["last_turn_index"] == 1
        assert ledger_a.count_consumed_nonces() == 1
        assert ledger_a.clock_high_water() == NOW + 1
        assert ledger_b.get_seal("seal-race")["turns_used"] == 1
    finally:
        ledger_a.close()
        ledger_b.close()


def test_concurrent_same_jti_different_seals_exactly_one_wins(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as setup:
        register(setup, "seal-a", max_turns=5)
        register(setup, "seal-b", max_turns=5)
    ledger_a = Ledger(ledger_path, now_utc=NOW)
    ledger_b = Ledger(ledger_path, now_utc=NOW)
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, str, object]] = []
    outcomes_lock = threading.Lock()

    def worker(instance: Ledger, seal_id: str) -> None:
        barrier.wait()
        try:
            decision = instance.authorize_turn(
                seal_id,
                turn_index=1,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 1,
                jti="shared-jti",
            )
            result: tuple[str, str, object] = (seal_id, "ok", decision)
        except LedgerError as exc:
            result = (seal_id, "err", exc)
        with outcomes_lock:
            outcomes.append(result)

    threads = [
        threading.Thread(target=worker, args=(ledger_a, "seal-a")),
        threading.Thread(target=worker, args=(ledger_b, "seal-b")),
    ]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert not any(thread.is_alive() for thread in threads)
        successes = [item for item in outcomes if item[1] == "ok"]
        failures = [item for item in outcomes if item[1] == "err"]
        assert len(successes) == 1
        assert len(failures) == 1
        assert isinstance(failures[0][2], NonceReplayError)
        assert ledger_a.count_consumed_nonces() == 1
        seal_a = ledger_a.get_seal("seal-a")
        seal_b = ledger_a.get_seal("seal-b")
        assert seal_a["turns_used"] + seal_b["turns_used"] == 1
        winner = successes[0][0]
        assert ledger_a.get_seal(winner)["turns_used"] == 1
        assert ledger_a.clock_high_water() == NOW + 1
        assert ledger_a.snapshot()["consumed_nonces"] == [
            {"jti": "shared-jti", "seal_id": winner, "consumed_utc": NOW + 1}
        ]
    finally:
        ledger_a.close()
        ledger_b.close()


def test_concurrent_authorize_and_revoke_serialize(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as setup:
        register(setup, "seal-rev-race", max_turns=5, exp_utc=NOW + 1000)
    ledger_a = Ledger(ledger_path, now_utc=NOW)
    ledger_b = Ledger(ledger_path, now_utc=NOW)
    barrier = threading.Barrier(2)
    outcomes: dict[str, tuple[str, object]] = {}
    outcomes_lock = threading.Lock()

    def authorize_worker() -> None:
        barrier.wait()
        try:
            decision = ledger_a.authorize_turn(
                "seal-rev-race",
                turn_index=1,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 1,
            )
            result: tuple[str, object] = ("ok", decision)
        except LedgerError as exc:
            result = ("err", exc)
        with outcomes_lock:
            outcomes["authorize"] = result

    def revoke_worker() -> None:
        barrier.wait()
        try:
            stamp = ledger_b.revoke_seal(
                "seal-rev-race", "race", now_utc=NOW + 1
            )
            result: tuple[str, object] = ("ok", stamp)
        except LedgerError as exc:
            result = ("err", exc)
        with outcomes_lock:
            outcomes["revoke"] = result

    threads = [
        threading.Thread(target=authorize_worker),
        threading.Thread(target=revoke_worker),
    ]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        assert not any(thread.is_alive() for thread in threads)
        assert outcomes["revoke"][0] == "ok"
        assert outcomes["revoke"][1] in (NOW + 1,)
        seal = ledger_a.get_seal("seal-rev-race")
        assert ledger_a.is_revoked("seal-rev-race") is True
        if outcomes["authorize"][0] == "ok":
            assert seal["turns_used"] == 1
            assert seal["last_turn_index"] == 1
        else:
            assert isinstance(outcomes["authorize"][1], SealRevokedError)
            assert seal["turns_used"] == 0
            assert seal["last_turn_index"] == -1
        with pytest.raises(SealRevokedError):
            ledger_a.authorize_turn(
                "seal-rev-race",
                turn_index=2,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 2,
            )
    finally:
        ledger_a.close()
        ledger_b.close()


def test_busy_database_maps_to_ledger_busy_error_without_hanging(ledger_path):
    with Ledger(ledger_path, now_utc=NOW) as setup:
        register(setup, "seal-busy", max_turns=5)
    led = Ledger(ledger_path, now_utc=NOW)
    blocker = sqlite3.connect(str(ledger_path), timeout=1.0, isolation_level=None)
    try:
        led._conn.execute("PRAGMA busy_timeout=50")
        blocker.execute("BEGIN IMMEDIATE")
        before = led.snapshot()
        started = time.monotonic()
        with pytest.raises(LedgerBusyError):
            led.authorize_turn(
                "seal-busy",
                turn_index=1,
                requested_compartments=["meta_audit"],
                now_utc=NOW + 1,
            )
        elapsed = time.monotonic() - started
        assert elapsed < 2.0
        assert led.snapshot() == before
        assert led.get_seal("seal-busy")["turns_used"] == 0
        assert led.get_seal("seal-busy")["last_turn_index"] == -1
        assert led.count_consumed_nonces() == 0
        blocker.execute("ROLLBACK")
        decision = led.authorize_turn(
            "seal-busy",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 1,
        )
        assert decision.turns_used == 1
    finally:
        blocker.close()
        led.close()


def test_import_legacy_json_mapping_and_replay_blocked(ledger, tmp_path):
    legacy = write_legacy(
        tmp_path / "legacy.json",
        {"version": 1, "nonces": {"abc": [1, 2], "empty": []}},
    )
    count = ledger.import_legacy_json(legacy, now_utc=NOW + 50)
    assert count == 2
    assert ledger.clock_high_water() == NOW + 50
    assert ledger.get_seal("legacy:abc") == {
        "seal_id": "legacy:abc",
        "session_id": "abc",
        "mode": "master",
        "allowed_compartments": [],
        "max_turns": 2,
        "turns_used": 2,
        "last_turn_index": 2,
        "exp_utc": LEGACY_EXP_UTC,
        "created_utc": NOW + 50,
    }
    assert ledger.get_seal("legacy:empty") == {
        "seal_id": "legacy:empty",
        "session_id": "empty",
        "mode": "master",
        "allowed_compartments": [],
        "max_turns": 0,
        "turns_used": 0,
        "last_turn_index": -1,
        "exp_utc": LEGACY_EXP_UTC,
        "created_utc": NOW + 50,
    }
    raw = ledger._conn.execute(
        "SELECT allowed_compartments FROM seals WHERE seal_id = 'legacy:abc'"
    ).fetchone()
    assert raw["allowed_compartments"] == "[]"
    assert ledger.count_consumed_nonces() == 0
    before = ledger.snapshot()
    with pytest.raises(TurnCapError):
        ledger.authorize_turn(
            "legacy:abc",
            turn_index=3,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 51,
            jti="legacy-jti",
        )
    assert ledger.snapshot() == before
    with pytest.raises(TurnCapError):
        ledger.authorize_turn(
            "legacy:empty",
            turn_index=1,
            requested_compartments=["meta_audit"],
            now_utc=NOW + 51,
        )
    assert ledger.snapshot() == before
    assert ledger.count_consumed_nonces() == 0
    assert [seal["seal_id"] for seal in ledger.snapshot()["seals"]] == [
        "legacy:abc",
        "legacy:empty",
    ]


def test_import_legacy_gatekeeper_fixture(ledger, tmp_path):
    import gatekeeper as gk

    legacy_path = tmp_path / "gatekeeper-ledger.json"
    session_ledger = gk.SessionLedger(legacy_path)
    session_ledger.consume("nonce-1", 1, 3)
    session_ledger.consume("nonce-1", 2, 3)
    assert ledger.import_legacy_json(legacy_path, now_utc=NOW) == 1
    seal = ledger.get_seal("legacy:nonce-1")
    assert seal["session_id"] == "nonce-1"
    assert seal["mode"] == "master"
    assert seal["allowed_compartments"] == []
    assert seal["max_turns"] == 2
    assert seal["turns_used"] == 2
    assert seal["last_turn_index"] == 2
    assert seal["exp_utc"] == LEGACY_EXP_UTC
    assert seal["created_utc"] == NOW


def test_import_legacy_session_ledger_alias(ledger_path, tmp_path):
    legacy = write_legacy(
        tmp_path / "legacy.json", {"version": 1, "nonces": {"n": [1]}}
    )
    with Ledger(ledger_path, now_utc=NOW) as led:
        assert led.import_legacy_session_ledger(legacy, now_utc=NOW + 5) == 1
        assert led.get_seal("legacy:n")["turns_used"] == 1
        assert led.clock_high_water() == NOW + 5


@pytest.mark.parametrize(
    "content",
    [
        b"{not json",
        b"[]",
        json.dumps({"version": 2, "nonces": {}}).encode(),
        json.dumps({"version": True, "nonces": {}}).encode(),
        json.dumps({"version": 1}).encode(),
        json.dumps({"version": 1, "nonces": []}).encode(),
        json.dumps({"version": 1, "nonces": {"": [1]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": "1"}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [0]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [-1]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [True]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [1.5]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [1, 1]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [2, 1]}}).encode(),
        json.dumps({"version": 1, "nonces": {"n": [1, 3]}}).encode(),
    ],
)
def test_import_legacy_rejects_malformed_files(ledger, tmp_path, content):
    path = tmp_path / "bad-legacy.json"
    path.write_bytes(content)
    before = ledger.snapshot()
    with pytest.raises(LedgerFormatError):
        ledger.import_legacy_json(path, now_utc=NOW + 99)
    assert ledger.snapshot() == before
    assert ledger.clock_high_water() == NOW


def test_import_legacy_missing_or_directory_path(ledger, tmp_path):
    with pytest.raises(LedgerFormatError):
        ledger.import_legacy_json(tmp_path / "missing.json", now_utc=NOW)
    with pytest.raises(LedgerFormatError):
        ledger.import_legacy_json(tmp_path, now_utc=NOW)
    with pytest.raises(ValueError):
        ledger.import_legacy_json(
            write_legacy(tmp_path / "ok.json", {"version": 1, "nonces": {}}),
            now_utc=True,
        )
    assert ledger.clock_high_water() == NOW


def test_import_legacy_atomic_on_conflict(ledger, tmp_path):
    first = write_legacy(
        tmp_path / "first.json", {"version": 1, "nonces": {"dup": [1]}}
    )
    assert ledger.import_legacy_json(first, now_utc=NOW + 1) == 1
    before = ledger.snapshot()
    conflict = write_legacy(
        tmp_path / "conflict.json",
        {"version": 1, "nonces": {"aaa": [1, 2], "dup": [1, 2]}},
    )
    with pytest.raises(SealExistsError):
        ledger.import_legacy_json(conflict, now_utc=NOW + 50)
    assert ledger.snapshot() == before
    assert ledger.clock_high_water() == NOW + 1
    with pytest.raises(SealNotFoundError):
        ledger.get_seal("legacy:aaa")


def test_import_legacy_empty_nonces(ledger, tmp_path):
    path = write_legacy(tmp_path / "empty.json", {"version": 1, "nonces": {}})
    assert ledger.import_legacy_json(path, now_utc=NOW + 10) == 0
    assert ledger.snapshot()["seals"] == []
    assert ledger.clock_high_water() == NOW + 10
