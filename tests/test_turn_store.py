import base64
import copy
import json
import os
import stat
import time

import pytest

from onyx.crypto import keytree as kt
from onyx.state import turn_store as turn_store_mod
from onyx.state.turn_store import (
    TURN_STORE_VERSION,
    TurnNotFoundError,
    TurnStore,
    TurnStoreError,
    TurnStoreExistsError,
    TurnStoreFormatError,
)

K_MASTER = bytes(range(32, 64))
SID = "sess-vector-1"
TURN = 2
SYMBOLIC_MARKER = "SYMBOLIC_PAYLOAD_UNIQUE_MARKER_7f3a"
PLAINTEXT_MARKER = "PLAINTEXT_COMPARTMENT_UNIQUE_MARKER_9c1d"


def _seal(sid=SID, turn=TURN, payload=None, compartments=None):
    if payload is None:
        payload = f"+marker {SYMBOLIC_MARKER} -> node"
    if compartments is None:
        compartments = {
            "meta_audit": f"audit {PLAINTEXT_MARKER}",
            "summary_public": f"summary {PLAINTEXT_MARKER}",
            "redacted_diff": f"diff {PLAINTEXT_MARKER}",
            "full_reasoning": f"reasoning {PLAINTEXT_MARKER}",
            "raw_pii_vault": f"pii {PLAINTEXT_MARKER}",
        }
    return kt.seal_turn(
        k_master=K_MASTER,
        sid=sid,
        turn=turn,
        symbolic_payload=payload,
        compartments=compartments,
    )


def _save(store, sid=SID, turn=TURN, sealed=None, **kwargs):
    if sealed is None:
        sealed = _seal(sid=sid, turn=turn)
    return store.save_turn(
        sid,
        turn,
        sym_sha256=sealed["sym_sha256"],
        compartments=sealed["compartments"],
        **kwargs,
    )


def _record(sealed=None, recorded=1700000000, sid=SID, turn=TURN):
    if sealed is None:
        sealed = _seal(sid=sid, turn=turn)
    return {
        "version": TURN_STORE_VERSION,
        "session_id": sid,
        "turn": turn,
        "sym_sha256": sealed["sym_sha256"],
        "recorded_utc": recorded,
        "compartments": copy.deepcopy(sealed["compartments"]),
    }


def test_constants_and_exception_hierarchy():
    assert TURN_STORE_VERSION == 1
    assert issubclass(TurnNotFoundError, TurnStoreError)
    assert issubclass(TurnStoreFormatError, TurnStoreError)
    assert issubclass(TurnStoreExistsError, TurnStoreError)


def test_save_load_roundtrip_preserves_envelopes_and_hides_plaintext(tmp_path):
    store = TurnStore(tmp_path)
    sealed = _seal()
    original = copy.deepcopy(sealed)

    path = _save(store, sealed=sealed, recorded_utc=1700000000)

    assert path == tmp_path / SID / f"turn_{TURN}.json"
    assert sealed == original
    raw = path.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    assert raw == (
        json.dumps(
            parsed,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
    )
    assert set(parsed) == {
        "version",
        "session_id",
        "turn",
        "sym_sha256",
        "recorded_utc",
        "compartments",
    }
    assert PLAINTEXT_MARKER not in raw
    assert SYMBOLIC_MARKER not in raw
    assert K_MASTER.hex() not in raw
    assert '"k_master"' not in raw

    loaded = store.load_turn(SID, TURN)
    assert loaded == {
        "version": 1,
        "session_id": SID,
        "turn": TURN,
        "sym_sha256": sealed["sym_sha256"],
        "recorded_utc": 1700000000,
        "compartments": sealed["compartments"],
    }
    assert loaded["compartments"] == sealed["compartments"]
    assert type(loaded["recorded_utc"]) is int

    opened = kt.open_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        sym_sha256=loaded["sym_sha256"],
        compartments=loaded["compartments"],
        requested=["meta_audit", "raw_pii_vault"],
    )
    assert opened["meta_audit"].decode("utf-8") == f"audit {PLAINTEXT_MARKER}"
    assert opened["raw_pii_vault"].decode("utf-8") == f"pii {PLAINTEXT_MARKER}"

    assert [entry.name for entry in path.parent.iterdir()] == [path.name]

    loaded["compartments"].clear()
    reloaded = store.load_turn(SID, TURN)
    assert len(reloaded["compartments"]) == 5


