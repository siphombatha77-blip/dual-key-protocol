import hashlib
import json
from pathlib import Path

import pytest

import gatekeeper as gk

ROOT = Path(__file__).resolve().parent.parent
SECRET = bytes.fromhex("00112233445566778899aabbccddeeff")
NONCE = "transcript-store-test-nonce-01"
DEMO_NOW = "2026-12-27T21:30:00Z"
CODEX_TEMPLATE_A = ROOT / "attachments" / "obsidian_codex.md"
CORE = frozenset(gk.CORE_OPERATORS)


def non_core(text: str) -> str:
    return "".join(ch for ch in text if ch not in CORE)


def make_store(secret: bytes = SECRET, nonce: str = NONCE) -> gk.RotatedTranscriptStore:
    return gk.RotatedTranscriptStore(secret, nonce)


def test_empty_store_returns_empty_history_and_entries():
    store = make_store()
    assert len(store) == 0
    assert store.encoded_entries() == ()
    assert store.canonical_history() == []


def test_append_and_canonical_history_roundtrip_per_turn():
    samples = [
        (1, "user", "α:17; β:23; γ:19; α*β→δ; δ+γ→ε; ε→ANS{410}"),
        (2, "assistant", "α:3.5; β:60; α*β→γ; γ→ANS{210}"),
        (3, "user", "β:_; α:3*β; α+12=2*(β+12); β→12; →ANS{12}"),
        (4, "assistant", "α:\"quoted\"; β:'single'; γ→ANS{210}"),
        (5, "user", ""),
    ]
    store = make_store()
    for turn, role, text in samples:
        store.append(turn, role, text)

    assert len(store) == len(samples)
    assert store.canonical_history() == [
        {"role": role, "content": text} for _, role, text in samples
    ]


def test_encoded_entries_differ_for_non_identity_turn_and_decode_exactly():
    text = "α:17; β:23; α*β→δ; ε→ANS{410}"
    # Pick a turn whose rotation is not the identity mapping.
    turn = next(
        turn
        for turn in range(1, 64)
        if gk.rotate_core_operators(text, SECRET, NONCE, turn) != text
    )
    store = make_store()
    store.append(turn, "user", text)

    entries = store.encoded_entries()
    assert len(entries) == 1
    entry = entries[0]
    assert isinstance(entry, gk.StoredTranscriptEntry)
    assert entry.turn == turn
    assert entry.role == "user"
    assert entry.content_encoded == gk.rotate_core_operators(
        text, SECRET, NONCE, turn
    )
    assert entry.content_encoded != text
    assert (
        gk.unrotate_core_operators(
            entry.content_encoded, SECRET, NONCE, turn
        )
        == text
    )
    assert non_core(entry.content_encoded) == non_core(text)
    assert len(entry.tag) == gk.TRANSCRIPT_TAG_HEX_LENGTH
    assert entry.tag == entry.tag.lower()
    assert store.canonical_history() == [{"role": "user", "content": text}]


def test_non_core_characters_preserved():
    text = (
        "αβγδεζηθ→←↔∀∃∈ABCxyz0123456789{}[]\"'\t\n\r \\; "
        "α:3.5; β:60.25; γ→ANS{210}"
    )
    store = make_store()
    store.append(1, "assistant", text)
    entry = store.encoded_entries()[0]
    assert non_core(entry.content_encoded) == non_core(text)
    assert store.canonical_history() == [
        {"role": "assistant", "content": text}
    ]


def test_entries_hold_no_secret_and_reprs_hide_secret():
    text = "α:3; β:4; α+β→γ; γ→ANS{7}"
    store = make_store()
    store.append(1, "user", text)
    store.append(2, "assistant", "→ANS{7}")

    entry = store.encoded_entries()[0]
    assert SECRET.hex() not in repr(store)
    assert SECRET.hex() not in repr(entry)
    assert SECRET.hex() not in entry.content_encoded
    assert SECRET.hex() not in entry.tag
    assert str(SECRET) not in repr(store)
    assert NONCE not in repr(store)


@pytest.mark.parametrize("turn", [0, -1, True, False, "1", 1.5, None])
def test_append_rejects_bad_turn(turn):
    store = make_store()
    with pytest.raises(ValueError):
        store.append(turn, "user", "α:1")


@pytest.mark.parametrize("role", ["system", "tool", "", "USER", None, 1])
def test_append_rejects_bad_role(role):
    store = make_store()
    with pytest.raises(ValueError):
        store.append(1, role, "α:1")


@pytest.mark.parametrize("content_value", [None, 123, b"bytes", ["x"]])
def test_append_rejects_non_str_content(content_value):
    store = make_store()
    with pytest.raises((TypeError, ValueError)):
        store.append(1, "user", content_value)


