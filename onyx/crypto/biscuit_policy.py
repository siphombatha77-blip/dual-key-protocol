"""Biscuit policy and capability layer for Onyx v1.0 (Aegis Seal v2).

Mode 2 (``mode="biscuit"``) issues Ed25519-signed Biscuit tokens carrying
``session_id``, per-compartment ``allowed_compartments``, ``exp_utc``,
``max_turns`` and ``jti``. Biscuit has no encryption: under the Mode-2 threat
model the claims are public and only the Datalog policy is protected.
Verification is stateless; replay, turn accounting and revocation belong in
the SQLite ledger keyed by the authoritative root ``jti``. The root ``jti``
is the only Biscuit fact signed by the owner's root key and therefore the only
non-spoofable seal identity: revoking the root ``jti`` invalidates every
attenuated descendant. An attenuation block may carry an advisory
``attenuated_jti`` for receipt metadata, which is never used for authorization
or revocation.

Mode 1 (``mode="offline_bundle"``) packages derived per-turn ``K_comp`` keys
only for pre-redacted compartments (``meta_audit``, ``summary_public``,
``redacted_diff``) unless the owner explicitly opts in to sensitive
compartments. The bundle is signed with the same Ed25519 identity key as the
Biscuit root and may be passphrase-wrapped with the v0.1 scrypt envelope.
Mode-1 expiry and turn limits are advisory only: an offline recipient holding
key bytes can ignore them. Use Mode 2 when gatekeeper-enforced expiry or turn
caps are required.

Root private key material derived from ``K_master`` is never serialized into
tokens, bundles, logs or error messages.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from biscuit_auth import (
    Algorithm,
    AuthorizerBuilder,
    Biscuit,
    BiscuitBuilder,
    BiscuitError,
    BlockBuilder,
    Check,
    Fact,
    Policy,
    PrivateKey,
    PublicKey,
    Rule,
    UnauthorizedError,
)
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .keytree import COMPARTMENTS, KeyTreeError, derive_compartment_key_for

CLAIM_FIELDS: tuple[str, ...] = (
    "session_id",
    "allowed_compartments",
    "exp_utc",
    "max_turns",
    "jti",
)
ROOT_SIGN_INFO = b"onyx:biscuit:root-sign"
ROOT_KEY_BYTES = 32
JTI_BYTES = 16
OFFLINE_BUNDLE_VERSION = 1
OFFLINE_BUNDLE_MODE = "offline_bundle"
SENSITIVE_COMPARTMENTS: tuple[str, ...] = ("full_reasoning", "raw_pii_vault")
PRE_REDACTED_COMPARTMENTS: tuple[str, ...] = tuple(
    name for name in COMPARTMENTS if name not in SENSITIVE_COMPARTMENTS
)
OFFLINE_BUNDLE_KEYS = frozenset(
    {
        "version",
        "mode",
        "session_id",
        "allowed_compartments",
        "turns",
        "exp_utc",
        "keys",
        "public_key_hex",
    }
)
_OFFLINE_SIGNED_KEYS = OFFLINE_BUNDLE_KEYS | {"signature"}

_HEX64_RE = re.compile(r"[0-9a-fA-F]{64}")
_NARROWED_EXP_RE = re.compile(r"\bnarrowed_exp\(\s*(-?[0-9]+)\s*\)")
_NARROWED_MAX_TURNS_RE = re.compile(r"\bnarrowed_max_turns\(\s*(-?[0-9]+)\s*\)")
_NARROWED_COMP_RE = re.compile(r'\bnarrowed\(\s*"([a-z_]+)"\s*\)')
_ATTENUATED_JTI_RE = re.compile(r'\battenuated_jti\(\s*"([0-9a-fA-F]+)"\s*\)')

_AUTH_CHECKS = (
    "check if session($s), expected_session($s)",
    "check if requested_compartment($c), allowed_compartment($c)",
    "check if exp_utc($e), now_utc($n), $n < $e",
    "check if max_turns($m), turn($t), $t >= 1, $t <= $m",
)
_AUTH_POLICY = (
    "allow if session($s), expected_session($s), "
    "requested_compartment($c), allowed_compartment($c)"
)
_ATTENUATION_CHECKS = (
    "check if requested_compartment($c), narrowed($c)",
    "check if narrowed($c), allowed_compartment($c)",
    "check if narrowed_exp($e), exp_utc($root_e), $e <= $root_e",
    "check if now_utc($now), narrowed_exp($e), $now < $e",
    "check if narrowed_max_turns($m), max_turns($root_m), $m <= $root_m",
    "check if turn($t), narrowed_max_turns($m), $t <= $m",
)


class PolicyError(Exception):
    """Base exception for sub-seal policy, attenuation and offline bundles."""


class PolicyMintError(PolicyError):
    """Raised when a Mode-2 sub-seal cannot be minted from invalid input."""


class PolicyValidationError(PolicyError):
    """Raised when a sub-seal or its requested scope fails validation."""


class PolicyAttenuationError(PolicyError):
    """Raised when a sub-seal cannot be attenuated safely."""


class OfflineBundleError(PolicyError):
    """Raised for Mode-1 offline bundle minting, parsing or key access errors."""


@dataclass(frozen=True)
class SubSealClaims:
    """Claims carried by a Mode-2 sub-seal."""

    session_id: str
    allowed_compartments: tuple[str, ...]
    exp_utc: int
    max_turns: int
    jti: str

    def __post_init__(self) -> None:
        _require_text(self.session_id, "session_id", PolicyValidationError)
        normalized = _normalize_compartments(
            self.allowed_compartments, PolicyValidationError
        )
        object.__setattr__(self, "allowed_compartments", normalized)
        _require_int(self.exp_utc, "exp_utc", PolicyValidationError, minimum=1)
        _require_int(self.max_turns, "max_turns", PolicyValidationError, minimum=1)
        _require_text(self.jti, "jti", PolicyValidationError)

    @property
    def seal_id(self) -> str:
        """Return the seal identifier, which is the root ``jti``."""

        return self.jti


@dataclass(frozen=True)
class MintedSubSeal:
    """A freshly minted or attenuated Mode-2 sub-seal and its receipt metadata."""

    token_b64: str
    claims: SubSealClaims
    public_key_hex: str
    mode: str = "biscuit"

    @property
    def seal_id(self) -> str:
        """Return the receipt seal identifier for this token."""

        return self.claims.jti


@dataclass(frozen=True)
class VerifiedSubSeal:
    """Verified Mode-2 claims returned after Datalog authorization."""

    session_id: str
    allowed_compartments: tuple[str, ...]
    exp_utc: int
    max_turns: int
    jti: str
    attenuated_jti: str | None = None


@dataclass(frozen=True)
class OfflineBundleClaims:
    """Advisory claims embedded in a Mode-1 offline view-key bundle."""

    session_id: str
    allowed_compartments: tuple[str, ...]
    turns: tuple[int, ...]
    exp_utc: int


@dataclass(frozen=True)
class OfflineBundle:
    """Verified Mode-1 offline bundle with derived per-turn compartment keys."""

    claims: OfflineBundleClaims
    keys: Mapping[int, Mapping[str, bytes]]
    public_key_hex: str
    version: int = OFFLINE_BUNDLE_VERSION
    mode: str = OFFLINE_BUNDLE_MODE

    @property
    def session_id(self) -> str:
        return self.claims.session_id

    @property
    def allowed_compartments(self) -> tuple[str, ...]:
        return self.claims.allowed_compartments

    @property
    def turns(self) -> tuple[int, ...]:
        return self.claims.turns

    @property
    def exp_utc(self) -> int:
        return self.claims.exp_utc

    def get_key(self, turn: int, compartment: str) -> bytes:
        """Return a derived compartment key from this bundle."""

        return get_offline_key(self, turn=turn, compartment=compartment)


def _require_master(k_master: bytes) -> bytes:
    if not isinstance(k_master, (bytes, bytearray, memoryview)):
        raise PolicyError("k_master must be exactly 32 bytes")
    master = bytes(k_master)
    if len(master) != ROOT_KEY_BYTES:
        raise PolicyError("k_master must be exactly 32 bytes")
    return master


def _derive_root_seed(k_master: bytes) -> bytes:
    master = _require_master(k_master)
    return HKDF(
        algorithm=hashes.SHA256(),
        length=ROOT_KEY_BYTES,
        salt=None,
        info=ROOT_SIGN_INFO,
    ).derive(master)


def derive_root_private_key(k_master: bytes) -> PrivateKey:
    """Derive the deterministic Ed25519 Biscuit root key from ``K_master``."""

    seed = _derive_root_seed(k_master)
    try:
        return PrivateKey.from_bytes(seed, Algorithm.Ed25519)
    except (BiscuitError, ValueError, TypeError):
        raise PolicyError("failed to derive Biscuit root key") from None


def root_public_key_hex(k_master: bytes) -> str:
    """Return the 64-character lowercase hex public key for ``K_master``."""

    return derive_root_private_key(k_master).public_key.to_bytes().hex()

def _require_text(value: Any, label: str, error_cls: type[PolicyError]) -> str:
    if not isinstance(value, str) or not value:
        raise error_cls(f"{label} must be a non-empty string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise error_cls(f"{label} must be valid UTF-8 text") from None
    return value


def _require_int(
    value: Any,
    label: str,
    error_cls: type[PolicyError],
    *,
    minimum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise error_cls(f"{label} must be an integer")
    if minimum is not None and value < minimum:
        raise error_cls(f"{label} must be >= {minimum}")
    return value


def _normalize_compartments(
    values: Any, error_cls: type[PolicyError]
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise error_cls("compartments must be a non-empty sequence of names")
    selected: set[str] = set()
    for value in values:
        if not isinstance(value, str) or value not in COMPARTMENTS:
            raise error_cls("unknown compartment")
        selected.add(value)
    if not selected:
        raise error_cls("compartments must be non-empty")
    return tuple(name for name in COMPARTMENTS if name in selected)


def _normalize_turns(values: Any, error_cls: type[PolicyError]) -> tuple[int, ...]:
    if isinstance(values, (str, bytes, bytearray)) or not isinstance(values, Sequence):
        raise error_cls("turns must be a non-empty sequence of positive integers")
    selected: set[int] = set()
    for value in values:
        _require_int(value, "turn", error_cls, minimum=1)
        selected.add(value)
    if not selected:
        raise error_cls("turns must be non-empty")
    return tuple(sorted(selected))


def _normalize_jti(jti: Any, error_cls: type[PolicyError]) -> str:
    if jti is None:
        return secrets.token_hex(JTI_BYTES)
    return _require_text(jti, "jti", error_cls)


def _parse_public_key_hex(
    value: Any, error_cls: type[PolicyError]
) -> tuple[PublicKey, str]:
    if not isinstance(value, str) or _HEX64_RE.fullmatch(value) is None:
        raise error_cls("public_key_hex must be 64 hexadecimal characters")
    raw = bytes.fromhex(value)
    try:
        public_key = PublicKey.from_bytes(raw, Algorithm.Ed25519)
    except (BiscuitError, ValueError, TypeError):
        raise error_cls("invalid Ed25519 public key") from None
    return public_key, value.lower()


def _normalize_public_key_hex(value: Any, error_cls: type[PolicyError]) -> str:
    if not isinstance(value, str) or _HEX64_RE.fullmatch(value) is None:
        raise error_cls("public_key_hex must be 64 hexadecimal characters")
    return value.lower()


def _canonical_json_bytes(
    payload: dict[str, Any], error_cls: type[PolicyError]
) -> bytes:
    try:
        return json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise error_cls("payload is not canonical JSON") from None


def _encode_b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _decode_b64_strict(
    value: Any, label: str, error_cls: type[PolicyError]
) -> bytes:
    if not isinstance(value, str) or not value:
        raise error_cls(f"{label} must be a non-empty base64 string")
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError):
        raise error_cls(f"{label} is not valid base64") from None
    if _encode_b64(raw) != value:
        raise error_cls(f"{label} is not canonical base64")
    return raw


def _root_source_and_params(
    *,
    session_id: str,
    allowed_compartments: tuple[str, ...],
    exp_utc: int,
    max_turns: int,
    jti: str,
) -> tuple[str, dict[str, Any]]:
    params: dict[str, Any] = {
        "sid": session_id,
        "exp": exp_utc,
        "max_turns": max_turns,
        "jti": jti,
    }
    parts = [
        "session({sid})",
        "exp_utc({exp})",
        "max_turns({max_turns})",
        "jti({jti})",
    ]
    for index, compartment in enumerate(allowed_compartments):
        key = f"c{index}"
        params[key] = compartment
        parts.append(f"allowed_compartment({{{key}}})")
    return "; ".join(parts) + ";", params


def _attenuation_source_and_params(
    *,
    allowed_compartments: tuple[str, ...],
    exp_utc: int,
    max_turns: int,
    jti: str,
) -> tuple[str, dict[str, Any]]:
    params: dict[str, Any] = {
        "exp": exp_utc,
        "max_turns": max_turns,
        "jti_hex": jti.encode("utf-8").hex(),
    }
    parts: list[str] = []
    for index, compartment in enumerate(allowed_compartments):
        key = f"c{index}"
        params[key] = compartment
        parts.append(f"narrowed({{{key}}})")
    parts.extend(
        [
            "narrowed_exp({exp})",
            "narrowed_max_turns({max_turns})",
            "attenuated_jti({jti_hex})",
        ]
    )
    parts.extend(_ATTENUATION_CHECKS)
    return "; ".join(parts) + ";", params


def _query_terms(
    authorizer: Any, predicate: str, error_cls: type[PolicyError]
) -> list[Any]:
    rule = Rule(f"value($x) <- {predicate}($x)")
    try:
        facts = authorizer.query(rule)
    except BiscuitError:
        raise error_cls("malformed sub-seal claims") from None
    if not isinstance(facts, list):
        raise error_cls("malformed sub-seal claims")
    values: list[Any] = []
    for fact in facts:
        terms = getattr(fact, "terms", None)
        if not isinstance(terms, list) or len(terms) != 1:
            raise error_cls("malformed sub-seal claims")
        values.append(terms[0])
    return values


def _query_root_claims(
    token: Biscuit, *, error_cls: type[PolicyError]
) -> SubSealClaims:
    try:
        authorizer = AuthorizerBuilder().build(token)
    except (BiscuitError, ValueError, TypeError):
        raise error_cls("malformed sub-seal claims") from None

    sessions = _query_terms(authorizer, "session", error_cls)
    if len(sessions) != 1:
        raise error_cls("malformed sub-seal claims")
    session_id = _require_text(sessions[0], "session_id", error_cls)

    exps = _query_terms(authorizer, "exp_utc", error_cls)
    if len(exps) != 1:
        raise error_cls("malformed sub-seal claims")
    exp_utc = _require_int(exps[0], "exp_utc", error_cls, minimum=1)

    max_turns_values = _query_terms(authorizer, "max_turns", error_cls)
    if len(max_turns_values) != 1:
        raise error_cls("malformed sub-seal claims")
    max_turns = _require_int(
        max_turns_values[0], "max_turns", error_cls, minimum=1
    )

    jtis = _query_terms(authorizer, "jti", error_cls)
    if len(jtis) != 1:
        raise error_cls("malformed sub-seal claims")
    jti = _require_text(jtis[0], "jti", error_cls)

    allowed_values = _query_terms(authorizer, "allowed_compartment", error_cls)
    if not allowed_values:
        raise error_cls("malformed sub-seal claims")
    allowed: set[str] = set()
    for value in allowed_values:
        if not isinstance(value, str) or value not in COMPARTMENTS:
            raise error_cls("malformed sub-seal claims")
        allowed.add(value)

    try:
        return SubSealClaims(
            session_id=session_id,
            allowed_compartments=tuple(
                name for name in COMPARTMENTS if name in allowed
            ),
            exp_utc=exp_utc,
            max_turns=max_turns,
            jti=jti,
        )
    except PolicyValidationError:
        raise error_cls("malformed sub-seal claims") from None

def _authorize_single(
    token: Biscuit,
    *,
    session_id: str,
    compartment: str,
    now_utc: int,
    turn: int,
) -> bool:
    try:
        builder = AuthorizerBuilder()
        builder.add_fact(Fact("requested_compartment({c})", {"c": compartment}))
        builder.add_fact(Fact("expected_session({s})", {"s": session_id}))
        builder.add_fact(Fact("now_utc({n})", {"n": now_utc}))
        builder.add_fact(Fact("turn({t})", {"t": turn}))
        for source in _AUTH_CHECKS:
            builder.add_check(Check(source))
        builder.add_policy(Policy(_AUTH_POLICY))
        authorizer = builder.build(token)
    except (BiscuitError, ValueError, TypeError):
        raise PolicyValidationError("failed to evaluate sub-seal policy") from None
    try:
        authorizer.authorize()
        return True
    except UnauthorizedError:
        return False
    except BiscuitError:
        raise PolicyValidationError("failed to evaluate sub-seal policy") from None


def _extract_verify_metadata(
    token: Biscuit, root: SubSealClaims
) -> tuple[int, int, str | None]:
    effective_exp = root.exp_utc
    effective_max_turns = root.max_turns
    attenuated_jti: str | None = None
    try:
        block_count = token.block_count()
    except BiscuitError:
        raise PolicyValidationError("malformed attenuation block") from None
    for index in range(1, block_count):
        try:
            source = token.block_source(index)
        except BiscuitError:
            raise PolicyValidationError("malformed attenuation block") from None
        if not isinstance(source, str):
            raise PolicyValidationError("malformed attenuation block")
        for match in _NARROWED_EXP_RE.finditer(source):
            value = int(match.group(1))
            if value > 0:
                effective_exp = min(effective_exp, value)
        for match in _NARROWED_MAX_TURNS_RE.finditer(source):
            value = int(match.group(1))
            if value > 0:
                effective_max_turns = min(effective_max_turns, value)
        jti_matches = _ATTENUATED_JTI_RE.findall(source)
        if len(jti_matches) > 1:
            raise PolicyValidationError("ambiguous attenuation identity")
        if len(jti_matches) == 1:
            try:
                decoded = bytes.fromhex(jti_matches[0]).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                raise PolicyValidationError("malformed attenuation identity") from None
            if not decoded:
                raise PolicyValidationError("malformed attenuation identity")
            attenuated_jti = decoded
    return effective_exp, effective_max_turns, attenuated_jti


def _extract_parent_bounds(
    token: Biscuit, root: SubSealClaims, error_cls: type[PolicyError]
) -> tuple[tuple[str, ...], int, int]:
    effective_exp = root.exp_utc
    effective_max_turns = root.max_turns
    allowed = set(root.allowed_compartments)
    try:
        block_count = token.block_count()
    except BiscuitError:
        raise error_cls("malformed parent token") from None
    for index in range(1, block_count):
        try:
            source = token.block_source(index)
        except BiscuitError:
            raise error_cls("malformed parent token") from None
        if not isinstance(source, str):
            raise error_cls("malformed parent token")
        for match in _NARROWED_EXP_RE.finditer(source):
            value = int(match.group(1))
            if value > 0:
                effective_exp = min(effective_exp, value)
        for match in _NARROWED_MAX_TURNS_RE.finditer(source):
            value = int(match.group(1))
            if value > 0:
                effective_max_turns = min(effective_max_turns, value)
        narrowed = {
            match.group(1)
            for match in _NARROWED_COMP_RE.finditer(source)
            if match.group(1) in COMPARTMENTS
        }
        if narrowed:
            allowed &= narrowed
    return (
        tuple(name for name in COMPARTMENTS if name in allowed),
        effective_exp,
        effective_max_turns,
    )


def mint_subseal(
    k_master: bytes,
    *,
    session_id: str,
    allowed_compartments: Sequence[str],
    exp_utc: int,
    max_turns: int,
    jti: str | None = None,
) -> MintedSubSeal:
    """Mint a Mode-2 Biscuit sub-seal signed by the root derived from ``k_master``.

    Claims are stored as Datalog facts and are visible to any token holder;
    Biscuit provides policy attenuation, not confidentiality. No raw key
    material is placed in the token.
    """

    try:
        master = _require_master(k_master)
    except PolicyError:
        raise PolicyMintError("k_master must be exactly 32 bytes") from None
    root = derive_root_private_key(master)
    session = _require_text(session_id, "session_id", PolicyMintError)
    compartments = _normalize_compartments(allowed_compartments, PolicyMintError)
    expiry = _require_int(exp_utc, "exp_utc", PolicyMintError, minimum=1)
    max_turn_limit = _require_int(max_turns, "max_turns", PolicyMintError, minimum=1)
    resolved_jti = _normalize_jti(jti, PolicyMintError)
    source, params = _root_source_and_params(
        session_id=session,
        allowed_compartments=compartments,
        exp_utc=expiry,
        max_turns=max_turn_limit,
        jti=resolved_jti,
    )
    try:
        token = BiscuitBuilder(source, params).build(root)
        token_b64 = token.to_base64()
    except (BiscuitError, ValueError, TypeError):
        raise PolicyMintError("failed to mint sub-seal") from None
    claims = SubSealClaims(
        session_id=session,
        allowed_compartments=compartments,
        exp_utc=expiry,
        max_turns=max_turn_limit,
        jti=resolved_jti,
    )
    return MintedSubSeal(
        token_b64=token_b64,
        claims=claims,
        public_key_hex=root.public_key.to_bytes().hex(),
        mode="biscuit",
    )


def attenuate_subseal(
    parent_token_b64: str,
    public_key_hex: str,
    *,
    allowed_compartments: Sequence[str],
    exp_utc: int,
    max_turns: int,
    jti: str | None = None,
) -> MintedSubSeal:
    """Offline-attenuate a Mode-2 sub-seal using only the root public key.

    The appended block carries narrowed facts and Datalog checks that reject
    compartment widening, expiry extension and turn-limit extension. The
    verifier runs all appended block checks together with the root policy;
    any forged or malformed widening block fails authorization. A sealed
    parent token cannot be attenuated.
    """

    if not isinstance(parent_token_b64, str) or not parent_token_b64:
        raise PolicyAttenuationError("parent token must be a non-empty base64 string")
    public_key, normalized_public_hex = _parse_public_key_hex(
        public_key_hex, PolicyAttenuationError
    )
    compartments = _normalize_compartments(allowed_compartments, PolicyAttenuationError)
    expiry = _require_int(exp_utc, "exp_utc", PolicyAttenuationError, minimum=1)
    max_turn_limit = _require_int(
        max_turns, "max_turns", PolicyAttenuationError, minimum=1
    )
    resolved_jti = _normalize_jti(jti, PolicyAttenuationError)
    try:
        parent = Biscuit.from_base64(parent_token_b64, public_key)
    except (BiscuitError, ValueError, TypeError):
        raise PolicyAttenuationError("invalid parent token or signature") from None
    root_claims = _query_root_claims(parent, error_cls=PolicyAttenuationError)
    parent_allowed, parent_expiry, parent_max_turns = _extract_parent_bounds(
        parent, root_claims, PolicyAttenuationError
    )
    if not set(compartments).issubset(set(parent_allowed)):
        raise PolicyAttenuationError("attenuation cannot widen allowed compartments")
    if expiry > parent_expiry:
        raise PolicyAttenuationError("attenuation cannot extend expiry")
    if max_turn_limit > parent_max_turns:
        raise PolicyAttenuationError("attenuation cannot extend turn limit")
    source, params = _attenuation_source_and_params(
        allowed_compartments=compartments,
        exp_utc=expiry,
        max_turns=max_turn_limit,
        jti=resolved_jti,
    )
    try:
        block = BlockBuilder(source, params)
    except (BiscuitError, ValueError, TypeError):
        raise PolicyAttenuationError("failed to build attenuation block") from None
    try:
        child = parent.append(block)
        token_b64 = child.to_base64()
    except (BiscuitError, ValueError, TypeError):
        raise PolicyAttenuationError("failed to attenuate sub-seal") from None
    claims = SubSealClaims(
        session_id=root_claims.session_id,
        allowed_compartments=compartments,
        exp_utc=expiry,
        max_turns=max_turn_limit,
        jti=resolved_jti,
    )
    return MintedSubSeal(
        token_b64=token_b64,
        claims=claims,
        public_key_hex=normalized_public_hex,
        mode="biscuit",
    )

def verify_subseal(
    token_b64: str,
    root_public_key_hex: str,
    *,
    session_id: str,
    requested_compartments: Sequence[str],
    now_utc: int,
    turn: int,
) -> VerifiedSubSeal:
    """Verify a Mode-2 sub-seal for one session, request set, time and turn.

    Every requested compartment is authorized individually by the Datalog
    authorizer; all requested compartments must pass. Block-local attenuation
    facts are untrusted and are never used to widen the root policy. Returned
    ``jti`` is always the authoritative root ``jti``; ``attenuated_jti`` is
    advisory receipt metadata from attenuated blocks.
    """

    if not isinstance(token_b64, str) or not token_b64:
        raise PolicyValidationError("token must be a non-empty base64 string")
    public_key, _ = _parse_public_key_hex(root_public_key_hex, PolicyValidationError)
    expected_session = _require_text(session_id, "session_id", PolicyValidationError)
    requested = _normalize_compartments(requested_compartments, PolicyValidationError)
    now = _require_int(now_utc, "now_utc", PolicyValidationError)
    turn_index = _require_int(turn, "turn", PolicyValidationError, minimum=1)
    try:
        token = Biscuit.from_base64(token_b64, public_key)
    except (BiscuitError, ValueError, TypeError):
        raise PolicyValidationError("invalid sub-seal token or signature") from None
    root = _query_root_claims(token, error_cls=PolicyValidationError)
    if root.session_id != expected_session:
        raise PolicyValidationError("session does not match sub-seal")
    if now >= root.exp_utc:
        raise PolicyValidationError("sub-seal has expired")
    if turn_index > root.max_turns:
        raise PolicyValidationError("turn exceeds sub-seal limit")
    root_allowed = set(root.allowed_compartments)
    if not set(requested).issubset(root_allowed):
        raise PolicyValidationError("requested compartment is not allowed")

    effective_allowed: list[str] = []
    requested_set = set(requested)
    for compartment in root.allowed_compartments:
        allowed = _authorize_single(
            token,
            session_id=root.session_id,
            compartment=compartment,
            now_utc=now,
            turn=turn_index,
        )
        if allowed:
            effective_allowed.append(compartment)
        elif compartment in requested_set:
            raise PolicyValidationError(
                "sub-seal is not authorized for the requested scope"
            )
    if not requested_set.issubset(set(effective_allowed)):
        raise PolicyValidationError("sub-seal is not authorized for the requested scope")

    effective_exp, effective_max_turns, attenuated_jti = _extract_verify_metadata(
        token, root
    )
    return VerifiedSubSeal(
        session_id=root.session_id,
        allowed_compartments=tuple(effective_allowed),
        exp_utc=effective_exp,
        max_turns=effective_max_turns,
        jti=root.jti,
        attenuated_jti=attenuated_jti,
    )


def mint_offline_bundle(
    k_master: bytes,
    *,
    session_id: str,
    allowed_compartments: Sequence[str],
    turns: Sequence[int],
    exp_utc: int,
    wrap_passphrase: str | None = None,
    include_sensitive: bool = False,
) -> dict[str, Any]:
    """Mint a Mode-1 signed (optionally passphrase-wrapped) offline view-key bundle.

    Only derived per-turn ``K_comp`` keys for the allowed compartments and
    requested turns are included; ``K_master`` is never stored. Sensitive
    compartments (``full_reasoning``, ``raw_pii_vault``) require
    ``include_sensitive=True``. Expiry and turn limits in Mode-1 bundles are
    advisory only.
    """

    try:
        master = _require_master(k_master)
    except PolicyError:
        raise OfflineBundleError("k_master must be exactly 32 bytes") from None
    session = _require_text(session_id, "session_id", OfflineBundleError)
    compartments = _normalize_compartments(allowed_compartments, OfflineBundleError)
    if not include_sensitive and any(
        name in SENSITIVE_COMPARTMENTS for name in compartments
    ):
        raise OfflineBundleError(
            "sensitive compartments require explicit opt-in for offline bundles"
        )
    turn_list = _normalize_turns(turns, OfflineBundleError)
    expiry = _require_int(exp_utc, "exp_utc", OfflineBundleError, minimum=1)
    if wrap_passphrase is not None and (
        not isinstance(wrap_passphrase, str) or not wrap_passphrase
    ):
        raise OfflineBundleError("wrap_passphrase must be a non-empty string")
    seed = _derive_root_seed(master)
    try:
        signer = Ed25519PrivateKey.from_private_bytes(seed)
        public_hex = signer.public_key().public_bytes_raw().hex()
    except ValueError:
        raise OfflineBundleError("failed to derive offline signing key") from None
    keys: dict[str, dict[str, str]] = {}
    for turn_index in turn_list:
        per_turn: dict[str, str] = {}
        for compartment in compartments:
            try:
                key = derive_compartment_key_for(
                    master, session, turn_index, compartment
                )
            except KeyTreeError:
                raise OfflineBundleError("failed to derive compartment keys") from None
            if not isinstance(key, (bytes, bytearray)) or len(key) != ROOT_KEY_BYTES:
                raise OfflineBundleError("derived compartment key has an invalid length")
            per_turn[compartment] = _encode_b64(bytes(key))
        keys[str(turn_index)] = per_turn
    payload: dict[str, Any] = {
        "version": OFFLINE_BUNDLE_VERSION,
        "mode": OFFLINE_BUNDLE_MODE,
        "session_id": session,
        "allowed_compartments": list(compartments),
        "turns": list(turn_list),
        "exp_utc": expiry,
        "keys": keys,
        "public_key_hex": public_hex,
    }
    canonical = _canonical_json_bytes(payload, OfflineBundleError)
    try:
        signature = signer.sign(canonical)
    except ValueError:
        raise OfflineBundleError("failed to sign offline bundle") from None
    signed = dict(payload)
    signed["signature"] = _encode_b64(signature)
    if wrap_passphrase is None:
        return signed
    try:
        import sealing
    except ImportError:
        raise OfflineBundleError("offline bundle wrapping is unavailable") from None
    try:
        return sealing.seal_token(signed, wrap_passphrase)
    except sealing.SealError:
        raise OfflineBundleError("failed to wrap offline bundle") from None

def verify_offline_bundle(
    bundle: Any,
    *,
    public_key_hex: str | None = None,
    passphrase: str | None = None,
) -> OfflineBundle:
    """Verify a Mode-1 offline bundle's signature and structure.

    Sealed v0.1 scrypt envelopes require the correct ``passphrase``; failures
    are reported generically. An explicit ``public_key_hex`` must match the
    embedded signing key. Expiry is not enforced here because Mode-1 expiry is
    advisory; pass ``now_utc`` to ``get_offline_key`` for the advisory check.
    """

    if not isinstance(bundle, dict):
        raise OfflineBundleError("offline bundle must be a JSON object")
    try:
        import sealing
    except ImportError:
        raise OfflineBundleError("offline bundle unwrapping is unavailable") from None
    if sealing.is_sealed_envelope(bundle):
        if not isinstance(passphrase, str) or not passphrase:
            raise OfflineBundleError(
                "passphrase required to open sealed offline bundle"
            )
        try:
            unsealed = sealing.unseal_token(bundle, passphrase)
        except sealing.SealError:
            raise OfflineBundleError(
                "invalid passphrase or corrupted offline bundle"
            ) from None
        if not isinstance(unsealed, dict):
            raise OfflineBundleError("offline bundle must be a JSON object")
        signed: dict[str, Any] = unsealed
    else:
        signed = bundle
    if set(signed.keys()) != _OFFLINE_SIGNED_KEYS:
        raise OfflineBundleError("offline bundle has missing or unexpected fields")
    signature_raw = _decode_b64_strict(
        signed["signature"], "signature", OfflineBundleError
    )
    if len(signature_raw) != 64:
        raise OfflineBundleError("offline bundle signature has an invalid length")
    payload = {key: value for key, value in signed.items() if key != "signature"}
    embedded_hex = _normalize_public_key_hex(
        payload["public_key_hex"], OfflineBundleError
    )
    if public_key_hex is not None:
        expected_hex = _normalize_public_key_hex(public_key_hex, OfflineBundleError)
        if expected_hex != embedded_hex:
            raise OfflineBundleError("offline bundle public key mismatch")
    canonical = _canonical_json_bytes(payload, OfflineBundleError)
    try:
        verifier = Ed25519PublicKey.from_public_bytes(bytes.fromhex(embedded_hex))
        verifier.verify(signature_raw, canonical)
    except (InvalidSignature, ValueError):
        raise OfflineBundleError("offline bundle signature is invalid") from None

    version = payload["version"]
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != OFFLINE_BUNDLE_VERSION
    ):
        raise OfflineBundleError("unsupported offline bundle version")
    if payload["mode"] != OFFLINE_BUNDLE_MODE:
        raise OfflineBundleError("unsupported offline bundle mode")
    session = _require_text(payload["session_id"], "session_id", OfflineBundleError)
    expiry = _require_int(payload["exp_utc"], "exp_utc", OfflineBundleError, minimum=1)

    raw_compartments = payload["allowed_compartments"]
    if (
        isinstance(raw_compartments, (str, bytes, bytearray))
        or not isinstance(raw_compartments, Sequence)
        or not raw_compartments
    ):
        raise OfflineBundleError("allowed_compartments must be a non-empty list")
    allowed_set: set[str] = set()
    for item in raw_compartments:
        if not isinstance(item, str) or item not in COMPARTMENTS:
            raise OfflineBundleError("unknown compartment in offline bundle")
        if item in allowed_set:
            raise OfflineBundleError("duplicate compartment in offline bundle")
        allowed_set.add(item)
    compartments = tuple(name for name in COMPARTMENTS if name in allowed_set)

    raw_turns = payload["turns"]
    if (
        isinstance(raw_turns, (str, bytes, bytearray))
        or not isinstance(raw_turns, Sequence)
        or not raw_turns
    ):
        raise OfflineBundleError("turns must be a non-empty list")
    turn_set: set[int] = set()
    for item in raw_turns:
        value = _require_int(item, "turn", OfflineBundleError, minimum=1)
        if value in turn_set:
            raise OfflineBundleError("duplicate turn in offline bundle")
        turn_set.add(value)
    turns = tuple(sorted(turn_set))

    raw_keys = payload["keys"]
    if not isinstance(raw_keys, dict):
        raise OfflineBundleError("offline bundle keys must be an object")
    if set(raw_keys.keys()) != {str(turn_index) for turn_index in turns}:
        raise OfflineBundleError("offline bundle keys do not match turns")
    keys: dict[int, dict[str, bytes]] = {}
    for turn_index in turns:
        inner = raw_keys[str(turn_index)]
        if not isinstance(inner, dict) or set(inner.keys()) != allowed_set:
            raise OfflineBundleError("offline bundle keys do not match compartments")
        decoded: dict[str, bytes] = {}
        for compartment in compartments:
            raw_key = _decode_b64_strict(
                inner[compartment], "compartment key", OfflineBundleError
            )
            if len(raw_key) != ROOT_KEY_BYTES:
                raise OfflineBundleError("offline bundle key has an invalid length")
            decoded[compartment] = raw_key
        keys[turn_index] = decoded

    claims = OfflineBundleClaims(
        session_id=session,
        allowed_compartments=compartments,
        turns=turns,
        exp_utc=expiry,
    )
    return OfflineBundle(
        claims=claims,
        keys=keys,
        public_key_hex=embedded_hex,
        version=OFFLINE_BUNDLE_VERSION,
        mode=OFFLINE_BUNDLE_MODE,
    )


def get_offline_key(
    bundle_obj: OfflineBundle,
    *,
    turn: int,
    compartment: str,
    now_utc: int | None = None,
) -> bytes:
    """Return a 32-byte derived key if present in a verified offline bundle.

    Mode-1 expiry is advisory: passing ``now_utc`` raises
    ``OfflineBundleError`` once ``now_utc >= claims.exp_utc``, but a recipient
    holding the bundle can ignore this helper or omit ``now_utc``. No key is
    derived on the fly and keys for sibling compartments or absent turns are
    never returned.
    """

    if not isinstance(bundle_obj, OfflineBundle):
        raise OfflineBundleError("bundle_obj must be a verified OfflineBundle")
    turn_index = _require_int(turn, "turn", OfflineBundleError, minimum=1)
    if not isinstance(compartment, str) or compartment not in COMPARTMENTS:
        raise OfflineBundleError("unknown compartment")
    claims = bundle_obj.claims
    if turn_index not in claims.turns:
        raise OfflineBundleError("turn is not included in this offline bundle")
    if compartment not in claims.allowed_compartments:
        raise OfflineBundleError("compartment is not included in this offline bundle")
    if now_utc is not None:
        now = _require_int(now_utc, "now_utc", OfflineBundleError)
        if now >= claims.exp_utc:
            raise OfflineBundleError("offline bundle advisory expiry has passed")
    try:
        key = bundle_obj.keys[turn_index][compartment]
    except (KeyError, TypeError):
        raise OfflineBundleError("offline key is not available") from None
    if not isinstance(key, (bytes, bytearray)) or len(key) != ROOT_KEY_BYTES:
        raise OfflineBundleError("offline key is malformed")
    return bytes(key)