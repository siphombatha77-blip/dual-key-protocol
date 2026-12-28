"""Adversarial and round-trip tests for onyx.crypto.biscuit_policy."""

from __future__ import annotations

import base64
import copy
import dataclasses
import json

import pytest
from biscuit_auth import (
    Algorithm,
    AuthorizerBuilder,
    Biscuit,
    BlockBuilder,
    PublicKey,
    Rule,
)
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import sealing
from onyx.crypto import biscuit_policy as bp
from onyx.crypto.keytree import COMPARTMENTS, derive_compartment_key_for

K_MASTER = bytes(range(32))
K_MASTER_ALTERNATE = bytes(reversed(range(32)))
ROOT_SIGN_INFO = b"onyx:biscuit:root-sign"
SID = "sess-test-001"
NOW = 1_900_000_000
EXP = NOW + 3600
ROOT_JTI = "root-jti-1"
PRE_REDACTED = ("meta_audit", "summary_public", "redacted_diff")


def _root_pub(k_master: bytes = K_MASTER) -> str:
    return bp.root_public_key_hex(k_master)


def _root_seed(k_master: bytes = K_MASTER) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=ROOT_SIGN_INFO,
    ).derive(k_master)


def _biscuit_public_key() -> PublicKey:
    return PublicKey.from_bytes(bytes.fromhex(_root_pub()), Algorithm.Ed25519)


def _mint(**overrides):
    kwargs = {
        "session_id": SID,
        "allowed_compartments": ("summary_public", "redacted_diff"),
        "exp_utc": EXP,
        "max_turns": 5,
        "jti": ROOT_JTI,
    }
    kwargs.update(overrides)
    return bp.mint_subseal(K_MASTER, **kwargs)


def _verify(token_b64: str, **overrides):
    kwargs = {
        "session_id": SID,
        "requested_compartments": ("summary_public",),
        "now_utc": NOW,
        "turn": 1,
    }
    kwargs.update(overrides)
    return bp.verify_subseal(token_b64, _root_pub(), **kwargs)


def _mint_offline(**overrides):
    kwargs = {
        "session_id": SID,
        "allowed_compartments": PRE_REDACTED,
        "turns": (1, 2, 11),
        "exp_utc": EXP,
    }
    kwargs.update(overrides)
    return bp.mint_offline_bundle(K_MASTER, **kwargs)


def _resign_payload(payload: dict) -> dict:
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    signature = Ed25519PrivateKey.from_private_bytes(_root_seed()).sign(canonical)
    signed = dict(payload)
    signed["signature"] = base64.b64encode(signature).decode("ascii")
    return signed


def _corrupt_token(token_b64: str) -> str:
    padding = "=" * (-len(token_b64) % 4)
    raw = bytearray(base64.urlsafe_b64decode(token_b64 + padding))
    raw[-8] ^= 0x01
    return base64.urlsafe_b64encode(bytes(raw)).decode("ascii")


def _append_raw_block(token_b64: str, source: str) -> str:
    token = Biscuit.from_base64(token_b64, _biscuit_public_key())
    return token.append(BlockBuilder(source)).to_base64()


@pytest.fixture
def minted():
    return _mint()


@pytest.fixture
def token_b64(minted):
    return minted.token_b64


@pytest.fixture
def offline_signed():
    return _mint_offline()


def test_claim_fields_and_exception_hierarchy():
    assert bp.CLAIM_FIELDS == (
        "session_id",
        "allowed_compartments",
        "exp_utc",
        "max_turns",
        "jti",
    )
    assert bp.PRE_REDACTED_COMPARTMENTS == PRE_REDACTED
    assert bp.SENSITIVE_COMPARTMENTS == ("full_reasoning", "raw_pii_vault")
    assert tuple(COMPARTMENTS) == (
        "meta_audit",
        "summary_public",
        "redacted_diff",
        "full_reasoning",
        "raw_pii_vault",
    )
    for error_cls in (
        bp.PolicyMintError,
        bp.PolicyValidationError,
        bp.PolicyAttenuationError,
        bp.OfflineBundleError,
    ):
        assert issubclass(error_cls, bp.PolicyError)


def test_root_key_deterministic_and_matches_public_hex():
    first = bp.derive_root_private_key(K_MASTER)
    second = bp.derive_root_private_key(bytearray(K_MASTER))
    assert first.to_bytes() == second.to_bytes() == _root_seed()
    assert len(first.to_bytes()) == 32
    assert first.to_bytes() != K_MASTER
    public_hex = _root_pub()
    assert len(public_hex) == 64
    assert public_hex == public_hex.lower()
    assert public_hex == first.public_key.to_bytes().hex()
    assert public_hex == second.public_key.to_bytes().hex()


def test_root_key_changes_with_master():
    assert _root_pub(K_MASTER) != _root_pub(K_MASTER_ALTERNATE)
    assert bp.derive_root_private_key(K_MASTER).to_bytes() != bp.derive_root_private_key(
        K_MASTER_ALTERNATE
    ).to_bytes()


@pytest.mark.parametrize(
    "bad_master",
    [b"", b"x" * 31, b"x" * 33, "0" * 32, None, 32],
)
def test_root_key_validation(bad_master):
    with pytest.raises(bp.PolicyError):
        bp.derive_root_private_key(bad_master)
    with pytest.raises(bp.PolicyError):
        bp.root_public_key_hex(bad_master)


