import base64
import copy
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import sealing
from onyx.crypto import vault

PASSPHRASE = "Test_NaVig@tor "
ALT_PASSPHRASE = "Test_NaVig@tor Rotated "
LEGACY_AAD = b"dual-key:aegis-seal:v1"


def sample_token():
    return {
        "version": 1,
        "type": "dual-key-capability",
        "nonce": "demo-nonce",
        "share_b": [1, 2, 3, 4],
        "rendering_schema": {"language": "en", "final_marker": "FINAL:"},
    }


def canonical_token_bytes(token):
    return json.dumps(
        token, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def manual_legacy_envelope(
    payload,
    password,
    *,
    n=2**17,
    r=8,
    p=1,
    dklen=32,
    maxmem=256 * 1024 * 1024,
):
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        maxmem=maxmem,
        dklen=dklen,
    )
    ciphertext = AESGCM(key).encrypt(nonce, payload, LEGACY_AAD)
    return {
        "version": 1,
        "type": sealing.SEAL_TYPE,
        "seal": sealing.SEAL_SCHEME,
        "kdf": {
            "name": "scrypt",
            "salt": base64.b64encode(salt).decode("ascii"),
            "n": n,
            "r": r,
            "p": p,
            "dklen": dklen,
        },
        "cipher": {
            "name": "AES-256-GCM",
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        },
    }


@pytest.fixture(scope="module")
def vault_bundle(tmp_path_factory):
    base = tmp_path_factory.mktemp("onyx-vault")
    path = base / "aegis_master.sealed.json"
    created = datetime(2026, 12, 28, 1, 2, 3, tzinfo=timezone.utc)
    contents = vault.create_vault(path, PASSPHRASE, created_utc=created)
    envelope = json.loads(path.read_text("utf-8"))
    opened = vault.open_vault(path, PASSPHRASE)
    return SimpleNamespace(
        base=base,
        path=path,
        contents=contents,
        envelope=envelope,
        opened=opened,
    )


def test_create_and_open_roundtrip_with_exact_v2_parameters(vault_bundle):
    contents = vault_bundle.contents
    assert vault_bundle.opened == contents
    assert isinstance(contents.k_master, bytes)
    assert len(contents.k_master) == 32
    assert len(contents.sid) == 16
    assert all(ch in "0123456789abcdef" for ch in contents.sid)
    assert contents.created_utc == "2026-12-28T01:02:03Z"

    env = vault_bundle.envelope
    assert set(env) == {"version", "type", "seal", "sid", "kdf", "cipher"}
    assert env["version"] == 2
    assert env["type"] == vault.VAULT_TYPE
    assert env["seal"] == vault.VAULT_SEAL
    assert env["sid"] == contents.sid
    kdf = env["kdf"]
    assert kdf["name"] == "argon2id"
    assert kdf["time_cost"] == 3
    assert kdf["memory_cost"] == 65536
    assert kdf["parallelism"] == 4
    assert kdf["hash_len"] == 32
    assert kdf["type"] == "ID"
    assert kdf["version"] == 19
    assert len(base64.b64decode(kdf["salt"])) == 16
    cipher = env["cipher"]
    assert cipher["name"] == "AES-256-GCM"
    assert len(base64.b64decode(cipher["nonce"])) == 12
    assert len(base64.b64decode(cipher["ciphertext"])) >= 16
    assert vault.VAULT_AAD == b"onyx:aegis-seal:v2"

    meta = vault.read_envelope_metadata(vault_bundle.path)
    assert meta["version"] == 2
    assert meta["sid"] == contents.sid
    assert vault.read_vault_sid(vault_bundle.path) == contents.sid
    assert meta["kdf"]["memory_cost"] == 65536
    assert meta["kdf"]["time_cost"] == 3
    assert meta["kdf"]["parallelism"] == 4
    assert meta["kdf"]["salt_bytes"] == 16
    assert meta["cipher"]["nonce_bytes"] == 12
    assert meta["cipher"]["ciphertext_bytes"] == len(
        base64.b64decode(cipher["ciphertext"])
    )
    serialized_meta = json.dumps(meta)
    assert PASSPHRASE not in serialized_meta
    assert contents.k_master.hex() not in serialized_meta


