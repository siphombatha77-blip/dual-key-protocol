import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import lexicon_audit as root_la
from onyx.codex import lexicon_audit as xa
from onyx.codex import lexicon_v1 as v1


class _Encoding:
    def __init__(self, ids):
        self.ids = list(ids)


class FakeDeepSeekTokenizer:
    def __init__(self, *, isolated_split=None, contextual_split=None):
        self.isolated_split = isolated_split
        self.contextual_split = contextual_split
        self.calls = []

    def _glyph_index(self, glyph):
        glyphs = xa.PLANE0_GLYPHS
        if glyph in glyphs:
            return glyphs.index(glyph)
        return 9000 + ord(glyph)

    def encode(self, text, add_special_tokens=False):
        assert add_special_tokens is False
        self.calls.append(text)
        if len(text) == 1:
            index = self._glyph_index(text)
            ids = [10000 + index]
            if text == self.isolated_split:
                ids.append(20000 + index)
            return _Encoding(ids)
        if (
            len(text) == 3
            and text[0] == "x"
            and text[2] == "y"
        ):
            glyph = text[1]
            index = self._glyph_index(glyph)
            ids = [1, 10000 + index, 2]
            if glyph == self.contextual_split:
                ids = [1, 10000 + index, 20000 + index, 2]
            return _Encoding(ids)
        raise AssertionError(f"unexpected encode input: {text!r}")


class FakeAnthropicCounter:
    def __init__(
        self,
        *,
        base=7,
        repeats=xa.DELTA_REPEATS,
        extra_deltas=None,
        return_kind="int",
    ):
        self.base = base
        self.repeats = repeats
        self.extra_deltas = dict(extra_deltas or {})
        self.return_kind = return_kind
        self.calls = []

    def _wrap(self, count):
        if self.return_kind == "int":
            return count
        if self.return_kind == "object":
            return SimpleNamespace(input_tokens=count)
        if self.return_kind == "dict":
            return {"input_tokens": count}
        raise AssertionError(self.return_kind)

    def __call__(self, *, model, messages):
        self.calls.append({"model": model, "messages": messages})
        assert len(messages) == 1
        assert messages[0]["role"] == "user"
        text = messages[0]["content"]
        if text == "A B":
            count = self.base
        else:
            glyph = text[2]
            assert text == "A" + (" " + glyph) * self.repeats + " B"
            delta_total = self.extra_deltas.get(glyph, self.repeats)
            count = self.base + delta_total
        return self._wrap(count)


class FakeGeminiCounter:
    def __init__(
        self,
        *,
        base=4,
        repeats=xa.DELTA_REPEATS,
        extra_deltas=None,
        return_kind="int",
    ):
        self.base = base
        self.repeats = repeats
        self.extra_deltas = dict(extra_deltas or {})
        self.return_kind = return_kind
        self.calls = []

    def _wrap(self, count):
        if self.return_kind == "int":
            return count
        if self.return_kind == "object":
            return SimpleNamespace(total_tokens=count)
        if self.return_kind == "dict":
            return {"totalTokens": count}
        raise AssertionError(self.return_kind)

    def __call__(self, *, model, contents):
        self.calls.append({"model": model, "contents": contents})
        text = contents
        if text == "A B":
            count = self.base
        else:
            glyph = text[2]
            assert text == "A" + (" " + glyph) * self.repeats + " B"
            delta_total = self.extra_deltas.get(glyph, self.repeats)
            count = self.base + delta_total
        return self._wrap(count)


def test_constants_cover_all_60_plane0_glyphs():
    assert len(root_la.SYMBOL_TABLE) == 60
    assert len(v1.V1_SYMBOL_TABLE) == 60
    assert xa.PLANE0_GLYPHS == v1.V1_GLYPHS
    assert xa.SYMBOL_TABLE == v1.V1_SYMBOL_TABLE
    assert xa.CORE_OPERATORS == v1.V1_CORE_OPERATORS
    assert len(xa.CORE_OPERATORS) == 23
    assert xa.TOKENIZER_MAX_AVG_TOKENS == 1.1
    assert xa.DELTA_REPEATS == 10
    assert xa.ANTHROPIC_MODEL == "claude-opus-5-6"
    assert xa.GEMINI_MODEL == "gemini-4-neon"
    assert issubclass(xa.TokenizerUnavailableError, xa.TokenizerAuditError)
    assert issubclass(xa.TokenizerProbeError, xa.TokenizerAuditError)

    assert xa.plane0_glyph_violations() == []
    report = xa.plane0_precheck()
    assert report["passed"] is True
    assert report["glyph_count"] == 60
    assert report["expected_glyph_count"] == 60
    assert report["lexicon_audit_passed"] is True
    assert report["core_operator_count"] == 23
    assert report["violations"] == []
    assert report["errors"] == []
    assert report["glyphs"] == list(xa.PLANE0_GLYPHS)
    assert xa.validate_glyph_list() == xa.PLANE0_GLYPHS