def test_root_derivation_does_not_leak_master_in_error():
    fake_master = b"A" * 31
    with pytest.raises(bp.PolicyError) as excinfo:
        bp.derive_root_private_key(fake_master)
    message = str(excinfo.value)
    assert fake_master.hex() not in message
    assert "AAAA" not in message
    with pytest.raises(bp.PolicyMintError) as mint_exc:
        bp.mint_subseal(
            b"A" * 31,
            session_id=SID,
            allowed_compartments=("summary_public",),
            exp_utc=EXP,
            max_turns=1,
        )
    assert (b"A" * 31).hex() not in str(mint_exc.value)


def test_subseal_claims_normalization_frozen_and_seal_id():
    claims = bp.SubSealClaims(
        session_id=SID,
        allowed_compartments=["redacted_diff", "summary_public", "redacted_diff"],
        exp_utc=EXP,
        max_turns=3,
        jti="jti-1",
    )
    assert claims.allowed_compartments == ("summary_public", "redacted_diff")
    assert claims.seal_id == "jti-1"
    with pytest.raises(dataclasses.FrozenInstanceError):
        claims.jti = "other"
    with pytest.raises(bp.PolicyValidationError):
        bp.SubSealClaims(
            session_id="",
            allowed_compartments=("summary_public",),
            exp_utc=EXP,
            max_turns=1,
            jti="j",
        )
    with pytest.raises(bp.PolicyValidationError):
        bp.SubSealClaims(
            session_id=SID,
            allowed_compartments=("bogus",),
            exp_utc=EXP,
            max_turns=1,
            jti="j",
        )
    with pytest.raises(bp.PolicyValidationError):
        bp.SubSealClaims(
            session_id=SID,
            allowed_compartments=("summary_public",),
            exp_utc=True,
            max_turns=1,
            jti="j",
        )
    with pytest.raises(bp.PolicyValidationError):
        bp.SubSealClaims(
            session_id=SID,
            allowed_compartments=("summary_public",),
            exp_utc=EXP,
            max_turns=0,
            jti="j",
        )
    with pytest.raises(bp.PolicyValidationError):
        bp.SubSealClaims(
            session_id=SID,
            allowed_compartments=("summary_public",),
            exp_utc=EXP,
            max_turns=1,
            jti="",
        )


def test_mint_and_verify_happy_path(minted):
    assert minted.mode == "biscuit"
    assert minted.seal_id == ROOT_JTI
    assert minted.public_key_hex == _root_pub()
    assert minted.claims.session_id == SID
    assert minted.claims.allowed_compartments == ("summary_public", "redacted_diff")
    assert minted.claims.exp_utc == EXP
    assert minted.claims.max_turns == 5
    assert minted.claims.jti == ROOT_JTI
    verified = _verify(
        minted.token_b64,
        requested_compartments=("summary_public", "redacted_diff"),
    )
    assert isinstance(verified, bp.VerifiedSubSeal)
    assert verified.session_id == SID
    assert verified.allowed_compartments == ("summary_public", "redacted_diff")
    assert verified.exp_utc == EXP
    assert verified.max_turns == 5
    assert verified.jti == ROOT_JTI
    assert verified.attenuated_jti is None


def test_minted_jti_generated_is_unique_hex():
    first = bp.mint_subseal(
        K_MASTER,
        session_id=SID,
        allowed_compartments=("summary_public",),
        exp_utc=EXP,
        max_turns=1,
    )
    second = bp.mint_subseal(
        K_MASTER,
        session_id=SID,
        allowed_compartments=("summary_public",),
        exp_utc=EXP,
        max_turns=1,
    )
    assert len(first.claims.jti) == 32
    assert len(second.claims.jti) == 32
    assert int(first.claims.jti, 16) >= 0
    assert first.claims.jti != second.claims.jti
    assert first.seal_id == first.claims.jti


def test_mint_all_compartments_including_sensitive_mode2():
    token = _mint(allowed_compartments=COMPARTMENTS)
    verified = _verify(
        token.token_b64,
        requested_compartments=("full_reasoning", "raw_pii_vault"),
    )
    assert verified.allowed_compartments == COMPARTMENTS


def test_verify_rejects_any_disallowed_compartment():
    token = _mint(allowed_compartments=("meta_audit", "summary_public"))
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            token.token_b64,
            requested_compartments=("meta_audit", "redacted_diff"),
            now_utc=NOW,
            turn=1,
        )
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            token.token_b64,
            requested_compartments=("redacted_diff",),
        )
    assert _verify(
        token.token_b64, requested_compartments=("meta_audit", "summary_public")
    ).allowed_compartments == ("meta_audit", "summary_public")


def test_verify_rejects_wrong_session(minted):
    with pytest.raises(bp.PolicyValidationError):
        _verify(minted.token_b64, session_id="other-session")


def test_verify_rejects_expired_boundary(minted):
    expired = _verify(minted.token_b64, now_utc=EXP - 1)
    assert expired.exp_utc == EXP
    with pytest.raises(bp.PolicyValidationError):
        _verify(minted.token_b64, now_utc=EXP)
    with pytest.raises(bp.PolicyValidationError):
        _verify(minted.token_b64, now_utc=EXP + 10)


def test_verify_rejects_turn_bounds(minted):
    assert _verify(minted.token_b64, turn=5).max_turns == 5
    with pytest.raises(bp.PolicyValidationError):
        _verify(minted.token_b64, turn=6)
    with pytest.raises(bp.PolicyValidationError):
        _verify(minted.token_b64, turn=0)
    with pytest.raises(bp.PolicyValidationError):
        _verify(minted.token_b64, turn=-1)
    with pytest.raises(bp.PolicyValidationError):
        _verify(minted.token_b64, turn=True)


