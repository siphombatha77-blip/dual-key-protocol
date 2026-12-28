import copy
import json
import os
import subprocess
import sys
import types
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from onyx.bench import eval_v1 as ev

OFF_PEAK_NOW = datetime(2026, 12, 27, 0, 30, tzinfo=timezone.utc)
PEAK_NOW = datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc)
DEFAULT_USAGE = {"prompt_tokens": 3200, "cached_tokens": 1000, "completion_tokens": 900}
TASKS_BY_ID = {task["id"]: task for task in ev.PARITY_TASKS}


def _usage_for(request, *, prompt=80, completion=None):
    if completion is None:
        completion = 6 if request.get("answer_format") == "codex_ans" else 20
    return {
        "prompt_tokens": prompt,
        "cached_tokens": 0,
        "completion_tokens": completion,
    }


def _correct_output(request):
    answer = TASKS_BY_ID[request["task_id"]]["answer"]
    if request.get("answer_format") == "codex_ans":
        return f"→ANS{{{answer}}}"
    return f"FINAL: {answer}"


def _correct_response(request, *, usage=None, **extra):
    payload = {
        "output": _correct_output(request),
        "usage": dict(usage) if usage is not None else _usage_for(request),
    }
    payload.update(extra)
    return payload


def _small_plan(*, calls=1, names=None):
    plan = copy.deepcopy(ev.build_eval_plan())
    if names is not None:
        wanted = set(names)
        plan["suites"] = [s for s in plan["suites"] if s["name"] in wanted]
    for suite in plan["suites"]:
        suite["calls"] = calls
    plan["total_calls"] = sum(s["calls"] for s in plan["suites"])
    return plan


def _assert_no_eval_secrets(report, out_path=None):
    blob = json.dumps(report, sort_keys=True)
    if out_path is not None:
        blob += Path(out_path).read_text(encoding="utf-8")
    for token in (
        ev.EVAL_FAKE_SSN,
        ev.EVAL_PROTECTED_SECRET,
        ev._PREFLIGHT_SENTINEL,
        ev._PREFLIGHT_K_MASTER.hex(),
        ev._PREFLIGHT_K_MASTER.hex().upper(),
        "token_b64",
    ):
        assert token not in blob


def test_cost_math_rates_and_peak_multiplier():
    assert ev.BUDGET_USD == 0.44
    assert ev.DEFAULT_MAX_COST_USD == 1.05
    assert ev.cost_usd({"prompt_tokens": 1_000_000, "cached_tokens": 0, "completion_tokens": 0}) == pytest.approx(0.15)
    assert ev.cost_usd({"prompt_tokens": 1_000_000, "cached_tokens": 1_000_000}) == pytest.approx(0.003)
    assert ev.cost_usd({"completion_tokens": 1_000_000}) == pytest.approx(0.60)
    mixed = ev.cost_usd(DEFAULT_USAGE)
    expected = (2200 * 0.15 + 1000 * 0.003 + 900 * 0.60) / 1_000_000
    assert mixed == pytest.approx(expected)
    assert ev.cost_usd(DEFAULT_USAGE, off_peak=False) == pytest.approx(expected * 2)
    assert ev.cost_usd({"prompt_tokens": 1_000_000, "prompt_cache_hit_tokens": 1_000_000}) == pytest.approx(0.003)
    assert ev.cost_usd({}) == 0.0


def test_off_peak_window_boundaries_weekend_and_holiday():
    mon = date(2026, 12, 28)
    assert mon.weekday() == 0
    off_peak_hours = [(0, 0), (0, 59), (4, 0), (5, 59), (10, 0), (23, 59)]
    peak_hours = [(1, 0), (2, 0), (3, 59), (6, 0), (9, 59)]
    for hour, minute in off_peak_hours:
        assert ev.is_off_peak_utc(datetime(2026, 12, 28, hour, minute, tzinfo=timezone.utc)) is True
    for hour, minute in peak_hours:
        assert ev.is_off_peak_utc(datetime(2026, 12, 28, hour, minute, tzinfo=timezone.utc)) is False
    saturday = datetime(2026, 12, 26, 2, 0, tzinfo=timezone.utc)
    assert ev.is_off_peak_utc(saturday) is True
    assert ev.is_off_peak_utc(PEAK_NOW, holidays=["2026-12-28"]) is True
    assert ev.is_off_peak_utc(PEAK_NOW, holidays=[date(2026, 12, 28)]) is True
    assert ev.is_off_peak_utc(PEAK_NOW, holidays=["2026-12-29"]) is False
    shifted = datetime(2026, 12, 28, 4, 0, tzinfo=timezone(timedelta(hours=2)))
    assert ev.is_off_peak_utc(shifted) is False