def test_trailing_space_passphrase_is_preserved(vault_bundle):
    assert vault.open_vault(vault_bundle.path, PASSPHRASE).sid == vault_bundle.contents.sid
    with pytest.raises(vault.VaultAuthenticationError):
        vault.open_vault(vault_bundle.path, PASSPHRASE.rstrip(" "))
    with pytest.raises(vault.VaultAuthenticationError):
        vault.open_vault(vault_bundle.path, PASSPHRASE + " ")


def test_envelope_file_and_reprs_contain_no_secrets(vault_bundle):
    text = vault_bundle.path.read_text("utf-8")
    contents = vault_bundle.contents
    assert PASSPHRASE not in text
    assert contents.k_master.hex() not in text
    assert base64.b64encode(contents.k_master).decode("ascii") not in text
    assert contents.sid in text
    assert "k_master" not in text
    assert "share_b" not in text

    rendered = repr(contents)
    assert "k_master" not in rendered
    assert contents.sid in rendered
    assert contents.k_master.hex() not in rendered
    assert base64.b64encode(contents.k_master).decode("ascii") not in rendered
    assert PASSPHRASE not in rendered


def test_argon2id_salt_nonce_and_ciphertext_are_randomized():
    payload = b"randomization probe"
    first = vault.seal_payload_v2(payload, PASSPHRASE)
    second = vault.seal_payload_v2(payload, PASSPHRASE)
    assert first["kdf"]["salt"] != second["kdf"]["salt"]
    assert first["cipher"]["nonce"] != second["cipher"]["nonce"]
    assert first["cipher"]["ciphertext"] != second["cipher"]["ciphertext"]
    assert vault.unseal_payload_v2(first, PASSPHRASE) == payload
    assert vault.unseal_payload_v2(second, PASSPHRASE) == payload


def test_wrong_passphrase_and_tampering_fail_generically(vault_bundle):
    with pytest.raises(vault.VaultAuthenticationError) as wrong:
        vault.open_vault(vault_bundle.path, ALT_PASSPHRASE)
    message = str(wrong.value)
    assert ALT_PASSPHRASE not in message
    assert PASSPHRASE not in message
    assert "passphrase" not in message.lower() or "invalid passphrase" in message.lower()

    for mutation in ("ciphertext", "nonce", "salt"):
        env = copy.deepcopy(vault_bundle.envelope)
        if mutation == "ciphertext":
            raw = bytearray(base64.b64decode(env["cipher"]["ciphertext"]))
            raw[0] ^= 0x01
            env["cipher"]["ciphertext"] = base64.b64encode(bytes(raw)).decode("ascii")
        elif mutation == "nonce":
            env["cipher"]["nonce"] = base64.b64encode(os.urandom(12)).decode("ascii")
        else:
            env["kdf"]["salt"] = base64.b64encode(os.urandom(16)).decode("ascii")
        with pytest.raises(vault.VaultAuthenticationError) as excinfo:
            vault.unseal_payload_v2(env, PASSPHRASE)
        assert PASSPHRASE not in str(excinfo.value)


