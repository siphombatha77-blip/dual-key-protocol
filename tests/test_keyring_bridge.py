import base64
import json
import os
import secrets
import shutil
import stat
from pathlib import Path
from types import SimpleNamespace

import keyring
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from onyx.crypto import vault
from onyx.mcp_server import keyring_bridge as kb

PASSPHRASE = "Test_NaVig@tor "
ALT_PASSPHRASE = "Wrong_Passphrase! "
AAD = b"onyx:unlock-cache:v1"
KEY = (kb.KEYRING_SERVICE, kb.KEYRING_USERNAME)


class FakeKeyring:
    def __init__(self):
        self.store = {}
        self.get_error = None
        self.set_error = None
        self.delete_error = None

    def set_password(self, service, username, password):
        if self.set_error is not None:
            raise self.set_error
        self.store[(service, username)] = password

    def get_password(self, service, username):
        if self.get_error is not None:
            raise self.get_error
        return self.store.get((service, username))

    def delete_password(self, service, username):
        if self.delete_error is not None:
            raise self.delete_error
        if (service, username) not in self.store:
            raise keyring.errors.PasswordDeleteError("not found")
        del self.store[(service, username)]


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch):
    fake = FakeKeyring()
    monkeypatch.setattr(keyring, "set_password", fake.set_password)
    monkeypatch.setattr(keyring, "get_password", fake.get_password)
    monkeypatch.setattr(keyring, "delete_password", fake.delete_password)
    return fake


@pytest.fixture(scope="module")
def vault_data(tmp_path_factory):
    base = tmp_path_factory.mktemp("kb-vault")
    path = base / "aegis_master.sealed.json"
    contents = vault.create_vault(path, PASSPHRASE)
    return SimpleNamespace(base=base, path=path, contents=contents)


def copy_vault(vault_data, tmp_path):
    target = tmp_path / "aegis_master.sealed.json"
    shutil.copy2(vault_data.path, target)
    return target


def create_session(vault_data, tmp_path, fake_keyring, *, now_utc=1_800_000_000, ttl=1800):
    path = copy_vault(vault_data, tmp_path)
    status = kb.create_unlock_session(
        path, PASSPHRASE, ttl_seconds=ttl, now_utc=now_utc
    )
    handle = fake_keyring.store[KEY]
    return path, status, handle


def encrypt_payload(payload, handle):
    key = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"onyx:unlock-handle:v1",
    ).derive(bytes.fromhex(handle))
    nonce = os.urandom(12)
    raw = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, raw, AAD)
    return {
        "version": 1,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }


def test_constants_and_unlocked_master_repr():
    assert kb.KEYRING_SERVICE == "onyx"
    assert kb.KEYRING_USERNAME == "unlock_handle"
    assert kb.HANDLE_HEX_LEN == 64
    assert kb.MAX_HANDLE_UTF16LE_BYTES == 512
    assert kb.DEFAULT_TTL_SECONDS == 1800
    assert kb.MAX_TTL_SECONDS == 86400
    assert kb.UNLOCK_CACHE_VERSION == 1
    assert kb.LOCKED_OUT_OF_BAND == "LOCKED_OUT_OF_BAND"
    assert issubclass(kb.UnlockRequiredError, kb.KeyringBridgeError)
    assert issubclass(kb.KeyringBridgeError, Exception)

    secret = bytes(range(32))
    master = kb.UnlockedMaster(
        k_master=secret,
        sid="sid-123",
        vault_path="C:/vault/aegis_master.sealed.json",
        expires_utc=1234,
    )
    rendered = repr(master)
    assert secret.hex() not in rendered
    assert base64.b64encode(secret).decode("ascii") not in rendered
    assert "k_master" not in rendered
    assert "sid-123" in rendered
    assert master.k_master == secret