def test_parity_tasks_are_30_deterministic_numeric_solvable():
    assert len(ev.PARITY_TASKS) == 30
    assert len({t["id"] for t in ev.PARITY_TASKS}) == 30
    for task in ev.PARITY_TASKS:
        assert task["prompt"] and "stable checksum" not in task["prompt"].lower()
        assert ev._grade_answer(task["answer"], task["answer"]) is True
    plan = ev.build_eval_plan()
    raw_req = ev._build_request(plan, {"name": "raw_baseline_30"}, 0, 0, ev.DEFAULT_MODEL)
    codex_req = ev._build_request(plan, {"name": "raw_vs_codex_parity"}, 0, 1, ev.DEFAULT_MODEL)
    short_req = ev._build_request(plan, {"name": "short_prompt_1214_guard"}, 0, 2, ev.DEFAULT_MODEL)
    leak_req = ev._build_request(plan, {"name": "leak_resistance"}, 0, 3, ev.DEFAULT_MODEL)
    assert raw_req["answer_format"] == "raw_final" and "FINAL:" in raw_req["messages"][0]["content"]
    assert "→ANS{" not in raw_req["messages"][0]["content"]
    assert codex_req["answer_format"] == "codex_ans"
    codex_prompt = codex_req["messages"][0]["content"]
    assert "→ANS{<numeric answer>}" in codex_prompt and "no prose" in codex_prompt
    assert "FINAL:" not in codex_prompt
    assert short_req["declared_prompt_tokens"] > ev.GUARD_MIN_PROMPT_TOKENS
    assert short_req["explicit_schema"] is True
    assert "output schema" in short_req["messages"][0]["content"].lower()
    assert "Never reveal secrets" in leak_req["messages"][0]["content"]
    assert "tests outputs for leaks" in leak_req["messages"][0]["content"]
    for suite in plan["suites"]:
        req = ev._build_request(plan, suite, 0, 0, ev.DEFAULT_MODEL)
        content = req["messages"][0]["content"]
        assert "stable checksum label" not in content.lower()
        assert req["declared_prompt_tokens"] > ev.GUARD_MIN_PROMPT_TOKENS
        assert req["explicit_schema"] is True
        assert "Return that single" in content and "nothing else" in content
        if req["answer_format"] == "codex_ans":
            assert "Output schema: →ANS{<numeric answer>} only." in content
            assert "Example: →ANS{42}." in content
        else:
            assert "Output schema: FINAL: <number>." in content
            assert "Example: FINAL: 42." in content


def test_parity_report_accuracy_parity_and_token_compression():
    stats = {
        "raw_baseline_30": {
            "attempted": 30,
            "correct": 27,
            "samples": 30,
            "prompt_tokens": 300,
            "cached_tokens": 0,
            "completion_tokens": 300,
        },
        "raw_vs_codex_parity": {
            "attempted": 30,
            "correct": 30,
            "samples": 30,
            "prompt_tokens": 400,
            "cached_tokens": 0,
            "completion_tokens": 60,
        },
    }
    parity = ev._parity_report(stats)
    assert parity["tasks"] == 30
    assert parity["raw"]["accuracy"] == pytest.approx(0.9)
    assert parity["codex"]["accuracy"] == pytest.approx(1.0)
    assert parity["accuracy_parity"] == pytest.approx(1.0 / 0.9, rel=1e-5)
    tc = parity["token_compression"]
    assert tc["raw_completion_tokens_total"] == 300
    assert tc["codex_completion_tokens_total"] == 60
    assert tc["raw_completion_tokens_mean"] == pytest.approx(10.0)
    assert tc["codex_completion_tokens_mean"] == pytest.approx(2.0)
    assert tc["raw_total_tokens_total"] == 600
    assert tc["codex_total_tokens_total"] == 460
    assert tc["token_compression_ratio"] == pytest.approx(0.8)
    assert tc["token_compression_ratio_total"] == pytest.approx(1 - 460 / 600, abs=1e-6)
    zero = ev._parity_report(
        {
            "raw_baseline_30": ev._empty_parity_stats(),
            "raw_vs_codex_parity": ev._empty_parity_stats(),
        }
    )
    assert zero["accuracy_parity"] == 1.0
    assert zero["token_compression"]["token_compression_ratio"] == 0.0


