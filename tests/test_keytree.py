import base64
import hashlib
import hmac
import json

import pytest

from onyx.crypto import keytree as kt

K_MASTER = bytes(range(32))
SID = "sess-vector-1"
TURN = 4
SYM_DIGEST = kt.symbolic_sha256("+alpha -> beta")
PAYLOAD = "symbolic turn payload"


def _independent_hkdf(ikm: bytes, info: bytes) -> bytes:
    prk = hmac.new(b"\x00" * 32, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()


def _seal(**overrides):
    kwargs = {
        "k_master": K_MASTER,
        "sid": SID,
        "turn": TURN,
        "comp": "summary_public",
        "plaintext": "hello world",
        "sym_sha256": SYM_DIGEST,
    }
    kwargs.update(overrides)
    return kt.seal_compartment(**kwargs)


def _open(envelope, **overrides):
    kwargs = {
        "k_master": K_MASTER,
        "sid": SID,
        "turn": TURN,
        "comp": "summary_public",
        "envelope": envelope,
        "sym_sha256": SYM_DIGEST,
    }
    kwargs.update(overrides)
    return kt.open_compartment(**kwargs)


def test_constants_are_exact():
    assert kt.COMPARTMENTS == (
        "meta_audit",
        "summary_public",
        "redacted_diff",
        "full_reasoning",
        "raw_pii_vault",
    )
    assert kt.AAD_VERSION == 2
    assert kt.NONCE_BYTES == 12
    assert kt.TAG_BYTES == 16
    assert kt.KEY_BYTES == 32


def test_exception_hierarchy():
    assert issubclass(kt.UnknownCompartmentError, kt.KeyTreeError)
    assert issubclass(kt.CompartmentAuthenticationError, kt.KeyTreeError)
    assert issubclass(kt.KeyTreeFormatError, kt.KeyTreeError)
    assert kt.KeyTreeError.__bases__ == (Exception,)


def test_fixed_session_derivation_matches_independent_hkdf():
    expected = bytes.fromhex(
        "afa971f9d4daedda3da324ef3bc6d04196e993d91e76040f22fc2ccf64dd1c0e"
    )
    key = kt.derive_session_key(K_MASTER, SID)
    assert key == expected
    assert key == _independent_hkdf(K_MASTER, b"session:" + SID.encode("utf-8"))
    assert isinstance(key, bytes) and len(key) == 32


def test_fixed_epoch_derivation_matches_independent_hkdf():
    k_session = kt.derive_session_key(K_MASTER, SID)
    expected = bytes.fromhex(
        "ea8d0d9800a948689e22cdca7c15956daecd333be394393cbfda3be24e841bf5"
    )
    key = kt.derive_epoch_key(k_session, 3)
    assert key == expected
    assert key == _independent_hkdf(k_session, b"epoch:0")
    assert isinstance(key, bytes) and len(key) == 32


def test_fixed_compartment_derivation_matches_independent_hkdf():
    k_session = kt.derive_session_key(K_MASTER, SID)
    k_epoch = kt.derive_epoch_key(k_session, 3)
    expected = bytes.fromhex(
        "646d423481d282d2df4b7215cba8f1cf6e63ff54a8cb678efe022e3f5f10c2aa"
    )
    key = kt.derive_compartment_key(k_epoch, "redacted_diff")
    assert key == expected
    assert key == _independent_hkdf(k_epoch, b"comp:redacted_diff")
    assert isinstance(key, bytes) and len(key) == 32


def test_fixed_canonical_aad_vector():
    aad = kt.canonical_aad(
        sid=SID,
        turn=3,
        comp="redacted_diff",
        sym_sha256=hashlib.sha256(b"payload").hexdigest(),
    )
    assert aad == (
        b'{"comp":"redacted_diff","sid":"sess-vector-1",'
        b'"sym_sha256":"239f59ed55e737c77147cf55ad0c1b030b6d7ee748a7426952f9b852d5a935e5",'
        b'"turn":3,"v":2}'
    )


def test_derive_compartment_key_for_matches_full_chain():
    k_session = kt.derive_session_key(K_MASTER, SID)
    k_epoch = kt.derive_epoch_key(k_session, TURN)
    expected = kt.derive_compartment_key(k_epoch, "full_reasoning")
    assert kt.derive_compartment_key_for(K_MASTER, SID, TURN, "full_reasoning") == expected


def test_epoch_grouping_turns_0_through_9_share_key():
    k_session = kt.derive_session_key(K_MASTER, SID)
    keys = {kt.derive_epoch_key(k_session, turn) for turn in range(10)}
    assert len(keys) == 1
    assert kt.derive_epoch_key(k_session, 0) == kt.derive_epoch_key(k_session, 9)


def test_epoch_boundary_turn_9_and_10_differ():
    k_session = kt.derive_session_key(K_MASTER, SID)
    key9 = kt.derive_epoch_key(k_session, 9)
    key10 = kt.derive_epoch_key(k_session, 10)
    key19 = kt.derive_epoch_key(k_session, 19)
    key20 = kt.derive_epoch_key(k_session, 20)
    assert key9 != key10
    assert key10 == key19
    assert key10 != key20


def test_different_compartments_produce_distinct_keys():
    k_session = kt.derive_session_key(K_MASTER, SID)
    k_epoch = kt.derive_epoch_key(k_session, TURN)
    keys = [kt.derive_compartment_key(k_epoch, comp) for comp in kt.COMPARTMENTS]
    assert len(set(keys)) == len(kt.COMPARTMENTS)
    assert all(len(key) == 32 for key in keys)


def test_different_sid_and_master_produce_distinct_keys():
    session_a = kt.derive_session_key(K_MASTER, "sess-a")
    session_b = kt.derive_session_key(K_MASTER, "sess-b")
    session_c = kt.derive_session_key(bytes(reversed(K_MASTER)), "sess-a")
    assert len({session_a, session_b, session_c}) == 3

    epoch_a = kt.derive_epoch_key(session_a, TURN)
    epoch_b = kt.derive_epoch_key(session_b, TURN)
    epoch_c = kt.derive_epoch_key(session_c, TURN)
    assert len({epoch_a, epoch_b, epoch_c}) == 3


@pytest.mark.parametrize(
    "bad_master",
    [b"", b"short", b"x" * 31, b"x" * 33, "0" * 32, None, 32, bytearray(31)],
)
def test_derive_session_key_rejects_invalid_master(bad_master):
    with pytest.raises(kt.KeyTreeFormatError):
        kt.derive_session_key(bad_master, SID)


@pytest.mark.parametrize("bad_sid", ["", None, 123, b"sess", "\ud800"])
def test_derive_session_key_rejects_invalid_sid(bad_sid):
    with pytest.raises(kt.KeyTreeFormatError):
        kt.derive_session_key(K_MASTER, bad_sid)


@pytest.mark.parametrize(
    "bad_session_key",
    [b"", b"short", b"x" * 31, b"x" * 33, "0" * 32, None, 32],
)
def test_derive_epoch_key_rejects_invalid_session_key(bad_session_key):
    with pytest.raises(kt.KeyTreeFormatError):
        kt.derive_epoch_key(bad_session_key, TURN)


@pytest.mark.parametrize("bad_turn", [-1, -10, True, False, 1.0, "1", None, [1]])
def test_derive_epoch_key_rejects_invalid_turn(bad_turn):
    k_session = kt.derive_session_key(K_MASTER, SID)
    with pytest.raises(kt.KeyTreeFormatError):
        kt.derive_epoch_key(k_session, bad_turn)


@pytest.mark.parametrize("bad_epoch_key", [b"", b"short", b"x" * 33, "0" * 32, None])
def test_derive_compartment_key_rejects_invalid_epoch_key(bad_epoch_key):
    with pytest.raises(kt.KeyTreeFormatError):
        kt.derive_compartment_key(bad_epoch_key, "meta_audit")


@pytest.mark.parametrize("bad_comp", ["", "bogus", "SUMMARY_PUBLIC", "meta-audit", None, 1])
def test_derive_compartment_key_rejects_unknown_compartment(bad_comp):
    k_session = kt.derive_session_key(K_MASTER, SID)
    k_epoch = kt.derive_epoch_key(k_session, TURN)
    expected = (
        kt.UnknownCompartmentError
        if isinstance(bad_comp, str)
        else kt.KeyTreeFormatError
    )
    with pytest.raises(expected):
        kt.derive_compartment_key(k_epoch, bad_comp)


def test_derive_compartment_key_for_rejects_unknown_compartment():
    with pytest.raises(kt.UnknownCompartmentError):
        kt.derive_compartment_key_for(K_MASTER, SID, TURN, "not_a_compartment")


def test_symbolic_sha256_str_and_bytes_match_and_known_digest():
    expected = hashlib.sha256("héllo".encode("utf-8")).hexdigest()
    assert kt.symbolic_sha256("héllo") == expected
    assert kt.symbolic_sha256("héllo".encode("utf-8")) == expected
    assert kt.symbolic_sha256(b"") == hashlib.sha256(b"").hexdigest()


@pytest.mark.parametrize("bad_payload", [None, 123, bytearray(b"x"), ["x"]])
def test_symbolic_sha256_rejects_invalid_types(bad_payload):
    with pytest.raises(kt.KeyTreeFormatError):
        kt.symbolic_sha256(bad_payload)


def test_symbolic_sha256_rejects_lone_surrogate():
    with pytest.raises(kt.KeyTreeFormatError):
        kt.symbolic_sha256("\ud800")


def test_canonical_aad_sorted_compact_utf8():
    digest = "0" * 64
    aad = kt.canonical_aad(sid="sess-é", turn=0, comp="meta_audit", sym_sha256=digest)
    expected = json.dumps(
        {"v": 2, "sid": "sess-é", "turn": 0, "comp": "meta_audit", "sym_sha256": digest},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    assert aad == expected
    assert "é".encode("utf-8") in aad
    assert b": " not in aad and b", " not in aad


@pytest.mark.parametrize("bad_v", [0, 1, 3, -1, True, False, "2", 2.0, None])
def test_canonical_aad_rejects_invalid_version(bad_v):
    with pytest.raises(kt.KeyTreeFormatError):
        kt.canonical_aad(v=bad_v, sid=SID, turn=TURN, comp="meta_audit", sym_sha256="0" * 64)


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
        123,
        " " + "0" * 63,
        "0" * 64 + "\n",
    ],
)
def test_canonical_aad_rejects_invalid_sym_sha256(bad_digest):
    with pytest.raises(kt.KeyTreeFormatError):
        kt.canonical_aad(sid=SID, turn=TURN, comp="meta_audit", sym_sha256=bad_digest)