def test_default_recorded_utc_is_integer_timestamp(tmp_path):
    store = TurnStore(tmp_path)
    before = int(time.time())
    _save(store)
    after = int(time.time())
    recorded = store.load_turn(SID, TURN)["recorded_utc"]
    assert type(recorded) is int
    assert before <= recorded <= after


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits only")
def test_file_mode_is_0600_on_posix(tmp_path):
    store = TurnStore(tmp_path)
    path = _save(store, recorded_utc=1)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_duplicate_rejected_without_overwrite_and_replaced_with_overwrite(tmp_path):
    store = TurnStore(tmp_path)
    first = _seal()
    path = _save(store, sealed=first, recorded_utc=100)
    second = _seal(payload=f"+other {SYMBOLIC_MARKER} -> node")

    with pytest.raises(TurnStoreExistsError):
        _save(store, sealed=second, overwrite=False)

    still_first = store.load_turn(SID, TURN)
    assert still_first["recorded_utc"] == 100
    assert still_first["compartments"] == first["compartments"]
    assert still_first["sym_sha256"] == first["sym_sha256"]

    _save(store, sealed=second, recorded_utc=200, overwrite=True)
    replaced = store.load_turn(SID, TURN)
    assert replaced["recorded_utc"] == 200
    assert replaced["compartments"] == second["compartments"]
    assert replaced["sym_sha256"] == second["sym_sha256"]
    assert replaced["compartments"] != first["compartments"]
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]


def test_turn_exists_list_turns_and_latest_turn(tmp_path):
    store = TurnStore(tmp_path)
    assert store.turn_exists(SID, 1) is False
    assert store.list_turns(SID) == []
    assert store.latest_turn(SID) is None

    for index in (3, 1, 7):
        _save(store, turn=index, sealed=_seal(turn=index))

    assert store.turn_exists(SID, 1) is True
    assert store.turn_exists(SID, 3) is True
    assert store.turn_exists(SID, 7) is True
    assert store.turn_exists(SID, 2) is False
    assert store.list_turns(SID) == [1, 3, 7]
    assert store.latest_turn(SID) == 7

    sdir = tmp_path / SID
    (sdir / "turn_0.json").write_text("{}", encoding="utf-8")
    (sdir / "turn_01.json").write_text("{}", encoding="utf-8")
    (sdir / "turn_99.json").mkdir()
    (sdir / "notes.txt").write_text("x", encoding="utf-8")
    assert store.list_turns(SID) == [1, 3, 7]
    assert store.latest_turn(SID) == 7


@pytest.mark.parametrize(
    "bad_sid",
    [
        "",
        "../x",
        "a/b",
        "a\\b",
        "..",
        ".",
        "-x",
        "_x",
        "x" * 129,
        "a..b",
        "abc.",
        "with space",
        "sess\n",
        "sess:id",
        "sess\u00e9",
        123,
        None,
        b"sid",
        ["sid"],
    ],
)
def test_invalid_session_ids_rejected(tmp_path, bad_sid):
    store = TurnStore(tmp_path)
    sealed = _seal()
    with pytest.raises(TurnStoreFormatError):
        store.save_turn(
            bad_sid,
            TURN,
            sym_sha256=sealed["sym_sha256"],
            compartments=sealed["compartments"],
        )
    with pytest.raises(TurnStoreFormatError):
        store.load_turn(bad_sid, TURN)
    with pytest.raises(TurnStoreFormatError):
        store.turn_exists(bad_sid, TURN)
    with pytest.raises(TurnStoreFormatError):
        store.list_turns(bad_sid)
    with pytest.raises(TurnStoreFormatError):
        store.latest_turn(bad_sid)