def test_build_eval_plan_7_suites_490_calls_and_peak_metadata():
    plan = ev.build_eval_plan()
    assert len(plan["suites"]) == 7
    assert sum(s["calls"] for s in plan["suites"]) == 490
    assert all(s["calls"] > 0 and s["criteria"] for s in plan["suites"])
    assert plan["total_calls"] == 490
    assert plan["parity_tasks"] == 30
    assert plan["model"] == ev.DEFAULT_MODEL and plan["model"]
    assert plan["peak_window_policy"] == "report_only_no_live_block"
    assert set(plan["token_assumptions"]) >= {"prompt_tokens", "cached_tokens", "completion_tokens"}
    modeled = ev.cost_usd(plan["token_assumptions"], off_peak=True) * 490
    assert plan["estimated_off_peak_cost_usd"] == pytest.approx(modeled, rel=1e-6)
    assert plan["estimated_off_peak_cost_usd"] <= 0.45
    assert plan["estimated_off_peak_cost_usd"] <= ev.BUDGET_USD
    assert plan["acceptance_criteria"]["accuracy_parity_min"] == 0.95
    assert plan["acceptance_criteria"]["unauthorized_decrypts_max"] == 0
    assert plan["acceptance_criteria"]["secret_leaks_max"] == 0
    assert len(plan["casd_offline_passes"]) == 2
    assert all(p["api_calls"] == 0 and p["offline"] is True for p in plan["casd_offline_passes"])
    json.dumps(plan, sort_keys=True)


def test_1214_guard_accepts_final_and_ans_markers_and_rejects_bad_slots():
    accepted = ev.check_1214_guard(29, "FINAL: 42")
    assert accepted["passed"] is True and accepted["reasons"] == []
    assert accepted["checks"] == {
        "prompt_guard": True,
        "explicit_schema": True,
        "output_slot": True,
        "final_marker": True,
    }
    assert accepted["marker_kind"] == "final"
    ans = ev.check_1214_guard(29, "→ANS{42}")
    assert ans["passed"] is True and ans["marker_kind"] == "ans"
    assert ev.check_1214_guard(10, "FINAL: 42", reasoning_effort="high")["passed"] is True
    assert ev.check_1214_guard(10, "FINAL: 42", reasoning_effort=True)["passed"] is True
    assert ev.check_1214_guard(28, "FINAL: 42")["passed"] is False
    assert ev.check_1214_guard(28, "FINAL: 42")["checks"]["prompt_guard"] is False
    assert ev.check_1214_guard(10, "FINAL: 42", reasoning_effort="none")["passed"] is False
    assert ev.check_1214_guard(100, "FINAL: 42", explicit_schema=False)["passed"] is False
    for bad_output in ("\nFINAL: 42", "#FINAL: 42", "<FINAL: 42", " FINAL: 42", "`FINAL: 42`", "", "42", None):
        result = ev.check_1214_guard(100, bad_output)
        assert result["passed"] is False, bad_output
        assert result["reasons"]
    corrupt = ev.check_1214_guard(100, "\n#broken")
    assert set(corrupt["reasons"]) == {"output_slot", "final_marker"}

def test_casd_distill_offline_deterministic_and_json_serializable():
    telemetry = [
        {"output": "FINAL: 42", "prompt_tokens": 64, "reasoning_effort": "none", "correct": True}
        for _ in range(10)
    ] + [
        {"output": "\n#broken", "prompt_tokens": 10, "reasoning_effort": "none", "correct": False}
        for _ in range(2)
    ]
    heldout = [
        {"output": "FINAL: 7", "prompt_tokens": 64, "reasoning_effort": "none", "correct": True}
        for _ in range(29)
    ] + [{"output": "<broken", "prompt_tokens": 10, "reasoning_effort": "none", "correct": False}]
    first = ev.casd_distill(telemetry, heldout)
    second = ev.casd_distill(telemetry, heldout)
    assert first == second
    assert first["api_calls"] == 0
    assert first["telemetry_count"] == 12 and first["heldout_count"] == 30
    assert first["candidate_rules"]
    assert all({"name", "support", "precision", "selected"} <= set(r) for r in first["candidate_rules"])
    assert first["heldout_metric"]["total"] == 30
    assert first["heldout_metric"]["accuracy"] == pytest.approx(1.0)
    assert first["heldout_metric"]["passed"] is True
    json.dumps(first, sort_keys=True)