def test_canonical_aad_rejects_bad_sid_turn_comp():
    digest = "0" * 64
    with pytest.raises(kt.KeyTreeFormatError):
        kt.canonical_aad(sid="", turn=0, comp="meta_audit", sym_sha256=digest)
    for bad_turn in (-1, True, False, 1.5, "1"):
        with pytest.raises(kt.KeyTreeFormatError):
            kt.canonical_aad(sid=SID, turn=bad_turn, comp="meta_audit", sym_sha256=digest)
    with pytest.raises(kt.UnknownCompartmentError):
        kt.canonical_aad(sid=SID, turn=0, comp="not_real", sym_sha256=digest)


def test_round_trip_all_compartments_str_and_bytes():
    for comp in kt.COMPARTMENTS:
        text_envelope = _seal(comp=comp, plaintext=f"plain-{comp}-é")
        assert _open(text_envelope, comp=comp) == f"plain-{comp}-é".encode("utf-8")
        binary_envelope = _seal(comp=comp, plaintext=b"\x00\x01\xffbinary")
        assert _open(binary_envelope, comp=comp) == b"\x00\x01\xffbinary"


def test_round_trip_empty_plaintext():
    envelope = _seal(plaintext=b"")
    assert _open(envelope) == b""


def test_envelope_shape_and_json_serializable():
    envelope = _seal()
    assert set(envelope) == {"v", "comp", "turn", "nonce", "ct"}
    assert envelope["v"] == 2
    assert envelope["comp"] == "summary_public"
    assert envelope["turn"] == TURN
    assert isinstance(envelope["nonce"], str)
    assert isinstance(envelope["ct"], str)
    encoded = json.dumps(envelope)
    assert json.loads(encoded) == envelope


