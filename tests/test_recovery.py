import builtins
import inspect
import io
import re
import sys
from dataclasses import FrozenInstanceError

import pytest
from shamir_mnemonic import MnemonicError, Share

from onyx.crypto import recovery
from onyx.crypto.recovery import (
    SECRET_BYTES,
    SHARE_COUNT,
    THRESHOLD,
    RecoveryCard,
    RecoveryError,
    RecoveryFormatError,
    RecoveryShareError,
    RecoveryTtyError,
    format_card,
    print_recovery_cards,
    require_local_tty,
    restore_master_key,
    set_fingerprint_from_mnemonics,
    split_master_key,
    verify_share_set,
    wipe_buffer,
)


class FakeTtyStream(io.StringIO):
    def __init__(self, tty: bool = True):
        super().__init__()
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


@pytest.fixture(scope="module")
def master_key():
    return bytes(range(32))


@pytest.fixture(scope="module")
def cards(master_key):
    return split_master_key(master_key, vault_id="vault-alpha")


def _distinct_cards(master_key, fingerprint):
    for _ in range(10):
        other = split_master_key(master_key)
        if other[0].set_fingerprint != fingerprint:
            return other
    pytest.skip("repeated SLIP-0039 identifier collision")


def _assert_no_mnemonic_leak(message, *mnemonics):
    for mnemonic in mnemonics:
        assert mnemonic not in message
        words = mnemonic.split()
        for start in range(0, len(words), 5):
            assert " ".join(words[start : start + 5]) not in message


def test_constants():
    assert SHARE_COUNT == 3
    assert THRESHOLD == 2
    assert SECRET_BYTES == 32
    assert issubclass(RecoveryFormatError, RecoveryError)
    assert issubclass(RecoveryTtyError, RecoveryError)
    assert issubclass(RecoveryShareError, RecoveryError)


def test_split_returns_three_valid_cards(master_key, cards):
    assert isinstance(cards, tuple)
    assert len(cards) == 3
    assert [c.index for c in cards] == [1, 2, 3]
    assert all(c.share_count == 3 for c in cards)
    assert all(c.threshold == 2 for c in cards)
    assert all(c.vault_id == "vault-alpha" for c in cards)

    identifiers = set()
    for expected_share_index, card in enumerate(cards):
        assert isinstance(card, RecoveryCard)
        words = card.mnemonic.split()
        assert len(words) == 33
        assert all(w.islower() and w.isalpha() for w in words)
        parsed = Share.from_mnemonic(card.mnemonic)
        identifiers.add(int(parsed.identifier))
        assert parsed.index == expected_share_index
        assert parsed.group_count == 1
        assert parsed.group_threshold == 1
        assert parsed.member_threshold == 2
        assert re.fullmatch(r"[0-9a-f]{12}", card.set_fingerprint)
    assert len(identifiers) == 1

    fingerprints = {c.set_fingerprint for c in cards}
    assert len(fingerprints) == 1
    fingerprint = cards[0].set_fingerprint
    assert set_fingerprint_from_mnemonics([cards[0].mnemonic]) == fingerprint
    assert set_fingerprint_from_mnemonics([c.mnemonic for c in cards[:2]]) == fingerprint
    assert set_fingerprint_from_mnemonics([c.mnemonic for c in cards]) == fingerprint

    with pytest.raises(FrozenInstanceError):
        cards[0].index = 9


def test_split_default_vault_id_and_format_header(master_key):
    fresh = split_master_key(master_key)
    assert all(card.vault_id is None for card in fresh)
    text = format_card(fresh[0])
    assert "Vault ID:          (not provided)" in text
    assert fresh[0].mnemonic in text


def test_fingerprint_non_secret_and_changes_across_splits(master_key, cards):
    fingerprint = cards[0].set_fingerprint
    assert re.fullmatch(r"[0-9a-f]{12}", fingerprint)
    assert cards[0].mnemonic not in fingerprint
    assert " ".join(cards[0].mnemonic.split()[:5]) not in fingerprint
    assert set_fingerprint_from_mnemonics([cards[0].mnemonic]) == fingerprint
    assert set_fingerprint_from_mnemonics([c.mnemonic for c in cards]) == fingerprint

    other = _distinct_cards(master_key, fingerprint)
    assert other[0].set_fingerprint != fingerprint
    assert all(c.set_fingerprint == other[0].set_fingerprint for c in other)