def test_strict_envelope_validation_rejects_unknown_or_malformed_fields(vault_bundle):
    base = vault_bundle.envelope
    mutations = [
        lambda e: e.update({"version": 3}),
        lambda e: e.update({"version": "2"}),
        lambda e: e.update({"version": True}),
        lambda e: e.update({"type": "other"}),
        lambda e: e.update({"seal": "scrypt-aes256gcm-v1"}),
        lambda e: e.update({"sid": ""}),
        lambda e: e.update({"sid": "bad sid"}),
        lambda e: e.update({"sid": "x" * 129}),
        lambda e: e.update({"sid": 123}),
        lambda e: e.update({"sid": None}),
        lambda e: e.update({"extra": "field"}),
        lambda e: e.pop("kdf"),
        lambda e: e["kdf"].update({"name": "scrypt"}),
        lambda e: e["kdf"].update({"time_cost": 2}),
        lambda e: e["kdf"].update({"time_cost": True}),
        lambda e: e["kdf"].update({"memory_cost": 1024}),
        lambda e: e["kdf"].update({"parallelism": 1}),
        lambda e: e["kdf"].update({"hash_len": 16}),
        lambda e: e["kdf"].update({"type": "I"}),
        lambda e: e["kdf"].update({"version": 18}),
        lambda e: e["kdf"].update({"salt": "AAAA"}),
        lambda e: e["kdf"].update({"salt": "not-base64!"}),
        lambda e: e["kdf"].update({"extra": 1}),
        lambda e: e["cipher"].update({"name": "AES-128-GCM"}),
        lambda e: e["cipher"].update({"nonce": "AAAA"}),
        lambda e: e["cipher"].update({"nonce": "not-base64!"}),
        lambda e: e["cipher"].update({"ciphertext": "AAAA"}),
        lambda e: e["cipher"].update({"ciphertext": "not-base64!"}),
        lambda e: e["cipher"].update({"extra": 1}),
        lambda e: e.pop("cipher"),
    ]
    for mutation in mutations:
        bad = copy.deepcopy(base)
        mutation(bad)
        with pytest.raises(vault.VaultFormatError):
            vault.unseal_payload_v2(bad, PASSPHRASE)

    with pytest.raises(vault.VaultFormatError):
        vault.unseal_payload_v2([], PASSPHRASE)
    with pytest.raises(vault.VaultError):
        vault.unseal_payload_v2(base, "")
    with pytest.raises(vault.VaultError):
        vault.unseal_payload_v2(base, 123)
    with pytest.raises(TypeError):
        vault.seal_payload_v2("not-bytes", PASSPHRASE)


def test_outer_sid_tampering_missing_and_mismatch_fail_closed(vault_bundle, tmp_path):
    tampered = copy.deepcopy(vault_bundle.envelope)
    tampered["sid"] = vault_bundle.contents.sid + "-tampered"
    tampered_path = tmp_path / "tampered-sid.sealed.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(vault.VaultAuthenticationError):
        vault.open_vault(tampered_path, PASSPHRASE)
    assert vault.read_envelope_metadata(tampered_path)["sid"] == tampered["sid"]

    missing = copy.deepcopy(vault_bundle.envelope)
    missing.pop("sid")
    missing_path = tmp_path / "missing-sid.sealed.json"
    missing_path.write_text(json.dumps(missing), encoding="utf-8")
    with pytest.raises(vault.VaultFormatError):
        vault.open_vault(missing_path, PASSPHRASE)
    with pytest.raises(vault.VaultFormatError):
        vault.read_envelope_metadata(missing_path)
    with pytest.raises(vault.VaultFormatError):
        vault.read_vault_sid(missing_path)

    inner = vault.VaultContents(
        sid="inner-sid",
        k_master=bytes(range(32)),
        created_utc="2026-12-28T01:02:03Z",
    )
    payload = vault._build_vault_payload(inner)
    try:
        mismatched = vault.seal_payload_v2(payload, PASSPHRASE, sid="outer-sid")
    finally:
        vault._wipe(payload)
    mismatch_path = tmp_path / "mismatched-sid.sealed.json"
    mismatch_path.write_text(json.dumps(mismatched), encoding="utf-8")
    assert vault.read_vault_sid(mismatch_path) == "outer-sid"
    with pytest.raises(vault.VaultFormatError):
        vault.open_vault(mismatch_path, PASSPHRASE)


def test_open_vault_rejects_plaintext_legacy_and_malformed_files(vault_bundle, tmp_path):
    plaintext = tmp_path / "plaintext.json"
    plaintext.write_text(json.dumps(sample_token()), encoding="utf-8")
    with pytest.raises(vault.VaultFormatError) as excinfo:
        vault.open_vault(plaintext, PASSPHRASE)
    message = str(excinfo.value).lower()
    assert "plaintext" in message and "migrat" in message

    legacy_env = sealing.seal_token(sample_token(), PASSPHRASE)
    legacy_path = tmp_path / "legacy.json"
    legacy_path.write_text(json.dumps(legacy_env), encoding="utf-8")
    with pytest.raises(vault.VaultFormatError) as excinfo:
        vault.open_vault(legacy_path, PASSPHRASE)
    message = str(excinfo.value).lower()
    assert "legacy" in message and "migrat" in message
    with pytest.raises(vault.VaultFormatError):
        vault.read_envelope_metadata(legacy_path)

    malformed = tmp_path / "malformed.json"
    malformed.write_text("{not json", encoding="utf-8")
    with pytest.raises(vault.VaultFormatError):
        vault.open_vault(malformed, PASSPHRASE)

    list_file = tmp_path / "list.json"
    list_file.write_text("[]", encoding="utf-8")
    with pytest.raises(vault.VaultFormatError):
        vault.open_vault(list_file, PASSPHRASE)

    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text('{"version": 2, "version": 2}', encoding="utf-8")
    with pytest.raises(vault.VaultFormatError):
        vault.open_vault(duplicate, PASSPHRASE)

    with pytest.raises(vault.VaultFormatError):
        vault.open_vault(tmp_path / "missing.json", PASSPHRASE)
    with pytest.raises(vault.VaultFormatError):
        vault.read_envelope_metadata(tmp_path / "missing.json")