def test_envelope_contains_no_raw_key_sid_or_plaintext():
    secret_text = "UNIQUE_SECRET_PLAINTEXT_MARKER"
    envelope = _seal(plaintext=secret_text)
    serialized = json.dumps(envelope)
    assert K_MASTER.hex() not in serialized
    assert SID not in serialized
    assert secret_text not in serialized
    assert SYM_DIGEST not in serialized
    derived = kt.derive_compartment_key_for(K_MASTER, SID, TURN, "summary_public")
    assert derived.hex() not in serialized
    assert derived not in envelope.values()


def test_nonce_and_tag_decoded_lengths():
    plaintext = b"0123456789"
    envelope = _seal(plaintext=plaintext)
    nonce = base64.b64decode(envelope["nonce"])
    ct = base64.b64decode(envelope["ct"])
    assert len(nonce) == 12
    assert len(ct) == len(plaintext) + 16
    assert len(ct) == len(plaintext) + kt.TAG_BYTES


def test_random_nonces_differ_between_seals():
    first = _seal(plaintext="same")
    second = _seal(plaintext="same")
    assert first["nonce"] != second["nonce"]
    assert first["ct"] != second["ct"]
    assert _open(first) == _open(second) == b"same"


def test_provided_nonce_is_used_and_validated():
    nonce = bytes(range(12))
    first = _seal(nonce=nonce)
    second = _seal(nonce=nonce)
    assert base64.b64decode(first["nonce"]) == nonce
    assert first == second
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(nonce=b"short")
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(nonce=b"x" * 13)
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(nonce="0" * 12)
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(nonce=123)