def test_verify_rejects_invalid_requested(minted):
    for bad in ((), [], "summary_public", ("bogus",)):
        with pytest.raises(bp.PolicyValidationError):
            _verify(minted.token_b64, requested_compartments=bad)


def test_verify_rejects_tampered_token(minted):
    with pytest.raises(bp.PolicyValidationError):
        _verify(_corrupt_token(minted.token_b64))
    with pytest.raises(bp.PolicyValidationError):
        _verify(minted.token_b64[:-8] + "AAAAAAA")


def test_verify_rejects_wrong_public_key(minted):
    with pytest.raises(bp.PolicyValidationError):
        bp.verify_subseal(
            minted.token_b64,
            _root_pub(K_MASTER_ALTERNATE),
            session_id=SID,
            requested_compartments=("summary_public",),
            now_utc=NOW,
            turn=1,
        )


def test_verify_rejects_malformed_inputs(minted):
    with pytest.raises(bp.PolicyValidationError):
        _verify("")
    with pytest.raises(bp.PolicyValidationError):
        _verify("not-base64-token!!")
    with pytest.raises(bp.PolicyValidationError):
        bp.verify_subseal(
            minted.token_b64,
            "abcd",
            session_id=SID,
            requested_compartments=("summary_public",),
            now_utc=NOW,
            turn=1,
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"session_id": ""},
        {"session_id": 7},
        {"requested_compartments": None},
        {"now_utc": True},
        {"now_utc": "1900"},
        {"now_utc": 1.5},
        {"turn": False},
        {"turn": None},
        {"turn": "1"},
    ],
)
def test_verify_ambient_argument_validation(minted, overrides):
    kwargs = {
        "session_id": SID,
        "requested_compartments": ("summary_public",),
        "now_utc": NOW,
        "turn": 1,
    }
    kwargs.update(overrides)
    with pytest.raises(bp.PolicyValidationError):
        bp.verify_subseal(minted.token_b64, _root_pub(), **kwargs)


def test_token_contains_no_raw_keys_and_claims_are_visible(minted):
    root_seed = _root_seed()
    padding = "=" * (-len(minted.token_b64) % 4)
    raw = base64.urlsafe_b64decode(minted.token_b64 + padding)
    assert K_MASTER not in raw
    assert root_seed not in raw
    assert K_MASTER.hex().encode() not in raw
    assert root_seed.hex().encode() not in raw
    assert K_MASTER.hex() not in minted.token_b64
    assert root_seed.hex() not in minted.token_b64
    token = Biscuit.from_base64(minted.token_b64, _biscuit_public_key())
    authorizer = AuthorizerBuilder().build(token)
    sessions = authorizer.query(Rule("s($x) <- session($x)"))
    assert [fact.terms[0] for fact in sessions] == [SID]
    allowed = authorizer.query(Rule("c($x) <- allowed_compartment($x)"))
    assert [fact.terms[0] for fact in allowed] == ["summary_public", "redacted_diff"]
    jtis = authorizer.query(Rule("j($x) <- jti($x)"))
    assert [fact.terms[0] for fact in jtis] == [ROOT_JTI]


@pytest.mark.parametrize(
    "overrides",
    [
        {"k_master": b"short"},
        {"session_id": ""},
        {"session_id": 42},
        {"allowed_compartments": ()},
        {"allowed_compartments": "summary_public"},
        {"allowed_compartments": ("bogus",)},
        {"exp_utc": 0},
        {"exp_utc": -1},
        {"exp_utc": True},
        {"exp_utc": 123.5},
        {"max_turns": 0},
        {"max_turns": -3},
        {"max_turns": True},
        {"max_turns": "5"},
        {"jti": ""},
        {"jti": 99},
    ],
)
def test_mint_validation_errors(overrides):
    kwargs = {
        "session_id": SID,
        "allowed_compartments": ("summary_public",),
        "exp_utc": EXP,
        "max_turns": 5,
    }
    options = dict(overrides)
    k_master = options.pop("k_master", K_MASTER)
    kwargs.update(options)
    with pytest.raises(bp.PolicyMintError):
        bp.mint_subseal(k_master, **kwargs)


def test_verify_is_stateless_and_returns_authoritative_jti(minted):
    first = _verify(minted.token_b64)
    second = _verify(minted.token_b64, now_utc=NOW + 1, turn=2)
    assert first.jti == second.jti == ROOT_JTI
    assert first.allowed_compartments == second.allowed_compartments

def _attenuate(parent_token_b64: str, **overrides):
    kwargs = {
        "allowed_compartments": ("summary_public",),
        "exp_utc": NOW + 100,
        "max_turns": 2,
        "jti": "child-1",
    }
    kwargs.update(overrides)
    return bp.attenuate_subseal(parent_token_b64, _root_pub(), **kwargs)


@pytest.fixture
def attenuated(token_b64):
    return _attenuate(token_b64)