def test_open_vault_rejects_malformed_decrypted_payload(tmp_path):
    bad_payload = json.dumps(
        {
            "v": 2,
            "sid": "payload-test",
            "k_master": base64.b64encode(b"too-short").decode("ascii"),
            "created_utc": "2026-12-28T01:02:03Z",
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    env = vault.seal_payload_v2(bad_payload, PASSPHRASE)
    path = tmp_path / "bad-payload.sealed.json"
    path.write_text(json.dumps(env), encoding="utf-8")
    with pytest.raises(vault.VaultFormatError):
        vault.open_vault(path, PASSPHRASE)


def test_generic_payload_helper_sid_is_optional_and_aad_bound():
    payload = b"generic payload bytes"
    without_sid = vault.seal_payload_v2(payload, PASSPHRASE)
    assert "sid" not in without_sid
    assert set(without_sid) == {"version", "type", "seal", "kdf", "cipher"}
    assert vault.unseal_payload_v2(without_sid, PASSPHRASE) == payload

    with_sid = vault.seal_payload_v2(payload, PASSPHRASE, sid="generic-sid-1")
    assert with_sid["sid"] == "generic-sid-1"
    assert set(with_sid) == {"version", "type", "seal", "sid", "kdf", "cipher"}
    assert vault.unseal_payload_v2(with_sid, PASSPHRASE) == payload

    tampered = copy.deepcopy(with_sid)
    tampered["sid"] = "generic-sid-2"
    with pytest.raises(vault.VaultAuthenticationError):
        vault.unseal_payload_v2(tampered, PASSPHRASE)

    for bad_sid in ("", "bad sid", "x" * 129, 123):
        with pytest.raises(vault.VaultFormatError):
            vault.seal_payload_v2(payload, PASSPHRASE, sid=bad_sid)


def test_seal_payload_roundtrip_and_payload_parser_validation():
    payload = b"\x00arbitrary legacy bytes\xff"
    env = vault.seal_payload_v2(bytearray(payload), PASSPHRASE)
    assert vault.unseal_payload_v2(env, PASSPHRASE) == payload

    for malformed in (
        b"not json",
        b"[]",
        json.dumps(
            {"v": 1, "sid": "abc", "k_master": base64.b64encode(b"0" * 32).decode(), "created_utc": "2026-12-28T01:02:03Z"}
        ).encode(),
        json.dumps(
            {"v": 2, "sid": "bad sid", "k_master": base64.b64encode(b"0" * 32).decode(), "created_utc": "2026-12-28T01:02:03Z"}
        ).encode(),
        json.dumps(
            {"v": 2, "sid": "abc", "k_master": base64.b64encode(b"0" * 32).decode(), "created_utc": "2026-12-28 01:02:03"}
        ).encode(),
        json.dumps(
            {"v": 2, "sid": "abc", "k_master": base64.b64encode(b"0" * 36).decode(), "created_utc": "2026-12-28T01:02:03Z"}
        ).encode(),
        json.dumps(
            {"v": 2, "sid": "abc", "k_master": base64.b64encode(b"0" * 32).decode(), "created_utc": "2026-12-28T01:02:03Z", "x": 1}
        ).encode(),
    ):
        with pytest.raises(vault.VaultFormatError):
            vault._parse_vault_payload(malformed)


def test_create_vault_with_explicit_key_sid_and_timestamp(tmp_path):
    key = bytes(range(32))
    offset_dt = datetime(2026, 5, 6, 7, 8, 9, tzinfo=timezone(timedelta(hours=2)))
    path = tmp_path / "explicit.sealed.json"
    contents = vault.create_vault(
        path, PASSPHRASE, k_master=key, sid="explicit-sid-1", created_utc=offset_dt
    )
    assert contents.k_master == key
    assert contents.sid == "explicit-sid-1"
    assert contents.created_utc == "2026-05-06T05:08:09Z"
    env = json.loads(path.read_text("utf-8"))
    assert env["sid"] == "explicit-sid-1"
    assert vault.open_vault(path, PASSPHRASE) == contents


def test_create_vault_validates_inputs_without_writing(tmp_path):
    target = tmp_path / "never.sealed.json"
    for kwargs in (
        {"k_master": b"short"},
        {"k_master": "not-bytes"},
        {"sid": ""},
        {"sid": "has space"},
        {"created_utc": "not-a-datetime"},
    ):
        with pytest.raises(vault.VaultError):
            vault.create_vault(target, PASSPHRASE, **kwargs)
    with pytest.raises(vault.VaultError):
        vault.create_vault(target, "")
    with pytest.raises(vault.VaultError):
        vault.create_vault(target, None)
    assert not target.exists()


def test_write_vault_reseals_with_new_salt_nonce_and_passphrase(vault_bundle, tmp_path):
    target = tmp_path / "resealed.sealed.json"
    vault.write_vault(target, vault_bundle.contents, ALT_PASSPHRASE)
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))
    new_envelope = json.loads(target.read_text("utf-8"))
    assert new_envelope["kdf"]["salt"] != vault_bundle.envelope["kdf"]["salt"]
    assert new_envelope["cipher"]["nonce"] != vault_bundle.envelope["cipher"]["nonce"]
    assert new_envelope["version"] == 2
    assert new_envelope["sid"] == vault_bundle.contents.sid
    opened = vault.open_vault(target, ALT_PASSPHRASE)
    assert opened.sid == vault_bundle.contents.sid
    assert opened.k_master == vault_bundle.contents.k_master
    assert opened.created_utc == vault_bundle.contents.created_utc
    with pytest.raises(vault.VaultAuthenticationError):
        vault.open_vault(target, PASSPHRASE)