def test_parse_ttl_seconds_valid_and_invalid():
    assert kb.parse_ttl_seconds("30m") == 1800
    assert kb.parse_ttl_seconds("2h") == 7200
    assert kb.parse_ttl_seconds("45s") == 45
    assert kb.parse_ttl_seconds("30M") == 1800
    assert kb.parse_ttl_seconds("2H") == 7200
    assert kb.parse_ttl_seconds("45S") == 45
    assert kb.parse_ttl_seconds(" 15m ") == 900
    assert kb.parse_ttl_seconds("1s") == 1
    assert kb.parse_ttl_seconds("24h") == kb.MAX_TTL_SECONDS
    assert kb.parse_ttl_seconds("86400s") == kb.MAX_TTL_SECONDS

    invalid = [
        "",
        "   ",
        "0s",
        "0m",
        "-5m",
        "+5m",
        "1.5h",
        "30",
        "1800",
        "30x",
        "1d",
        "h",
        "m",
        "30 m",
        "30ms",
        "86401s",
        "25h",
        "99999999999999999999999999s",
        "abc",
        None,
        30,
        True,
    ]
    for value in invalid:
        with pytest.raises(kb.KeyringBridgeError):
            kb.parse_ttl_seconds(value)


def test_handle_size_valid_edges():
    valid = "0123456789abcdef" * 4
    assert len(valid) == 64
    assert kb.handle_size_valid(valid) is True
    assert kb.handle_size_valid("a" * 64) is True
    assert len(valid.encode("utf-16-le")) == 128
    assert len(valid.encode("utf-16-le")) <= kb.MAX_HANDLE_UTF16LE_BYTES

    invalid = [
        "",
        "a" * 63,
        "a" * 65,
        "A" * 64,
        "g" * 64,
        " " * 64,
        valid + "a",
        valid[:-1] + "g",
        valid[:-1] + "A",
        "0x" + "a" * 62,
        None,
        123,
        b"a" * 64,
    ]
    for value in invalid:
        assert kb.handle_size_valid(value) is False


def test_store_unlock_handle_validates_without_echoing_handle(fake_keyring):
    bad = "Z" * 64
    with pytest.raises(kb.KeyringBridgeError) as excinfo:
        kb.store_unlock_handle(bad)
    assert bad not in str(excinfo.value)

    good = "0123456789abcdef" * 4
    kb.store_unlock_handle(good)
    assert fake_keyring.store[KEY] == good
    assert kb.load_unlock_handle() == good

    fake_keyring.set_error = RuntimeError("backend failure " + good)
    with pytest.raises(kb.KeyringBridgeError) as excinfo:
        kb.store_unlock_handle(good)
    assert good not in str(excinfo.value)
    assert "backend failure" not in str(excinfo.value)