def test_sibling_compartment_keys_and_ciphertexts_differ():
    envelope_a = _seal(comp="full_reasoning", plaintext="same text")
    envelope_b = _seal(comp="summary_public", plaintext="same text")
    assert envelope_a["ct"] != envelope_b["ct"]
    assert envelope_a["nonce"] != envelope_b["nonce"]
    with pytest.raises(kt.KeyTreeError):
        _open(envelope_a, comp="summary_public")


def test_compartment_isolation_full_reasoning_cannot_open_as_summary_public():
    envelope = _seal(comp="full_reasoning", plaintext="private reasoning", sym_sha256=SYM_DIGEST)
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, comp="summary_public", sym_sha256=SYM_DIGEST)
    with pytest.raises(kt.CompartmentAuthenticationError):
        tampered = dict(envelope)
        tampered["comp"] = "summary_public"
        _open(tampered, comp="summary_public", sym_sha256=SYM_DIGEST)


def test_mutating_compartment_binding_fails():
    envelope = _seal(comp="meta_audit", plaintext="audit")
    tampered = dict(envelope)
    tampered["comp"] = "summary_public"
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(tampered, comp="summary_public")


def test_mutating_envelope_version_fails_format():
    envelope = _seal()
    for bad_v in (0, 1, 3, True, "2", None):
        tampered = dict(envelope)
        tampered["v"] = bad_v
        with pytest.raises(kt.KeyTreeFormatError):
            _open(tampered)


def test_mutating_sid_fails_authentication():
    envelope = _seal()
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(envelope, sid="different-session")


def test_mutating_turn_binding_fails():
    envelope = _seal(turn=4)
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, turn=5)
    tampered = dict(envelope)
    tampered["turn"] = 5
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(tampered, turn=5)


def test_mutating_sym_sha256_fails_authentication():
    envelope = _seal()
    other_digest = kt.symbolic_sha256("different symbolic payload")
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(envelope, sym_sha256=other_digest)


def test_wrong_master_key_fails_authentication():
    envelope = _seal()
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(envelope, k_master=b"\xff" * 32)


def test_swapping_sealed_turn_4_to_5_fails():
    envelope = _seal(turn=4, plaintext="turn four")
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, turn=5)
    mutated = dict(envelope, turn=5)
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(mutated, turn=5)


def test_epoch_boundary_cross_open_fails():
    envelope = _seal(turn=9, plaintext="epoch zero")
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, turn=10)
    mutated = dict(envelope, turn=10)
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(mutated, turn=10)


def test_within_epoch_turn_still_bound_by_aad():
    envelope = _seal(turn=4, plaintext="same epoch")
    mutated = dict(envelope, turn=5)
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(mutated, turn=5)
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, turn=5)


def test_tampered_ciphertext_bytes_fail_authentication():
    envelope = _seal(plaintext="tamper me")
    ct = bytearray(base64.b64decode(envelope["ct"]))
    ct[0] ^= 0x01
    tampered = dict(envelope, ct=base64.b64encode(bytes(ct)).decode("ascii"))
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(tampered)


def test_tampered_tag_fails_authentication():
    envelope = _seal(plaintext="tamper tag")
    ct = bytearray(base64.b64decode(envelope["ct"]))
    ct[-1] ^= 0x80
    tampered = dict(envelope, ct=base64.b64encode(bytes(ct)).decode("ascii"))
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(tampered)