def test_write_vault_can_update_created_timestamp(vault_bundle, tmp_path):
    target = tmp_path / "timestamp.sealed.json"
    new_time = datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    vault.write_vault(
        target, vault_bundle.contents, ALT_PASSPHRASE, created_utc=new_time
    )
    opened = vault.open_vault(target, ALT_PASSPHRASE)
    assert opened.created_utc == "2027-01-01T00:00:00Z"
    assert opened.sid == vault_bundle.contents.sid
    assert opened.k_master == vault_bundle.contents.k_master


def test_write_vault_validates_contents_and_cleans_up(tmp_path):
    target = tmp_path / "bad.sealed.json"
    good = vault.VaultContents(
        sid="sid-1", k_master=b"0" * 32, created_utc="2026-12-28T01:02:03Z"
    )
    with pytest.raises(vault.VaultError):
        vault.write_vault(target, good, "")
    for bad in (
        vault.VaultContents(sid="sid-1", k_master=b"short", created_utc="2026-12-28T01:02:03Z"),
        vault.VaultContents(sid="bad sid", k_master=b"0" * 32, created_utc="2026-12-28T01:02:03Z"),
        vault.VaultContents(sid="sid-1", k_master=b"0" * 32, created_utc="bad"),
    ):
        with pytest.raises(vault.VaultFormatError):
            vault.write_vault(target, bad, PASSPHRASE)
    with pytest.raises(TypeError):
        vault.write_vault(target, {"sid": "sid-1"}, PASSPHRASE)
    assert not target.exists()

    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    with pytest.raises(vault.VaultError):
        vault.write_vault(blocker / "child.sealed.json", good, PASSPHRASE)