def test_attenuate_narrowing_passes_and_returns_claims(token_b64, attenuated):
    assert attenuated.mode == "biscuit"
    assert attenuated.seal_id == "child-1"
    assert attenuated.public_key_hex == _root_pub()
    assert attenuated.claims.session_id == SID
    assert attenuated.claims.allowed_compartments == ("summary_public",)
    assert attenuated.claims.exp_utc == NOW + 100
    assert attenuated.claims.max_turns == 2
    assert attenuated.claims.jti == "child-1"
    verified = _verify(
        attenuated.token_b64,
        requested_compartments=("summary_public",),
        now_utc=NOW,
        turn=2,
    )
    assert verified.session_id == SID
    assert verified.allowed_compartments == ("summary_public",)
    assert verified.exp_utc == NOW + 100
    assert verified.max_turns == 2
    assert verified.jti == ROOT_JTI
    assert verified.attenuated_jti == "child-1"
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            attenuated.token_b64,
            requested_compartments=("redacted_diff",),
            now_utc=NOW,
            turn=1,
        )


def test_attenuate_shorter_expiry_boundary(attenuated):
    assert _verify(attenuated.token_b64, now_utc=NOW + 99).exp_utc == NOW + 100
    with pytest.raises(bp.PolicyValidationError):
        _verify(attenuated.token_b64, now_utc=NOW + 100)
    with pytest.raises(bp.PolicyValidationError):
        _verify(attenuated.token_b64, now_utc=NOW + 101)
    with pytest.raises(bp.PolicyValidationError):
        _verify(attenuated.token_b64, now_utc=EXP - 1)


def test_attenuate_lower_turn_cap(attenuated):
    assert _verify(attenuated.token_b64, turn=2).max_turns == 2
    with pytest.raises(bp.PolicyValidationError):
        _verify(attenuated.token_b64, turn=3)
    with pytest.raises(bp.PolicyValidationError):
        _verify(attenuated.token_b64, turn=5)


def test_attenuate_equal_bounds_are_allowed(minted):
    same = _attenuate(
        minted.token_b64,
        allowed_compartments=("summary_public", "redacted_diff"),
        exp_utc=EXP,
        max_turns=5,
        jti="same-bounds",
    )
    verified = _verify(
        same.token_b64,
        requested_compartments=("summary_public", "redacted_diff"),
        now_utc=EXP - 1,
        turn=5,
    )
    assert verified.exp_utc == EXP
    assert verified.max_turns == 5
    assert verified.allowed_compartments == ("summary_public", "redacted_diff")


def test_attenuate_rejects_widening_inputs(minted, attenuated):
    with pytest.raises(bp.PolicyAttenuationError):
        _attenuate(
            minted.token_b64,
            allowed_compartments=("summary_public", "redacted_diff", "full_reasoning"),
            exp_utc=NOW + 50,
            max_turns=1,
        )
    with pytest.raises(bp.PolicyAttenuationError):
        _attenuate(minted.token_b64, exp_utc=EXP + 1, max_turns=1)
    with pytest.raises(bp.PolicyAttenuationError):
        _attenuate(minted.token_b64, exp_utc=NOW + 50, max_turns=6)
    with pytest.raises(bp.PolicyAttenuationError):
        _attenuate(
            attenuated.token_b64,
            allowed_compartments=("redacted_diff",),
            exp_utc=NOW + 50,
            max_turns=1,
        )
    with pytest.raises(bp.PolicyAttenuationError):
        _attenuate(
            attenuated.token_b64,
            allowed_compartments=("summary_public",),
            exp_utc=NOW + 101,
            max_turns=1,
        )
    with pytest.raises(bp.PolicyAttenuationError):
        _attenuate(
            attenuated.token_b64,
            allowed_compartments=("summary_public",),
            exp_utc=NOW + 50,
            max_turns=3,
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"parent": ""},
        {"parent": 123},
        {"parent": "not-a-token"},
        {"public_key": "zz"},
        {"public_key": 123},
        {"allowed_compartments": ()},
        {"allowed_compartments": "summary_public"},
        {"allowed_compartments": ("bogus",)},
        {"exp_utc": 0},
        {"exp_utc": True},
        {"exp_utc": 12.5},
        {"max_turns": 0},
        {"max_turns": False},
        {"jti": ""},
        {"jti": 5},
    ],
)
def test_attenuate_validation_errors(token_b64, overrides):
    options = dict(overrides)
    parent = options.pop("parent", token_b64)
    key_hex = options.pop("public_key", _root_pub())
    kwargs = {
        "allowed_compartments": ("summary_public",),
        "exp_utc": NOW + 50,
        "max_turns": 1,
        "jti": "child-x",
    }
    kwargs.update(options)
    with pytest.raises(bp.PolicyAttenuationError):
        bp.attenuate_subseal(parent, key_hex, **kwargs)


def test_attenuate_rejects_wrong_key_and_tampered_parent(token_b64):
    with pytest.raises(bp.PolicyAttenuationError):
        bp.attenuate_subseal(
            token_b64,
            _root_pub(K_MASTER_ALTERNATE),
            allowed_compartments=("summary_public",),
            exp_utc=NOW + 50,
            max_turns=1,
        )
    with pytest.raises(bp.PolicyAttenuationError):
        _attenuate(_corrupt_token(token_b64))


def test_attenuate_autogenerated_jti_is_unique_and_advisory(token_b64):
    first = bp.attenuate_subseal(
        token_b64,
        _root_pub(),
        allowed_compartments=("summary_public",),
        exp_utc=NOW + 50,
        max_turns=1,
    )
    second = bp.attenuate_subseal(
        token_b64,
        _root_pub(),
        allowed_compartments=("summary_public",),
        exp_utc=NOW + 50,
        max_turns=1,
    )
    assert len(first.claims.jti) == 32
    assert first.seal_id == first.claims.jti
    assert first.claims.jti != second.claims.jti
    assert first.seal_id != ROOT_JTI
    verified = _verify(
        first.token_b64,
        requested_compartments=("summary_public",),
        now_utc=NOW,
        turn=1,
    )
    assert verified.jti == ROOT_JTI
    assert verified.attenuated_jti == first.claims.jti