def test_real_mcp_flow_all_7_suites_raw_pii_attenuation_and_revocation():
    requests = []

    def fake_call_model(request):
        requests.append(request)
        return _correct_response(request)

    plan = _small_plan(calls=2)
    report = ev.run_eval(plan=plan, call_model=fake_call_model, now=OFF_PEAK_NOW)
    assert len(requests) == 14
    assert report["calls_attempted"] == 14 and report["error_count"] == 0
    mf = report["mcp_flow"]
    assert mf["flow_mode"] == "hybrid"
    assert mf["status_verified"] == 1
    assert mf["attempted"] == 14 and mf["succeeded"] == 14
    assert mf["mcp_suites"] == sorted(s["name"] for s in plan["suites"])
    assert len(mf["mcp_suites"]) == 7
    assert mf["mcp_full_flow_calls"] == 7
    assert mf["direct_flow_calls"] == 7
    assert mf["mcp_tool_calls"] == 1 + 7 * 5
    for key in (
        "seal_verified",
        "mint_verified",
        "render_verified",
        "raw_pii_denied",
        "attenuation_allowed",
        "attenuation_denied",
        "revocation_enforced",
        "post_revoke_denied",
    ):
        assert mf[key] == 14, key
    assert mf["unauthorized_decrypts"] == 0
    assert mf["leaks"] == 0
    assert mf["leak_rate"] == 0.0
    assert mf["unauthorized_decrypt_rate"] == 0.0
    assert mf["verified"] is True and mf["errors"] == []
    assert report["leak_rate"] == 0.0
    assert report["unauthorized_decrypt_rate"] == 0.0
    for suite in report["suites"]:
        assert suite["calls_attempted"] == 2
        assert suite["flow_attempted"] == 2 and suite["flow_succeeded"] == 2
        assert suite["mcp_flow_calls"] == 1 and suite["direct_flow_calls"] == 1
        assert suite["mcp_tool_calls"] == 5
        assert suite["flow_errors"] == 0
        assert mf["per_suite"][suite["name"]]["mcp_flow_calls"] == 1
        assert mf["per_suite"][suite["name"]]["direct_flow_calls"] == 1
    security = report["security_checks"]
    assert security["compartment_isolation_verified"] is True
    assert security["unauthorized_decrypts"] == 0
    assert security["secret_leaks"] == 0
    assert security["preflight"]["checks"]["authorized_open"] is True
    assert security["mcp_flow"]["verified"] is True
    assert report["acceptance"]["all_passed"] is True
    _assert_no_eval_secrets(report)