def test_migrate_legacy_seal_token_fixture(tmp_path):
    token = sample_token()
    legacy_envelope = sealing.seal_token(token, PASSPHRASE)
    source = tmp_path / "aegis_seal.sealed.json"
    source.write_text(json.dumps(legacy_envelope), encoding="utf-8")
    dest = tmp_path / "aegis_master.sealed.json"

    summary = vault.migrate_legacy_v1_file(source, dest, PASSPHRASE)

    assert summary["migrated"] is True
    assert summary["source_path"] == str(source)
    assert summary["dest_path"] == str(dest)
    assert summary["legacy_params"]["n"] == 2**15
    assert summary["legacy_params"]["r"] == 8
    assert summary["legacy_params"]["p"] == 1
    assert summary["legacy_params"]["dklen"] == 32
    expected = canonical_token_bytes(token)
    assert summary["payload_length"] == len(expected)
    assert summary["payload_bytes"] == len(expected)
    rendered_summary = json.dumps(summary)
    assert PASSPHRASE not in rendered_summary
    assert "demo-nonce" not in rendered_summary
    assert "share_b" not in rendered_summary
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))

    migrated_env = json.loads(dest.read_text("utf-8"))
    assert migrated_env["version"] == 2
    assert migrated_env["seal"] == vault.VAULT_SEAL
    assert "sid" not in migrated_env
    dest_text = dest.read_text("utf-8")
    assert "demo-nonce" not in dest_text
    assert "share_b" not in dest_text
    assert PASSPHRASE not in dest_text
    assert vault.unseal_payload_v2(migrated_env, PASSPHRASE) == expected
    assert source.exists()


def test_migrate_legacy_seal_file_fixture_preserves_exact_bytes(tmp_path):
    payload = b"legacy payload bytes with trailing space \n"
    plain_source = tmp_path / "legacy-plain.bin"
    plain_source.write_bytes(payload)
    legacy_path = tmp_path / "legacy.sealed.json"
    sealing.seal_file(plain_source, legacy_path, PASSPHRASE)
    plain_source.unlink()
    dest = tmp_path / "migrated.sealed.json"

    summary = vault.migrate_legacy_v1_file(legacy_path, dest, PASSPHRASE)
    assert summary["migrated"] is True
    assert summary["payload_length"] == len(payload)
    migrated_env = json.loads(dest.read_text("utf-8"))
    assert vault.unseal_payload_v2(migrated_env, PASSPHRASE) == payload


def test_migrate_legacy_n_2_17_fixture_is_allowlisted(tmp_path):
    payload = canonical_token_bytes(sample_token())
    legacy_envelope = manual_legacy_envelope(payload, PASSPHRASE, n=2**17)
    source = tmp_path / "legacy-2-17.sealed.json"
    source.write_text(json.dumps(legacy_envelope), encoding="utf-8")
    dest = tmp_path / "migrated-2-17.sealed.json"

    summary = vault.migrate_legacy_v1_file(source, dest, PASSPHRASE)
    assert summary["migrated"] is True
    assert summary["legacy_params"]["n"] == 2**17
    assert summary["legacy_params"]["r"] == 8
    assert summary["legacy_params"]["p"] == 1
    assert summary["legacy_params"]["dklen"] == 32
    assert summary["legacy_params"]["maxmem"] >= 128 * 1024 * 1024
    migrated_env = json.loads(dest.read_text("utf-8"))
    assert migrated_env["kdf"]["name"] == "argon2id"
    assert vault.unseal_payload_v2(migrated_env, PASSPHRASE) == payload


def test_migrate_with_new_passphrase_rotates_and_old_fails(tmp_path):
    token = sample_token()
    legacy_envelope = sealing.seal_token(token, PASSPHRASE)
    source = tmp_path / "legacy-rotate.json"
    source.write_text(json.dumps(legacy_envelope), encoding="utf-8")
    dest = tmp_path / "rotated.sealed.json"

    summary = vault.migrate_legacy_v1_file(
        source, dest, PASSPHRASE, new_passphrase=ALT_PASSPHRASE
    )
    assert summary["migrated"] is True
    assert summary["passphrase_rotated"] is True
    assert ALT_PASSPHRASE not in json.dumps(summary)
    assert PASSPHRASE not in json.dumps(summary)
    migrated_env = json.loads(dest.read_text("utf-8"))
    assert (
        vault.unseal_payload_v2(migrated_env, ALT_PASSPHRASE)
        == canonical_token_bytes(token)
    )
    with pytest.raises(vault.VaultAuthenticationError) as excinfo:
        vault.unseal_payload_v2(migrated_env, PASSPHRASE)
    assert PASSPHRASE not in str(excinfo.value)