def test_card_repr_redacts_mnemonic(cards):
    for card in cards:
        rendered = repr(card)
        assert card.mnemonic not in rendered
        assert " ".join(card.mnemonic.split()[:5]) not in rendered
        assert "<redacted>" in rendered
        assert str(card.index) in rendered


def test_format_card_contents(cards):
    card = cards[1]
    text = format_card(card)
    assert "ONYX RECOVERY CARD" in text
    assert "Share index:       2 of 3" in text
    assert "Threshold:         2 of 3 shares required" in text
    assert f"Set fingerprint:   {card.set_fingerprint}" in text
    assert "Vault ID:          vault-alpha" in text
    mnemonic_lines = [line for line in text.splitlines() if line == card.mnemonic]
    assert mnemonic_lines == [card.mnemonic]
    assert len(mnemonic_lines[0].split()) == 33
    lowered = text.lower()
    assert "offline" in lowered
    assert "password manager" in lowered
    assert "never share" in lowered
    assert cards[0].mnemonic not in text
    assert cards[2].mnemonic not in text


def test_format_card_rejects_non_card():
    with pytest.raises(RecoveryFormatError):
        format_card("not a card")


@pytest.mark.parametrize(
    "indices",
    [(0, 1), (0, 2), (1, 2), (0, 1, 2), (2, 1, 0), (2, 0, 1)],
)
def test_restore_any_two_or_three(master_key, cards, indices):
    selected = [cards[i].mnemonic for i in indices]
    restored = restore_master_key(
        selected, expected_fingerprint=cards[0].set_fingerprint
    )
    assert isinstance(restored, bytes)
    assert restored == master_key


def test_verify_share_set_metadata_without_secret(cards):
    info = verify_share_set([cards[0].mnemonic, cards[2].mnemonic])
    assert info["valid"] is True
    assert info["fingerprint"] == cards[0].set_fingerprint
    assert info["share_count"] == 3
    assert info["threshold"] == 2
    assert info["member_threshold"] == 2
    assert info["group_count"] == 1
    assert info["group_threshold"] == 1
    assert info["share_indices"] == [1, 3]
    for value in info.values():
        assert isinstance(value, (str, int, bool, list))
    serialized = repr(info)
    assert cards[0].mnemonic not in serialized
    assert cards[2].mnemonic not in serialized


def test_restore_normalizes_whitespace_and_case(master_key, cards):
    first = cards[0].mnemonic
    second = cards[1].mnemonic
    messy_first = "  \n\t".join(first.upper().split()) + "  "
    messy_second = "   " + " \t\n ".join(second.split()) + "\r\n"
    restored = restore_master_key(
        [messy_first, messy_second],
        expected_fingerprint="  " + cards[0].set_fingerprint.upper() + " ",
    )
    assert restored == master_key


def test_expected_fingerprint_match_and_mismatch(master_key, cards):
    selected = [cards[0].mnemonic, cards[1].mnemonic]
    assert restore_master_key(selected, expected_fingerprint=cards[0].set_fingerprint) == master_key
    with pytest.raises(RecoveryShareError) as excinfo:
        restore_master_key(selected, expected_fingerprint="000000000000")
    assert "fingerprint" in str(excinfo.value).lower()
    _assert_no_mnemonic_leak(str(excinfo.value), *selected)

    other = _distinct_cards(master_key, cards[0].set_fingerprint)
    with pytest.raises(RecoveryShareError):
        restore_master_key(selected, expected_fingerprint=other[0].set_fingerprint)

    for invalid in ("", "   ", 123, b"abc", []):
        with pytest.raises(RecoveryFormatError):
            restore_master_key(selected, expected_fingerprint=invalid)


def test_mixed_sets_fail_closed(master_key, cards):
    other = _distinct_cards(master_key, cards[0].set_fingerprint)
    mixed_two = [cards[0].mnemonic, other[1].mnemonic]
    mixed_three = [cards[0].mnemonic, cards[1].mnemonic, other[2].mnemonic]

    for candidate in (mixed_two, mixed_three):
        with pytest.raises(RecoveryShareError) as excinfo:
            restore_master_key(candidate)
        _assert_no_mnemonic_leak(str(excinfo.value), *candidate)

    with pytest.raises(RecoveryShareError):
        verify_share_set(mixed_two)
    with pytest.raises(RecoveryShareError):
        set_fingerprint_from_mnemonics(mixed_two)
    with pytest.raises(RecoveryShareError):
        set_fingerprint_from_mnemonics([cards[0].mnemonic, other[0].mnemonic])