def test_create_and_load_roundtrip_status_cache_and_keyring(
    vault_data, tmp_path, fake_keyring
):
    now = 1_800_000_000
    ttl = 1800
    path = tmp_path / "aegis_master.sealed.json"
    shutil.copy2(vault_data.path, path)

    status = kb.create_unlock_session(
        path, PASSPHRASE, ttl_seconds=ttl, now_utc=now
    )
    contents = vault_data.contents
    cache_path = Path(str(path) + ".unlock")

    assert set(status) == {
        "state",
        "vault",
        "sid",
        "expires_utc",
        "ttl_seconds",
        "cache_path",
        "handle_chars",
    }
    assert status["state"] == "UNLOCKED"
    assert status["vault"] == str(path.resolve())
    assert status["sid"] == contents.sid
    assert status["expires_utc"] == now + ttl
    assert status["ttl_seconds"] == ttl
    assert status["cache_path"] == str(cache_path)
    assert status["handle_chars"] == 64

    handle = fake_keyring.store[KEY]
    assert kb.handle_size_valid(handle)
    assert len(handle) == 64
    assert handle == handle.lower()
    assert len(handle.encode("utf-16-le")) == 128
    assert len(handle.encode("utf-16-le")) <= kb.MAX_HANDLE_UTF16LE_BYTES

    status_json = json.dumps(status)
    km_hex = contents.k_master.hex()
    km_b64 = base64.b64encode(contents.k_master).decode("ascii")
    assert handle not in status_json
    assert PASSPHRASE not in status_json
    assert km_hex not in status_json
    assert km_b64 not in status_json
    assert "k_master" not in status_json

    assert cache_path.exists()
    cache_text = cache_path.read_text("utf-8")
    assert PASSPHRASE not in cache_text
    assert handle not in cache_text
    assert km_hex not in cache_text
    assert km_b64 not in cache_text
    assert contents.sid not in cache_text
    assert '"k_master"' not in cache_text
    assert '"sid"' not in cache_text

    envelope = json.loads(cache_text)
    assert set(envelope) == {"version", "nonce", "ciphertext"}
    assert envelope["version"] == 1
    assert len(base64.b64decode(envelope["nonce"])) == 12
    assert len(base64.b64decode(envelope["ciphertext"])) >= 16

    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(cache_path).st_mode) == 0o600

    loaded = kb.load_unlocked_master(path, now_utc=now + 10)
    assert loaded is not None
    assert loaded.k_master == contents.k_master
    assert loaded.sid == contents.sid
    assert loaded.vault_path == str(path.resolve())
    assert loaded.expires_utc == now + ttl
    rendered = repr(loaded)
    assert km_hex not in rendered
    assert km_b64 not in rendered
    assert "k_master" not in rendered
    assert PASSPHRASE not in rendered
    assert contents.sid in rendered

    assert kb.load_unlocked_master(path, now_utc=now + ttl - 1) is not None
    assert kb.load_unlocked_master(path, now_utc=now + ttl) is None
    assert kb.load_unlocked_master(path, now_utc=now + ttl + 1) is None

    status_open = kb.get_lock_status(path, now_utc=now + 10)
    assert set(status_open) == {
        "state",
        "vault",
        "sid",
        "expires_utc",
        "remaining_seconds",
        "message",
    }
    assert status_open["state"] == "UNLOCKED"
    assert status_open["vault"] == str(path.resolve())
    assert status_open["sid"] == contents.sid
    assert status_open["expires_utc"] == now + ttl
    assert status_open["remaining_seconds"] == ttl - 10
    open_json = json.dumps(status_open)
    assert handle not in open_json
    assert PASSPHRASE not in open_json
    assert km_hex not in open_json

    status_locked = kb.get_lock_status(path, now_utc=now + ttl)
    assert status_locked["state"] == kb.LOCKED_OUT_OF_BAND
    assert status_locked["vault"] == str(path.resolve())
    assert status_locked["sid"] is None
    assert status_locked["expires_utc"] is None
    assert status_locked["remaining_seconds"] is None
    assert "onyx unlock --ttl 30m" in status_locked["message"]
    assert "locally" in status_locked["message"]
    locked_json = json.dumps(status_locked)
    assert handle not in locked_json
    assert PASSPHRASE not in locked_json
    assert km_hex not in locked_json