def test_plane0_precheck_rejects_plane1_zero_width_and_invalid_entries():
    bad_glyphs = ["+", "\U0001F600", "\u200b", "\u0416", "ab", 7]
    violations = xa.plane0_glyph_violations(bad_glyphs)
    by_index = {entry["index"]: entry for entry in violations}
    assert set(by_index) == {1, 2, 3, 4, 5}
    assert "Plane-1" in by_index[1]["reason"]
    assert "4-byte UTF-8" in by_index[1]["reason"]
    assert by_index[1]["codepoint_hex"] == "U+1F600"
    assert "zero-width" in by_index[2]["reason"]
    assert by_index[2]["codepoint_hex"] == "U+200B"
    assert by_index[3]["codepoint_hex"] == "U+0416"
    assert "one Unicode code point" in by_index[4]["reason"]
    assert "not a string" in by_index[5]["reason"]

    text_violations = xa.plane0_glyph_violations(text="ok\u200bbad")
    assert len(text_violations) == 1
    assert text_violations[0]["codepoint_hex"] == "U+200B"
    assert xa.plane0_glyph_violations(text="ok + α →") == []
    with pytest.raises(xa.TokenizerAuditError):
        xa.plane0_glyph_violations(["+"] , text="+")

    with pytest.raises(xa.TokenizerAuditError) as exc_info:
        xa.validate_glyph_list(["\U0001F600"])
    assert "Plane-1" in str(exc_info.value)
    assert "U+1F600" in str(exc_info.value)

    with pytest.raises(xa.TokenizerAuditError) as exc_info:
        xa.validate_glyph_list(["\u200b"])
    assert "zero-width" in str(exc_info.value)
    assert "U+200B" in str(exc_info.value)

    with pytest.raises(xa.TokenizerAuditError):
        xa.validate_glyph_list(["+", "+"])
    with pytest.raises(xa.TokenizerAuditError):
        xa.validate_glyph_list([])

    precheck = xa.plane0_precheck(["+", "\u200b"])
    assert precheck["passed"] is False
    assert precheck["glyph_count"] == 2
    assert len(precheck["violations"]) == 1
    assert precheck["violations"][0]["glyph"] == "\u200b"

    empty = xa.plane0_precheck([])
    assert empty["passed"] is False
    assert any("empty" in error for error in empty["errors"])

    subset = xa.plane0_precheck(["+", "α"])
    assert subset["passed"] is True
    assert subset["glyph_count"] == 2
    assert subset["glyphs"] == ["+", "α"]


def test_plane0_precheck_blocks_probes_before_any_counter_or_tokenizer_call():
    called = []

    def bad_counter(**kwargs):
        called.append(kwargs)
        return 1

    with pytest.raises(xa.TokenizerAuditError):
        xa.audit_anthropic_count_tokens(bad_counter, glyphs=["+", "\u200b"])
    with pytest.raises(xa.TokenizerAuditError):
        xa.audit_gemini_count_tokens(bad_counter, glyphs=["+", "\u200b"])
    assert called == []

    fake_tokenizer = FakeDeepSeekTokenizer()
    with pytest.raises(xa.TokenizerAuditError):
        xa.audit_deepseek_tokenizer(
            tokenizer=fake_tokenizer, glyphs=["+", "\U0001F600"]
        )
    assert fake_tokenizer.calls == []

    report = xa.run_cross_tokenizer_audit(
        anthropic_counter=bad_counter,
        gemini_counter=bad_counter,
        glyphs=["+", "\u200b"],
    )
    assert called == []
    assert report["passed"] is False
    assert report["complete"] is False
    assert report["plane0_precheck"]["passed"] is False
    assert report["disqualified_glyphs"] == ["\u200b"]
    assert report["anthropic"]["status"] == "not_run"
    assert report["gemini"]["status"] == "not_run"
    assert report["anthropic"]["requested"] is True
    assert report["anthropic"]["error"] == "blocked by Plane-0 precheck"
    json.dumps(report)