def test_invalid_share_counts_and_input_types(cards):
    m1 = cards[0].mnemonic
    m2 = cards[1].mnemonic
    with pytest.raises(RecoveryShareError):
        restore_master_key([m1])
    with pytest.raises(RecoveryShareError):
        restore_master_key([])
    with pytest.raises(RecoveryShareError):
        restore_master_key([m1, m2, cards[2].mnemonic, m1])
    with pytest.raises(RecoveryFormatError):
        restore_master_key(m1)
    with pytest.raises(RecoveryFormatError):
        restore_master_key(None)
    with pytest.raises(RecoveryFormatError):
        restore_master_key([m1, 123])
    with pytest.raises(RecoveryFormatError):
        restore_master_key([m1, "   "])
    with pytest.raises(RecoveryFormatError):
        restore_master_key([m1, b"bytes"])


def test_malformed_and_mutated_shares_fail_typed(cards):
    m1 = cards[0].mnemonic
    m2 = cards[1].mnemonic
    with pytest.raises(RecoveryShareError) as excinfo:
        restore_master_key([m1, "not a valid recovery mnemonic"])
    _assert_no_mnemonic_leak(str(excinfo.value), m1)

    words = m2.split()
    words[5] = "academic" if words[5] != "academic" else "acid"
    mutated = " ".join(words)
    with pytest.raises(RecoveryShareError) as excinfo:
        restore_master_key([m1, mutated])
    _assert_no_mnemonic_leak(str(excinfo.value), m1, m2, mutated)

    with pytest.raises(RecoveryShareError):
        restore_master_key([m1, m1])

    with pytest.raises(RecoveryShareError):
        verify_share_set([m1, "garbage"])


def test_combine_library_error_is_wrapped_without_leaking_words(cards, monkeypatch):
    m1 = cards[0].mnemonic
    m2 = cards[1].mnemonic
    secretish_message = f'Wrong number of mnemonics. Expected 2 mnemonics starting with "{m1}"'

    def _raise_combine(selected):
        assert selected == [m1, m2]
        raise MnemonicError(secretish_message)

    monkeypatch.setattr(recovery, "combine_mnemonics", _raise_combine)
    with pytest.raises(RecoveryShareError) as excinfo:
        restore_master_key([m1, m2])
    message = str(excinfo.value)
    assert message == "could not combine recovery shares"
    _assert_no_mnemonic_leak(message, m1, m2, secretish_message)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__ is True


def test_invalid_secret_for_split():
    bad_values = [
        b"",
        b"x" * 31,
        b"x" * 33,
        "x" * 32,
        None,
        123,
        True,
        False,
        [0] * 32,
        object(),
    ]
    for bad in bad_values:
        with pytest.raises(RecoveryFormatError):
            split_master_key(bad)


def test_split_accepts_bytes_like(master_key):
    for source in (bytes(master_key), bytearray(master_key), memoryview(master_key)):
        fresh = split_master_key(source)
        assert len(fresh) == 3
        assert restore_master_key([fresh[0].mnemonic, fresh[1].mnemonic]) == master_key


def test_invalid_vault_id(master_key, cards):
    for bad in ("", "   ", "\n", "line\nbreak", 123, b"vault"):
        with pytest.raises(RecoveryFormatError):
            split_master_key(master_key, vault_id=bad)
        with pytest.raises(RecoveryFormatError):
            restore_master_key([cards[0].mnemonic, cards[1].mnemonic], vault_id=bad)

    trimmed = split_master_key(master_key, vault_id="  vault-beta  ")
    assert trimmed[0].vault_id == "vault-beta"
    selected = [cards[0].mnemonic, cards[1].mnemonic]
    assert (
        restore_master_key(
            selected,
            vault_id="some-other-vault",
            expected_fingerprint=cards[0].set_fingerprint,
        )
        == master_key
    )


def test_wipe_buffer_zeroes_and_preserves_length():
    assert wipe_buffer(None) is None
    buf = bytearray(b"super-secret-bytes")
    original_len = len(buf)
    assert wipe_buffer(buf) is None
    assert len(buf) == original_len
    assert buf == bytearray(original_len)

    empty = bytearray()
    assert wipe_buffer(empty) is None
    assert empty == bytearray()

    backing = bytearray(b"abc")
    view = memoryview(backing)
    wipe_buffer(view)
    assert backing == b"\x00\x00\x00"