def test_load_fails_closed_on_missing_tampered_and_mismatched_inputs(
    vault_data, tmp_path, fake_keyring
):
    now = 1_800_000_000
    path, status, handle = create_session(
        vault_data, tmp_path, fake_keyring, now_utc=now
    )
    contents = vault_data.contents
    cache_path = Path(str(path) + ".unlock")
    original_text = cache_path.read_text("utf-8")

    def write_cache(obj_or_text):
        if isinstance(obj_or_text, str):
            cache_path.write_text(obj_or_text, encoding="utf-8")
        else:
            cache_path.write_text(
                json.dumps(obj_or_text, sort_keys=True), encoding="utf-8"
            )

    fake_keyring.store.clear()
    assert kb.load_unlocked_master(path, now_utc=now) is None
    assert kb.get_lock_status(path, now_utc=now)["state"] == kb.LOCKED_OUT_OF_BAND

    kb.store_unlock_handle(handle)
    cache_path.unlink()
    assert kb.load_unlocked_master(path, now_utc=now) is None

    write_cache(original_text)
    assert kb.load_unlocked_master(path, now_utc=now) is not None

    base_env = json.loads(original_text)

    ct_mut = json.loads(original_text)
    raw_ct = bytearray(base64.b64decode(ct_mut["ciphertext"]))
    raw_ct[0] ^= 0x01
    ct_mut["ciphertext"] = base64.b64encode(bytes(raw_ct)).decode("ascii")
    write_cache(ct_mut)
    assert kb.load_unlocked_master(path, now_utc=now) is None

    nonce_mut = json.loads(original_text)
    nonce_mut["nonce"] = base64.b64encode(os.urandom(12)).decode("ascii")
    write_cache(nonce_mut)
    assert kb.load_unlocked_master(path, now_utc=now) is None

    short_nonce = json.loads(original_text)
    short_nonce["nonce"] = base64.b64encode(b"short").decode("ascii")
    write_cache(short_nonce)
    assert kb.load_unlocked_master(path, now_utc=now) is None

    version_mut = json.loads(original_text)
    version_mut["version"] = 2
    write_cache(version_mut)
    assert kb.load_unlocked_master(path, now_utc=now) is None

    extra_mut = json.loads(original_text)
    extra_mut["extra"] = 1
    write_cache(extra_mut)
    assert kb.load_unlocked_master(path, now_utc=now) is None

    short_ct = json.loads(original_text)
    short_ct["ciphertext"] = base64.b64encode(b"short").decode("ascii")
    write_cache(short_ct)
    assert kb.load_unlocked_master(path, now_utc=now) is None

    write_cache("{not json")
    assert kb.load_unlocked_master(path, now_utc=now) is None

    duplicate = (
        '{"version":1,"version":1,"nonce":"'
        + base_env["nonce"]
        + '","ciphertext":"'
        + base_env["ciphertext"]
        + '"}'
    )
    write_cache(duplicate)
    assert kb.load_unlocked_master(path, now_utc=now) is None

    write_cache(original_text)
    wrong_handle = secrets.token_hex(32)
    fake_keyring.store[KEY] = wrong_handle
    assert kb.load_unlocked_master(path, now_utc=now) is None

    fake_keyring.store[KEY] = handle.upper()
    assert kb.load_unlock_handle() is None
    assert kb.load_unlocked_master(path, now_utc=now) is None

    fake_keyring.store[KEY] = "not-a-hex-handle"
    assert kb.load_unlock_handle() is None
    fake_keyring.store[KEY] = handle

    second_path = tmp_path / "other.sealed.json"
    Path(str(second_path) + ".unlock").write_text(original_text, encoding="utf-8")
    assert kb.load_unlocked_master(second_path, now_utc=now) is None

    base_payload = {
        "v": 1,
        "vault": str(path.resolve()),
        "sid": contents.sid,
        "k_master": base64.b64encode(contents.k_master).decode("ascii"),
        "expires_utc": now + 1800,
    }
    valid_env = encrypt_payload(base_payload, handle)
    write_cache(valid_env)
    loaded = kb.load_unlocked_master(path, now_utc=now)
    assert loaded is not None
    assert loaded.k_master == contents.k_master
    assert loaded.sid == contents.sid

    payload_mutations = [
        lambda p: p.update({"v": 2}),
        lambda p: p.update({"v": True}),
        lambda p: p.update({"vault": str(second_path.resolve())}),
        lambda p: p.update({"vault": 123}),
        lambda p: p.update({"sid": ""}),
        lambda p: p.update({"sid": "bad sid"}),
        lambda p: p.update({"sid": 123}),
        lambda p: p.update(
            {"k_master": base64.b64encode(b"short").decode("ascii")}
        ),
        lambda p: p.update({"k_master": "not-base64!"}),
        lambda p: p.update({"expires_utc": "123"}),
        lambda p: p.update({"expires_utc": True}),
        lambda p: p.update({"extra": 1}),
        lambda p: p.pop("sid"),
        lambda p: p.update({"expires_utc": now}),
        lambda p: p.update({"expires_utc": now - 1}),
    ]
    for mutation in payload_mutations:
        payload = dict(base_payload)
        mutation(payload)
        write_cache(encrypt_payload(payload, handle))
        assert kb.load_unlocked_master(path, now_utc=now) is None