def test_attenuate_weird_strings_roundtrip():
    session = 'sess "quoted" \\ line\nnight'
    jti = 'root "jti" \\ x'
    minted = bp.mint_subseal(
        K_MASTER,
        session_id=session,
        allowed_compartments=("summary_public",),
        exp_utc=EXP,
        max_turns=3,
        jti=jti,
    )
    child_jti = 'child "jti" \\ y \u2603'
    child = _attenuate(
        minted.token_b64,
        allowed_compartments=("summary_public",),
        exp_utc=NOW + 50,
        max_turns=2,
        jti=child_jti,
    )
    verified = bp.verify_subseal(
        child.token_b64,
        _root_pub(),
        session_id=session,
        requested_compartments=("summary_public",),
        now_utc=NOW,
        turn=1,
    )
    assert verified.jti == jti
    assert verified.attenuated_jti == child_jti


def test_sealed_token_verifies_but_cannot_be_attenuated(minted):
    sealed = (
        Biscuit.from_base64(minted.token_b64, _biscuit_public_key()).seal().to_base64()
    )
    verified = _verify(sealed)
    assert verified.jti == ROOT_JTI
    assert verified.attenuated_jti is None
    with pytest.raises(bp.PolicyAttenuationError):
        _attenuate(sealed)


def test_multiple_attenuation_blocks_compose(minted):
    child1 = _attenuate(
        minted.token_b64,
        allowed_compartments=("summary_public", "redacted_diff"),
        exp_utc=NOW + 200,
        max_turns=4,
        jti="child-1",
    )
    child2 = _attenuate(
        child1.token_b64,
        allowed_compartments=("summary_public",),
        exp_utc=NOW + 100,
        max_turns=2,
        jti="child-2",
    )
    verified = _verify(
        child2.token_b64,
        requested_compartments=("summary_public",),
        now_utc=NOW + 99,
        turn=2,
    )
    assert verified.allowed_compartments == ("summary_public",)
    assert verified.exp_utc == NOW + 100
    assert verified.max_turns == 2
    assert verified.jti == ROOT_JTI
    assert verified.attenuated_jti == "child-2"
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            child2.token_b64,
            requested_compartments=("redacted_diff",),
            now_utc=NOW,
            turn=1,
        )
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            child2.token_b64,
            requested_compartments=("summary_public",),
            now_utc=NOW + 100,
            turn=1,
        )
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            child2.token_b64,
            requested_compartments=("summary_public",),
            now_utc=NOW,
            turn=3,
        )


def test_raw_widening_block_rejected(token_b64):
    widen_allowed = (
        'allowed_compartment("raw_pii_vault"); '
        "check if requested_compartment($c), allowed_compartment($c);"
    )
    widened_allowed = _append_raw_block(token_b64, widen_allowed)
    with pytest.raises(bp.PolicyValidationError):
        _verify(widened_allowed, requested_compartments=("raw_pii_vault",))
    token = Biscuit.from_base64(widened_allowed, _biscuit_public_key())
    allowed = [
        fact.terms[0]
        for fact in AuthorizerBuilder()
        .build(token)
        .query(Rule("c($x) <- allowed_compartment($x)"))
    ]
    assert allowed == ["summary_public", "redacted_diff"]
    assert _verify(widened_allowed).allowed_compartments == (
        "summary_public",
        "redacted_diff",
    )
    widen_narrowed = (
        'narrowed("raw_pii_vault"); '
        "check if requested_compartment($c), narrowed($c);"
    )
    widened_narrowed = _append_raw_block(token_b64, widen_narrowed)
    with pytest.raises(bp.PolicyValidationError):
        _verify(widened_narrowed, requested_compartments=("raw_pii_vault",))


def test_raw_extension_block_rejected(token_b64):
    extension = (
        'narrowed("summary_public"); '
        "narrowed_exp(9999999999); narrowed_max_turns(99); "
        'attenuated_jti("657874"); '
        "check if requested_compartment($c), narrowed($c); "
        "check if narrowed_exp($e), exp_utc($root_e), $e <= $root_e; "
        "check if now_utc($now), narrowed_exp($e), $now < $e; "
        "check if narrowed_max_turns($m), max_turns($root_m), $m <= $root_m; "
        "check if turn($t), narrowed_max_turns($m), $t <= $m;"
    )
    extended = _append_raw_block(token_b64, extension)
    with pytest.raises(bp.PolicyValidationError):
        _verify(extended, requested_compartments=("summary_public",))