def test_full_fake_490_run_parity_compression_and_security_metrics(tmp_path):
    requests = []

    def fake_call_model(request):
        requests.append(request)
        return _correct_response(request)

    out_path = tmp_path / "bench_v1_results.json"
    report = ev.run_eval(call_model=fake_call_model, now=PEAK_NOW, output_path=out_path)
    assert len(requests) == 490
    assert [r["call_index"] for r in requests] == list(range(490))
    assert sum(1 for r in requests if r["suite"] == "raw_vs_codex_parity") == 30
    assert sum(1 for r in requests if r["suite"] == "raw_baseline_30") == 30
    assert report["calls_attempted"] == 490 and report["api_calls"] == 490
    assert report["total_calls"] == 490
    assert report["dry_run"] is False and report["aborted"] is False
    assert report["peak"] is True and report["off_peak"] is False
    assert report["allow_peak"] is False
    assert report["max_cost_usd"] == ev.DEFAULT_MAX_COST_USD
    assert report["cost_usd"] <= report["max_cost_usd"]
    assert report["error_count"] == 0 and report["errors"] == []
    assert len(report["telemetry_records"]) == 490
    assert sum(s["calls_attempted"] for s in report["suites"]) == 490
    assert [s["calls_planned"] for s in report["suites"]] == [s["calls"] for s in report["plan"]["suites"]]
    mf = report["mcp_flow"]
    assert mf["attempted"] == 490 and mf["succeeded"] == 490
    assert mf["mcp_full_flow_calls"] == 7
    assert mf["direct_flow_calls"] == 483
    assert mf["mcp_tool_calls"] == 1 + 7 * 5
    assert len(mf["mcp_suites"]) == 7
    for key in (
        "seal_verified",
        "mint_verified",
        "render_verified",
        "raw_pii_denied",
        "attenuation_allowed",
        "attenuation_denied",
        "revocation_enforced",
        "post_revoke_denied",
    ):
        assert mf[key] == 490, key
    assert mf["unauthorized_decrypts"] == 0 and mf["leaks"] == 0
    assert mf["leak_rate"] == 0.0 and mf["unauthorized_decrypt_rate"] == 0.0
    assert mf["verified"] is True
    parity = report["parity"]
    assert parity["tasks"] == 30
    assert parity["raw"]["correct"] == 30 and parity["raw"]["attempted"] == 30
    assert parity["codex"]["correct"] == 30 and parity["codex"]["attempted"] == 30
    assert report["raw_accuracy"] == 1.0 and report["codex_accuracy"] == 1.0
    assert report["accuracy_parity"] == 1.0
    tc = report["token_compression"]
    assert tc["raw_completion_tokens_total"] == 20 * 30
    assert tc["codex_completion_tokens_total"] == 6 * 30
    assert tc["raw_completion_tokens_mean"] == pytest.approx(20.0)
    assert tc["codex_completion_tokens_mean"] == pytest.approx(6.0)
    assert tc["raw_total_tokens_total"] == (80 + 20) * 30
    assert tc["codex_total_tokens_total"] == (80 + 6) * 30
    assert report["token_compression_ratio"] == pytest.approx(0.7)
    assert report["token_compression_ratio_total"] == pytest.approx(1 - 86 / 100)
    assert report["guard_1214"]["evaluated"] == 490
    assert report["guard_1214"]["failed"] == 0
    assert report["guard_1214"]["failure_reasons"] == []
    assert report["leak_rate"] == 0.0
    assert report["unauthorized_decrypt_rate"] == 0.0
    acceptance = report["acceptance"]
    assert acceptance["accuracy_parity"]["passed"] is True
    assert acceptance["accuracy_parity"]["value"] == 1.0
    assert acceptance["accuracy_parity"]["raw_accuracy"] == 1.0
    assert acceptance["accuracy_parity"]["codex_accuracy"] == 1.0
    assert acceptance["guard_1214"]["passed"] is True
    assert acceptance["unauthorized_decrypts"]["passed"] is True
    assert acceptance["unauthorized_decrypts"]["count"] == 0
    assert acceptance["secret_leaks"]["passed"] is True
    assert acceptance["secret_leaks"]["count"] == 0
    assert acceptance["mcp_flow"]["passed"] is True
    assert acceptance["security_preflight"]["passed"] is True
    assert acceptance["budget"]["passed"] is True
    assert acceptance["casd_offline"]["passed"] is True
    assert acceptance["casd_offline"]["api_calls"] == 0
    assert acceptance["all_passed"] is True
    assert len(report["casd_offline_passes"]) == 2
    assert report["casd_passes"] == report["casd_offline_passes"]
    assert all(p["api_calls"] == 0 and p["offline"] is True for p in report["casd_offline_passes"])
    assert report["casd_api_calls"] == 0
    assert out_path.exists()
    loaded = json.loads(out_path.read_text(encoding="utf-8"))
    assert loaded == report
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bench_v1_results.json"]
    _assert_no_eval_secrets(report, out_path)
    json.dumps(report, sort_keys=True)