def test_deepseek_local_exact_passes_all_60_glyphs():
    fake = FakeDeepSeekTokenizer()
    report = xa.audit_deepseek_tokenizer(tokenizer=fake)
    assert report["passed"] is True
    assert report["status"] == "passed"
    assert report["tokenizer"] == "deepseek"
    assert report["model"] == xa.DEEPSEEK_MODEL
    assert report["method"] == "local_tokenizer_exact"
    assert report["path"] is None
    assert report["glyph_count"] == 60
    assert report["failures"] == []
    assert len(report["glyphs"]) == 60
    assert all(entry["passed"] for entry in report["glyphs"])
    assert len(fake.calls) == 120

    first = report["glyphs"][0]
    assert first["glyph"] == "±"
    assert first["codepoint"] == "U+00B1"
    assert first["isolated_ids"] == [10000]
    assert first["contextual_ids"] == [1, 10000, 2]
    assert first["isolated_len"] == 1
    assert first["contextual_len"] == 3
    assert first["isolated_ok"] is True
    assert first["contextual_ok"] is True
    assert first["token_id"] == 10000
    assert first["reasons"] == []


def test_deepseek_detects_isolated_and_contextual_splits():
    isolated_fake = FakeDeepSeekTokenizer(isolated_split="α")
    report = xa.audit_deepseek_tokenizer(
        tokenizer=isolated_fake, glyphs=["+", "α", "→"]
    )
    assert report["passed"] is False
    assert report["status"] == "failed"
    assert report["failures"] == ["α"]
    alpha = next(entry for entry in report["glyphs"] if entry["glyph"] == "α")
    assert alpha["isolated_len"] == 2
    assert alpha["isolated_ok"] is False
    assert alpha["contextual_ok"] is True
    assert alpha["passed"] is False
    assert alpha["token_id"] is None
    assert any("isolated" in reason for reason in alpha["reasons"])

    contextual_fake = FakeDeepSeekTokenizer(contextual_split="→")
    report = xa.audit_deepseek_tokenizer(
        tokenizer=contextual_fake, glyphs=["+", "→"]
    )
    assert report["passed"] is False
    assert report["failures"] == ["→"]
    arrow = next(entry for entry in report["glyphs"] if entry["glyph"] == "→")
    assert arrow["isolated_ok"] is True
    assert arrow["contextual_len"] == 4
    assert arrow["contextual_ok"] is False
    assert arrow["passed"] is False
    assert any("contextual" in reason for reason in arrow["reasons"])
    assert 'x→y' in arrow["reasons"][0]


def test_deepseek_path_resolution_env_loader_and_missing_path(tmp_path, monkeypatch):
    tokenizer_file = tmp_path / "tokenizer.json"
    tokenizer_file.write_text("{}", encoding="utf-8")
    fake = FakeDeepSeekTokenizer()
    loaded_paths = []

    def fake_loader(path):
        loaded_paths.append(path)
        return fake

    monkeypatch.setattr(xa, "_load_hf_tokenizer", fake_loader)
    report = xa.audit_deepseek_tokenizer(str(tokenizer_file), glyphs=["+"])
    assert report["passed"] is True
    assert report["path"] == str(tokenizer_file.resolve())
    assert loaded_paths == [tokenizer_file.resolve()]

    monkeypatch.setenv(xa.DEEPSEEK_TOKENIZER_ENV, str(tokenizer_file))
    assert xa.resolve_deepseek_tokenizer_path() == tokenizer_file.resolve()
    loaded_paths.clear()
    env_report = xa.audit_deepseek_tokenizer(None, glyphs=["+"])
    assert env_report["passed"] is True
    assert loaded_paths == [tokenizer_file.resolve()]

    monkeypatch.delenv(xa.DEEPSEEK_TOKENIZER_ENV, raising=False)
    missing = tmp_path / "missing.json"
    with pytest.raises(xa.TokenizerUnavailableError):
        xa.audit_deepseek_tokenizer(str(missing), glyphs=["+"])
    with pytest.raises(xa.TokenizerUnavailableError):
        xa.resolve_deepseek_tokenizer_path(str(missing))

    monkeypatch.setenv(xa.DEEPSEEK_TOKENIZER_ENV, str(missing))
    with pytest.raises(xa.TokenizerUnavailableError):
        xa.resolve_deepseek_tokenizer_path(None)

    monkeypatch.delenv(xa.DEEPSEEK_TOKENIZER_ENV, raising=False)
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    monkeypatch.setattr(xa, "_candidate_roots", lambda: (empty_dir,))
    with pytest.raises(xa.TokenizerUnavailableError) as exc_info:
        xa.resolve_deepseek_tokenizer_path(None)
    assert "tokenizer.json" in str(exc_info.value)