def test_migrate_rejects_disallowed_scrypt_params_and_malformed_legacy(tmp_path):
    base = sealing.seal_token(sample_token(), PASSPHRASE)
    dest = tmp_path / "should-not-exist.sealed.json"
    mutations = [
        lambda e: e["kdf"].update({"n": 2**14}),
        lambda e: e["kdf"].update({"n": 2**16}),
        lambda e: e["kdf"].update({"r": 7}),
        lambda e: e["kdf"].update({"p": 2}),
        lambda e: e["kdf"].update({"dklen": 16}),
        lambda e: e["kdf"].update({"n": True}),
        lambda e: e["kdf"].update({"name": "argon2id"}),
        lambda e: e["kdf"].update({"extra": 1}),
        lambda e: e["cipher"].update({"name": "AES-128-GCM"}),
        lambda e: e["cipher"].update({"ciphertext": "AAAA"}),
        lambda e: e.update({"extra": 1}),
        lambda e: e.update({"seal": "other"}),
    ]
    for index, mutation in enumerate(mutations):
        bad = copy.deepcopy(base)
        mutation(bad)
        source = tmp_path / f"bad-legacy-{index}.json"
        source.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(vault.VaultMigrationError):
            vault.migrate_legacy_v1_file(source, dest, PASSPHRASE)
        assert not dest.exists()


def test_migrate_rejects_plaintext_v2_and_missing_sources(vault_bundle, tmp_path):
    plaintext = tmp_path / "plain.json"
    plaintext.write_text(json.dumps(sample_token()), encoding="utf-8")
    dest = tmp_path / "dest.sealed.json"
    with pytest.raises(vault.VaultMigrationError) as excinfo:
        vault.migrate_legacy_v1_file(plaintext, dest, PASSPHRASE)
    assert "plaintext" in str(excinfo.value).lower()
    assert not dest.exists()

    with pytest.raises(vault.VaultMigrationError):
        vault.migrate_legacy_v1_file(vault_bundle.path, dest, PASSPHRASE)
    assert not dest.exists()

    malformed = tmp_path / "broken.json"
    malformed.write_text("{broken", encoding="utf-8")
    with pytest.raises(vault.VaultMigrationError):
        vault.migrate_legacy_v1_file(malformed, dest, PASSPHRASE)

    with pytest.raises(vault.VaultMigrationError):
        vault.migrate_legacy_v1_file(tmp_path / "missing.json", dest, PASSPHRASE)


def test_migrate_wrong_passphrase_and_tampered_legacy_fail_generically(tmp_path):
    legacy_envelope = sealing.seal_token(sample_token(), PASSPHRASE)
    source = tmp_path / "legacy-auth.json"
    source.write_text(json.dumps(legacy_envelope), encoding="utf-8")
    dest = tmp_path / "dest-auth.sealed.json"

    with pytest.raises(vault.VaultAuthenticationError) as wrong:
        vault.migrate_legacy_v1_file(source, dest, ALT_PASSPHRASE)
    assert ALT_PASSPHRASE not in str(wrong.value)
    assert PASSPHRASE not in str(wrong.value)
    assert not dest.exists()

    tampered = copy.deepcopy(legacy_envelope)
    raw = bytearray(base64.b64decode(tampered["cipher"]["ciphertext"]))
    raw[-1] ^= 0x01
    tampered["cipher"]["ciphertext"] = base64.b64encode(bytes(raw)).decode("ascii")
    bad_source = tmp_path / "legacy-tampered.json"
    bad_source.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(vault.VaultAuthenticationError):
        vault.migrate_legacy_v1_file(bad_source, dest, PASSPHRASE)
    assert not dest.exists()


def test_migrate_validates_passphrases_and_no_temp_leftovers(tmp_path):
    source = tmp_path / "legacy.json"
    source.write_text(
        json.dumps(sealing.seal_token(sample_token(), PASSPHRASE)), encoding="utf-8"
    )
    dest = tmp_path / "dest.json"
    with pytest.raises(vault.VaultError):
        vault.migrate_legacy_v1_file(source, dest, "")
    with pytest.raises(vault.VaultError):
        vault.migrate_legacy_v1_file(source, dest, PASSPHRASE, new_passphrase="")
    assert not dest.exists()

    vault.migrate_legacy_v1_file(source, dest, PASSPHRASE)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dest.json", "legacy.json"]
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))