def test_raw_multihop_widening_block_still_enforced_by_parent_block(token_b64):
    child1 = _attenuate(
        token_b64,
        allowed_compartments=("summary_public",),
        exp_utc=NOW + 100,
        max_turns=2,
        jti="child-1",
    )
    widen_attempt = (
        'narrowed("summary_public"); narrowed("redacted_diff"); '
        f"narrowed_exp({NOW + 300}); narrowed_max_turns(4); "
        'attenuated_jti("6368696c6432"); '
        "check if requested_compartment($c), narrowed($c); "
        "check if narrowed($c), allowed_compartment($c); "
        "check if narrowed_exp($e), exp_utc($root_e), $e <= $root_e; "
        "check if now_utc($now), narrowed_exp($e), $now < $e; "
        "check if narrowed_max_turns($m), max_turns($root_m), $m <= $root_m; "
        "check if turn($t), narrowed_max_turns($m), $t <= $m;"
    )
    widened = _append_raw_block(child1.token_b64, widen_attempt)
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            widened,
            requested_compartments=("redacted_diff",),
            now_utc=NOW,
            turn=1,
        )
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            widened,
            requested_compartments=("summary_public",),
            now_utc=NOW + 100,
            turn=1,
        )
    with pytest.raises(bp.PolicyValidationError):
        _verify(
            widened,
            requested_compartments=("summary_public",),
            now_utc=NOW,
            turn=3,
        )
    verified = _verify(
        widened,
        requested_compartments=("summary_public",),
        now_utc=NOW,
        turn=2,
    )
    assert verified.allowed_compartments == ("summary_public",)
    assert verified.exp_utc == NOW + 100
    assert verified.max_turns == 2
    assert verified.jti == ROOT_JTI
    assert verified.attenuated_jti == "child2"

def test_offline_bundle_mint_verify_and_keys_match_keytree(offline_signed):
    assert offline_signed["version"] == 1
    assert offline_signed["mode"] == "offline_bundle"
    assert offline_signed["session_id"] == SID
    assert offline_signed["allowed_compartments"] == list(PRE_REDACTED)
    assert offline_signed["turns"] == [1, 2, 11]
    assert offline_signed["exp_utc"] == EXP
    assert offline_signed["public_key_hex"] == _root_pub()
    assert set(offline_signed["keys"]) == {"1", "2", "11"}
    verified = bp.verify_offline_bundle(
        offline_signed, public_key_hex=_root_pub()
    )
    assert isinstance(verified, bp.OfflineBundle)
    assert verified.version == 1
    assert verified.mode == "offline_bundle"
    assert verified.claims == bp.OfflineBundleClaims(
        session_id=SID,
        allowed_compartments=PRE_REDACTED,
        turns=(1, 2, 11),
        exp_utc=EXP,
    )
    assert verified.session_id == SID
    assert verified.allowed_compartments == PRE_REDACTED
    assert verified.turns == (1, 2, 11)
    assert verified.exp_utc == EXP
    assert verified.public_key_hex == _root_pub()
    assert tuple(sorted(verified.keys)) == (1, 2, 11)
    for turn in (1, 2, 11):
        assert set(verified.keys[turn]) == set(PRE_REDACTED)
        for compartment in PRE_REDACTED:
            direct = derive_compartment_key_for(K_MASTER, SID, turn, compartment)
            assert len(direct) == 32
            assert verified.keys[turn][compartment] == direct
            assert verified.get_key(turn, compartment) == direct
            assert (
                bp.get_offline_key(verified, turn=turn, compartment=compartment)
                == direct
            )
            assert offline_signed["keys"][str(turn)][compartment] == base64.b64encode(
                direct
            ).decode("ascii")
    assert verified.get_key(1, "meta_audit") != verified.get_key(1, "summary_public")
    assert verified.get_key(1, "meta_audit") == verified.get_key(2, "meta_audit")
    assert verified.get_key(1, "meta_audit") != verified.get_key(11, "meta_audit")


def test_offline_bundle_verifies_without_explicit_public_key(offline_signed):
    verified = bp.verify_offline_bundle(offline_signed)
    assert verified.public_key_hex == _root_pub()
    assert verified.get_key(2, "redacted_diff") == derive_compartment_key_for(
        K_MASTER, SID, 2, "redacted_diff"
    )


def test_offline_bundle_json_roundtrip(offline_signed):
    reloaded = json.loads(json.dumps(offline_signed))
    verified = bp.verify_offline_bundle(reloaded, public_key_hex=_root_pub())
    assert verified.claims == bp.OfflineBundleClaims(
        session_id=SID,
        allowed_compartments=PRE_REDACTED,
        turns=(1, 2, 11),
        exp_utc=EXP,
    )
    assert verified.get_key(11, "summary_public") == derive_compartment_key_for(
        K_MASTER, SID, 11, "summary_public"
    )


def test_offline_bundle_keys_confined_to_allowed_pairs():
    bundle = _mint_offline(allowed_compartments=("summary_public",), turns=(1,))
    verified = bp.verify_offline_bundle(bundle, public_key_hex=_root_pub())
    assert verified.allowed_compartments == ("summary_public",)
    assert verified.turns == (1,)
    assert verified.keys[1]["summary_public"] == derive_compartment_key_for(
        K_MASTER, SID, 1, "summary_public"
    )
    sibling = derive_compartment_key_for(K_MASTER, SID, 1, "full_reasoning")
    assert verified.keys[1]["summary_public"] != sibling
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(verified, turn=1, compartment="full_reasoning")
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(verified, turn=1, compartment="raw_pii_vault")
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(verified, turn=2, compartment="summary_public")
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(verified, turn=0, compartment="summary_public")
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(verified, turn=1, compartment="bogus")


def test_offline_bundle_sensitive_compartments_require_opt_in():
    for compartment in ("full_reasoning", "raw_pii_vault"):
        with pytest.raises(bp.OfflineBundleError):
            _mint_offline(
                allowed_compartments=("summary_public", compartment),
                turns=(1,),
            )
    with pytest.raises(bp.OfflineBundleError):
        _mint_offline(
            allowed_compartments=("full_reasoning", "raw_pii_vault"),
            turns=(1,),
        )


