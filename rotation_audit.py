"""Deterministic audit for the exact Z_23 operator-rotation codec."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Sequence
from datetime import datetime, timezone

import gatekeeper as gk
import sealing

AUDIT_VERSION = "1"

DEFAULT_SAMPLES: tuple[str, ...] = (
    "α:17; β:23; γ:19; α*β→δ; δ+γ→ε; ε→ANS{410}",
    "α:240; β:15; γ:9; δ:8; ε:5; α-β*γ→ζ; ζ+2*δ*ε→η; η→ANS{185}",
    "β:_; α:3*β; α+12=2*(β+12); β→12; →ANS{12}",
    "α:3.5; β:60; α*β→γ; γ→ANS{210}",
    "α:2; β:6; γ:12; δ:20; ε:30; α+4→β; β+6→γ; γ+8→δ; δ+10→ε; ε+12→ζ; ζ:42; →ANS{42}",
)

NON_CORE_PROBE = "αβγδεζηθ→←↔∀∃∈ABCxyz0123456789{}[]\"'\t\n\r \\"

DEFAULT_ATTACHMENT_A = "attachments/obsidian_codex.md"
DEFAULT_ATTACHMENT_B = "attachments/aegis_seal.sealed.json"


def _validate_samples(samples: Sequence[str]) -> tuple[str, ...]:
    if isinstance(samples, (str, bytes)) or not isinstance(samples, Sequence):
        raise TypeError("samples must be a sequence of strings")
    validated: list[str] = []
    for index, sample in enumerate(samples):
        if not isinstance(sample, str):
            raise TypeError(f"samples[{index}] must be a string")
        validated.append(sample)
    return tuple(validated)


def audit_rotation(
    secret: bytes,
    nonce: str,
    *,
    max_turn: int = 64,
    samples: Sequence[str] | None = None,
) -> dict:
    if not isinstance(secret, (bytes, bytearray)) or not secret:
        raise ValueError("secret must be non-empty bytes")
    if not isinstance(nonce, str) or not nonce:
        raise ValueError("nonce must be a non-empty string")
    if isinstance(max_turn, bool) or not isinstance(max_turn, int) or max_turn <= 0:
        raise ValueError("max_turn must be a positive integer")
    sample_list = DEFAULT_SAMPLES if samples is None else _validate_samples(samples)

    errors: list[str] = []
    identity_turns: list[int] = []
    unique_mappings: set[tuple[str, ...]] = set()
    roundtrip_failures = 0

    coverage = " ".join(gk.CORE_OPERATORS)
    for turn in range(1, max_turn + 1):
        a, b = gk.derive_turn_permutation(secret, nonce, turn)
        valid_a = (
            isinstance(a, int)
            and not isinstance(a, bool)
            and 1 <= a < gk.TURN_MODULUS
            and math.gcd(a, gk.TURN_MODULUS) == 1
        )
        valid_b = (
            isinstance(b, int)
            and not isinstance(b, bool)
            and 0 <= b < gk.TURN_MODULUS
        )
        if not valid_a:
            errors.append(
                f"turn {turn}: multiplier a={a!r} is not coprime to {gk.TURN_MODULUS}"
            )
        if not valid_b:
            errors.append(
                f"turn {turn}: offset b={b!r} is outside 0..{gk.TURN_MODULUS - 1}"
            )

        forward = gk.permute_operators(secret, nonce, turn)
        backward = gk.unpermute_operators(secret, nonce, turn)
        if set(forward) != set(gk.CORE_OPERATORS):
            errors.append(
                f"turn {turn}: forward mapping keys do not match core operators"
            )
        if set(forward.values()) != set(gk.CORE_OPERATORS):
            errors.append(
                f"turn {turn}: forward mapping is not a bijection over 23 symbols"
            )

        for index, symbol in enumerate(gk.CORE_OPERATORS):
            mapped = forward.get(symbol)
            if mapped is None:
                errors.append(
                    f"turn {turn}: missing forward mapping for {symbol!r}"
                )
                continue
            if backward.get(mapped) != symbol:
                errors.append(
                    f"turn {turn}: inverse mapping mismatch for {symbol!r}"
                )
                roundtrip_failures += 1
            if valid_a and valid_b:
                expected = gk.CORE_OPERATORS[
                    gk.permute_index(index, a, b)
                ]
                if mapped != expected:
                    errors.append(
                        f"turn {turn}: mapping for {symbol!r} does not match "
                        "the exact affine permutation"
                    )

        signature = tuple(
            forward.get(symbol, "") for symbol in gk.CORE_OPERATORS
        )
        unique_mappings.add(signature)
        identity = all(
            forward.get(symbol) == symbol for symbol in gk.CORE_OPERATORS
        )
        if identity:
            identity_turns.append(turn)

        expected_rotated = " ".join(
            forward.get(symbol, symbol) for symbol in gk.CORE_OPERATORS
        )
        rotated_coverage = gk.rotate_core_operators(
            coverage, secret, nonce, turn
        )
        if rotated_coverage != expected_rotated:
            errors.append(f"turn {turn}: coverage string rotation mismatch")
        if (
            gk.unrotate_core_operators(rotated_coverage, secret, nonce, turn)
            != coverage
        ):
            errors.append(f"turn {turn}: coverage string inverse mismatch")
            roundtrip_failures += 1

        if (
            gk.rotate_core_operators(NON_CORE_PROBE, secret, nonce, turn)
            != NON_CORE_PROBE
        ):
            errors.append(
                f"turn {turn}: rotation changed non-core characters"
            )
        if (
            gk.unrotate_core_operators(NON_CORE_PROBE, secret, nonce, turn)
            != NON_CORE_PROBE
        ):
            errors.append(
                f"turn {turn}: inverse rotation changed non-core characters"
            )

        for sample_index, sample in enumerate(sample_list):
            rotated = gk.rotate_core_operators(sample, secret, nonce, turn)
            recovered = gk.unrotate_core_operators(
                rotated, secret, nonce, turn
            )
            if recovered != sample:
                roundtrip_failures += 1
                errors.append(
                    f"turn {turn} sample {sample_index}: round-trip mismatch"
                )
            moved = any(
                symbol in forward and forward[symbol] != symbol
                for symbol in sample
            )
            if not identity and moved and rotated == sample:
                errors.append(
                    f"turn {turn} sample {sample_index}: rotation left moved "
                    "operators unchanged on a non-identity turn"
                )

    if len(identity_turns) == max_turn:
        errors.append("all audited turns produced identity mappings")
    if max_turn >= 2 and len(unique_mappings) < 2:
        errors.append(
            f"degenerate rotation: only {len(unique_mappings)} distinct "
            f"mapping(s) across {max_turn} turns"
        )

    return {
        "passed": not errors,
        "errors": errors,
        "protocol_version": gk.PROTOCOL_VERSION,
        "audit_version": AUDIT_VERSION,
        "nonce": nonce,
        "max_turn": max_turn,
        "turns_checked": max_turn,
        "operators_checked": len(gk.CORE_OPERATORS) * max_turn,
        "samples_checked": len(sample_list) * max_turn,
        "distinct_mappings": len(unique_mappings),
        "identity_turns": identity_turns,
        "roundtrip_failures": roundtrip_failures,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Audit the deterministic Z_23 operator-rotation codec."
    )
    parser.add_argument(
        "--attachment-a",
        default=DEFAULT_ATTACHMENT_A,
        help="Path to the Obsidian Codex (Attachment A)",
    )
    parser.add_argument(
        "--attachment-b",
        default=DEFAULT_ATTACHMENT_B,
        help="Path to the password-sealed Aegis Seal (Attachment B)",
    )
    parser.add_argument(
        "--password-file",
        help="Path to a one-line file containing the Aegis Seal passphrase",
    )
    parser.add_argument(
        "--now", help="ISO-8601 UTC timestamp for TTL checks"
    )
    parser.add_argument(
        "--turns",
        type=int,
        help="Number of turns to audit (1..N); defaults to Attachment B max_turns",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON report (output is always JSON)",
    )
    args = parser.parse_args(argv)

    try:
        if args.turns is not None and args.turns <= 0:
            raise ValueError("--turns must be a positive integer")
        passphrase = sealing.resolve_password(
            password_file=args.password_file, allow_prompt=True
        )
        attachment_a = gk.load_attachment_a(args.attachment_a)
        attachment_b = gk.load_attachment_b(
            args.attachment_b, password=passphrase
        )
        now = (
            gk.parse_timestamp(args.now)
            if args.now
            else datetime.now(timezone.utc)
        )
        grant = gk.authorize_english(
            attachment_a,
            attachment_b,
            now=now,
            turn=1,
        )
        max_turn = (
            args.turns if args.turns is not None else grant.max_turns
        )
        report = audit_rotation(
            grant.secret,
            grant.nonce,
            max_turn=max_turn,
        )
    except (
        gk.GatekeeperError,
        sealing.SealError,
        ValueError,
        TypeError,
    ) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    summary = {
        "status": "OK" if report["passed"] else "FAIL",
        **report,
    }
    print(json.dumps(summary, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