def test_session_id_boundary_length_accepted(tmp_path):
    store = TurnStore(tmp_path)
    sid = "A" + "b" * 127
    _save(store, sid=sid, sealed=_seal(sid=sid))
    assert store.load_turn(sid, TURN)["session_id"] == sid
    assert store.list_turns(sid) == [TURN]


@pytest.mark.parametrize("bad_turn", [0, -1, True, False, "1", 1.0, None, [1]])
def test_invalid_turn_indexes_rejected(tmp_path, bad_turn):
    store = TurnStore(tmp_path)
    sealed = _seal()
    with pytest.raises(TurnStoreFormatError):
        store.save_turn(
            SID,
            bad_turn,
            sym_sha256=sealed["sym_sha256"],
            compartments=sealed["compartments"],
        )
    with pytest.raises(TurnStoreFormatError):
        store.load_turn(SID, bad_turn)
    with pytest.raises(TurnStoreFormatError):
        store.turn_exists(SID, bad_turn)


@pytest.mark.parametrize(
    "bad_digest",
    [
        "",
        "0" * 63,
        "0" * 65,
        "A" * 64,
        "g" * 64,
        "0" * 63 + "G",
        None,
        b"0" * 64,
        123,
    ],
)
def test_invalid_sym_sha256_rejected(tmp_path, bad_digest):
    store = TurnStore(tmp_path)
    sealed = _seal()
    with pytest.raises(TurnStoreFormatError):
        store.save_turn(
            SID,
            TURN,
            sym_sha256=bad_digest,
            compartments=sealed["compartments"],
        )


@pytest.mark.parametrize("bad_recorded", [-1, True, False, "1", 1.0, [1]])
def test_invalid_recorded_utc_rejected(tmp_path, bad_recorded):
    store = TurnStore(tmp_path)
    with pytest.raises(TurnStoreFormatError):
        _save(store, recorded_utc=bad_recorded)


def test_invalid_compartments_and_envelopes_rejected_on_save(tmp_path):
    store = TurnStore(tmp_path)
    sealed = _seal()
    digest = sealed["sym_sha256"]
    comps = sealed["compartments"]

    with pytest.raises(TurnStoreFormatError):
        store.save_turn(SID, TURN, sym_sha256=digest, compartments={})
    with pytest.raises(TurnStoreFormatError):
        store.save_turn(SID, TURN, sym_sha256=digest, compartments=[])
    with pytest.raises(TurnStoreFormatError):
        store.save_turn(
            SID,
            TURN,
            sym_sha256=digest,
            compartments={"unknown": comps["meta_audit"]},
        )
    with pytest.raises(TurnStoreFormatError):
        store.save_turn(
            SID,
            TURN,
            sym_sha256=digest,
            compartments={1: comps["meta_audit"]},
        )

    def bad_envelope(mutate):
        envelope = copy.deepcopy(comps["meta_audit"])
        mutate(envelope)
        return {"meta_audit": envelope}

    mutations = [
        lambda e: e.pop("nonce"),
        lambda e: e.update({"plaintext": "leak"}),
        lambda e: e.update({"v": 1}),
        lambda e: e.update({"v": True}),
        lambda e: e.update({"v": "2"}),
        lambda e: e.update({"comp": "summary_public"}),
        lambda e: e.update({"comp": "unknown"}),
        lambda e: e.update({"turn": TURN + 1}),
        lambda e: e.update({"turn": True}),
        lambda e: e.update({"turn": 0}),
        lambda e: e.update({"nonce": "!!!!"}),
        lambda e: e.update({"nonce": 123}),
        lambda e: e.update({"nonce": base64.b64encode(b"x" * 11).decode()}),
        lambda e: e.update({"nonce": base64.b64encode(b"x" * 12).decode() + "\n"}),
        lambda e: e.update({"ct": "!!!!"}),
        lambda e: e.update({"ct": 123}),
        lambda e: e.update({"ct": base64.b64encode(b"x" * 15).decode()}),
    ]
    for mutate in mutations:
        with pytest.raises(TurnStoreFormatError):
            store.save_turn(
                SID,
                TURN,
                sym_sha256=digest,
                compartments=bad_envelope(mutate),
            )

    for bad in (None, [], "envelope", 1):
        with pytest.raises(TurnStoreFormatError):
            store.save_turn(
                SID,
                TURN,
                sym_sha256=digest,
                compartments={"meta_audit": bad},
            )

    with pytest.raises(TurnStoreFormatError):
        store.save_turn(
            SID,
            TURN,
            sym_sha256=digest,
            compartments={"summary_public": comps["meta_audit"]},
        )

    other_turn = _seal(turn=TURN + 1)
    with pytest.raises(TurnStoreFormatError):
        store.save_turn(
            SID,
            TURN,
            sym_sha256=other_turn["sym_sha256"],
            compartments=other_turn["compartments"],
        )

    assert store.list_turns(SID) == []
    assert not (tmp_path / SID).exists()