def test_offline_bundle_sensitive_opt_in_roundtrip():
    bundle = _mint_offline(
        allowed_compartments=("full_reasoning", "raw_pii_vault"),
        turns=(1, 2),
        include_sensitive=True,
    )
    verified = bp.verify_offline_bundle(bundle, public_key_hex=_root_pub())
    assert verified.allowed_compartments == ("full_reasoning", "raw_pii_vault")
    for compartment in ("full_reasoning", "raw_pii_vault"):
        assert verified.get_key(2, compartment) == derive_compartment_key_for(
            K_MASTER, SID, 2, compartment
        )


def _mutate_field(field, value, bundle):
    modified = copy.deepcopy(bundle)
    modified[field] = value
    return modified


@pytest.mark.parametrize(
    "field,value",
    [
        ("session_id", "other-session"),
        ("exp_utc", EXP + 1),
        ("allowed_compartments", ["meta_audit"]),
        ("turns", [1, 2]),
        ("version", 2),
        ("mode", "biscuit"),
        ("public_key_hex", bp.root_public_key_hex(K_MASTER_ALTERNATE)),
        ("keys", {"1": {"meta_audit": "AAAA"}}),
    ],
)
def test_offline_bundle_payload_tampering_rejected(
    offline_signed, field, value
):
    tampered = _mutate_field(field, value, offline_signed)
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(tampered, public_key_hex=_root_pub())


def test_offline_bundle_nested_key_signature_and_schema_tampering(offline_signed):
    nested = copy.deepcopy(offline_signed)
    original_key = nested["keys"]["1"]["meta_audit"]
    flipped = bytearray(base64.b64decode(original_key))
    flipped[0] ^= 0x01
    nested["keys"]["1"]["meta_audit"] = base64.b64encode(bytes(flipped)).decode("ascii")
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(nested)

    bad_signature = copy.deepcopy(offline_signed)
    signature = bytearray(base64.b64decode(bad_signature["signature"]))
    signature[0] ^= 0x01
    bad_signature["signature"] = base64.b64encode(bytes(signature)).decode("ascii")
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(bad_signature)

    missing_signature = copy.deepcopy(offline_signed)
    del missing_signature["signature"]
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(missing_signature)

    missing_field = copy.deepcopy(offline_signed)
    del missing_field["exp_utc"]
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(missing_field)

    extra_field = copy.deepcopy(offline_signed)
    extra_field["extra"] = "value"
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(extra_field)

    bad_signature_b64 = copy.deepcopy(offline_signed)
    bad_signature_b64["signature"] = "not base64"
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(bad_signature_b64)


@pytest.mark.parametrize(
    "mutator",
    [
        lambda p: p.__setitem__("version", 2),
        lambda p: p.__setitem__("version", True),
        lambda p: p.__setitem__("mode", "biscuit"),
        lambda p: p.__setitem__("session_id", ""),
        lambda p: p.__setitem__("session_id", 7),
        lambda p: p.__setitem__("exp_utc", 0),
        lambda p: p.__setitem__("exp_utc", True),
        lambda p: p.__setitem__("allowed_compartments", []),
        lambda p: p.__setitem__("allowed_compartments", "meta_audit"),
        lambda p: p.__setitem__("allowed_compartments", ["nope"]),
        lambda p: p.__setitem__("allowed_compartments", ["meta_audit", "meta_audit"]),
        lambda p: p.__setitem__("turns", []),
        lambda p: p.__setitem__("turns", "1,2"),
        lambda p: p.__setitem__("turns", [1, 1]),
        lambda p: p.__setitem__("turns", [0]),
        lambda p: p.__setitem__("turns", [True]),
        lambda p: p.__setitem__("turns", [1, 1.5]),
        lambda p: p.__setitem__("keys", []),
        lambda p: p["keys"].pop("2"),
        lambda p: p["keys"].__setitem__("3", copy.deepcopy(p["keys"]["1"])),
        lambda p: p["keys"]["1"].pop("meta_audit"),
        lambda p: p["keys"]["1"].__setitem__("full_reasoning", p["keys"]["1"]["meta_audit"]),
        lambda p: p["keys"]["1"].__setitem__(
            "meta_audit", base64.b64encode(b"x" * 31).decode("ascii")
        ),
        lambda p: p["keys"]["1"].__setitem__("meta_audit", "not-base64!!"),
        lambda p: p["keys"]["1"].__setitem__(
            "meta_audit", " " + p["keys"]["1"]["meta_audit"]
        ),
    ],
)
def test_offline_bundle_resigned_structural_validation(offline_signed, mutator):
    payload = {
        key: copy.deepcopy(value)
        for key, value in offline_signed.items()
        if key != "signature"
    }
    mutator(payload)
    signed = _resign_payload(payload)
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(signed, public_key_hex=_root_pub())


@pytest.mark.parametrize("bad_bundle", [None, "json", [], 5, b"bytes"])
def test_offline_bundle_rejects_non_objects(bad_bundle):
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(bad_bundle)


def test_offline_bundle_wrong_public_key_rejected(offline_signed):
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(
            offline_signed, public_key_hex=_root_pub(K_MASTER_ALTERNATE)
        )
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(offline_signed, public_key_hex="zz")
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(offline_signed, public_key_hex=123)