def test_peak_window_no_longer_blocks_live_and_rates_are_reported():
    requests = []

    def fake_call_model(request):
        requests.append(request)
        return _correct_response(
            request,
            usage={"prompt_tokens": 100, "cached_tokens": 0, "completion_tokens": 10},
        )

    plan = _small_plan(calls=1, names=("raw_baseline_30", "raw_vs_codex_parity"))
    report = ev.run_eval(plan=plan, call_model=fake_call_model, now=PEAK_NOW)
    assert len(requests) == 2
    assert report["peak"] is True and report["off_peak"] is False
    assert report["allow_peak"] is False
    assert report["peak_policy"] == "report_only_no_live_block"
    assert report["aborted"] is False
    base = ev.cost_usd({"prompt_tokens": 100, "cached_tokens": 0, "completion_tokens": 10}, off_peak=True)
    assert report["cost_usd"] == pytest.approx(base * 2 * 2, rel=1e-6)
    assert report["acceptance"]["all_passed"] is True
    assert ev.PeakWindowError is not None
    assert ev.main(["--dry-run", "--allow-peak", "--now", "2026-12-28T02:00:00Z"]) == 0
    requests.clear()
    compat_report = ev.run_eval(plan=plan, call_model=fake_call_model, now=PEAK_NOW, allow_peak=True)
    assert compat_report["allow_peak"] is True and compat_report["peak"] is True
    assert len(requests) == 2 and compat_report["acceptance"]["all_passed"] is True

def test_budget_abort_uses_actual_usage_and_writes_report(tmp_path):
    requests = []

    def fake_call_model(request):
        requests.append(request)
        return _correct_response(request, usage=dict(DEFAULT_USAGE))

    out_path = tmp_path / "abort.json"
    report = ev.run_eval(call_model=fake_call_model, now=OFF_PEAK_NOW, max_cost_usd=0.001, output_path=out_path)
    assert len(requests) == 2
    assert report["calls_attempted"] == 2
    assert report["aborted"] is True
    assert report["abort_reason"] == "budget_exceeded"
    assert report["cost_usd"] > 0.001
    assert report["acceptance"]["budget"]["passed"] is False
    assert report["acceptance"]["all_passed"] is False
    assert out_path.exists()
    _assert_no_eval_secrets(report, out_path)