def test_truncated_ciphertext_fails():
    envelope = _seal(plaintext="truncate me please")
    ct = base64.b64decode(envelope["ct"])
    still_tag_sized = ct[:-1]
    tampered = dict(envelope, ct=base64.b64encode(still_tag_sized).decode("ascii"))
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(tampered)
    too_short = ct[:15]
    short_env = dict(envelope, ct=base64.b64encode(too_short).decode("ascii"))
    with pytest.raises(kt.KeyTreeFormatError):
        _open(short_env)


def test_tampered_nonce_fails():
    envelope = _seal()
    nonce = bytearray(base64.b64decode(envelope["nonce"]))
    nonce[0] ^= 0x01
    tampered = dict(envelope, nonce=base64.b64encode(bytes(nonce)).decode("ascii"))
    with pytest.raises(kt.CompartmentAuthenticationError):
        _open(tampered)


def test_bad_base64_and_nonce_length_rejected():
    envelope = _seal()
    for bad in ("not base64!!!", "", "AAAA", "A" * 15, "A" * 17, "é" * 16):
        tampered = dict(envelope, nonce=bad)
        with pytest.raises(kt.KeyTreeFormatError):
            _open(tampered)
    for bad in ("not base64!!!", "A", "AB==", "AAAA"):
        tampered = dict(envelope, ct=bad)
        with pytest.raises(kt.KeyTreeFormatError):
            _open(tampered)
    raw_ct = b"\x00" * 17
    canonical_ct = base64.b64encode(raw_ct).decode("ascii")
    assert canonical_ct.endswith("=")
    noncanonical_ct = canonical_ct[:-2] + "B="
    tampered = dict(envelope, ct=noncanonical_ct)
    with pytest.raises(kt.KeyTreeFormatError):
        _open(tampered)
    for field in ("nonce", "ct"):
        tampered = dict(envelope)
        tampered[field] = 123
        with pytest.raises(kt.KeyTreeFormatError):
            _open(tampered)


def test_envelope_strict_structure_validation():
    envelope = _seal()
    with pytest.raises(kt.KeyTreeFormatError):
        _open("not a dict")
    with pytest.raises(kt.KeyTreeFormatError):
        _open(None)
    missing = dict(envelope)
    del missing["ct"]
    with pytest.raises(kt.KeyTreeFormatError):
        _open(missing)
    extra = dict(envelope, extra="field")
    with pytest.raises(kt.KeyTreeFormatError):
        _open(extra)
    unknown_comp = dict(envelope, comp="not_a_compartment")
    with pytest.raises(kt.UnknownCompartmentError):
        _open(unknown_comp)
    bad_comp_type = dict(envelope, comp=7)
    with pytest.raises(kt.KeyTreeFormatError):
        _open(bad_comp_type)
    for bad_turn in (-1, True, False, 1.0, "4", None):
        tampered = dict(envelope, turn=bad_turn)
        with pytest.raises(kt.KeyTreeFormatError):
            _open(tampered)


def test_open_compartment_validates_arguments():
    envelope = _seal()
    with pytest.raises(kt.UnknownCompartmentError):
        _open(envelope, comp="bogus")
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, k_master=b"short")
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, sid="")
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, turn=-1)
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, turn=True)
    with pytest.raises(kt.KeyTreeFormatError):
        _open(envelope, sym_sha256="ABC")


def test_seal_compartment_validates_arguments():
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(k_master=b"short")
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(sid="")
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(sid=123)
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(turn=-1)
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(turn=False)
    with pytest.raises(kt.UnknownCompartmentError):
        _seal(comp="unknown")
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(comp=123)
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(plaintext=None)
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(plaintext=123)
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(plaintext=bytearray(b"x"))
    with pytest.raises(kt.KeyTreeFormatError):
        _seal(sym_sha256="0" * 64 + "x")