def test_clear_unlock_session_is_idempotent(
    vault_data, tmp_path, fake_keyring
):
    now = 1_800_000_000
    path, status, handle = create_session(
        vault_data, tmp_path, fake_keyring, now_utc=now
    )
    cache_path = Path(str(path) + ".unlock")
    assert cache_path.exists()
    assert fake_keyring.store[KEY] == handle

    result = kb.clear_unlock_session(path)
    assert result == {
        "state": kb.LOCKED_OUT_OF_BAND,
        "vault": str(path.resolve()),
        "cache_removed": True,
    }
    assert not cache_path.exists()
    assert fake_keyring.store == {}
    assert kb.load_unlocked_master(path, now_utc=now) is None
    assert kb.get_lock_status(path, now_utc=now)["state"] == kb.LOCKED_OUT_OF_BAND

    second = kb.clear_unlock_session(path)
    assert second == {
        "state": kb.LOCKED_OUT_OF_BAND,
        "vault": str(path.resolve()),
        "cache_removed": False,
    }
    assert kb.load_unlocked_master(path, now_utc=now) is None

    kb.store_unlock_handle(handle)
    none_result = kb.clear_unlock_session(None)
    assert none_result == {
        "state": kb.LOCKED_OUT_OF_BAND,
        "vault": None,
        "cache_removed": False,
    }
    assert fake_keyring.store == {}

    kb.store_unlock_handle(handle)
    fake_keyring.delete_error = RuntimeError("backend delete failure")
    error_result = kb.clear_unlock_session(path)
    assert error_result["state"] == kb.LOCKED_OUT_OF_BAND
    assert error_result["cache_removed"] is False
    fake_keyring.delete_error = None
    kb.clear_unlock_session(None)
    assert fake_keyring.store == {}


def test_get_lock_status_locked_without_session_and_bad_now(vault_data):
    status = kb.get_lock_status(vault_data.path, now_utc=123)
    assert status["state"] == kb.LOCKED_OUT_OF_BAND
    assert status["vault"] == str(vault_data.path.resolve())
    assert status["sid"] is None
    assert status["expires_utc"] is None
    assert status["remaining_seconds"] is None
    assert "onyx unlock --ttl 30m" in status["message"]
    rendered = json.dumps(status)
    assert PASSPHRASE not in rendered
    assert vault_data.contents.k_master.hex() not in rendered
    assert vault_data.contents.sid not in rendered

    for bad_now in (True, "123", 1.5):
        with pytest.raises(kb.KeyringBridgeError):
            kb.get_lock_status(vault_data.path, now_utc=bad_now)
        with pytest.raises(kb.KeyringBridgeError):
            kb.load_unlocked_master(vault_data.path, now_utc=bad_now)


def test_ttl_and_now_validation_happen_before_vault_open(tmp_path):
    missing = tmp_path / "missing.sealed.json"
    for bad_ttl in (0, -1, kb.MAX_TTL_SECONDS + 1, True, False, "30m", 1.5, None):
        with pytest.raises(kb.KeyringBridgeError):
            kb.create_unlock_session(
                missing, PASSPHRASE, ttl_seconds=bad_ttl, now_utc=1
            )
    for bad_now in (True, "123", 1.5):
        with pytest.raises(kb.KeyringBridgeError):
            kb.create_unlock_session(
                missing, PASSPHRASE, ttl_seconds=60, now_utc=bad_now
            )
    assert not Path(str(missing) + ".unlock").exists()


def test_create_keyring_failure_removes_cache_without_leaking_secrets(
    vault_data, tmp_path, fake_keyring, monkeypatch
):
    path = copy_vault(vault_data, tmp_path)
    cache_path = Path(str(path) + ".unlock")

    def failing_set_password(service, username, password):
        raise RuntimeError("backend unavailable")

    monkeypatch.setattr(keyring, "set_password", failing_set_password)
    with pytest.raises(kb.KeyringBridgeError) as excinfo:
        kb.create_unlock_session(path, PASSPHRASE, now_utc=1_800_000_000)
    message = str(excinfo.value)
    assert PASSPHRASE not in message
    assert vault_data.contents.k_master.hex() not in message
    assert base64.b64encode(vault_data.contents.k_master).decode("ascii") not in message
    assert not cache_path.exists()
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob(".*.tmp"))
    assert fake_keyring.store == {}
    assert kb.load_unlocked_master(path, now_utc=1_800_000_000) is None


def test_wrong_passphrase_propagates_without_secrets_or_side_effects(
    vault_data, tmp_path, fake_keyring
):
    path = copy_vault(vault_data, tmp_path)
    with pytest.raises(vault.VaultAuthenticationError) as excinfo:
        kb.create_unlock_session(
            path, ALT_PASSPHRASE, ttl_seconds=60, now_utc=1_800_000_000
        )
    message = str(excinfo.value)
    assert ALT_PASSPHRASE not in message
    assert PASSPHRASE not in message
    assert vault_data.contents.k_master.hex() not in message
    assert not Path(str(path) + ".unlock").exists()
    assert fake_keyring.store == {}