def test_require_local_tty(monkeypatch):
    require_local_tty(stdin=FakeTtyStream(True), stdout=FakeTtyStream(True))
    for stdin, stdout in (
        (FakeTtyStream(True), FakeTtyStream(False)),
        (FakeTtyStream(False), FakeTtyStream(True)),
        (FakeTtyStream(False), FakeTtyStream(False)),
        (object(), FakeTtyStream(True)),
        (FakeTtyStream(True), object()),
    ):
        with pytest.raises(RecoveryTtyError) as excinfo:
            require_local_tty(stdin=stdin, stdout=stdout)
        message = str(excinfo.value)
        assert "TTY" in message
        assert "local-terminal-only" in message

    monkeypatch.setattr(sys, "stdin", FakeTtyStream(False))
    monkeypatch.setattr(sys, "stdout", FakeTtyStream(True))
    with pytest.raises(RecoveryTtyError):
        require_local_tty()


def test_print_recovery_cards_non_tty_writes_nothing(cards, monkeypatch):
    stdout = FakeTtyStream(False)
    monkeypatch.setattr(sys, "stdin", FakeTtyStream(True))
    with pytest.raises(RecoveryTtyError):
        print_recovery_cards(cards, stream=stdout)
    assert stdout.getvalue() == ""

    stdin = FakeTtyStream(False)
    stdout = FakeTtyStream(True)
    monkeypatch.setattr(sys, "stdin", stdin)
    with pytest.raises(RecoveryTtyError):
        print_recovery_cards(cards, stream=stdout)
    assert stdout.getvalue() == ""

    default_stdout = FakeTtyStream(False)
    monkeypatch.setattr(sys, "stdin", FakeTtyStream(False))
    monkeypatch.setattr(sys, "stdout", default_stdout)
    with pytest.raises(RecoveryTtyError):
        print_recovery_cards(cards)
    assert default_stdout.getvalue() == ""


def test_print_recovery_cards_tty_writes_all_cards(cards, monkeypatch):
    monkeypatch.setattr(sys, "stdin", FakeTtyStream(True))
    stdout = FakeTtyStream(True)
    assert print_recovery_cards(cards, stream=stdout) is None
    text = stdout.getvalue()
    assert text.count("ONYX RECOVERY CARD") == 3
    assert text.endswith("\n")
    positions = []
    for card in cards:
        assert card.mnemonic in text
        assert card.set_fingerprint in text
        assert "Vault ID:          vault-alpha" in text
        positions.append(text.index(card.mnemonic))
    assert positions == sorted(positions)

    plain = io.StringIO()
    print_recovery_cards(cards[:1], stream=plain, require_tty=False)
    assert cards[0].mnemonic in plain.getvalue()


def test_print_recovery_cards_rejects_empty_or_invalid(cards):
    with pytest.raises(RecoveryFormatError):
        print_recovery_cards([], stream=io.StringIO(), require_tty=False)
    with pytest.raises(RecoveryFormatError):
        print_recovery_cards(["bad"], stream=io.StringIO(), require_tty=False)


def test_no_file_writes_or_mcp_imports(cards, master_key, monkeypatch):
    original_open = builtins.open

    def _forbid_open(*args, **kwargs):
        raise AssertionError("recovery module attempted to open a file")

    monkeypatch.setattr(builtins, "open", _forbid_open)
    try:
        fresh = split_master_key(master_key, vault_id="vault-no-files")
        restored = restore_master_key(
            [fresh[0].mnemonic, fresh[1].mnemonic],
            expected_fingerprint=fresh[0].set_fingerprint,
        )
        assert restored == master_key
        card_text = format_card(fresh[2])
        assert fresh[2].mnemonic in card_text
        out = FakeTtyStream(True)
        monkeypatch.setattr(sys, "stdin", FakeTtyStream(True))
        print_recovery_cards(fresh, stream=out)
        assert out.getvalue().count("ONYX RECOVERY CARD") == 3
    finally:
        monkeypatch.setattr(builtins, "open", original_open)

    module_source = inspect.getsource(recovery)
    import_lines = [
        line.strip()
        for line in module_source.splitlines()
        if line.strip().startswith(("import ", "from "))
    ]
    joined = "\n".join(import_lines)
    assert "mcp" not in joined.lower()
    assert "logging" not in joined
    assert "onnx" not in joined
    test_source = inspect.getsource(sys.modules[__name__])
    test_import_lines = [
        line.strip()
        for line in test_source.splitlines()
        if line.strip().startswith(("import ", "from "))
    ]
    assert "mcp" not in "\n".join(test_import_lines).lower()