def test_missing_artifact_raises_not_found(tmp_path):
    store = TurnStore(tmp_path)
    with pytest.raises(TurnNotFoundError):
        store.load_turn(SID, TURN)
    with pytest.raises(TurnNotFoundError):
        store.load_turn("other-session", 1)


def test_malformed_stored_files_raise_format_error(tmp_path):
    store = TurnStore(tmp_path)
    sealed = _seal()
    sdir = tmp_path / SID
    sdir.mkdir()
    path = sdir / f"turn_{TURN}.json"

    raw_cases = [
        "",
        "{not json",
        "[]",
        "null",
        '"text"',
    ]
    for raw in raw_cases:
        path.write_text(raw, encoding="utf-8")
        with pytest.raises(TurnStoreFormatError):
            store.load_turn(SID, TURN)

    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(TurnStoreFormatError):
        store.load_turn(SID, TURN)

    valid = _record(sealed=sealed)
    duplicate = json.dumps(valid, sort_keys=True)
    duplicate = duplicate.replace(
        '"version": 1', '"version": 1, "version": 1', 1
    )
    path.write_text(duplicate, encoding="utf-8")
    with pytest.raises(TurnStoreFormatError):
        store.load_turn(SID, TURN)

    nan_record = copy.deepcopy(valid)
    nan_record["recorded_utc"] = float("nan")
    path.write_text(json.dumps(nan_record), encoding="utf-8")
    with pytest.raises(TurnStoreFormatError):
        store.load_turn(SID, TURN)

    mutations = [
        lambda r: r.pop("version"),
        lambda r: r.pop("compartments"),
        lambda r: r.update({"extra": 1}),
        lambda r: r.update({"version": 2}),
        lambda r: r.update({"version": 0}),
        lambda r: r.update({"version": True}),
        lambda r: r.update({"version": "1"}),
        lambda r: r.update({"session_id": "other-session"}),
        lambda r: r.update({"session_id": "../x"}),
        lambda r: r.update({"turn": TURN + 1}),
        lambda r: r.update({"turn": True}),
        lambda r: r.update({"turn": "2"}),
        lambda r: r.update({"sym_sha256": "A" * 64}),
        lambda r: r.update({"sym_sha256": None}),
        lambda r: r.update({"recorded_utc": -1}),
        lambda r: r.update({"recorded_utc": True}),
        lambda r: r.update({"recorded_utc": "1"}),
        lambda r: r.update({"recorded_utc": None}),
        lambda r: r.update({"compartments": {}}),
        lambda r: r.update({"compartments": []}),
        lambda r: r["compartments"].update({"unknown": copy.deepcopy(sealed["compartments"]["meta_audit"])}),
        lambda r: r["compartments"]["meta_audit"].pop("ct"),
        lambda r: r["compartments"]["meta_audit"].update({"extra": 1}),
        lambda r: r["compartments"]["meta_audit"].update({"v": 1}),
        lambda r: r["compartments"]["meta_audit"].update({"comp": "summary_public"}),
        lambda r: r["compartments"]["meta_audit"].update({"turn": TURN + 1}),
        lambda r: r["compartments"]["meta_audit"].update({"nonce": "!!!!"}),
        lambda r: r["compartments"]["meta_audit"].update({"ct": "!!!!"}),
        lambda r: r["compartments"].update({"meta_audit": "not-a-dict"}),
    ]
    for mutate in mutations:
        record = copy.deepcopy(valid)
        mutate(record)
        path.write_text(json.dumps(record), encoding="utf-8")
        with pytest.raises(TurnStoreFormatError):
            store.load_turn(SID, TURN)