@pytest.mark.parametrize("secret", [b"", "not-bytes", 123, None])
def test_constructor_rejects_invalid_secret(secret):
    with pytest.raises(ValueError):
        gk.RotatedTranscriptStore(secret, NONCE)


@pytest.mark.parametrize("nonce", ["", 123, None])
def test_constructor_rejects_invalid_nonce(nonce):
    with pytest.raises(ValueError):
        gk.RotatedTranscriptStore(SECRET, nonce)


def test_private_copies_do_not_alias_caller_secret():
    secret = bytearray(SECRET)
    store = gk.RotatedTranscriptStore(secret, NONCE)
    store.append(1, "user", "α:1; β:2; α+β→γ")
    secret[:] = b"\x00" * len(secret)
    assert store.canonical_history() == [
        {"role": "user", "content": "α:1; β:2; α+β→γ"}
    ]


def test_save_load_persistence_roundtrip_and_file_contents(tmp_path):
    text = "α:17; β:23; α*β→δ; ε→ANS{410}"
    store = make_store()
    store.append(1, "user", text)
    store.append(2, "assistant", "→ANS{410}")
    path = tmp_path / "nested" / "dir" / "transcript.json"
    store.save(path)

    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert set(data) == {"version", "encoding", "nonce8", "entries"}
    assert data["version"] == 1
    assert data["encoding"] == "z23_rotated_v1"
    assert data["nonce8"] == hashlib.sha256(
        NONCE.encode("utf-8")
    ).hexdigest()[:8]
    assert len(data["entries"]) == 2
    assert set(data["entries"][0]) == {
        "turn",
        "role",
        "content_encoded",
        "tag",
    }
    assert SECRET.hex() not in raw
    assert SECRET.hex().upper() not in raw
    assert NONCE not in raw
    entries = store.encoded_entries()
    assert entries[0].content_encoded in raw
    assert entries[0].content_encoded != text
    assert text not in raw
    assert data["entries"][0]["tag"] == entries[0].tag

    loaded = gk.RotatedTranscriptStore.load(path, SECRET, NONCE)
    assert len(loaded) == 2
    assert loaded.canonical_history() == store.canonical_history()
    assert loaded.encoded_entries() == store.encoded_entries()
    loaded.save(path)
    assert path.read_text(encoding="utf-8") == raw


def test_save_and_load_empty_store(tmp_path):
    store = make_store()
    path = tmp_path / "empty.json"
    store.save(path)
    loaded = gk.RotatedTranscriptStore.load(path, SECRET, NONCE)
    assert loaded.canonical_history() == []
    assert loaded.encoded_entries() == ()


def test_load_missing_and_corrupt_files(tmp_path):
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(
            tmp_path / "missing.json", SECRET, NONCE
        )

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not-json", encoding="utf-8")
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(corrupt, SECRET, NONCE)

    not_object = tmp_path / "list.json"
    not_object.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(not_object, SECRET, NONCE)


def _saved_payload(tmp_path: Path) -> tuple[Path, dict]:
    store = make_store()
    store.append(1, "user", "α:17; β:23; α*β→δ; ε→ANS{410}")
    store.append(2, "assistant", "→ANS{410}")
    path = tmp_path / "transcript.json"
    store.save(path)
    return path, json.loads(path.read_text(encoding="utf-8"))


def _write_payload(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def test_load_rejects_wrong_header_fields(tmp_path):
    path, data = _saved_payload(tmp_path)

    bad = dict(data)
    bad["version"] = 2
    _write_payload(path, bad)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    bad = dict(data)
    bad["version"] = True
    _write_payload(path, bad)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    bad = dict(data)
    bad["encoding"] = "plaintext"
    _write_payload(path, bad)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    bad = dict(data)
    bad["nonce8"] = "00000000"
    _write_payload(path, bad)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    bad = dict(data)
    bad["nonce8"] = 123
    _write_payload(path, bad)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    bad = dict(data)
    bad["extra"] = 1
    _write_payload(path, bad)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    bad = dict(data)
    del bad["nonce8"]
    _write_payload(path, bad)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)


def test_load_rejects_wrong_nonce(tmp_path):
    path, _data = _saved_payload(tmp_path)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(
            path, SECRET, "different-nonce"
        )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda entries: "not-a-list",
        lambda entries: [1],
        lambda entries: [{**entries[0], "turn": 0}],
        lambda entries: [{**entries[0], "turn": -1}],
        lambda entries: [{**entries[0], "turn": True}],
        lambda entries: [{**entries[0], "turn": "1"}],
        lambda entries: [{**entries[0], "role": "system"}],
        lambda entries: [{**entries[0], "role": ""}],
        lambda entries: [{**entries[0], "content_encoded": 123}],
        lambda entries: [{**entries[0], "tag": "not-hex"}],
        lambda entries: [{**entries[0], "tag": "0" * 15}],
        lambda entries: [{**entries[0], "tag": "0" * 16}],
        lambda entries: [{k: v for k, v in entries[0].items() if k != "tag"}],
        lambda entries: [{**entries[0], "extra": "x"}],
    ],
)
def test_load_rejects_malformed_or_tampered_entries(tmp_path, mutate):
    path, data = _saved_payload(tmp_path)
    data["entries"] = mutate(data["entries"])
    _write_payload(path, data)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)