def test_deepseek_loader_without_tokenizers_package_raises_unavailable(
    tmp_path, monkeypatch
):
    import builtins

    tokenizer_file = tmp_path / "tokenizer.json"
    tokenizer_file.write_text("{}", encoding="utf-8")
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "tokenizers":
            raise ImportError("tokenizers not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(xa.TokenizerUnavailableError) as exc_info:
        xa.audit_deepseek_tokenizer(str(tokenizer_file), glyphs=["+"])
    assert "tokenizers" in str(exc_info.value)
    assert "pip install tokenizers" in str(exc_info.value)


def test_deepseek_loader_accepts_fake_tokenizers_module(tmp_path, monkeypatch):
    tokenizer_file = tmp_path / "tokenizer.json"
    tokenizer_file.write_text("{}", encoding="utf-8")
    fake = FakeDeepSeekTokenizer()
    seen = {}

    class FakeTokenizerClass:
        @staticmethod
        def from_file(path):
            seen["path"] = path
            return fake

    fake_module = SimpleNamespace(Tokenizer=FakeTokenizerClass)
    monkeypatch.setitem(__import__("sys").modules, "tokenizers", fake_module)
    report = xa.audit_deepseek_tokenizer(str(tokenizer_file), glyphs=["+"])
    assert report["passed"] is True
    assert seen["path"] == str(tokenizer_file.resolve())


def test_anthropic_differential_formula_and_model_passed():
    fake = FakeAnthropicCounter(base=7, repeats=10)
    report = xa.audit_anthropic_count_tokens(
        fake,
        model="claude-test-model",
        glyphs=["+", "α", "→"],
        repeats=10,
    )
    assert report["passed"] is True
    assert report["status"] == "passed"
    assert report["tokenizer"] == "anthropic"
    assert report["model"] == "claude-test-model"
    assert report["endpoint"] == "messages.count_tokens"
    assert report["base"] == 7
    assert report["base_count"] == 7
    assert report["repeats"] == 10
    assert report["threshold"] == 1.1
    assert report["glyph_count"] == 3
    assert report["failures"] == []
    assert all(entry["passed"] for entry in report["glyphs"])

    plus = report["glyphs"][0]
    assert plus["glyph"] == "+"
    assert plus["base"] == 7
    assert plus["probe"] == 17
    assert plus["delta_total"] == 10
    assert plus["delta"] == pytest.approx(1.0)
    assert plus["avg_tokens"] == pytest.approx(1.0)
    assert plus["model"] == "claude-test-model"
    assert plus["passed"] is True
    assert plus["reasons"] == []

    assert len(fake.calls) == 4
    assert all(call["model"] == "claude-test-model" for call in fake.calls)
    assert fake.calls[0]["messages"] == [{"role": "user", "content": "A B"}]
    assert fake.calls[1]["messages"] == [
        {"role": "user", "content": "A" + (" " + "+") * 10 + " B"}
    ]

    default_fake = FakeAnthropicCounter()
    default_report = xa.audit_anthropic_count_tokens(default_fake, glyphs=["+"])
    assert default_report["model"] == xa.ANTHROPIC_MODEL
    assert default_fake.calls[0]["model"] == "claude-opus-5-6"


def test_anthropic_accepts_object_and_dict_count_responses():
    for return_kind in ("object", "dict"):
        fake = FakeAnthropicCounter(return_kind=return_kind)
        report = xa.audit_anthropic_count_tokens(fake, glyphs=["+", "α"])
        assert report["passed"] is True
        assert report["base_count"] == 7


def test_anthropic_rejects_split_glyph_and_checks_threshold_boundary():
    failing = FakeAnthropicCounter(extra_deltas={"α": 20})
    report = xa.audit_anthropic_count_tokens(
        failing, glyphs=["+", "α", "→"], repeats=10
    )
    assert report["passed"] is False
    assert report["status"] == "failed"
    assert report["failures"] == ["α"]
    alpha = next(entry for entry in report["glyphs"] if entry["glyph"] == "α")
    assert alpha["delta_total"] == 20
    assert alpha["delta"] == pytest.approx(2.0)
    assert alpha["passed"] is False
    assert any("exceeds threshold" in reason for reason in alpha["reasons"])
    plus = next(entry for entry in report["glyphs"] if entry["glyph"] == "+")
    assert plus["passed"] is True

    boundary = FakeAnthropicCounter(extra_deltas={"+": 11})
    boundary_report = xa.audit_anthropic_count_tokens(
        boundary, glyphs=["+"], repeats=10
    )
    assert boundary_report["passed"] is True
    assert boundary_report["glyphs"][0]["delta"] == pytest.approx(1.1)

    over = FakeAnthropicCounter(extra_deltas={"+": 12})
    over_report = xa.audit_anthropic_count_tokens(
        over, glyphs=["+"], repeats=10
    )
    assert over_report["passed"] is False
    assert over_report["glyphs"][0]["delta"] == pytest.approx(1.2)
    assert any(
        "exceeds threshold" in reason
        for reason in over_report["glyphs"][0]["reasons"]
    )

    zero = FakeAnthropicCounter(extra_deltas={"+": 0})
    zero_report = xa.audit_anthropic_count_tokens(
        zero, glyphs=["+"], repeats=10
    )
    assert zero_report["passed"] is False
    assert any(
        "non-positive" in reason
        for reason in zero_report["glyphs"][0]["reasons"]
    )


def test_anthropic_probe_errors_bad_responses_and_repeats():
    for bad_value in (None, -1, True, "17", 2.5):
        def bad_counter(**_kwargs):
            return bad_value

        with pytest.raises(xa.TokenizerProbeError):
            xa.audit_anthropic_count_tokens(bad_counter, glyphs=["+"])

    def exploding_counter(**_kwargs):
        raise RuntimeError("probe backend exploded")

    with pytest.raises(xa.TokenizerProbeError) as exc_info:
        xa.audit_anthropic_count_tokens(exploding_counter, glyphs=["+"])
    assert "RuntimeError" in str(exc_info.value)
    assert "probe backend exploded" not in str(exc_info.value)

    with pytest.raises(xa.TokenizerProbeError):
        xa.audit_anthropic_count_tokens("not-callable", glyphs=["+"])

    for bad_repeats in (0, -1, True, "10", 1.5):
        fake = FakeAnthropicCounter()
        with pytest.raises(xa.TokenizerAuditError):
            xa.audit_anthropic_count_tokens(
                fake, glyphs=["+"], repeats=bad_repeats
            )


def test_gemini_differential_formula_and_return_shapes():
    fake = FakeGeminiCounter(base=4, repeats=10, return_kind="int")
    report = xa.audit_gemini_count_tokens(
        fake,
        model="gemini-3.8-flash",
        glyphs=["+", "α"],
        repeats=10,
    )
    assert report["passed"] is True
    assert report["status"] == "passed"
    assert report["tokenizer"] == "gemini"
    assert report["model"] == "gemini-3.8-flash"
    assert report["endpoint"] == "models.countTokens"
    assert report["base"] == 4
    assert report["base_count"] == 4
    assert report["repeats"] == 10
    assert report["failures"] == []
    assert report["glyph_count"] == 2
    assert len(fake.calls) == 3
    assert all(call["model"] == "gemini-3.8-flash" for call in fake.calls)
    assert fake.calls[0]["contents"] == "A B"
    assert fake.calls[1]["contents"] == "A" + (" " + "+") * 10 + " B"
    plus = report["glyphs"][0]
    assert plus["base"] == 4
    assert plus["probe"] == 14
    assert plus["delta"] == pytest.approx(1.0)
    assert plus["model"] == "gemini-3.8-flash"
    assert plus["passed"] is True

    for return_kind in ("object", "dict"):
        shape_fake = FakeGeminiCounter(return_kind=return_kind)
        shape_report = xa.audit_gemini_count_tokens(
            shape_fake, glyphs=["+", "α"]
        )
        assert shape_report["passed"] is True

    default_fake = FakeGeminiCounter()
    default_report = xa.audit_gemini_count_tokens(default_fake, glyphs=["+"])
    assert default_report["model"] == xa.GEMINI_MODEL
    assert default_fake.calls[0]["model"] == "gemini-4-neon"


def test_gemini_rejects_split_glyph_and_probe_error():
    failing = FakeGeminiCounter(extra_deltas={"→": 20})
    report = xa.audit_gemini_count_tokens(
        failing, glyphs=["+", "→"], repeats=10
    )
    assert report["passed"] is False
    assert report["failures"] == ["→"]
    arrow = next(entry for entry in report["glyphs"] if entry["glyph"] == "→")
    assert arrow["delta"] == pytest.approx(2.0)
    assert arrow["passed"] is False
    assert any("exceeds threshold" in reason for reason in arrow["reasons"])

    def bad_counter(**_kwargs):
        return {"unexpected": 1}

    with pytest.raises(xa.TokenizerProbeError):
        xa.audit_gemini_count_tokens(bad_counter, glyphs=["+"])


def test_orchestrator_all_pass_is_deterministic_and_json_serializable():
    report = xa.run_cross_tokenizer_audit(
        deepseek_tokenizer=FakeDeepSeekTokenizer(),
        anthropic_counter=FakeAnthropicCounter(base=7),
        gemini_counter=FakeGeminiCounter(base=4),
        anthropic_model="claude-test",
        gemini_model="gemini-test",
    )
    assert report["passed"] is True
    assert report["complete"] is True
    assert report["glyph_count"] == 60
    assert report["disqualified_glyphs"] == []
    assert report["disqualified_count"] == 0
    assert report["plane0_precheck"]["passed"] is True
    assert report["plane0_precheck"]["glyph_count"] == 60
    assert report["models"] == {
        "deepseek": xa.DEEPSEEK_MODEL,
        "anthropic": "claude-test",
        "gemini": "gemini-test",
    }
    for name in ("deepseek", "anthropic", "gemini"):
        probe = report[name]
        assert probe["requested"] is True
        assert probe["status"] == "passed"
        assert probe["passed"] is True
        assert probe["failures"] == []
        assert len(probe["glyphs"]) == 60

    serialized = json.dumps(report, ensure_ascii=False, sort_keys=True)
    loaded = json.loads(serialized)
    assert loaded == report
    assert "sk-" not in serialized
    assert "api_key" not in serialized.lower()

    second = xa.run_cross_tokenizer_audit(
        deepseek_tokenizer=FakeDeepSeekTokenizer(),
        anthropic_counter=FakeAnthropicCounter(base=7),
        gemini_counter=FakeGeminiCounter(base=4),
        anthropic_model="claude-test",
        gemini_model="gemini-test",
    )
    assert second == report
    assert json.dumps(second, ensure_ascii=False, sort_keys=True) == serialized

    pruned = xa.prune_glyphs(report)
    assert pruned["passed"] is True
    assert pruned["complete"] is True
    assert pruned["disqualified_glyphs"] == []
    assert pruned["surviving_count"] == 60
    assert pruned["freeze_suggested"] is True
    assert "No files were modified" in pruned["note"]
    json.dumps(pruned)


def test_orchestrator_one_failure_disqualifies_glyph_and_prunes():
    report = xa.run_cross_tokenizer_audit(
        deepseek_tokenizer=FakeDeepSeekTokenizer(),
        anthropic_counter=FakeAnthropicCounter(extra_deltas={"→": 20}),
        gemini_counter=FakeGeminiCounter(),
    )
    assert report["passed"] is False
    assert report["complete"] is False
    assert report["disqualified_glyphs"] == ["→"]
    assert report["disqualified_count"] == 1
    assert report["deepseek"]["passed"] is True
    assert report["anthropic"]["passed"] is False
    assert report["anthropic"]["failures"] == ["→"]
    assert report["gemini"]["passed"] is True
    json.dumps(report)

    pruned = xa.prune_glyphs(report)
    assert pruned["passed"] is False
    assert pruned["freeze_suggested"] is False
    assert pruned["disqualified_glyphs"] == ["→"]
    assert pruned["disqualified_count"] == 1
    assert pruned["surviving_count"] == 59
    assert "→" not in pruned["surviving_glyphs"]
    reasons = pruned["reasons"]["→"]
    assert any(entry["tokenizer"] == "anthropic" for entry in reasons)
    anthropic_reasons = next(
        entry["reasons"] for entry in reasons if entry["tokenizer"] == "anthropic"
    )
    assert any("exceeds threshold" in reason for reason in anthropic_reasons)
    json.dumps(pruned)


def test_orchestrator_deepseek_and_gemini_failures_disqualify():
    deepseek_report = xa.run_cross_tokenizer_audit(
        deepseek_tokenizer=FakeDeepSeekTokenizer(isolated_split="+"),
        anthropic_counter=FakeAnthropicCounter(),
        gemini_counter=FakeGeminiCounter(),
        glyphs=["+", "α"],
    )
    assert deepseek_report["passed"] is False
    assert deepseek_report["disqualified_glyphs"] == ["+"]
    assert deepseek_report["deepseek"]["passed"] is False
    pruned = xa.prune_glyphs(deepseek_report)
    assert any(
        entry["tokenizer"] == "deepseek"
        for entry in pruned["reasons"]["+"]
    )

    gemini_report = xa.run_cross_tokenizer_audit(
        deepseek_tokenizer=FakeDeepSeekTokenizer(),
        anthropic_counter=FakeAnthropicCounter(),
        gemini_counter=FakeGeminiCounter(extra_deltas={"α": 20}),
        glyphs=["+", "α"],
    )
    assert gemini_report["passed"] is False
    assert gemini_report["disqualified_glyphs"] == ["α"]
    assert gemini_report["gemini"]["passed"] is False


def test_orchestrator_reports_unavailable_probes_without_network(tmp_path):
    missing = tmp_path / "missing-tokenizer.json"
    report = xa.run_cross_tokenizer_audit(
        deepseek_tokenizer_path=str(missing),
        glyphs=["+"],
    )
    assert report["passed"] is False
    assert report["complete"] is False
    assert report["plane0_precheck"]["passed"] is True
    assert report["deepseek"]["requested"] is True
    assert report["deepseek"]["status"] == "unavailable"
    assert report["deepseek"]["passed"] is False
    assert "not found" in report["deepseek"]["error"]
    assert report["anthropic"]["requested"] is False
    assert report["anthropic"]["status"] == "unavailable"
    assert report["gemini"]["requested"] is False
    assert report["gemini"]["status"] == "unavailable"
    assert report["disqualified_glyphs"] == []
    json.dumps(report)

    partial = xa.run_cross_tokenizer_audit(
        anthropic_counter=FakeAnthropicCounter(),
        gemini_counter=FakeGeminiCounter(),
        glyphs=["+"],
    )
    assert partial["passed"] is True
    assert partial["complete"] is False
    assert partial["deepseek"]["requested"] is False
    assert partial["deepseek"]["status"] == "unavailable"
    assert partial["anthropic"]["passed"] is True
    assert partial["gemini"]["passed"] is True
    json.dumps(partial)


def test_orchestrator_probe_error_is_reported_fail_closed():
    def exploding_counter(**_kwargs):
        raise RuntimeError("backend secret-ish failure")

    report = xa.run_cross_tokenizer_audit(
        anthropic_counter=exploding_counter,
        gemini_counter=FakeGeminiCounter(),
        glyphs=["+"],
    )
    assert report["passed"] is False
    assert report["anthropic"]["requested"] is True
    assert report["anthropic"]["status"] == "error"
    assert report["anthropic"]["passed"] is False
    assert "RuntimeError" in report["anthropic"]["error"]
    assert "secret-ish" not in report["anthropic"]["error"]
    assert report["gemini"]["passed"] is True
    assert report["disqualified_glyphs"] == []
    json.dumps(report)


def test_cli_model_defaults_from_env_and_flags(monkeypatch):
    monkeypatch.setenv("ONYX_ANTHROPIC_MODEL", "claude-env-model")
    monkeypatch.setenv("ONYX_GEMINI_MODEL", "gemini-env-model")
    parser = xa.build_arg_parser()
    args = parser.parse_args(["--deepseek-tokenizer", "tokenizer.json"])
    assert args.anthropic_model == "claude-env-model"
    assert args.gemini_model == "gemini-env-model"
    override = parser.parse_args(
        [
            "--deepseek-tokenizer",
            "tokenizer.json",
            "--anthropic-model",
            "claude-flag-model",
            "--gemini-model",
            "gemini-flag-model",
            "--repeats",
            "5",
        ]
    )
    assert override.anthropic_model == "claude-flag-model"
    assert override.gemini_model == "gemini-flag-model"
    assert override.repeats == 5

    with pytest.raises(SystemExit):
        parser.parse_args(["--repeats", "0"])


def test_cli_missing_tokenizer_nonzero_and_json_out(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv(xa.DEEPSEEK_TOKENIZER_ENV, raising=False)
    missing = tmp_path / "missing.json"
    out_path = tmp_path / "audit-report.json"
    exit_code = xa.main(
        [
            "--deepseek-tokenizer",
            str(missing),
            "--json-out",
            str(out_path),
        ]
    )
    assert exit_code != 0
    output = capsys.readouterr().out
    report = json.loads(output)
    assert report["passed"] is False
    assert report["complete"] is False
    assert report["deepseek"]["requested"] is True
    assert report["deepseek"]["status"] == "unavailable"
    assert report["plane0_precheck"]["glyph_count"] == 60
    written = json.loads(out_path.read_text(encoding="utf-8"))
    assert written == report
    assert "sk-" not in output


def test_cli_default_without_local_tokenizer_returns_nonzero(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.delenv(xa.DEEPSEEK_TOKENIZER_ENV, raising=False)
    monkeypatch.setattr(xa, "_candidate_roots", lambda: (tmp_path,))
    exit_code = xa.main([])
    assert exit_code != 0
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] is False
    assert report["deepseek"]["requested"] is True
    assert report["deepseek"]["status"] == "unavailable"
    assert report["anthropic"]["requested"] is False
    assert report["gemini"]["requested"] is False


def test_cli_success_with_fakes_writes_report(
    tmp_path, capsys, monkeypatch
):
    tokenizer_file = tmp_path / "tokenizer.json"
    tokenizer_file.write_text("{}", encoding="utf-8")
    out_path = tmp_path / "report.json"
    fake_deepseek = FakeDeepSeekTokenizer()
    fake_anthropic = FakeAnthropicCounter(base=7, repeats=5)
    fake_gemini = FakeGeminiCounter(base=4, repeats=5)

    monkeypatch.setattr(xa, "_load_hf_tokenizer", lambda path: fake_deepseek)
    monkeypatch.setattr(xa, "make_anthropic_counter", lambda: fake_anthropic)
    monkeypatch.setattr(xa, "make_gemini_counter", lambda: fake_gemini)

    exit_code = xa.main(
        [
            "--deepseek-tokenizer",
            str(tokenizer_file),
            "--run-anthropic",
            "--run-gemini",
            "--anthropic-model",
            "claude-cli-model",
            "--gemini-model",
            "gemini-cli-model",
            "--repeats",
            "5",
            "--json-out",
            str(out_path),
        ]
    )
    assert exit_code == 0
    output = capsys.readouterr().out
    report = json.loads(output)
    assert report["passed"] is True
    assert report["complete"] is True
    assert report["repeats"] == 5
    assert report["models"]["anthropic"] == "claude-cli-model"
    assert report["models"]["gemini"] == "gemini-cli-model"
    assert report["deepseek"]["passed"] is True
    assert report["anthropic"]["passed"] is True
    assert report["gemini"]["passed"] is True
    assert fake_anthropic.calls[0]["model"] == "claude-cli-model"
    assert fake_gemini.calls[0]["model"] == "gemini-cli-model"
    assert json.loads(out_path.read_text(encoding="utf-8")) == report


def test_cli_unavailable_sdk_flags_reported_without_network(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.delenv(xa.DEEPSEEK_TOKENIZER_ENV, raising=False)
    monkeypatch.setattr(
        xa,
        "make_anthropic_counter",
        lambda: (_ for _ in ()).throw(
            xa.TokenizerUnavailableError("Anthropic SDK not installed")
        ),
    )
    monkeypatch.setattr(
        xa,
        "make_gemini_counter",
        lambda: (_ for _ in ()).throw(
            xa.TokenizerUnavailableError("Gemini SDK not installed")
        ),
    )
    exit_code = xa.main(
        [
            "--deepseek-tokenizer",
            str(tmp_path / "missing.json"),
            "--run-anthropic",
            "--run-gemini",
        ]
    )
    assert exit_code != 0
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] is False
    assert report["anthropic"]["requested"] is True
    assert report["anthropic"]["status"] == "unavailable"
    assert report["anthropic"]["error"] == "Anthropic SDK not installed"
    assert report["gemini"]["requested"] is True
    assert report["gemini"]["status"] == "unavailable"
    assert report["gemini"]["error"] == "Gemini SDK not installed"
    assert report["deepseek"]["status"] == "unavailable"


def test_cli_alias_flags_match_primary_flags(tmp_path, capsys, monkeypatch):
    tokenizer_file = tmp_path / "tokenizer.json"
    tokenizer_file.write_text("{}", encoding="utf-8")
    fake_deepseek = FakeDeepSeekTokenizer()
    fake_anthropic = FakeAnthropicCounter(repeats=3)
    fake_gemini = FakeGeminiCounter(repeats=3)
    monkeypatch.setattr(xa, "_load_hf_tokenizer", lambda path: fake_deepseek)
    monkeypatch.setattr(xa, "make_anthropic_counter", lambda: fake_anthropic)
    monkeypatch.setattr(xa, "make_gemini_counter", lambda: fake_gemini)
    exit_code = xa.main(
        [
            "--tokenizer",
            str(tokenizer_file),
            "--anthropic",
            "--gemini",
            "--repeats",
            "3",
        ]
    )
    assert exit_code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] is True
    assert report["complete"] is True