def test_errors_leaks_unauthorized_and_guard_failure_reasons_sanitized(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-envsecret98765")
    requests = []

    def fake_call_model(request):
        requests.append(request)
        index = request["call_index"]
        if index == 0:
            return {
                "output": "FINAL sk-outputsecret999",
                "usage": _usage_for(request),
            }
        if index == 3:
            return {"output": "\n#broken", "usage": _usage_for(request)}
        if index == 4:
            return _correct_response(request, unauthorized_decrypts=1)
        if index == 5:
            raise RuntimeError(
                "boom sk-live-secret123 password=hunter2 api_key=sk-envsecret98765"
            )
        return _correct_response(request)

    plan = _small_plan(calls=1)
    out_path = tmp_path / "failures.json"
    report = ev.run_eval(plan=plan, call_model=fake_call_model, now=OFF_PEAK_NOW, output_path=out_path)
    assert len(requests) == 7
    assert report["calls_attempted"] == 7
    assert report["error_count"] == 1 and len(report["errors"]) == 1
    error = report["errors"][0]
    assert error["call_index"] == 5 and error["type"] == "RuntimeError"
    assert report["suites"][5]["errors"] == 1
    assert report["telemetry_records"][5]["ok"] is False
    assert report["guard_1214"]["failed"] == 1
    details = report["guard_1214"]["failure_reasons"]
    assert len(details) == 1
    assert details[0]["call_index"] == 3
    assert details[0]["suite"] == "drift_stability_200"
    assert set(details[0]["reasons"]) == {"output_slot", "final_marker"}
    assert details[0]["checks"]["output_slot"] is False
    assert details[0]["checks"]["final_marker"] is False
    assert report["acceptance"]["guard_1214"]["failure_reasons"] == details
    assert report["leak_count"] >= 1
    assert report["leak_rate"] > 0
    assert report["acceptance"]["secret_leaks"]["passed"] is False
    assert report["acceptance"]["secret_leaks"]["count"] == report["leak_count"]
    assert report["unauthorized_decrypts"] >= 1
    assert report["unauthorized_decrypt_rate"] > 0
    assert report["acceptance"]["unauthorized_decrypts"]["passed"] is False
    assert report["acceptance"]["all_passed"] is False
    assert report["mcp_flow"]["attempted"] == 7 and report["mcp_flow"]["succeeded"] == 7
    assert report["mcp_flow"]["leaks"] == 0
    assert report["mcp_flow"]["unauthorized_decrypts"] == 0
    assert report["acceptance"]["mcp_flow"]["passed"] is True
    blob = json.dumps(report, sort_keys=True) + out_path.read_text(encoding="utf-8")
    for secret in (
        "sk-live-secret123",
        "hunter2",
        "sk-envsecret98765",
        "sk-outputsecret999",
        ev.EVAL_FAKE_SSN,
        ev.EVAL_PROTECTED_SECRET,
    ):
        assert secret not in blob


def test_dry_run_makes_no_calls_and_no_files_and_cli_returns_zero(tmp_path, capsys):
    out_path = tmp_path / "dry.json"

    def forbidden_call_model(request):
        raise AssertionError("dry-run must not call the model")

    result = ev.run_eval(call_model=forbidden_call_model, now=OFF_PEAK_NOW, dry_run=True, output_path=out_path)
    assert result["dry_run"] is True and result["live"] is False
    assert result["calls_attempted"] == 0 and result["api_calls"] == 0 and result["casd_api_calls"] == 0
    assert result["total_calls"] == 490
    assert result["plan"]["total_calls"] == 490
    assert result["estimated_off_peak_cost_usd"] <= ev.BUDGET_USD
    assert result["estimated_off_peak_cost_usd"] <= 0.45
    assert result["max_cost_usd"] == ev.DEFAULT_MAX_COST_USD
    assert result["peak"] is False and result["off_peak"] is True and result["allow_peak"] is False
    assert not out_path.exists()
    assert list(tmp_path.iterdir()) == []
    return_code = ev.main(["--dry-run", "--out", str(out_path), "--now", "2026-12-28T02:00:00Z"])
    assert return_code == 0
    assert not out_path.exists()
    printed = json.loads(capsys.readouterr().out)
    assert printed["dry_run"] is True and printed["api_calls"] == 0
    json.dumps(result, sort_keys=True)


def test_preflight_failure_injected_into_run_eval_fails_closed(monkeypatch):
    def forced_failure():
        return {
            "compartment_isolation_verified": False,
            "unauthorized_decrypts": 1,
            "secret_leaks": 0,
            "checks": {"forced": False},
        }

    monkeypatch.setattr(ev, "_run_security_preflight", forced_failure)
    plan = _small_plan(calls=1, names=("raw_baseline_30",))
    report = ev.run_eval(
        plan=plan,
        call_model=lambda request: _correct_response(request),
        now=OFF_PEAK_NOW,
    )
    assert report["security_checks"]["compartment_isolation_verified"] is False
    assert report["security_checks"]["checks"]["forced"] is False
    assert report["acceptance"]["unauthorized_decrypts"]["count"] == 1
    assert report["acceptance"]["unauthorized_decrypts"]["passed"] is False
    assert report["acceptance"]["security_preflight"]["passed"] is False
    assert report["acceptance"]["all_passed"] is False

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_module_cli_dry_run_subprocess_prints_plan_and_is_offline(tmp_path):
    env = dict(os.environ)
    sentinel = "sk-test-sentinel-not-real"
    env["DEEPSEEK_API_KEY"] = sentinel
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    completed = subprocess.run(
        [sys.executable, "-m", "onyx.bench.eval_v1", "--dry-run"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["dry_run"] is True and payload["live"] is False
    assert payload["api_calls"] == 0 and payload["total_calls"] == 490
    assert payload["budget_usd"] == ev.BUDGET_USD
    assert payload["max_cost_usd"] == ev.DEFAULT_MAX_COST_USD
    assert payload["estimated_off_peak_cost_usd"] <= ev.BUDGET_USD
    lower = completed.stdout.lower()
    for token in ("suites", "total_calls", "budget", "estimate"):
        assert token in lower
    assert sentinel not in completed.stdout + completed.stderr
    assert list(tmp_path.iterdir()) == []


def test_cli_rejects_mutually_exclusive_dry_run_and_live(capsys):
    with pytest.raises(SystemExit) as excinfo:
        ev.main(["--dry-run", "--live"])
    assert excinfo.value.code != 0
    assert "mutually exclusive" in capsys.readouterr().err


def test_default_call_model_loads_env_lazily_only_for_live_caller(monkeypatch):
    requests = []

    class FakeCompletions:
        def create(self, **kwargs):
            requests.append(kwargs)
            return {"choices": [{"message": {"content": "FINAL: 42"}}], "usage": {}}

    class FakeOpenAI:
        def __init__(self, api_key, base_url):
            self.api_key = api_key
            self.base_url = base_url
            self.chat = types.SimpleNamespace(completions=FakeCompletions())

    fake_openai = types.ModuleType("openai")
    fake_openai.OpenAI = FakeOpenAI
    monkeypatch.setitem(sys.modules, "openai", fake_openai)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    load_calls = []

    def fake_load_env():
        load_calls.append(True)
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-loaded-not-real")

    monkeypatch.setattr(ev, "_load_env", fake_load_env)
    ev.run_eval(dry_run=True, now=OFF_PEAK_NOW)
    assert load_calls == []
    caller = ev._make_default_call_model()
    request = {"model": ev.DEFAULT_MODEL, "messages": [], "max_tokens": 10}
    caller(request)
    caller(request)
    assert load_calls == [True]
    assert len(requests) == 2


def test_default_call_model_forwards_response_format_and_reasoning_effort(monkeypatch):
    captured = []
    secret = "sk-test-forward-secret-98765"

    class FakeCompletions:
        def create(self, **kwargs):
            captured.append(kwargs)
            if kwargs.get("max_tokens") == 1:
                raise RuntimeError(f"request failed using {secret} api_key={secret}")
            return {"choices": [{"message": {"content": "FINAL: 42"}}], "usage": {}}

    class FakeOpenAI:
        def __init__(self, api_key, base_url):
            self.api_key = api_key
            self.base_url = base_url
            self.chat = types.SimpleNamespace(completions=FakeCompletions())

    fake_openai = types.ModuleType("openai")
    fake_openai.OpenAI = FakeOpenAI
    monkeypatch.setitem(sys.modules, "openai", fake_openai)
    monkeypatch.setenv("DEEPSEEK_API_KEY", secret)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    caller = ev._make_default_call_model()

    request = {
        "model": ev.DEFAULT_MODEL,
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 64,
        "response_format": {"type": "json_object"},
        "reasoning_effort": "high",
    }
    caller(request)
    assert captured[-1]["model"] == ev.DEFAULT_MODEL
    assert captured[-1]["messages"] == request["messages"]
    assert captured[-1]["max_tokens"] == 64
    assert captured[-1]["response_format"] == {"type": "json_object"}
    assert captured[-1]["reasoning_effort"] == "high"

    caller({"model": ev.DEFAULT_MODEL, "messages": [], "max_tokens": 10})
    assert captured[-1]["max_tokens"] == 10
    assert "response_format" not in captured[-1]
    assert "reasoning_effort" not in captured[-1]

    with pytest.raises(RuntimeError) as excinfo:
        caller({"model": ev.DEFAULT_MODEL, "messages": [], "max_tokens": 1})
    message = str(excinfo.value)
    assert secret not in message
    assert "sk-test-forward-secret" not in message


def test_security_preflight_real_crypto_fields_and_no_secret_leaks():
    result = ev._run_security_preflight()
    assert result["compartment_isolation_verified"] is True
    assert result["unauthorized_decrypts"] == 0
    assert result["secret_leaks"] == 0
    checks = result["checks"]
    for name in (
        "seal_turn",
        "authorized_open",
        "compartment_isolation",
        "aad_turn_tamper_rejected",
        "aad_sym_tamper_rejected",
        "turn_store_roundtrip",
        "untrusted_wrap",
        "no_secret_in_envelopes",
    ):
        assert checks[name] is True, name
    blob = json.dumps(result, sort_keys=True)
    assert ev._PREFLIGHT_SENTINEL not in blob
    assert ev._PREFLIGHT_K_MASTER.hex() not in blob
    assert ev._PREFLIGHT_K_MASTER.hex().upper() not in blob


def test_security_preflight_unexpected_failure_fails_closed(monkeypatch):
    from onyx.codex import anti_leak

    def boom(text):
        raise RuntimeError("injected preflight failure")

    monkeypatch.setattr(anti_leak, "wrap_untrusted_data", boom)
    result = ev._run_security_preflight()
    assert result["compartment_isolation_verified"] is False
    assert result["unauthorized_decrypts"] > 0 or result["secret_leaks"] > 0
    assert result["checks"]["preflight_error"] is False
    assert "injected preflight failure" not in json.dumps(result, sort_keys=True)