def test_atomic_write_failure_cleans_temp_file(tmp_path, monkeypatch):
    store = TurnStore(tmp_path)
    sealed = _seal()

    def boom(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(turn_store_mod.os, "replace", boom)
    with pytest.raises(TurnStoreError):
        _save(store, sealed=sealed)

    sdir = tmp_path / SID
    assert sdir.exists()
    assert list(sdir.iterdir()) == []
    assert store.turn_exists(SID, TURN) is False


def test_atomic_overwrite_failure_preserves_previous_and_cleans_temp(tmp_path, monkeypatch):
    store = TurnStore(tmp_path)
    first = _seal()
    _save(store, sealed=first, recorded_utc=111)
    second = _seal(payload=f"+second {SYMBOLIC_MARKER} -> node")

    def boom(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(turn_store_mod.os, "replace", boom)
    with pytest.raises(TurnStoreError):
        _save(store, sealed=second, recorded_utc=222, overwrite=True)

    loaded = store.load_turn(SID, TURN)
    assert loaded["recorded_utc"] == 111
    assert loaded["compartments"] == first["compartments"]
    assert [entry.name for entry in (tmp_path / SID).iterdir()] == [
        f"turn_{TURN}.json"
    ]


def test_multiple_sessions_are_isolated(tmp_path):
    store = TurnStore(tmp_path)
    sid_a = "session-A"
    sid_b = "session-B"
    sealed_a = _seal(sid=sid_a, turn=1)
    sealed_b = _seal(sid=sid_b, turn=1)
    _save(store, sid=sid_a, turn=1, sealed=sealed_a, recorded_utc=10)
    _save(store, sid=sid_b, turn=1, sealed=sealed_b, recorded_utc=20)

    assert store.list_turns(sid_a) == [1]
    assert store.list_turns(sid_b) == [1]
    assert store.load_turn(sid_a, 1)["compartments"] == sealed_a["compartments"]
    assert store.load_turn(sid_b, 1)["compartments"] == sealed_b["compartments"]
    assert store.load_turn(sid_a, 1)["recorded_utc"] == 10
    assert store.load_turn(sid_b, 1)["recorded_utc"] == 20

    (tmp_path / sid_a / "turn_1.json").write_text("corrupt", encoding="utf-8")
    with pytest.raises(TurnStoreFormatError):
        store.load_turn(sid_a, 1)
    assert store.load_turn(sid_b, 1)["compartments"] == sealed_b["compartments"]


def test_no_secret_raw_key_or_plaintext_in_any_file(tmp_path):
    store = TurnStore(tmp_path)
    _save(store, recorded_utc=1234)
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert files
    needles = [
        PLAINTEXT_MARKER.encode("utf-8"),
        SYMBOLIC_MARKER.encode("utf-8"),
        K_MASTER.hex().encode("ascii"),
        K_MASTER.hex().upper().encode("ascii"),
        base64.b64encode(K_MASTER),
        b"k_master",
        b"passphrase",
    ]
    for path in files:
        data = path.read_bytes()
        for needle in needles:
            assert needle not in data, (path, needle)