def test_same_key_material_never_appears_in_exception_messages():
    envelope = _seal(plaintext="secret")
    tampered = dict(envelope, ct=base64.b64encode(b"\x00" * 20).decode("ascii"))
    derived = kt.derive_compartment_key_for(K_MASTER, SID, TURN, "summary_public")
    with pytest.raises(kt.CompartmentAuthenticationError) as excinfo:
        _open(tampered)
    message = str(excinfo.value)
    assert K_MASTER.hex() not in message
    assert derived.hex() not in message
    assert repr(excinfo.value) == (
        "CompartmentAuthenticationError('compartment authentication failed')"
    )
    assert "secret" not in message
    with pytest.raises(kt.KeyTreeFormatError) as format_exc:
        _open(envelope, k_master=b"secret-key-bytes")
    assert "secret-key-bytes" not in str(format_exc.value)


def test_seal_turn_and_open_turn_round_trip_subset():
    sealed = kt.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        symbolic_payload=PAYLOAD,
        compartments={
            "meta_audit": "audit text",
            "summary_public": "public summary",
            "redacted_diff": b"diff bytes \x00\xff",
            "full_reasoning": "private reasoning",
            "raw_pii_vault": "pii",
        },
    )
    assert sealed["v"] == 2
    assert sealed["turn"] == TURN
    assert sealed["sym_sha256"] == kt.symbolic_sha256(PAYLOAD)
    assert set(sealed["compartments"]) == set(kt.COMPARTMENTS)
    for name, envelope in sealed["compartments"].items():
        assert set(envelope) == {"v", "comp", "turn", "nonce", "ct"}
        assert envelope["comp"] == name
        assert envelope["turn"] == TURN
    json.dumps(sealed)

    opened = kt.open_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        sym_sha256=sealed["sym_sha256"],
        compartments=sealed["compartments"],
        requested=["summary_public", "redacted_diff"],
    )
    assert set(opened) == {"summary_public", "redacted_diff"}
    assert opened["summary_public"] == b"public summary"
    assert opened["redacted_diff"] == b"diff bytes \x00\xff"


def test_open_turn_can_open_each_compartment_individually():
    sealed = kt.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=0,
        symbolic_payload=PAYLOAD,
        compartments={comp: f"value-{comp}" for comp in kt.COMPARTMENTS},
    )
    for comp in kt.COMPARTMENTS:
        opened = kt.open_turn(
            k_master=K_MASTER,
            sid=SID,
            turn=0,
            sym_sha256=sealed["sym_sha256"],
            compartments=sealed["compartments"],
            requested=[comp],
        )
        assert opened == {comp: f"value-{comp}".encode("utf-8")}


def test_seal_turn_allows_subset_and_requires_non_empty():
    sealed = kt.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        symbolic_payload=PAYLOAD,
        compartments={"summary_public": "only one"},
    )
    assert set(sealed["compartments"]) == {"summary_public"}
    with pytest.raises(kt.CompartmentAuthenticationError):
        kt.open_turn(
            k_master=K_MASTER,
            sid=SID,
            turn=TURN,
            sym_sha256=sealed["sym_sha256"],
            compartments=sealed["compartments"],
            requested=["full_reasoning"],
        )
    with pytest.raises(kt.KeyTreeFormatError):
        kt.seal_turn(
            k_master=K_MASTER,
            sid=SID,
            turn=TURN,
            symbolic_payload=PAYLOAD,
            compartments={},
        )
    with pytest.raises(kt.KeyTreeFormatError):
        kt.seal_turn(
            k_master=K_MASTER,
            sid=SID,
            turn=TURN,
            symbolic_payload=PAYLOAD,
            compartments=["summary_public"],
        )


def test_seal_turn_validates_compartments_and_payload():
    with pytest.raises(kt.UnknownCompartmentError):
        kt.seal_turn(
            k_master=K_MASTER,
            sid=SID,
            turn=TURN,
            symbolic_payload=PAYLOAD,
            compartments={"bogus": "x"},
        )
    with pytest.raises(kt.KeyTreeFormatError):
        kt.seal_turn(
            k_master=K_MASTER,
            sid=SID,
            turn=TURN,
            symbolic_payload=PAYLOAD,
            compartments={"summary_public": 123},
        )
    with pytest.raises(kt.KeyTreeFormatError):
        kt.seal_turn(
            k_master=K_MASTER,
            sid=SID,
            turn=TURN,
            symbolic_payload=123,
            compartments={"summary_public": "x"},
        )


def test_seal_turn_nonces_and_envelopes_are_independent():
    sealed = kt.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        symbolic_payload=PAYLOAD,
        compartments={comp: "same plaintext" for comp in kt.COMPARTMENTS},
    )
    nonces = {env["nonce"] for env in sealed["compartments"].values()}
    cts = {env["ct"] for env in sealed["compartments"].values()}
    assert len(nonces) == len(kt.COMPARTMENTS)
    assert len(cts) == len(kt.COMPARTMENTS)