def test_load_rejects_tampered_content_turn_role_and_tag(tmp_path):
    path, data = _saved_payload(tmp_path)

    tampered = json.loads(json.dumps(data))
    tampered["entries"][0]["content_encoded"] = (
        tampered["entries"][0]["content_encoded"] + "+"
    )
    _write_payload(path, tampered)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    tampered = json.loads(json.dumps(data))
    tampered["entries"][1]["turn"] = 3
    _write_payload(path, tampered)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    tampered = json.loads(json.dumps(data))
    tampered["entries"][0]["role"] = "assistant"
    _write_payload(path, tampered)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    tampered = json.loads(json.dumps(data))
    tampered["entries"][0]["tag"] = "f" * 16
    _write_payload(path, tampered)
    with pytest.raises(gk.TranscriptStoreError):
        gk.RotatedTranscriptStore.load(path, SECRET, NONCE)

    tampered = json.loads(json.dumps(data))
    tampered["entries"].reverse()
    _write_payload(path, tampered)
    # Reordering retains valid per-entry tags; load preserves file order.
    loaded = gk.RotatedTranscriptStore.load(path, SECRET, NONCE)
    assert [entry.turn for entry in loaded.encoded_entries()] == [2, 1]


def test_canonical_history_detects_in_memory_tamper():
    store = make_store()
    store.append(1, "user", "α:17; β:23; α*β→δ; ε→ANS{410}")
    original = store.encoded_entries()[0]
    store._entries[0] = gk.StoredTranscriptEntry(
        turn=original.turn,
        role=original.role,
        content_encoded=original.content_encoded + "+",
        tag=original.tag,
    )
    with pytest.raises(gk.TranscriptStoreError):
        store.canonical_history()


def test_defensive_copies_isolate_internal_state():
    store = make_store()
    store.append(1, "user", "α:1; β:2; α+β→γ")
    entries = store.encoded_entries()
    assert isinstance(entries, tuple)
    assert entries[0].turn == 1
    # Mutating the returned tuple is not possible; stored state is unchanged.
    assert len(store) == 1
    assert store.canonical_history() == [
        {"role": "user", "content": "α:1; β:2; α+β→γ"}
    ]


def test_save_error_raises_transcript_store_error(tmp_path):
    store = make_store()
    store.append(1, "user", "α:1")
    directory_target = tmp_path / "as-dir"
    directory_target.mkdir()
    with pytest.raises(gk.TranscriptStoreError):
        store.save(directory_target)


def test_integration_with_authorized_demo_attachments(tmp_path, test_password):
    now = gk.parse_timestamp(DEMO_NOW)
    mint = gk.mint_session(
        tmp_path / "session",
        password=test_password,
        template_a=CODEX_TEMPLATE_A,
        ttl_seconds=3600,
        max_turns=10,
        now=now,
    )
    attachment_a = gk.load_attachment_a(mint["obsidian_codex"])
    attachment_b = gk.load_attachment_b(mint["aegis_seal"], password=test_password)
    grant = gk.authorize_english(
        attachment_a,
        attachment_b,
        now=now,
        turn=1,
    )
    store = gk.RotatedTranscriptStore(grant.secret, grant.nonce)
    text = "α:17; β:23; γ:19; α*β→δ; δ+γ→ε; ε→ANS{410}"
    store.append(grant.turn, "user", text)
    store.append(grant.turn, "assistant", "→ANS{410}")

    history = store.canonical_history()
    assert history == [
        {"role": "user", "content": text},
        {"role": "assistant", "content": "→ANS{410}"},
    ]
    encoded = store.encoded_entries()[0]
    assert encoded.content_encoded == gk.rotate_core_operators(
        text, grant.secret, grant.nonce, grant.turn
    )
    assert grant.secret.hex() not in repr(store)
    assert grant.secret.hex() not in repr(encoded)

    path = tmp_path / "transcript.json"
    store.save(path)
    raw = path.read_text(encoding="utf-8")
    assert grant.secret.hex() not in raw
    assert grant.nonce not in raw
    loaded = gk.RotatedTranscriptStore.load(
        path, grant.secret, grant.nonce
    )
    assert loaded.canonical_history() == history