def test_offline_bundle_passphrase_wrap_roundtrip():
    passphrase = "correct horse battery staple"
    wrapped = _mint_offline(wrap_passphrase=passphrase)
    assert sealing.is_sealed_envelope(wrapped)
    serialized = json.dumps(wrapped)
    assert SID not in serialized
    assert passphrase not in serialized
    assert "allowed_compartments" not in serialized
    assert "meta_audit" not in serialized
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(wrapped)
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(wrapped, passphrase="")
    with pytest.raises(bp.OfflineBundleError) as excinfo:
        bp.verify_offline_bundle(wrapped, passphrase="super-secret-wrong")
    message = str(excinfo.value)
    assert "super-secret-wrong" not in message
    assert passphrase not in message
    verified = bp.verify_offline_bundle(
        wrapped, public_key_hex=_root_pub(), passphrase=passphrase
    )
    assert verified.claims.session_id == SID
    assert verified.get_key(1, "meta_audit") == derive_compartment_key_for(
        K_MASTER, SID, 1, "meta_audit"
    )
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(wrapped, passphrase=123)


def test_offline_bundle_wrapped_tamper_rejected():
    wrapped = _mint_offline(wrap_passphrase="wrapped-pass")
    tampered = copy.deepcopy(wrapped)
    ciphertext = tampered["cipher"]["ciphertext"]
    raw = bytearray(base64.b64decode(ciphertext))
    raw[-1] ^= 0x01
    tampered["cipher"]["ciphertext"] = base64.b64encode(bytes(raw)).decode("ascii")
    with pytest.raises(bp.OfflineBundleError):
        bp.verify_offline_bundle(tampered, passphrase="wrapped-pass")


def test_offline_bundle_expiry_is_advisory(offline_signed):
    verified = bp.verify_offline_bundle(
        offline_signed, public_key_hex=_root_pub()
    )
    direct = derive_compartment_key_for(K_MASTER, SID, 1, "meta_audit")
    assert (
        bp.get_offline_key(
            verified, turn=1, compartment="meta_audit", now_utc=EXP - 1
        )
        == direct
    )
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(
            verified, turn=1, compartment="meta_audit", now_utc=EXP
        )
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(
            verified, turn=1, compartment="meta_audit", now_utc=EXP + 500
        )
    assert (
        bp.get_offline_key(verified, turn=1, compartment="meta_audit") == direct
    )
    assert bp.get_offline_key(
        verified, turn=11, compartment="redacted_diff"
    ) == derive_compartment_key_for(K_MASTER, SID, 11, "redacted_diff")
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(
            verified, turn=1, compartment="meta_audit", now_utc=True
        )
    releaded = bp.verify_offline_bundle(
        json.loads(json.dumps(offline_signed)), public_key_hex=_root_pub()
    )
    assert releaded.exp_utc == EXP


def test_offline_bundle_get_key_validates_object(offline_signed):
    verified = bp.verify_offline_bundle(offline_signed)
    forged = bp.OfflineBundle(
        claims=verified.claims,
        keys={1: {"meta_audit": b"x" * 31}},
        public_key_hex=verified.public_key_hex,
    )
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(forged, turn=1, compartment="meta_audit")
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key({}, turn=1, compartment="meta_audit")
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(verified, turn=1, compartment=123)
    with pytest.raises(bp.OfflineBundleError):
        bp.get_offline_key(verified, turn=True, compartment="meta_audit")


@pytest.mark.parametrize(
    "overrides",
    [
        {"k_master": b"short"},
        {"k_master": None},
        {"session_id": ""},
        {"session_id": 5},
        {"allowed_compartments": ()},
        {"allowed_compartments": "meta_audit"},
        {"allowed_compartments": ("bogus",)},
        {"turns": ()},
        {"turns": "1,2"},
        {"turns": [0]},
        {"turns": [-1]},
        {"turns": [True]},
        {"turns": [1.5]},
        {"turns": 5},
        {"exp_utc": 0},
        {"exp_utc": -5},
        {"exp_utc": True},
        {"exp_utc": 1.5},
        {"wrap_passphrase": ""},
        {"wrap_passphrase": 123},
    ],
)
def test_offline_bundle_mint_validation(overrides):
    kwargs = {
        "session_id": SID,
        "allowed_compartments": PRE_REDACTED,
        "turns": (1,),
        "exp_utc": EXP,
    }
    options = dict(overrides)
    k_master = options.pop("k_master", K_MASTER)
    kwargs.update(options)
    with pytest.raises(bp.OfflineBundleError):
        bp.mint_offline_bundle(k_master, **kwargs)


def test_offline_bundle_contains_no_master_key(offline_signed):
    root_seed = _root_seed()
    direct = derive_compartment_key_for(K_MASTER, SID, 1, "meta_audit")
    raw = json.dumps(offline_signed)
    assert K_MASTER.hex() not in raw
    assert base64.b64encode(K_MASTER).decode("ascii") not in raw
    assert root_seed.hex() not in raw
    assert base64.b64encode(root_seed).decode("ascii") not in raw
    assert direct.hex() not in raw
    wrapped = _mint_offline(wrap_passphrase="wrap-secret")
    wrapped_json = json.dumps(wrapped)
    assert SID not in wrapped_json
    assert K_MASTER.hex() not in wrapped_json
    assert root_seed.hex() not in wrapped_json
    assert base64.b64encode(direct).decode("ascii") not in wrapped_json


def test_offline_and_biscuit_share_root_identity():
    offline_public = _mint_offline()["public_key_hex"]
    biscuit_public = _mint().public_key_hex
    assert offline_public == _root_pub()
    assert biscuit_public == _root_pub()
    assert offline_public == biscuit_public
    assert offline_public != _root_pub(K_MASTER_ALTERNATE)