def test_open_turn_rejects_unknown_and_malformed_requests():
    sealed = kt.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        symbolic_payload=PAYLOAD,
        compartments={"summary_public": "ok"},
    )
    base = {
        "k_master": K_MASTER,
        "sid": SID,
        "turn": TURN,
        "sym_sha256": sealed["sym_sha256"],
        "compartments": sealed["compartments"],
    }
    with pytest.raises(kt.UnknownCompartmentError):
        kt.open_turn(requested=["bogus"], **base)
    with pytest.raises(kt.CompartmentAuthenticationError):
        kt.open_turn(requested=["raw_pii_vault"], **base)
    with pytest.raises(kt.KeyTreeFormatError):
        kt.open_turn(requested="summary_public", **base)
    with pytest.raises(kt.KeyTreeFormatError):
        kt.open_turn(requested=123, **base)
    with pytest.raises(kt.KeyTreeFormatError):
        kt.open_turn(requested=[123], **base)
    with pytest.raises(kt.KeyTreeFormatError):
        kt.open_turn(requested=["summary_public"], **{**base, "compartments": ["not", "dict"]})


def test_open_turn_binding_failures():
    sealed = kt.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        symbolic_payload=PAYLOAD,
        compartments={"summary_public": "ok", "redacted_diff": "diff"},
    )
    base = {
        "k_master": K_MASTER,
        "sid": SID,
        "turn": TURN,
        "sym_sha256": sealed["sym_sha256"],
        "compartments": sealed["compartments"],
        "requested": ["summary_public"],
    }
    with pytest.raises(kt.CompartmentAuthenticationError):
        kt.open_turn(**{**base, "sid": "other-sid"})
    with pytest.raises(kt.KeyTreeFormatError):
        kt.open_turn(**{**base, "turn": TURN + 1})
    with pytest.raises(kt.CompartmentAuthenticationError):
        kt.open_turn(**{**base, "sym_sha256": kt.symbolic_sha256("other")})
    tampered_compartments = dict(sealed["compartments"])
    tampered_env = dict(tampered_compartments["summary_public"])
    ct = bytearray(base64.b64decode(tampered_env["ct"]))
    ct[0] ^= 0x01
    tampered_env["ct"] = base64.b64encode(bytes(ct)).decode("ascii")
    tampered_compartments["summary_public"] = tampered_env
    with pytest.raises(kt.CompartmentAuthenticationError):
        kt.open_turn(**{**base, "compartments": tampered_compartments})


def test_open_turn_does_not_touch_unrequested_tampered_compartment():
    sealed = kt.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        symbolic_payload=PAYLOAD,
        compartments={"summary_public": "ok", "full_reasoning": "private"},
    )
    compartments = dict(sealed["compartments"])
    compartments["full_reasoning"] = {"v": 2, "comp": "full_reasoning", "turn": TURN, "nonce": "bad", "ct": "bad"}
    opened = kt.open_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        sym_sha256=sealed["sym_sha256"],
        compartments=compartments,
        requested=["summary_public"],
    )
    assert opened == {"summary_public": b"ok"}


def test_seal_compartment_matches_seal_turn_member():
    k_session = kt.derive_session_key(K_MASTER, SID)
    k_epoch = kt.derive_epoch_key(k_session, TURN)
    k_comp = kt.derive_compartment_key(k_epoch, "summary_public")
    envelope = _seal(comp="summary_public", plaintext="hello world")
    assert k_comp == kt.derive_compartment_key_for(K_MASTER, SID, TURN, "summary_public")
    assert _open(envelope, comp="summary_public") == b"hello world"


def test_results_do_not_expose_master_key_bytes():
    sealed = kt.seal_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        symbolic_payload=PAYLOAD,
        compartments={"summary_public": "x"},
    )
    opened = kt.open_turn(
        k_master=K_MASTER,
        sid=SID,
        turn=TURN,
        sym_sha256=sealed["sym_sha256"],
        compartments=sealed["compartments"],
        requested=["summary_public"],
    )
    assert K_MASTER.hex() not in repr(sealed)
    assert K_MASTER.hex() not in repr(opened)
    assert SID not in repr(sealed)