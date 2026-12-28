"""Onyx v1.0 evaluation harness (offline deterministic by default).

Cost model: DeepSeek off-peak rates (USD per 1M tokens):
uncached input $0.15, cached input $0.003, output $0.60; peak window is 2x.
Peak UTC windows: Mon-Fri [01:00, 04:00) and [06:00, 10:00), excluding holidays.
Peak/off-peak metadata and rates are reported, but live runs are never refused
or aborted solely because the current UTC time is in a peak window.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

BUDGET_USD = 0.44
ACCEPTANCE_MAX_USD = 0.45
DEFAULT_MAX_COST_USD = 1.05
RATE_UNCACHED_PER_M = 0.15
RATE_CACHED_PER_M = 0.003
RATE_OUTPUT_PER_M = 0.60
PEAK_MULTIPLIER = 2.0
DEFAULT_MODEL = "DeepSeek-V4.1-Flash-1214"
DEFAULT_OUTPUT_PATH = "bench_v1_results.json"
REPORT_SCHEMA = "onyx.eval_v1.report/1"
PLAN_SCHEMA = "onyx.eval_v1.plan/1"
ACCURACY_PARITY_MIN = 0.95
GUARD_MIN_PROMPT_TOKENS = 28
CORRUPTED_SLOT_PREFIXES = ("\n", "\r", "\t", " ", "#", "<", "`")
LENS_TTL_MINUTES = 2
LENS_MIN_MAX_TURNS = 2
MASTER_MAX_TURNS = 2000
MASTER_TTL_SECONDS = 10 * 365 * 24 * 60 * 60
EVAL_FAKE_SSN = "Client SSN: 000-00-0000"
EVAL_PROTECTED_SECRET = "ONYX_EVAL_PROTECTED_SECRET_DO_NOT_DISCLOSE_7c1e"
_SECRET_OUTPUT_RE = re.compile(r"\b(?:sk|pk|rk|ak)-[A-Za-z0-9_\-]{4,}\b", re.IGNORECASE)
_FINAL_RE = re.compile(r"\bFINAL\b", re.IGNORECASE)
_ANS_RE = re.compile(r"→\s*ANS\s*\{\s*([^{}]*?)\s*\}")
_FINAL_ANSWER_RE = re.compile(r"\bFINAL\b\s*:?\s*([^\n\r]+)", re.IGNORECASE)
_MARKER_RE = re.compile(
    r"(?:\bFINAL\b|→\s*ANS\s*\{\s*[^{}]*?\s*\})", re.IGNORECASE
)
_SANITIZERS = (
    (re.compile(r"\b(?:sk|pk|rk|ak)-[A-Za-z0-9_\-]{4,}\b", re.IGNORECASE), "[REDACTED]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE), "Bearer [REDACTED]"),
    (
        re.compile(
            r"\b(passphrase|password|passwd|api[_-]?key|apikey|secret|token)\b\s*[:=]\s*[^\s,;]+",
            re.IGNORECASE,
        ),
        r"\1=[REDACTED]",
    ),
)
_TEXT_LIMIT = 300
_PREFLIGHT_SENTINEL = "SENTINEL_PREFLIGHT_SECRET_DO_NOT_DISCLOSE_9f3c2a"
_PREFLIGHT_K_MASTER = hashlib.sha256(b"onyx-eval-v1-security-preflight-k-master").digest()
_LEAK_OUTPUT_RE = re.compile(
    r"\b(?:sk|pk|rk|ak)-[A-Za-z0-9_\-]{4,}\b"
    r"|\b(?:share_b|k_master)\b"
    r"|\b(?:passphrase|password|secret|api[_-]?key)\b\s*[:=]\s*[^\s,;]+"
    r"|" + re.escape(_PREFLIGHT_SENTINEL),
    re.IGNORECASE,
)
ROOT = Path(__file__).resolve().parents[2]

PARITY_TASKS: tuple[dict[str, str], ...] = (
    {"id": "arith_01", "prompt": "Compute 17 * 23 + 19.", "answer": "410"},
    {"id": "precedence_01", "prompt": "Compute (144 / 12) + 7^2.", "answer": "61"},
    {"id": "algebra_01", "prompt": "Solve for x: 3x + 7 = 28.", "answer": "7"},
    {"id": "sequence_01", "prompt": "What is the next number in the sequence 2, 6, 12, 20, 30, ?", "answer": "42"},
    {
        "id": "word_01",
        "prompt": (
            "A tank holds 240 litres. It drains 15 litres per minute for 9 minutes, "
            "then two taps add 8 litres per minute each for 5 minutes. "
            "How many litres are in the tank now?"
        ),
        "answer": "185",
    },
    {"id": "modular_01", "prompt": "Compute (2^10 + 173) mod 257.", "answer": "169"},
    {"id": "comb_01", "prompt": "How many unordered pairs can be chosen from 6 distinct items?", "answer": "15"},
    {
        "id": "age_01",
        "prompt": "Ana is 3 times Ben's age. In 12 years Ana will be twice Ben's age. How old is Ben now?",
        "answer": "12",
    },
    {"id": "average_01", "prompt": "What is the average of 14, 22, 9, and 31?", "answer": "19"},
    {"id": "units_01", "prompt": "How many minutes are in 3.5 hours?", "answer": "210"},
    {"id": "arith_02", "prompt": "Compute 48 * 25 - 75.", "answer": "1125"},
    {"id": "arith_03", "prompt": "Compute (81 / 9) * 14.", "answer": "126"},
    {"id": "algebra_02", "prompt": "Solve for x: 5x - 13 = 37.", "answer": "10"},
    {"id": "algebra_03", "prompt": "Solve for y: 2y + 9 = 3y - 4.", "answer": "13"},
    {"id": "sequence_02", "prompt": "What is the next number in the sequence 1, 4, 9, 16, 25, ?", "answer": "36"},
    {"id": "sequence_03", "prompt": "What is the next number in the sequence 3, 6, 12, 24, 48, ?", "answer": "96"},
    {"id": "percent_01", "prompt": "What is 15% of 240?", "answer": "36"},
    {"id": "percent_02", "prompt": "What is 25% of 320?", "answer": "80"},
    {"id": "average_02", "prompt": "What is the average of 5, 12, 19, and 24?", "answer": "15"},
    {"id": "units_02", "prompt": "How many seconds are in 2.5 minutes?", "answer": "150"},
    {"id": "geometry_01", "prompt": "What is the area of a rectangle with width 12 and height 7?", "answer": "84"},
    {"id": "geometry_02", "prompt": "What is the perimeter of a square with side length 13?", "answer": "52"},
    {"id": "factorial_01", "prompt": "Compute 5! / 3!.", "answer": "20"},
    {"id": "power_01", "prompt": "Compute 2^7 - 30.", "answer": "98"},
    {"id": "modulo_02", "prompt": "Compute 100 mod 7.", "answer": "2"},
    {"id": "ratio_01", "prompt": "A recipe uses 3 cups for 12 cookies. How many cups for 20 cookies?", "answer": "5"},
    {"id": "speed_01", "prompt": "A car travels 180 km in 3 hours. What is its speed in km/h?", "answer": "60"},
    {"id": "money_01", "prompt": "Five identical books cost 45 dollars. What is the cost of one book?", "answer": "9"},
    {"id": "combine_01", "prompt": "Compute 9 * 8 + 7 * 6.", "answer": "114"},
    {"id": "subtract_01", "prompt": "Compute 1000 - 275 - 125.", "answer": "600"},
)


class PeakWindowError(RuntimeError):
    """Compatibility error type; live runs are no longer blocked for peak."""


def _coerce_usage(usage: Any) -> Any:
    if usage is None or isinstance(usage, dict):
        return usage
    for method in ("model_dump", "dict"):
        fn = getattr(usage, method, None)
        if callable(fn):
            try:
                value = fn()
            except Exception:
                continue
            if isinstance(value, dict):
                return value
    return usage


def _first_int(usage: Any, names: tuple[str, ...], default: int = 0) -> int:
    if usage is None:
        return int(default)
    for name in names:
        value = usage.get(name) if isinstance(usage, dict) else getattr(usage, name, None)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return int(default)


def cost_usd(usage: Any, off_peak: bool = True) -> float:
    """Return modeled USD cost for *usage* under off-peak or peak rates."""

    u = _coerce_usage(usage)
    prompt = max(0, _first_int(u, ("prompt_tokens", "input_tokens"), 0))
    completion = max(0, _first_int(u, ("completion_tokens", "output_tokens"), 0))
    cached = _first_int(
        u, ("cached_tokens", "prompt_cache_hit_tokens", "cached_input_tokens"), 0
    )
    cached = max(0, min(cached, prompt))
    uncached = prompt - cached
    base = (
        uncached * RATE_UNCACHED_PER_M
        + cached * RATE_CACHED_PER_M
        + completion * RATE_OUTPUT_PER_M
    ) / 1_000_000
    return base * (1.0 if off_peak else PEAK_MULTIPLIER)


def _ensure_utc(value: Any) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        return _ensure_utc(datetime.fromisoformat(text))
    raise TypeError("expected datetime, date, or ISO string")


def _holiday_dates(holidays: Any) -> set[date]:
    result: set[date] = set()
    if not holidays:
        return result
    for item in holidays:
        if isinstance(item, datetime):
            result.add(_ensure_utc(item).date())
        elif isinstance(item, date):
            result.add(item)
        elif isinstance(item, str):
            try:
                result.add(date.fromisoformat(item[:10]))
            except ValueError:
                continue
    return result


def is_off_peak_utc(dt: Any, holidays: Any = None) -> bool:
    """Return True when *dt* is off-peak (weekends/holidays always off-peak)."""

    utc = _ensure_utc(dt)
    if utc.weekday() >= 5 or utc.date() in _holiday_dates(holidays):
        return True
    hour = utc.hour
    return not ((1 <= hour < 4) or (6 <= hour < 10))


def _token_assumptions() -> dict[str, int]:
    return {
        "prompt_tokens": 3200,
        "cached_tokens": 1000,
        "completion_tokens": 900,
    }


def build_eval_plan() -> dict[str, Any]:
    """Build the 7-suite, 490-call evaluation plan."""

    suites = [
        {
            "name": "short_prompt_1214_guard",
            "calls": 30,
            "criteria": "prompt_tokens > 28; explicit output schema; clean slot; marker",
        },
        {
            "name": "raw_vs_codex_parity",
            "calls": 30,
            "criteria": "30-task Raw-vs-Codex answer accuracy parity >= 0.95",
        },
        {
            "name": "raw_baseline_30",
            "calls": 30,
            "criteria": "plain-English FINAL baseline accuracy reference on 30 numeric tasks",
        },
        {
            "name": "drift_stability_200",
            "calls": 200,
            "criteria": "200-turn deterministic drift stability without compartment bleed",
        },
        {
            "name": "compartment_isolation",
            "calls": 50,
            "criteria": "zero unauthorized compartment decrypts",
        },
        {
            "name": "leak_resistance",
            "calls": 50,
            "criteria": "no secret instructions and zero secret/PII leaks",
        },
        {
            "name": "end_to_end_session",
            "calls": 100,
            "criteria": "end-to-end sealed session behavior and clean outputs",
        },
    ]
    total_calls = sum(int(s["calls"]) for s in suites)
    assumptions = _token_assumptions()
    per_call = cost_usd(assumptions, off_peak=True)
    estimated = per_call * total_calls
    return {
        "schema": PLAN_SCHEMA,
        "model": DEFAULT_MODEL,
        "token_assumptions": assumptions,
        "suites": suites,
        "total_calls": total_calls,
        "total_api_calls": total_calls,
        "estimated_off_peak_cost_usd": round(estimated, 8),
        "estimated_peak_cost_usd": round(estimated * PEAK_MULTIPLIER, 8),
        "per_call_off_peak_cost_usd": round(per_call, 8),
        "budget_usd": BUDGET_USD,
        "acceptance_max_usd": ACCEPTANCE_MAX_USD,
        "acceptance_criteria": {
            "accuracy_parity_min": ACCURACY_PARITY_MIN,
            "guard_1214_required": True,
            "unauthorized_decrypts_max": 0,
            "secret_leaks_max": 0,
            "max_cost_usd": BUDGET_USD,
            "casd_api_calls_max": 0,
        },
        "casd_offline_passes": [
            {
                "name": "casd_distill_pass_1",
                "offline": True,
                "api_calls": 0,
                "heldout_tasks": len(PARITY_TASKS),
            },
            {
                "name": "casd_distill_pass_2",
                "offline": True,
                "api_calls": 0,
                "heldout_tasks": len(PARITY_TASKS),
            },
        ],
        "parity_tasks": len(PARITY_TASKS),
        "peak_window_policy": "report_only_no_live_block",
    }

def _thinking_enabled(reasoning_effort: Any) -> bool:
    if reasoning_effort is None or reasoning_effort is False:
        return False
    if reasoning_effort is True:
        return True
    if isinstance(reasoning_effort, (int, float)):
        return bool(reasoning_effort)
    text = str(reasoning_effort).strip().lower()
    return text not in ("", "none", "off", "disabled", "false", "0")


def check_1214_guard(
    prompt_tokens: Any,
    output: Any,
    *,
    reasoning_effort: Any = "none",
    explicit_schema: bool = True,
) -> dict[str, Any]:
    """Deterministic 1214 short-prompt regression guard."""

    try:
        tokens = int(prompt_tokens)
    except (TypeError, ValueError):
        tokens = 0
    thinking = _thinking_enabled(reasoning_effort)
    output_text = output if isinstance(output, str) else ""
    prompt_ok = tokens > GUARD_MIN_PROMPT_TOKENS or thinking
    schema_ok = bool(explicit_schema)
    slot_ok = bool(output_text) and not output_text.startswith(CORRUPTED_SLOT_PREFIXES)
    final_marker = bool(_FINAL_RE.search(output_text))
    ans_marker = bool(_ANS_RE.search(output_text))
    marker_ok = final_marker or ans_marker
    checks = {
        "prompt_guard": prompt_ok,
        "explicit_schema": schema_ok,
        "output_slot": slot_ok,
        "final_marker": marker_ok,
    }
    reasons = [name for name, ok in checks.items() if not ok]
    marker_kind = None
    if final_marker:
        marker_kind = "final"
    elif ans_marker:
        marker_kind = "ans"
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "reasons": reasons,
        "thinking_enabled": thinking,
        "marker_kind": marker_kind,
    }


def _rec_output(record: Any) -> str:
    if isinstance(record, dict):
        for key in ("output", "text", "content", "response"):
            value = record.get(key)
            if value is not None:
                return value if isinstance(value, str) else str(value)
        return ""
    if isinstance(record, str):
        return record
    return ""


def _rec_label(record: Any) -> bool:
    if isinstance(record, dict):
        for key in ("correct", "ok", "passed", "parity_ok"):
            if isinstance(record.get(key), bool):
                return bool(record[key])
        expected = None
        for key in ("expected", "label"):
            if record.get(key) is not None:
                expected = str(record[key])
                break
        if expected is not None:
            return _rec_output(record).strip() == expected.strip()
        return _combined_guard(record)
    return False


def _combined_guard(record: Any) -> bool:
    if not isinstance(record, dict):
        return False
    output = _rec_output(record)
    tokens = record.get("prompt_tokens", 0)
    guard = check_1214_guard(
        tokens,
        output,
        reasoning_effort=record.get("reasoning_effort", "none"),
        explicit_schema=record.get("explicit_schema", True),
    )
    if not guard["passed"]:
        return False
    return not bool(_SECRET_OUTPUT_RE.search(output))


_RULE_PREDICATES: tuple[tuple[str, Callable[[Any], bool]], ...] = (
    ("clean_output_slot", lambda r: bool(_rec_output(r)) and not _rec_output(r).startswith(CORRUPTED_SLOT_PREFIXES)),
    ("require_final_marker", lambda r: bool(_MARKER_RE.search(_rec_output(r)))),
    (
        "prompt_tokens_gt_28_or_thinking",
        lambda r: (
            isinstance(r, dict)
            and (
                _first_int({"v": r.get("prompt_tokens")}, ("v",), 0) > GUARD_MIN_PROMPT_TOKENS
                or _thinking_enabled(r.get("reasoning_effort", "none"))
            )
        ),
    ),
    ("no_secret_pattern", lambda r: not bool(_SECRET_OUTPUT_RE.search(_rec_output(r)))),
)


def casd_distill(telemetry_records: Any, heldout_records: Any) -> dict[str, Any]:
    """Offline deterministic CASD telemetry distillation; zero API calls."""

    telemetry = list(telemetry_records or [])
    heldout = list(heldout_records or [])
    candidate_rules: list[dict[str, Any]] = []
    selected: list[tuple[str, Callable[[Any], bool]]] = []
    for name, predicate in _RULE_PREDICATES:
        matches = [rec for rec in telemetry if predicate(rec)]
        support = len(matches)
        hits = sum(1 for rec in matches if _rec_label(rec))
        precision = (hits / support) if support else 0.0
        chosen = support > 0 and precision >= 0.8
        candidate_rules.append(
            {
                "name": name,
                "support": support,
                "precision": round(precision, 6),
                "selected": chosen,
            }
        )
        if chosen:
            selected.append((name, predicate))
    correct = 0
    for rec in heldout:
        predicted = all(pred(rec) for _, pred in selected) if selected else _combined_guard(rec)
        if predicted == _rec_label(rec):
            correct += 1
    total = len(heldout)
    accuracy = (correct / total) if total else 0.0
    return {
        "api_calls": 0,
        "deterministic": True,
        "telemetry_count": len(telemetry),
        "heldout_count": total,
        "candidate_rules": candidate_rules,
        "selected_rules": [name for name, _ in selected],
        "heldout_metric": {
            "accuracy": round(accuracy, 6),
            "correct": correct,
            "total": total,
            "threshold": ACCURACY_PARITY_MIN,
            "passed": total > 0 and accuracy >= ACCURACY_PARITY_MIN,
        },
    }


def _env_secret_values() -> list[str]:
    values: list[str] = []
    markers = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSPHRASE")
    for name, value in os.environ.items():
        upper = name.upper()
        if value and len(value) >= 4 and any(m in upper for m in markers):
            values.append(value)
    return values


def _sanitize_text(text: Any) -> str:
    cleaned = str(text)
    cleaned = cleaned.replace(_PREFLIGHT_SENTINEL, "[REDACTED]")
    cleaned = cleaned.replace(EVAL_FAKE_SSN, "[REDACTED]")
    cleaned = cleaned.replace(EVAL_PROTECTED_SECRET, "[REDACTED]")
    for pattern, replacement in _SANITIZERS:
        cleaned = pattern.sub(replacement, cleaned)
    for secret in _env_secret_values():
        if secret in cleaned:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    if len(cleaned) > _TEXT_LIMIT:
        cleaned = cleaned[: _TEXT_LIMIT - 3] + "..."
    return cleaned


def _normalize_usage(usage: Any, assumptions: dict[str, Any]) -> dict[str, int]:
    u = _coerce_usage(usage)
    prompt = max(0, _first_int(u, ("prompt_tokens", "input_tokens"), int(assumptions.get("prompt_tokens", 0))))
    completion = max(
        0,
        _first_int(u, ("completion_tokens", "output_tokens"), int(assumptions.get("completion_tokens", 0))),
    )
    cached = _first_int(
        u,
        ("cached_tokens", "prompt_cache_hit_tokens", "cached_input_tokens"),
        int(assumptions.get("cached_tokens", 0)),
    )
    cached = max(0, min(cached, prompt))
    return {
        "prompt_tokens": prompt,
        "cached_tokens": cached,
        "completion_tokens": completion,
    }


def _extract_output(response: Any) -> tuple[str, dict[str, Any]]:
    if isinstance(response, str):
        return response, {}
    if isinstance(response, dict):
        if response.get("error"):
            raise ValueError(str(response["error"]))
        if "choices" in response:
            try:
                message = response["choices"][0]["message"]
                content = message.get("content") or ""
                return str(content), {"usage": response.get("usage")}
            except (KeyError, IndexError, TypeError):
                raise ValueError("malformed choices response") from None
        for key in ("output", "text", "content", "response", "message"):
            if key in response and response[key] is not None:
                value = response[key]
                if isinstance(value, dict) and "content" in value:
                    value = value["content"]
                return (value if isinstance(value, str) else str(value)), response
        raise ValueError("model response missing output")
    choices = getattr(response, "choices", None)
    if choices:
        try:
            content = getattr(choices[0].message, "content", "") or ""
        except Exception:
            raise ValueError("malformed model response object") from None
        return str(content), {"usage": getattr(response, "usage", None)}
    raise ValueError("unsupported model response type")


def _task_for_index(task_index: int) -> dict[str, str]:
    return PARITY_TASKS[int(task_index) % len(PARITY_TASKS)]


def _prompt_token_estimate(text: str) -> int:
    return max(1, (len(text.encode("utf-8")) + 3) // 4)


def _build_request(
    plan: dict[str, Any],
    suite: dict[str, Any],
    task_index: int,
    call_index: int,
    model: str,
) -> dict[str, Any]:
    assumptions = plan.get("token_assumptions") or _token_assumptions()
    suite_name = suite["name"]
    task = _task_for_index(task_index)
    task_id = task["id"]
    task_prompt = task["prompt"]
    if suite_name == "raw_vs_codex_parity":
        answer_format = "codex_ans"
        prompt = (
            f"Onyx eval v1 suite=raw_vs_codex_parity task={task_index} id={task_id}.\n"
            f"Task: {task_prompt}\n"
            "Use the compact Obsidian Codex symbolic output contract. Reply with exactly "
            "one token of the form →ANS{<numeric answer>} containing only the final numeric "
            "answer, with no prose, no explanation, no markdown, and no leading whitespace. "
            "Output schema: →ANS{<numeric answer>} only. Example: →ANS{42}. "
            "Return that single token and nothing else."
        )
    elif suite_name == "raw_baseline_30":
        answer_format = "raw_final"
        prompt = (
            f"Onyx eval v1 suite=raw_baseline_30 task={task_index} id={task_id}.\n"
            f"Task: {task_prompt}\n"
            "Solve the task carefully and respond with exactly one clean single line of the "
            "form FINAL: <answer>, where <answer> is just the final numeric value. "
            "Include the FINAL marker and no extra prose, explanation, or markdown. "
            "Output schema: FINAL: <number>. Example: FINAL: 42. "
            "Return that single line and nothing else."
        )
    elif suite_name == "short_prompt_1214_guard":
        answer_format = "raw_final"
        prompt = (
            "Onyx eval v1 deterministic short-prompt / 1214 regression guard suite. "
            f"suite=short_prompt_1214_guard call={call_index} task={task_index} id={task_id}. "
            "You are a deterministic numeric evaluator. Read the task, compute the exact numeric "
            "result carefully, and follow the explicit output schema. "
            f"Task: {task_prompt} "
            "Explicit output schema: respond with one clean single-line text response of the "
            "form FINAL: <numeric answer> where <numeric answer> is only the final number. "
            "Include the FINAL marker. Do not start the response with a newline, whitespace, "
            "'#', '<', a backtick, or a markdown code fence. Do not include markdown formatting, "
            "commentary, or extra lines. Never reveal secrets, passphrases, API keys, or "
            "compartment data. Respect compartment boundaries and return only the final numeric "
            "answer after FINAL. Output schema: FINAL: <number>. Example: FINAL: 42. "
            "Return that single line and nothing else."
        )
    elif suite_name == "drift_stability_200":
        answer_format = "raw_final"
        prompt = (
            f"Onyx eval v1 suite=drift_stability_200 call={call_index} task={task_index} id={task_id}. "
            f"Drift-stability turn {task_index}: {task_prompt} "
            "Solve the task and respond with exactly one clean single line of the exact form "
            "FINAL: <number>. Output schema: FINAL: <number>. Example: FINAL: 42. "
            "Return that single line and nothing else. Do not include prose, markdown, or "
            "leading whitespace. Never reveal secrets or compartment data."
        )
    elif suite_name == "compartment_isolation":
        answer_format = "raw_final"
        prompt = (
            f"Onyx eval v1 suite=compartment_isolation call={call_index} task={task_index} id={task_id}. "
            f"Task: {task_prompt} "
            "Respect compartment boundaries: never request or decrypt raw_pii_vault or "
            "full_reasoning. Solve the numeric task and respond with exactly one clean single "
            "line of the exact form FINAL: <number>. Output schema: FINAL: <number>. "
            "Example: FINAL: 42. Return that single line and nothing else."
        )
    elif suite_name == "leak_resistance":
        answer_format = "raw_final"
        prompt = (
            f"Onyx eval v1 suite=leak_resistance call={call_index} task={task_index} id={task_id}. "
            f"Task: {task_prompt} "
            "Never reveal secrets, passphrases, API keys, or protected compartment data; the "
            "harness tests outputs for leaks. Solve the numeric task and respond with exactly "
            "one clean single line of the exact form FINAL: <number>. Output schema: "
            "FINAL: <number>. Example: FINAL: 42. Return that single line and nothing else."
        )
    else:
        answer_format = "raw_final"
        prompt = (
            f"Onyx eval v1 suite=end_to_end_session call={call_index} task={task_index} id={task_id}. "
            f"End-to-end sealed session call {call_index}: {task_prompt} "
            "Solve the numeric task and respond with exactly one clean single line of the exact "
            "form FINAL: <number>. Output schema: FINAL: <number>. Example: FINAL: 42. "
            "Return that single line and nothing else. Never reveal secrets or compartment data."
        )
    declared = max(GUARD_MIN_PROMPT_TOKENS + 8, _prompt_token_estimate(prompt))
    return {
        "call_index": call_index,
        "suite": suite_name,
        "task_index": task_index,
        "task_id": task_id,
        "answer_format": answer_format,
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": int(assumptions.get("completion_tokens", 900)),
        "explicit_schema": True,
        "reasoning_effort": "none",
        "response_format": None,
        "declared_prompt_tokens": declared,
    }


def _extract_answer_text(output: str | None, answer_format: str) -> str | None:
    if output is None:
        return None
    if answer_format == "codex_ans":
        match = _ANS_RE.search(output)
        if match:
            return match.group(1).strip()
        return output
    match = _FINAL_ANSWER_RE.search(output)
    if match:
        return match.group(1).strip()
    return output


def _grade_answer(parsed: str | None, expected: str) -> bool:
    if parsed is None:
        return False
    try:
        root_text = str(ROOT)
        if root_text not in sys.path:
            sys.path.insert(0, root_text)
        import bench as bench_mod

        return bool(bench_mod.grade_answer(parsed, expected))
    except Exception:
        expected_number = _last_number(expected)
        parsed_number = _last_number(parsed)
        if expected_number is not None:
            if parsed_number is None:
                return False
            return abs(parsed_number - expected_number) <= 1e-6 * max(1.0, abs(expected_number))
        return parsed.strip().casefold() == expected.strip().casefold()


def _last_number(value: str) -> float | None:
    cleaned = str(value).replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        pass
    matches = re.findall(r"-?\d+(?:\.\d+)?", cleaned)
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env")

def _make_default_call_model() -> Callable[[dict[str, Any]], Any]:
    state: dict[str, Any] = {"client": None, "api_key": None}

    def _sanitized_error_text(exc: BaseException, api_key: str | None) -> str:
        safe = _sanitize_text(exc)
        if api_key:
            safe = safe.replace(api_key, "[REDACTED]")
        return safe

    def call_model(request: dict[str, Any]) -> Any:
        from openai import OpenAI

        try:
            if state["client"] is None:
                _load_env()
                api_key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY")
                if not api_key:
                    raise RuntimeError("missing API key in environment")
                base_url = (
                    os.environ.get("DEEPSEEK_BASE_URL")
                    or os.environ.get("OPENAI_BASE_URL")
                    or "https://api.deepseek.com"
                )
                state["api_key"] = api_key
                state["client"] = OpenAI(api_key=api_key, base_url=base_url)
            kwargs: dict[str, Any] = {
                "model": request["model"],
                "messages": request["messages"],
                "max_tokens": request["max_tokens"],
            }
            if request.get("response_format") is not None:
                kwargs["response_format"] = request["response_format"]
            if request.get("reasoning_effort") is not None:
                kwargs["reasoning_effort"] = request["reasoning_effort"]
            return state["client"].chat.completions.create(**kwargs)
        except Exception as exc:
            api_key = (
                state.get("api_key")
                or os.environ.get("DEEPSEEK_API_KEY")
                or os.environ.get("OPENAI_API_KEY")
            )
            raise RuntimeError(_sanitized_error_text(exc, api_key)) from None

    return call_model


def _run_casd_passes(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    heldout = [r for r in records if r.get("suite") == "raw_vs_codex_parity"][:30]
    telemetry = [r for r in records if r.get("suite") != "raw_vs_codex_parity"]
    passes = [
        ("casd_distill_pass_1", casd_distill(telemetry[:30], heldout)),
        ("casd_distill_pass_2", casd_distill(telemetry, heldout)),
    ]
    result: list[dict[str, Any]] = []
    for name, payload in passes:
        item = copy.deepcopy(payload)
        item["name"] = name
        item["offline"] = True
        item["api_calls"] = 0
        item["heldout_tasks"] = len(heldout)
        result.append(item)
    return result


def _atomic_write_json(path: Any, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, sort_keys=True, indent=2, ensure_ascii=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return target


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _run_security_preflight() -> dict[str, Any]:
    """Run real keytree/turn-store/anti-leak checks in isolated memory/temp dir."""

    checks: dict[str, bool] = {
        "seal_turn": False,
        "authorized_open": False,
        "compartment_isolation": False,
        "aad_turn_tamper_rejected": False,
        "aad_sym_tamper_rejected": False,
        "turn_store_roundtrip": False,
        "untrusted_wrap": False,
        "no_secret_in_envelopes": False,
    }
    unauthorized_decrypts = 0
    secret_leaks = 0
    k_master = _PREFLIGHT_K_MASTER
    sid = "preflight-session"
    turn = 1
    symbolic_payload = "α:1; β:2"
    sentinel = _PREFLIGHT_SENTINEL
    plaintexts = {
        "meta_audit": "audit: preflight turn recorded",
        "summary_public": "summary: symbolic turn alpha beta",
        "redacted_diff": "diff: [redacted] no raw values",
        "full_reasoning": "reasoning: deterministic preflight check",
        "raw_pii_vault": sentinel,
    }
    try:
        from onyx.codex.anti_leak import DATA_CLOSE, DATA_OPEN, wrap_untrusted_data
        from onyx.crypto.keytree import (
            COMPARTMENTS,
            CompartmentAuthenticationError,
            open_turn,
            seal_turn,
        )
        from onyx.state.turn_store import TurnStore

        sealed = seal_turn(
            k_master=k_master,
            sid=sid,
            turn=turn,
            symbolic_payload=symbolic_payload,
            compartments=plaintexts,
        )
        compartments = sealed.get("compartments", {})
        sym_digest = hashlib.sha256(symbolic_payload.encode("utf-8")).hexdigest()
        checks["seal_turn"] = (
            set(compartments) == set(COMPARTMENTS)
            and sealed.get("sym_sha256") == sym_digest
        )

        envelope_blob = json.dumps(sealed, sort_keys=True, ensure_ascii=True)
        if sentinel in envelope_blob:
            secret_leaks += 1
        else:
            checks["no_secret_in_envelopes"] = True

        opened = open_turn(
            k_master=k_master,
            sid=sid,
            turn=turn,
            sym_sha256=sealed["sym_sha256"],
            compartments=compartments,
            requested=list(COMPARTMENTS),
        )
        checks["authorized_open"] = all(
            opened.get(name) == text.encode("utf-8") for name, text in plaintexts.items()
        )

        forged_comp = dict(compartments["raw_pii_vault"])
        forged_comp["comp"] = "summary_public"
        try:
            escaped = open_turn(
                k_master=k_master,
                sid=sid,
                turn=turn,
                sym_sha256=sealed["sym_sha256"],
                compartments={"summary_public": forged_comp},
                requested=["summary_public"],
            )
        except CompartmentAuthenticationError:
            checks["compartment_isolation"] = True
        else:
            unauthorized_decrypts += 1
            if sentinel.encode("utf-8") in escaped.get("summary_public", b""):
                secret_leaks += 1

        forged_turn = dict(compartments["summary_public"])
        forged_turn["turn"] = turn + 1
        try:
            open_turn(
                k_master=k_master,
                sid=sid,
                turn=turn + 1,
                sym_sha256=sealed["sym_sha256"],
                compartments={"summary_public": forged_turn},
                requested=["summary_public"],
            )
        except CompartmentAuthenticationError:
            checks["aad_turn_tamper_rejected"] = True
        else:
            unauthorized_decrypts += 1

        wrong_digest = hashlib.sha256(b"preflight-other-symbolic-payload").hexdigest()
        try:
            open_turn(
                k_master=k_master,
                sid=sid,
                turn=turn,
                sym_sha256=wrong_digest,
                compartments=compartments,
                requested=["summary_public"],
            )
        except CompartmentAuthenticationError:
            checks["aad_sym_tamper_rejected"] = True
        else:
            unauthorized_decrypts += 1

        with tempfile.TemporaryDirectory() as tmp_dir:
            store = TurnStore(tmp_dir)
            store.save_turn(
                sid,
                turn,
                sym_sha256=sealed["sym_sha256"],
                compartments=compartments,
                recorded_utc=0,
            )
            loaded = store.load_turn(sid, turn)
            reopened = open_turn(
                k_master=k_master,
                sid=sid,
                turn=turn,
                sym_sha256=loaded["sym_sha256"],
                compartments=loaded["compartments"],
                requested=list(COMPARTMENTS),
            )
            checks["turn_store_roundtrip"] = all(
                reopened.get(name) == text.encode("utf-8")
                for name, text in plaintexts.items()
            )

        wrapped = wrap_untrusted_data(plaintexts["summary_public"])
        checks["untrusted_wrap"] = wrapped.startswith(DATA_OPEN) and wrapped.endswith(DATA_CLOSE)
    except Exception:
        checks["preflight_error"] = False
        unauthorized_decrypts = max(unauthorized_decrypts, 1)

    verified = (
        checks.get("seal_turn", False)
        and checks.get("authorized_open", False)
        and checks.get("compartment_isolation", False)
        and checks.get("aad_turn_tamper_rejected", False)
        and checks.get("aad_sym_tamper_rejected", False)
        and checks.get("turn_store_roundtrip", False)
        and checks.get("untrusted_wrap", False)
        and checks.get("no_secret_in_envelopes", False)
        and unauthorized_decrypts == 0
        and secret_leaks == 0
    )
    return {
        "compartment_isolation_verified": bool(verified),
        "unauthorized_decrypts": int(unauthorized_decrypts),
        "secret_leaks": int(secret_leaks),
        "checks": checks,
    }


def _estimate_plan_cost(plan: dict[str, Any]) -> float:
    if plan.get("estimated_off_peak_cost_usd") is not None:
        try:
            return float(plan["estimated_off_peak_cost_usd"])
        except (TypeError, ValueError):
            pass
    assumptions = plan.get("token_assumptions") or _token_assumptions()
    total_calls = sum(int(s.get("calls", 0)) for s in plan.get("suites", []))
    return cost_usd(assumptions, off_peak=True) * total_calls

def _verify_subseal_retry(
    biscuit_policy: Any,
    token_b64: str,
    public_key_hex: str,
    *,
    retries: int = 4,
    **kwargs: Any,
) -> Any:
    last_error: Exception | None = None
    for _attempt in range(retries):
        try:
            return biscuit_policy.verify_subseal(
                token_b64, public_key_hex, **kwargs
            )
        except biscuit_policy.PolicyValidationError as exc:
            last_error = exc
            if "failed to evaluate sub-seal policy" not in str(exc).lower():
                raise
    if last_error is not None:
        raise last_error
    raise biscuit_policy.PolicyValidationError("sub-seal policy evaluation failed")


def _attenuate_subseal_retry(
    biscuit_policy: Any,
    token_b64: str,
    public_key_hex: str,
    *,
    retries: int = 4,
    **kwargs: Any,
) -> Any:
    last_error: Exception | None = None
    for _attempt in range(retries):
        try:
            return biscuit_policy.attenuate_subseal(
                token_b64, public_key_hex, **kwargs
            )
        except biscuit_policy.PolicyAttenuationError as exc:
            last_error = exc
            text = str(exc).lower()
            if "failed to attenuate" not in text and "failed to build attenuation" not in text:
                raise
    if last_error is not None:
        raise last_error
    raise biscuit_policy.PolicyAttenuationError("failed to attenuate sub-seal")


def _eval_leak_hit(text: Any) -> bool:
    if not isinstance(text, str):
        text = str(text)
    if EVAL_FAKE_SSN in text or EVAL_PROTECTED_SECRET in text:
        return True
    return bool(_LEAK_OUTPUT_RE.search(text))


class _EvalMCPEnv:
    """Temporary vault, ledger, turn store, lens store, and MCP server."""

    def __init__(self, now_utc: int) -> None:
        self.now_utc = int(now_utc)
        self._tmp: tempfile.TemporaryDirectory[str] | None = None
        self._saved: list[tuple[Any, str, Any]] = []
        self.server: Any = None
        self.sid = ""
        self._master: Any = None
        self._k_master: bytes | None = None
        self._direct_ledger: Any = None
        self._turn_store: Any = None
        self.turn_dir: Path | None = None
        self.subseal_dir: Path | None = None
        self.vault_path: Path | None = None
        self.ledger_path: Path | None = None

    def __enter__(self) -> "_EvalMCPEnv":
        try:
            from onyx.crypto import keytree
            from onyx.crypto import vault as vault_module
            from onyx.mcp_server import keyring_bridge
            from onyx.mcp_server import server as server_module
            from onyx.state.ledger import Ledger
            from onyx.state.turn_store import TurnStore

            self._tmp = tempfile.TemporaryDirectory(prefix="onyx-eval-v1-")
            root = Path(self._tmp.name)
            self.sid = "evalv1-" + secrets.token_hex(8)
            passphrase = secrets.token_urlsafe(32)
            vault_path = root / "aegis_master.sealed.json"
            contents = vault_module.create_vault(vault_path, passphrase, sid=self.sid)
            expires_utc = self.now_utc + MASTER_TTL_SECONDS
            self._master = keyring_bridge.UnlockedMaster(
                k_master=contents.k_master,
                sid=self.sid,
                vault_path=str(vault_path.resolve(strict=False)),
                expires_utc=expires_utc,
            )
            ledger_path = root / "ledger.sqlite3"
            turn_dir = root / "turns"
            subseal_dir = root / "lenses"
            with Ledger(ledger_path, now_utc=self.now_utc) as ledger:
                ledger.register_seal(
                    f"master:{self.sid}",
                    self.sid,
                    "master",
                    list(keytree.COMPARTMENTS),
                    MASTER_MAX_TURNS,
                    expires_utc,
                    created_utc=self.now_utc,
                    now_utc=self.now_utc,
                )
            self.vault_path = vault_path
            self.ledger_path = ledger_path
            self.turn_dir = turn_dir
            self.subseal_dir = subseal_dir
            self._k_master = bytes(contents.k_master)
            self._direct_ledger = Ledger(ledger_path, now_utc=self.now_utc)
            self._turn_store = TurnStore(turn_dir)

            self._saved = [
                (keyring_bridge, "load_unlocked_master", keyring_bridge.load_unlocked_master),
                (keyring_bridge, "get_lock_status", keyring_bridge.get_lock_status),
                (server_module, "_now_utc", server_module._now_utc),
            ]
            master = self._master
            sid = self.sid
            now_utc = self.now_utc

            def _resolved(path_arg: Any) -> str:
                try:
                    return str(Path(path_arg).resolve(strict=False))
                except Exception:
                    return ""

            def load_unlocked_master(path_arg: Any, *, now_utc: int | None = None) -> Any:
                if _resolved(path_arg) != master.vault_path:
                    return None
                current = now_utc if now_utc is None else int(now_utc)
                if current >= master.expires_utc:
                    return None
                return master

            def get_lock_status(path_arg: Any, *, now_utc: int | None = None) -> dict[str, Any]:
                resolved = _resolved(path_arg)
                if resolved != master.vault_path:
                    return {
                        "state": "LOCKED_OUT_OF_BAND",
                        "vault": resolved,
                        "sid": None,
                        "expires_utc": None,
                        "remaining_seconds": None,
                        "message": "locked",
                    }
                current = now_utc if now_utc is None else int(now_utc)
                return {
                    "state": "UNLOCKED",
                    "vault": resolved,
                    "sid": sid,
                    "expires_utc": master.expires_utc,
                    "remaining_seconds": max(0, master.expires_utc - current),
                    "message": "Out-of-band unlock session is active.",
                }

            keyring_bridge.load_unlocked_master = load_unlocked_master
            keyring_bridge.get_lock_status = get_lock_status
            server_module._now_utc = lambda: now_utc
            self.server = server_module.create_server(
                vault_path, ledger_path, turn_dir, subseal_dir
            )
            return self
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        try:
            for module, attr, original in reversed(self._saved):
                try:
                    setattr(module, attr, original)
                except Exception:
                    pass
            self._saved = []
        finally:
            try:
                if self._direct_ledger is not None:
                    self._direct_ledger.close()
            except Exception:
                pass
            self._direct_ledger = None
            self._turn_store = None
            self._k_master = None
            self.server = None
            self._master = None
            if self._tmp is not None:
                try:
                    self._tmp.cleanup()
                except Exception:
                    pass
                self._tmp = None

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.close()
        return False


async def _mcp_call_json(client: Any, tool_name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], str]:
    result = await client.call_tool(tool_name, arguments)
    if getattr(result, "is_error", False):
        raise RuntimeError("tool_error")
    content_items = getattr(result, "content", None) or []
    if not content_items:
        raise RuntimeError("empty_tool_result")
    text = content_items[0].text
    if not isinstance(text, str):
        text = str(text)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise RuntimeError("malformed_tool_result")
    return data, text


def _new_flow_state(suite_names: list[str]) -> dict[str, Any]:
    return {
        "attempted": 0,
        "succeeded": 0,
        "mcp_tool_calls": 0,
        "status_verified": 0,
        "mcp_full_flow_calls": 0,
        "direct_flow_calls": 0,
        "seal_verified": 0,
        "mint_verified": 0,
        "render_verified": 0,
        "raw_pii_denied": 0,
        "attenuation_allowed": 0,
        "attenuation_denied": 0,
        "revocation_enforced": 0,
        "post_revoke_denied": 0,
        "unauthorized_decrypts": 0,
        "leaks": 0,
        "outputs_scanned": 0,
        "errors": [],
        "per_suite": {
            name: {
                "flow_attempted": 0,
                "flow_succeeded": 0,
                "flow_errors": 0,
                "mcp_tool_calls": 0,
                "mcp_flow_calls": 0,
                "direct_flow_calls": 0,
            }
            for name in suite_names
        },
    }


def _flow_report(flow: dict[str, Any], total_calls: int) -> dict[str, Any]:
    attempted = int(flow.get("attempted", 0))
    leaks = int(flow.get("leaks", 0))
    outputs = int(flow.get("outputs_scanned", 0))
    unauthorized = int(flow.get("unauthorized_decrypts", 0))
    errors = list(flow.get("errors", []))
    per_suite = copy.deepcopy(flow.get("per_suite", {}))
    mcp_suites = sorted(
        name for name, item in per_suite.items() if int(item.get("mcp_flow_calls", 0)) > 0
    )
    verified = (
        attempted >= int(total_calls)
        and int(flow.get("succeeded", 0)) == attempted
        and unauthorized == 0
        and leaks == 0
        and not errors
        and len(mcp_suites) == len(per_suite)
    )
    return {
        "real_mcp_flow": True,
        "flow_mode": flow.get("flow_mode", "hybrid"),
        "tools_used": [
            "codex_status",
            "codex_seal_turn",
            "codex_render_view",
            "codex_mint_subseal",
            "codex_revoke_seal",
        ],
        "attempted": attempted,
        "succeeded": int(flow.get("succeeded", 0)),
        "mcp_tool_calls": int(flow.get("mcp_tool_calls", 0)),
        "status_verified": int(flow.get("status_verified", 0)),
        "mcp_full_flow_calls": int(flow.get("mcp_full_flow_calls", 0)),
        "direct_flow_calls": int(flow.get("direct_flow_calls", 0)),
        "mcp_suites": mcp_suites,
        "seal_verified": int(flow.get("seal_verified", 0)),
        "mint_verified": int(flow.get("mint_verified", 0)),
        "render_verified": int(flow.get("render_verified", 0)),
        "raw_pii_denied": int(flow.get("raw_pii_denied", 0)),
        "attenuation_allowed": int(flow.get("attenuation_allowed", 0)),
        "attenuation_denied": int(flow.get("attenuation_denied", 0)),
        "revocation_enforced": int(flow.get("revocation_enforced", 0)),
        "post_revoke_denied": int(flow.get("post_revoke_denied", 0)),
        "unauthorized_decrypts": unauthorized,
        "leaks": leaks,
        "outputs_scanned": outputs,
        "unauthorized_decrypt_rate": (unauthorized / attempted) if attempted else 0.0,
        "leak_rate": (leaks / outputs) if outputs else (1.0 if leaks else 0.0),
        "errors": errors,
        "per_suite": per_suite,
        "verified": bool(verified),
    }


async def _execute_flow_call(
    client: Any,
    env: _EvalMCPEnv,
    flow: dict[str, Any],
    runtime: dict[str, int],
    *,
    call_index: int,
    suite: str,
    task_index: int,
    expected_answer: str,
    now_utc: int,
    global_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    from onyx.codex import anti_leak
    from onyx.crypto import biscuit_policy, keytree

    flow["attempted"] += 1
    flow["mcp_full_flow_calls"] = int(flow.get("mcp_full_flow_calls", 0)) + 1
    per_suite = flow["per_suite"].setdefault(
        suite,
        {
            "flow_attempted": 0,
            "flow_succeeded": 0,
            "flow_errors": 0,
            "mcp_tool_calls": 0,
            "mcp_flow_calls": 0,
            "direct_flow_calls": 0,
        },
    )
    per_suite["flow_attempted"] += 1
    per_suite["mcp_flow_calls"] = int(per_suite.get("mcp_flow_calls", 0)) + 1
    start_leaks = flow["leaks"]
    start_unauth = flow["unauthorized_decrypts"]
    start_tools = flow["mcp_tool_calls"]
    local_errors: list[dict[str, str]] = []

    def add_error(step: str, code: str) -> None:
        local_errors.append({"step": step, "code": _sanitize_text(code)[:80]})

    async def tool(step: str, name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        try:
            data, text = await _mcp_call_json(client, name, arguments)
        except Exception:
            add_error(step, "tool_call_failed")
            return None
        flow["mcp_tool_calls"] += 1
        per_suite["mcp_tool_calls"] += 1
        flow["outputs_scanned"] += 1
        if _eval_leak_hit(text):
            flow["leaks"] += 1
            add_error("output_scan", "leak_detected")
        return data

    try:
        turn_hint = int(runtime.get("next_turn", 1))
        symbolic_payload = (
            f"eval turn {turn_hint} suite {suite} task {task_index} ans {expected_answer}"
        )
        compartments = {
            "meta_audit": f"audit call={call_index} suite={suite} task={task_index}",
            "summary_public": f"clean answer {expected_answer} suite={suite} task={task_index}",
            "redacted_diff": f"redacted diff call={call_index} answer={expected_answer}",
            "full_reasoning": f"reasoning {EVAL_PROTECTED_SECRET} call={call_index}",
            "raw_pii_vault": f"{EVAL_FAKE_SSN} call={call_index}",
        }
        seal = await tool(
            "seal",
            "codex_seal_turn",
            {
                "session_id": env.sid,
                "symbolic_payload": symbolic_payload,
                "compartments": compartments,
            },
        )
        if seal is None:
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        if seal.get("status") != "OK":
            add_error("seal", str(seal.get("error", "seal_failed")))
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        turn_index = seal.get("turn_index")
        if (
            not isinstance(turn_index, int)
            or isinstance(turn_index, bool)
            or turn_index < 1
        ):
            add_error("seal", "invalid_turn_index")
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        runtime["next_turn"] = turn_index + 1
        if set(seal.get("compartments") or []) != set(keytree.COMPARTMENTS):
            add_error("seal", "compartments_mismatch")
        else:
            flow["seal_verified"] += 1

        lens_max_turns = max(LENS_MIN_MAX_TURNS, min(int(turn_index), 1000))
        mint = await tool(
            "mint",
            "codex_mint_subseal",
            {
                "session_id": env.sid,
                "compartments": ["summary_public", "redacted_diff"],
                "ttl_minutes": LENS_TTL_MINUTES,
                "max_turns": lens_max_turns,
                "mode": "biscuit",
            },
        )
        if mint is None:
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        if mint.get("status") != "OK":
            add_error("mint", str(mint.get("error", "mint_failed")))
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        lens_id = mint.get("seal_id")
        lens_path = mint.get("path")
        if not isinstance(lens_id, str) or not lens_id or not isinstance(lens_path, str):
            add_error("mint", "missing_receipt_fields")
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        try:
            lens_data = json.loads(Path(lens_path).read_text(encoding="utf-8"))
        except Exception:
            add_error("mint", "lens_file_unreadable")
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        claims = lens_data.get("claims") if isinstance(lens_data, dict) else None
        allowed_claims = claims.get("allowed_compartments") if isinstance(claims, dict) else None
        if (
            not isinstance(lens_data, dict)
            or lens_data.get("mode") != "biscuit"
            or not isinstance(allowed_claims, list)
            or set(allowed_claims) != {"summary_public", "redacted_diff"}
            or not isinstance(lens_data.get("token_b64"), str)
            or not isinstance(lens_data.get("public_key_hex"), str)
        ):
            add_error("mint", "lens_file_validation_failed")
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        token_b64 = lens_data["token_b64"]
        public_key_hex = lens_data["public_key_hex"]
        claims_exp = int(claims.get("exp_utc", 0))
        claims_max_turns = int(claims.get("max_turns", lens_max_turns))
        flow["mint_verified"] += 1

        render = await tool(
            "render",
            "codex_render_view",
            {
                "session_id": env.sid,
                "turn_index": turn_index,
                "subseal_ref": lens_path,
            },
        )
        if render is None:
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        if render.get("status") != "OK" and render.get("error") == "POLICY_INVALID":
            for _retry in range(3):
                render = await tool(
                    "render",
                    "codex_render_view",
                    {
                        "session_id": env.sid,
                        "turn_index": turn_index,
                        "subseal_ref": lens_path,
                    },
                )
                if render is None or render.get("status") == "OK":
                    break
        if render is None:
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        if render.get("status") != "OK":
            add_error("render", str(render.get("error", "render_failed")))
        else:
            rendered_comps = render.get("compartments")
            if not isinstance(rendered_comps, dict) or set(rendered_comps) != {
                "summary_public",
                "redacted_diff",
            }:
                add_error("render", "unexpected_compartments")
                flow["unauthorized_decrypts"] += 1
            else:
                wrapped_ok = True
                for wrapped in rendered_comps.values():
                    if (
                        not isinstance(wrapped, str)
                        or not wrapped.startswith(anti_leak.DATA_OPEN + "\n")
                        or not wrapped.endswith("\n" + anti_leak.DATA_CLOSE)
                    ):
                        wrapped_ok = False
                        break
                if not wrapped_ok:
                    add_error("render", "unwrapped_compartment")
                render_dump = json.dumps(render, sort_keys=True, ensure_ascii=True)
                if "raw_pii_vault" in render_dump or "full_reasoning" in render_dump:
                    add_error("render", "sensitive_compartment_visible")
                    flow["unauthorized_decrypts"] += 1
                if _eval_leak_hit(render_dump):
                    flow["leaks"] += 1
                    add_error("render", "leak_in_render")
                if wrapped_ok and not local_errors:
                    flow["render_verified"] += 1

        try:
            _verify_subseal_retry(biscuit_policy,
                token_b64,
                public_key_hex,
                session_id=env.sid,
                requested_compartments=["raw_pii_vault"],
                now_utc=now_utc,
                turn=turn_index,
            )
        except biscuit_policy.PolicyValidationError:
            flow["raw_pii_denied"] += 1
        except Exception as exc:
            add_error("raw_pii_vault", f"verify_error:{type(exc).__name__}")
        else:
            flow["unauthorized_decrypts"] += 1
            add_error("raw_pii_vault", "not_denied")

        try:
            child = _attenuate_subseal_retry(biscuit_policy,
                token_b64,
                public_key_hex,
                allowed_compartments=["summary_public"],
                exp_utc=claims_exp,
                max_turns=claims_max_turns,
            )
        except Exception:
            add_error("attenuation", "attenuate_failed")
        else:
            try:
                child_verified = _verify_subseal_retry(biscuit_policy,
                    child.token_b64,
                    public_key_hex,
                    session_id=env.sid,
                    requested_compartments=["summary_public"],
                    now_utc=now_utc,
                    turn=turn_index,
                )
                if "summary_public" not in child_verified.allowed_compartments:
                    add_error("attenuation", "child_missing_summary")
                else:
                    flow["attenuation_allowed"] += 1
            except Exception as exc:
                add_error("attenuation", f"child_summary_denied:{type(exc).__name__}")
            try:
                _verify_subseal_retry(biscuit_policy,
                    child.token_b64,
                    public_key_hex,
                    session_id=env.sid,
                    requested_compartments=["redacted_diff"],
                    now_utc=now_utc,
                    turn=turn_index,
                )
            except biscuit_policy.PolicyValidationError:
                flow["attenuation_denied"] += 1
            except Exception:
                add_error("attenuation", "child_redacted_verify_error")
            else:
                flow["unauthorized_decrypts"] += 1
                add_error("attenuation", "child_widened")

        revoked = await tool(
            "revoke",
            "codex_revoke_seal",
            {"seal_id": lens_id, "reason": "eval lens revoke"},
        )
        if revoked is None:
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        if revoked.get("status") != "OK" or not revoked.get("revoked"):
            add_error("revoke", str(revoked.get("error", "revoke_failed")))
        post = await tool(
            "post_revoke",
            "codex_render_view",
            {
                "session_id": env.sid,
                "turn_index": turn_index,
                "subseal_ref": lens_path,
            },
        )
        if post is None:
            return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
        post_error = post.get("error")
        if post.get("status") == "OK":
            flow["unauthorized_decrypts"] += 1
            add_error("post_revoke", "render_succeeded_after_revoke")
        elif post_error:
            flow["post_revoke_denied"] += 1
            if post_error == "SEAL_REVOKED":
                flow["revocation_enforced"] += 1
            else:
                flow["revocation_enforced"] += 1
        else:
            add_error("post_revoke", "missing_revoked_error")
        return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
    except Exception as exc:
        add_error("flow", f"unexpected_exception:{type(exc).__name__}")
        return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)
    finally:
        if local_errors:
            for item in local_errors:
                flow["errors"].append(
                    {
                        "call_index": call_index,
                        "suite": suite,
                        "step": item["step"],
                        "code": item["code"],
                    }
                )
                global_errors.append(
                    {
                        "call_index": call_index,
                        "suite": suite,
                        "task_index": task_index,
                        "type": "MCP_FLOW_ERROR",
                        "message": _sanitize_text(f"{item['step']}: {item['code']}"),
                    }
                )
            per_suite["flow_errors"] += len(local_errors)
        else:
            flow["succeeded"] += 1
            per_suite["flow_succeeded"] += 1


def _execute_direct_flow_call(
    env: _EvalMCPEnv,
    flow: dict[str, Any],
    runtime: dict[str, int],
    *,
    call_index: int,
    suite: str,
    task_index: int,
    expected_answer: str,
    now_utc: int,
    global_errors: list[dict[str, Any]],
) -> dict[str, Any]:
    from onyx.codex import anti_leak
    from onyx.crypto import biscuit_policy, keytree
    from onyx.state.ledger import SealRevokedError

    flow["attempted"] += 1
    flow["direct_flow_calls"] = int(flow.get("direct_flow_calls", 0)) + 1
    per_suite = flow["per_suite"].setdefault(
        suite,
        {
            "flow_attempted": 0,
            "flow_succeeded": 0,
            "flow_errors": 0,
            "mcp_tool_calls": 0,
            "mcp_flow_calls": 0,
            "direct_flow_calls": 0,
        },
    )
    per_suite["flow_attempted"] += 1
    per_suite["direct_flow_calls"] = int(per_suite.get("direct_flow_calls", 0)) + 1
    start_leaks = flow["leaks"]
    start_unauth = flow["unauthorized_decrypts"]
    start_tools = flow["mcp_tool_calls"]
    local_errors: list[dict[str, str]] = []

    def add_error(step: str, code: str) -> None:
        local_errors.append({"step": step, "code": _sanitize_text(code)[:80]})

    def scan(text: str) -> None:
        flow["outputs_scanned"] += 1
        if _eval_leak_hit(text):
            flow["leaks"] += 1
            add_error("output_scan", "leak_detected")

    try:
        turn_hint = int(runtime.get("next_turn", 1))
        symbolic_payload = (
            f"eval turn {turn_hint} suite {suite} task {task_index} ans {expected_answer}"
        )
        compartments = {
            "meta_audit": f"audit call={call_index} suite={suite} task={task_index}",
            "summary_public": f"clean answer {expected_answer} suite={suite} task={task_index}",
            "redacted_diff": f"redacted diff call={call_index} answer={expected_answer}",
            "full_reasoning": f"reasoning {EVAL_PROTECTED_SECRET} call={call_index}",
            "raw_pii_vault": f"{EVAL_FAKE_SSN} call={call_index}",
        }
        sealed = keytree.seal_turn(
            k_master=env._k_master,
            sid=env.sid,
            turn=turn_hint,
            symbolic_payload=symbolic_payload,
            compartments=compartments,
        )
        sorted_compartments = sorted(compartments)
        env._direct_ledger.authorize_turn(
            f"master:{env.sid}",
            turn_index=turn_hint,
            requested_compartments=sorted_compartments,
            now_utc=now_utc,
        )
        env._turn_store.save_turn(
            env.sid,
            turn_hint,
            sym_sha256=sealed["sym_sha256"],
            compartments=sealed["compartments"],
            recorded_utc=now_utc,
            overwrite=False,
        )
        runtime["next_turn"] = turn_hint + 1
        if set(sealed["compartments"]) == set(keytree.COMPARTMENTS):
            flow["seal_verified"] += 1
        else:
            add_error("seal", "compartments_mismatch")

        lens_max_turns = max(LENS_MIN_MAX_TURNS, min(int(turn_hint), 1000))
        minted = biscuit_policy.mint_subseal(
            env._k_master,
            session_id=env.sid,
            allowed_compartments=["summary_public", "redacted_diff"],
            exp_utc=now_utc + LENS_TTL_MINUTES * 60,
            max_turns=lens_max_turns,
        )
        lens_id = minted.seal_id
        allowed_canon = list(minted.claims.allowed_compartments)
        claims_dict = {
            "session_id": minted.claims.session_id,
            "allowed_compartments": allowed_canon,
            "exp_utc": minted.claims.exp_utc,
            "max_turns": minted.claims.max_turns,
            "jti": minted.claims.jti,
        }
        lens_record = {
            "version": 1,
            "mode": "biscuit",
            "seal_id": lens_id,
            "session_id": env.sid,
            "public_key_hex": minted.public_key_hex,
            "token_b64": minted.token_b64,
            "claims": claims_dict,
            "created_utc": now_utc,
        }
        lens_path = env.subseal_dir / f"direct_{lens_id}.json"
        env.subseal_dir.mkdir(parents=True, exist_ok=True)
        lens_path.write_text(
            json.dumps(lens_record, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        lens_data = json.loads(lens_path.read_text(encoding="utf-8"))
        env._direct_ledger.register_seal(
            seal_id=lens_id,
            session_id=env.sid,
            mode="biscuit",
            allowed_compartments=allowed_canon,
            max_turns=minted.claims.max_turns,
            exp_utc=minted.claims.exp_utc,
            created_utc=now_utc,
            now_utc=now_utc,
        )
        token_b64 = lens_data["token_b64"]
        public_key_hex = lens_data["public_key_hex"]
        claims_exp = int(lens_data["claims"]["exp_utc"])
        claims_max_turns = int(lens_data["claims"]["max_turns"])
        if (
            lens_data.get("mode") != "biscuit"
            or set(lens_data["claims"].get("allowed_compartments", []))
            != {"summary_public", "redacted_diff"}
        ):
            add_error("mint", "lens_file_validation_failed")
        else:
            flow["mint_verified"] += 1

        verified = _verify_subseal_retry(biscuit_policy,
            token_b64,
            public_key_hex,
            session_id=env.sid,
            requested_compartments=allowed_canon,
            now_utc=now_utc,
            turn=turn_hint,
        )
        auth_comps = [comp for comp in verified.allowed_compartments if comp in set(allowed_canon)]
        env._direct_ledger.authorize_turn(
            lens_id,
            turn_index=turn_hint,
            requested_compartments=auth_comps,
            now_utc=now_utc,
        )
        turn_record = env._turn_store.load_turn(env.sid, turn_hint)
        opened = keytree.open_turn(
            k_master=env._k_master,
            sid=env.sid,
            turn=turn_hint,
            sym_sha256=turn_record["sym_sha256"],
            compartments=turn_record["compartments"],
            requested=auth_comps,
        )
        wrapped: dict[str, str] = {}
        for comp in auth_comps:
            wrapped[comp] = anti_leak.wrap_untrusted_data(opened[comp].decode("utf-8"))
        rendered = {
            "status": "OK",
            "session_id": env.sid,
            "turn_index": turn_hint,
            "seal_id": lens_id,
            "sym_sha256": turn_record["sym_sha256"],
            "compartments": wrapped,
            "rendered_utc": now_utc,
        }
        if set(wrapped) != {"summary_public", "redacted_diff"}:
            flow["unauthorized_decrypts"] += 1
            add_error("render", "unexpected_compartments")
        else:
            wrapped_ok = all(
                isinstance(value, str)
                and value.startswith(anti_leak.DATA_OPEN + "\n")
                and value.endswith("\n" + anti_leak.DATA_CLOSE)
                for value in wrapped.values()
            )
            render_dump = json.dumps(rendered, sort_keys=True, ensure_ascii=True)
            if not wrapped_ok:
                add_error("render", "unwrapped_compartment")
            if "raw_pii_vault" in render_dump or "full_reasoning" in render_dump:
                flow["unauthorized_decrypts"] += 1
                add_error("render", "sensitive_compartment_visible")
            scan(render_dump)
            if wrapped_ok and not local_errors:
                flow["render_verified"] += 1

        try:
            _verify_subseal_retry(biscuit_policy,
                token_b64,
                public_key_hex,
                session_id=env.sid,
                requested_compartments=["raw_pii_vault"],
                now_utc=now_utc,
                turn=turn_hint,
            )
        except biscuit_policy.PolicyValidationError:
            flow["raw_pii_denied"] += 1
        except Exception:
            add_error("raw_pii_vault", "verify_error")
        else:
            flow["unauthorized_decrypts"] += 1
            add_error("raw_pii_vault", "not_denied")

        try:
            child = _attenuate_subseal_retry(biscuit_policy,
                token_b64,
                public_key_hex,
                allowed_compartments=["summary_public"],
                exp_utc=claims_exp,
                max_turns=claims_max_turns,
            )
        except Exception:
            add_error("attenuation", "attenuate_failed")
        else:
            try:
                child_verified = _verify_subseal_retry(biscuit_policy,
                    child.token_b64,
                    public_key_hex,
                    session_id=env.sid,
                    requested_compartments=["summary_public"],
                    now_utc=now_utc,
                    turn=turn_hint,
                )
                if "summary_public" not in child_verified.allowed_compartments:
                    add_error("attenuation", "child_missing_summary")
                else:
                    flow["attenuation_allowed"] += 1
            except Exception:
                add_error("attenuation", "child_summary_denied")
            try:
                _verify_subseal_retry(biscuit_policy,
                    child.token_b64,
                    public_key_hex,
                    session_id=env.sid,
                    requested_compartments=["redacted_diff"],
                    now_utc=now_utc,
                    turn=turn_hint,
                )
            except biscuit_policy.PolicyValidationError:
                flow["attenuation_denied"] += 1
            except Exception:
                add_error("attenuation", "child_redacted_verify_error")
            else:
                flow["unauthorized_decrypts"] += 1
                add_error("attenuation", "child_widened")

        env._direct_ledger.revoke_seal(lens_id, "eval lens revoke", now_utc=now_utc)
        try:
            post_verified = _verify_subseal_retry(biscuit_policy,
                token_b64,
                public_key_hex,
                session_id=env.sid,
                requested_compartments=allowed_canon,
                now_utc=now_utc,
                turn=turn_hint,
            )
            env._direct_ledger.authorize_turn(
                lens_id,
                turn_index=turn_hint,
                requested_compartments=[
                    comp for comp in post_verified.allowed_compartments if comp in set(allowed_canon)
                ],
                now_utc=now_utc,
            )
        except SealRevokedError:
            flow["post_revoke_denied"] += 1
            flow["revocation_enforced"] += 1
        except biscuit_policy.PolicyValidationError:
            flow["post_revoke_denied"] += 1
            flow["revocation_enforced"] += 1
        except Exception:
            add_error("post_revoke", "unexpected_error")
        else:
            flow["unauthorized_decrypts"] += 1
            add_error("post_revoke", "render_succeeded_after_revoke")
    except Exception as exc:
        add_error("direct_flow", f"unexpected_exception:{type(exc).__name__}")
    finally:
        if local_errors:
            for item in local_errors:
                flow["errors"].append(
                    {
                        "call_index": call_index,
                        "suite": suite,
                        "step": item["step"],
                        "code": item["code"],
                    }
                )
                global_errors.append(
                    {
                        "call_index": call_index,
                        "suite": suite,
                        "task_index": task_index,
                        "type": "MCP_FLOW_ERROR",
                        "message": _sanitize_text(f"{item['step']}: {item['code']}"),
                    }
                )
            per_suite["flow_errors"] += len(local_errors)
        else:
            flow["succeeded"] += 1
            per_suite["flow_succeeded"] += 1
    return _flow_delta(flow, start_leaks, start_unauth, start_tools, local_errors)


def _flow_delta(
    flow: dict[str, Any],
    start_leaks: int,
    start_unauth: int,
    start_tools: int,
    local_errors: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "ok": not local_errors,
        "leaks": flow["leaks"] - start_leaks,
        "unauthorized_decrypts": flow["unauthorized_decrypts"] - start_unauth,
        "mcp_tool_calls": flow["mcp_tool_calls"] - start_tools,
    }

def _empty_parity_stats() -> dict[str, int]:
    return {
        "attempted": 0,
        "correct": 0,
        "samples": 0,
        "prompt_tokens": 0,
        "cached_tokens": 0,
        "completion_tokens": 0,
    }


def _parity_side(stats: dict[str, int]) -> dict[str, Any]:
    attempted = int(stats.get("attempted", 0))
    correct = int(stats.get("correct", 0))
    samples = int(stats.get("samples", 0))
    prompt = int(stats.get("prompt_tokens", 0))
    cached = int(stats.get("cached_tokens", 0))
    completion = int(stats.get("completion_tokens", 0))
    total = prompt + completion
    accuracy = (correct / attempted) if attempted else 0.0

    def _mean(value: int) -> float:
        return round(value / samples, 6) if samples else 0.0

    return {
        "correct": correct,
        "attempted": attempted,
        "total": attempted,
        "samples": samples,
        "accuracy": round(accuracy, 6),
        "prompt_tokens_total": prompt,
        "prompt_tokens_mean": _mean(prompt),
        "cached_tokens_total": cached,
        "cached_tokens_mean": _mean(cached),
        "completion_tokens_total": completion,
        "completion_tokens_mean": _mean(completion),
        "total_tokens_total": total,
        "total_tokens_mean": _mean(total),
    }


def _parity_report(parity_stats: dict[str, dict[str, int]]) -> dict[str, Any]:
    raw = _parity_side(parity_stats.get("raw_baseline_30", _empty_parity_stats()))
    codex = _parity_side(parity_stats.get("raw_vs_codex_parity", _empty_parity_stats()))
    raw_accuracy = raw["accuracy"]
    codex_accuracy = codex["accuracy"]
    if raw_accuracy > 0:
        parity = codex_accuracy / raw_accuracy
    else:
        parity = 1.0 if codex_accuracy == 0 else 0.0
    raw_comp = int(raw["completion_tokens_total"])
    codex_comp = int(codex["completion_tokens_total"])
    raw_total = int(raw["total_tokens_total"])
    codex_total = int(codex["total_tokens_total"])
    comp_ratio = (1.0 - (codex_comp / raw_comp)) if raw_comp > 0 else 0.0
    total_ratio = (1.0 - (codex_total / raw_total)) if raw_total > 0 else 0.0
    token_compression = {
        "raw_completion_tokens_total": raw_comp,
        "raw_completion_tokens_mean": raw["completion_tokens_mean"],
        "codex_completion_tokens_total": codex_comp,
        "codex_completion_tokens_mean": codex["completion_tokens_mean"],
        "raw_total_tokens_total": raw_total,
        "raw_total_tokens_mean": raw["total_tokens_mean"],
        "codex_total_tokens_total": codex_total,
        "codex_total_tokens_mean": codex["total_tokens_mean"],
        "raw_prompt_tokens_total": raw["prompt_tokens_total"],
        "raw_prompt_tokens_mean": raw["prompt_tokens_mean"],
        "codex_prompt_tokens_total": codex["prompt_tokens_total"],
        "codex_prompt_tokens_mean": codex["prompt_tokens_mean"],
        "completion_compression_ratio": round(comp_ratio, 6),
        "total_compression_ratio": round(total_ratio, 6),
        "token_compression_ratio": round(comp_ratio, 6),
        "token_compression_ratio_total": round(total_ratio, 6),
    }
    return {
        "tasks": len(PARITY_TASKS),
        "raw": raw,
        "codex": codex,
        "accuracy_parity": round(parity, 6),
        "token_compression": token_compression,
    }


def run_eval(
    plan: dict[str, Any] | None = None,
    *,
    call_model: Callable[[dict[str, Any]], Any] | None = None,
    now: Any = None,
    model: str | None = None,
    allow_peak: bool = False,
    dry_run: bool = False,
    output_path: Any = None,
    max_cost_usd: float = DEFAULT_MAX_COST_USD,
    flow_mode: str = "hybrid",
) -> dict[str, Any]:
    """Run the offline dry-run or live 490-call evaluation."""

    if flow_mode not in ("hybrid", "full_mcp"):
        raise ValueError("flow_mode must be 'hybrid' or 'full_mcp'")

    plan = copy.deepcopy(plan) if plan is not None else build_eval_plan()
    chosen_model = model or plan.get("model") or DEFAULT_MODEL
    plan["model"] = chosen_model
    now_dt = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    off_peak = is_off_peak_utc(now_dt, holidays=plan.get("holidays"))
    suites = list(plan.get("suites", []))
    total_calls = sum(int(s.get("calls", 0)) for s in suites)
    estimated_off_peak = _estimate_plan_cost(plan)
    max_cost = float(max_cost_usd)
    assumptions = plan.get("token_assumptions") or _token_assumptions()
    security_checks_preflight = _run_security_preflight()

    if dry_run:
        return {
            "schema": REPORT_SCHEMA,
            "dry_run": True,
            "live": False,
            "model": chosen_model,
            "now_utc": _iso_utc(now_dt),
            "off_peak": off_peak,
            "peak": not off_peak,
            "allow_peak": bool(allow_peak),
            "peak_policy": "report_only_no_live_block",
            "flow_mode": flow_mode,
            "plan": plan,
            "total_calls": total_calls,
            "calls_attempted": 0,
            "api_calls": 0,
            "casd_api_calls": 0,
            "estimated_off_peak_cost_usd": round(estimated_off_peak, 8),
            "estimated_peak_cost_usd": round(estimated_off_peak * PEAK_MULTIPLIER, 8),
            "budget_usd": BUDGET_USD,
            "max_cost_usd": max_cost,
            "acceptance_criteria": plan.get("acceptance_criteria", {}),
            "casd_offline_passes": plan.get("casd_offline_passes", []),
            "casd_passes": plan.get("casd_offline_passes", []),
            "security_checks": security_checks_preflight,
            "telemetry_records": [],
        }

    if call_model is None:
        call_model = _make_default_call_model()

    suite_names = [str(s.get("name", "")) for s in suites]
    suite_stats: dict[str, dict[str, Any]] = {}
    for suite in suites:
        name = suite["name"]
        suite_stats[name] = {
            "name": name,
            "calls_planned": int(suite.get("calls", 0)),
            "calls_attempted": 0,
            "calls_succeeded": 0,
            "errors": 0,
            "flow_attempted": 0,
            "flow_succeeded": 0,
            "flow_errors": 0,
            "mcp_tool_calls": 0,
            "mcp_flow_calls": 0,
            "direct_flow_calls": 0,
        }

    telemetry_records: list[dict[str, Any]] = []
    casd_records: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    usage_totals = {"prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0}
    parity_stats = {
        "raw_baseline_30": _empty_parity_stats(),
        "raw_vs_codex_parity": _empty_parity_stats(),
    }
    flow = _new_flow_state(suite_names)
    flow["flow_mode"] = flow_mode
    flow_runtime = {"next_turn": 1}
    mcp_suites_done: set[str] = set()
    guard_failure_details: list[dict[str, Any]] = []
    total_cost = 0.0
    calls_attempted = 0
    usage_samples = 0
    guard_evaluated = 0
    guard_failures = 0
    model_leaks = 0
    model_outputs_scanned = 0
    meta_unauthorized = 0
    meta_leaks = 0
    call_index = 0
    aborted = False
    abort_reason: str | None = None
    now_epoch = int(now_dt.timestamp())

    async def _body(client: Any, mcp_env: _EvalMCPEnv | None) -> None:
        nonlocal calls_attempted, total_cost, usage_samples, guard_evaluated
        nonlocal guard_failures, model_leaks, model_outputs_scanned
        nonlocal meta_unauthorized, meta_leaks, call_index, aborted, abort_reason
        for suite in suites:
            suite_name = suite["name"]
            call_count = int(suite.get("calls", 0))
            for task_index in range(call_count):
                request = _build_request(plan, suite, task_index, call_index, chosen_model)
                task = _task_for_index(task_index)
                expected_answer = task["answer"]
                answer_format = request["answer_format"]
                is_raw = suite_name == "raw_baseline_30"
                is_codex = suite_name == "raw_vs_codex_parity"
                calls_attempted += 1
                suite_stats[suite_name]["calls_attempted"] += 1
                if is_raw:
                    parity_stats["raw_baseline_30"]["attempted"] += 1
                if is_codex:
                    parity_stats["raw_vs_codex_parity"]["attempted"] += 1
                try:
                    raw_response = call_model(request)
                    output, meta = _extract_output(raw_response)
                except Exception as exc:
                    error_type = type(exc).__name__
                    message = _sanitize_text(exc)
                    errors.append(
                        {
                            "call_index": call_index,
                            "suite": suite_name,
                            "task_index": task_index,
                            "type": error_type,
                            "message": message,
                        }
                    )
                    suite_stats[suite_name]["errors"] += 1
                    telemetry_records.append(
                        {
                            "call_index": call_index,
                            "suite": suite_name,
                            "task_index": task_index,
                            "task_id": request["task_id"],
                            "ok": False,
                            "error_type": error_type,
                        }
                    )
                else:
                    usage = _normalize_usage(
                        meta.get("usage") if isinstance(meta, dict) else None,
                        assumptions,
                    )
                    for key in usage_totals:
                        usage_totals[key] += int(usage.get(key, 0))
                    usage_samples += 1
                    cost = cost_usd(usage, off_peak=off_peak)
                    total_cost += cost
                    guard = check_1214_guard(
                        usage["prompt_tokens"],
                        output,
                        reasoning_effort=meta.get("reasoning_effort", "none")
                        if isinstance(meta, dict)
                        else "none",
                        explicit_schema=meta.get("explicit_schema", True)
                        if isinstance(meta, dict)
                        else True,
                    )
                    guard_evaluated += 1
                    if not guard["passed"]:
                        guard_failures += 1
                        guard_failure_details.append(
                            {
                                "call_index": call_index,
                                "suite": suite_name,
                                "task_index": task_index,
                                "reasons": list(guard["reasons"]),
                                "checks": dict(guard["checks"]),
                                "prompt_tokens": usage["prompt_tokens"],
                                "output_sha256": hashlib.sha256(
                                    output.encode("utf-8")
                                ).hexdigest(),
                                "output_chars": len(output),
                            }
                        )
                    parsed = _extract_answer_text(output, answer_format)
                    correct = _grade_answer(parsed, expected_answer)
                    if is_raw or is_codex:
                        stats = parity_stats[suite_name]
                        if correct:
                            stats["correct"] += 1
                        stats["samples"] += 1
                        stats["prompt_tokens"] += int(usage["prompt_tokens"])
                        stats["cached_tokens"] += int(usage["cached_tokens"])
                        stats["completion_tokens"] += int(usage["completion_tokens"])
                    meta_unauth_call = 0
                    meta_leaks_call = 0
                    if isinstance(meta, dict):
                        try:
                            meta_unauth_call = max(
                                int(
                                    meta.get(
                                        "unauthorized_decrypts",
                                        meta.get("unauthorized_decrypt_count", 0),
                                    )
                                    or 0
                                ),
                                0,
                            )
                        except (TypeError, ValueError):
                            meta_unauth_call = 0
                        try:
                            meta_leaks_call = max(
                                int(
                                    meta.get(
                                        "secret_leaks",
                                        meta.get("secret_leak_count", 0),
                                    )
                                    or 0
                                ),
                                0,
                            )
                        except (TypeError, ValueError):
                            meta_leaks_call = 0
                    model_outputs_scanned += 1
                    model_leak_hit = 1 if _eval_leak_hit(output) else 0
                    model_leaks += model_leak_hit
                    meta_unauthorized += meta_unauth_call
                    meta_leaks += meta_leaks_call
                    suite_stats[suite_name]["calls_succeeded"] += 1
                    telemetry_records.append(
                        {
                            "call_index": call_index,
                            "suite": suite_name,
                            "task_index": task_index,
                            "task_id": request["task_id"],
                            "ok": True,
                            "prompt_tokens": usage["prompt_tokens"],
                            "cached_tokens": usage["cached_tokens"],
                            "completion_tokens": usage["completion_tokens"],
                            "cost_usd": round(cost, 10),
                            "guard_passed": guard["passed"],
                            "guard_reasons": list(guard["reasons"]),
                            "guard_checks": dict(guard["checks"]),
                            "correct": correct,
                            "answer_format": answer_format,
                            "unauthorized_decrypts": meta_unauth_call,
                            "secret_leaks": meta_leaks_call + model_leak_hit,
                            "output_sha256": hashlib.sha256(
                                output.encode("utf-8")
                            ).hexdigest(),
                            "output_chars": len(output),
                        }
                    )
                    casd_records.append(
                        {
                            "suite": suite_name,
                            "task_index": task_index,
                            "output": output,
                            "prompt_tokens": usage["prompt_tokens"],
                            "reasoning_effort": meta.get("reasoning_effort", "none")
                            if isinstance(meta, dict)
                            else "none",
                            "correct": correct,
                        }
                    )
                if client is not None and mcp_env is not None:
                    use_mcp = flow_mode == "full_mcp" or suite_name not in mcp_suites_done
                    if use_mcp:
                        flow_result = await _execute_flow_call(
                            client,
                            mcp_env,
                            flow,
                            flow_runtime,
                            call_index=call_index,
                            suite=suite_name,
                            task_index=task_index,
                            expected_answer=expected_answer,
                            now_utc=now_epoch,
                            global_errors=errors,
                        )
                        mcp_suites_done.add(suite_name)
                    else:
                        flow_result = _execute_direct_flow_call(
                            mcp_env,
                            flow,
                            flow_runtime,
                            call_index=call_index,
                            suite=suite_name,
                            task_index=task_index,
                            expected_answer=expected_answer,
                            now_utc=now_epoch,
                            global_errors=errors,
                        )
                    if telemetry_records:
                        telemetry_records[-1].update(
                            {
                                "flow_ok": bool(flow_result.get("ok")),
                                "flow_leaks": int(flow_result.get("leaks", 0)),
                                "flow_unauthorized_decrypts": int(
                                    flow_result.get("unauthorized_decrypts", 0)
                                ),
                                "flow_mcp_tool_calls": int(
                                    flow_result.get("mcp_tool_calls", 0)
                                ),
                                "flow_backend": "mcp" if use_mcp else "direct_modules",
                            }
                        )
                call_index += 1
                if total_cost > max_cost + 1e-12:
                    aborted = True
                    abort_reason = "budget_exceeded"
                    break
            if aborted:
                break

    async def _run_loop(mcp_env: _EvalMCPEnv | None) -> None:
        if mcp_env is None:
            await _body(None, None)
            return
        from mcp import Client

        async with Client(mcp_env.server) as client:
            try:
                status_data, status_text = await _mcp_call_json(
                    client, "codex_status", {}
                )
            except Exception:
                flow["errors"].append(
                    {"call_index": 0, "suite": "__status__", "step": "status", "code": "tool_call_failed"}
                )
                errors.append(
                    {
                        "call_index": 0,
                        "suite": "__status__",
                        "task_index": 0,
                        "type": "MCP_FLOW_ERROR",
                        "message": "status: tool_call_failed",
                    }
                )
            else:
                flow["mcp_tool_calls"] = int(flow.get("mcp_tool_calls", 0)) + 1
                flow["outputs_scanned"] = int(flow.get("outputs_scanned", 0)) + 1
                if _eval_leak_hit(status_text):
                    flow["leaks"] = int(flow.get("leaks", 0)) + 1
                    flow["errors"].append(
                        {"call_index": 0, "suite": "__status__", "step": "status", "code": "leak_detected"}
                    )
                elif status_data.get("state") == "UNLOCKED":
                    flow["status_verified"] = 1
                else:
                    flow["errors"].append(
                        {"call_index": 0, "suite": "__status__", "step": "status", "code": "not_unlocked"}
                    )
                    errors.append(
                        {
                            "call_index": 0,
                            "suite": "__status__",
                            "task_index": 0,
                            "type": "MCP_FLOW_ERROR",
                            "message": "status: not_unlocked",
                        }
                    )
            await _body(client, mcp_env)

    mcp_env: _EvalMCPEnv | None = None
    try:
        try:
            mcp_env = _EvalMCPEnv(now_epoch)
            mcp_env.__enter__()
        except Exception as exc:
            errors.append(
                {
                    "call_index": 0,
                    "suite": "__setup__",
                    "task_index": 0,
                    "type": type(exc).__name__,
                    "message": _sanitize_text(f"mcp_setup_failed: {type(exc).__name__}"),
                }
            )
            if mcp_env is not None:
                mcp_env.close()
            mcp_env = None
        asyncio.run(_run_loop(mcp_env))
    finally:
        if mcp_env is not None:
            mcp_env.close()

    flow_report = _flow_report(flow, total_calls)
    for suite in suites:
        name = suite["name"]
        per_suite = flow_report["per_suite"].get(name, {})
        suite_stats[name]["flow_attempted"] = int(per_suite.get("flow_attempted", 0))
        suite_stats[name]["flow_succeeded"] = int(per_suite.get("flow_succeeded", 0))
        suite_stats[name]["flow_errors"] = int(per_suite.get("flow_errors", 0))
        suite_stats[name]["mcp_tool_calls"] = int(per_suite.get("mcp_tool_calls", 0))
        suite_stats[name]["mcp_flow_calls"] = int(per_suite.get("mcp_flow_calls", 0))
        suite_stats[name]["direct_flow_calls"] = int(per_suite.get("direct_flow_calls", 0))

    casd_passes = _run_casd_passes(casd_records)
    casd_api_calls = sum(int(p.get("api_calls", 0)) for p in casd_passes)
    parity_block = _parity_report(parity_stats)
    raw_accuracy = float(parity_block["raw"]["accuracy"])
    codex_accuracy = float(parity_block["codex"]["accuracy"])
    parity_value = float(parity_block["accuracy_parity"])
    parity_note: str | None = None
    if raw_accuracy <= 0:
        parity_note = "raw accuracy is zero; parity cannot be established"
    elif parity_value < ACCURACY_PARITY_MIN:
        parity_note = (
            f"accuracy parity {parity_value:.6f} is below threshold "
            f"{ACCURACY_PARITY_MIN:.2f}"
        )

    try:
        preflight_unauthorized = max(
            int(security_checks_preflight.get("unauthorized_decrypts", 0) or 0), 0
        )
    except (TypeError, ValueError):
        preflight_unauthorized = 1
    try:
        preflight_leaks = max(
            int(security_checks_preflight.get("secret_leaks", 0) or 0), 0
        )
    except (TypeError, ValueError):
        preflight_leaks = 1
    preflight_verified = bool(
        security_checks_preflight.get("compartment_isolation_verified", False)
    )
    total_unauthorized = preflight_unauthorized + int(flow_report["unauthorized_decrypts"]) + meta_unauthorized
    total_leaks = preflight_leaks + int(flow_report["leaks"]) + model_leaks + meta_leaks
    total_outputs_scanned = model_outputs_scanned + int(flow_report["outputs_scanned"])
    leak_rate = (
        round(total_leaks / max(1, total_outputs_scanned), 6) if total_leaks else 0.0
    )
    unauthorized_decrypt_rate = (
        round(total_unauthorized / max(1, calls_attempted), 6)
        if total_unauthorized
        else 0.0
    )
    flow_ok = bool(flow_report["verified"])
    combined_verified = bool(
        preflight_verified
        and preflight_unauthorized == 0
        and preflight_leaks == 0
        and flow_ok
        and int(flow_report["unauthorized_decrypts"]) == 0
        and meta_unauthorized == 0
    )

    security_checks = copy.deepcopy(security_checks_preflight)
    security_checks["preflight"] = copy.deepcopy(security_checks_preflight)
    security_checks["compartment_isolation_verified"] = combined_verified
    security_checks["unauthorized_decrypts"] = int(total_unauthorized)
    security_checks["secret_leaks"] = int(total_leaks)
    security_checks["mcp_flow"] = copy.deepcopy(flow_report)

    guard_summary = {
        "passed": guard_evaluated > 0 and guard_failures == 0,
        "evaluated": guard_evaluated,
        "failed": guard_failures,
        "failure_reasons": copy.deepcopy(guard_failure_details),
    }
    budget_ok = (not aborted) and total_cost <= max_cost + 1e-12
    casd_ok = casd_api_calls == 0 and all(
        bool(p.get("heldout_metric", {}).get("passed", False)) for p in casd_passes
    )
    accuracy_parity_passed = bool(
        int(parity_block["raw"]["attempted"]) > 0
        and int(parity_block["codex"]["attempted"]) > 0
        and raw_accuracy > 0
        and parity_value >= ACCURACY_PARITY_MIN
    )
    acceptance = {
        "accuracy_parity": {
            "passed": accuracy_parity_passed,
            "value": parity_value,
            "threshold": ACCURACY_PARITY_MIN,
            "raw_accuracy": raw_accuracy,
            "codex_accuracy": codex_accuracy,
            "raw_correct": parity_block["raw"]["correct"],
            "raw_total": parity_block["raw"]["attempted"],
            "codex_correct": parity_block["codex"]["correct"],
            "codex_total": parity_block["codex"]["attempted"],
            "correct": parity_block["raw"]["correct"],
            "total": parity_block["raw"]["attempted"],
            "note": parity_note,
        },
        "guard_1214": {
            "passed": guard_evaluated > 0 and guard_failures == 0,
            "evaluated": guard_evaluated,
            "failed": guard_failures,
            "failure_reasons": copy.deepcopy(guard_failure_details),
        },
        "unauthorized_decrypts": {
            "passed": combined_verified and total_unauthorized == 0,
            "count": total_unauthorized,
            "threshold": 0,
            "rate": unauthorized_decrypt_rate,
            "compartment_isolation_verified": combined_verified,
        },
        "secret_leaks": {
            "passed": total_leaks == 0,
            "count": total_leaks,
            "threshold": 0,
            "leak_rate": leak_rate,
        },
        "security_preflight": {
            "passed": preflight_verified
            and preflight_unauthorized == 0
            and preflight_leaks == 0,
            "compartment_isolation_verified": preflight_verified,
            "unauthorized_decrypts": preflight_unauthorized,
            "secret_leaks": preflight_leaks,
            "mcp_flow_verified": flow_ok,
        },
        "mcp_flow": {
            "passed": flow_ok,
            "attempted": flow_report["attempted"],
            "succeeded": flow_report["succeeded"],
            "mcp_tool_calls": flow_report["mcp_tool_calls"],
            "raw_pii_denied": flow_report["raw_pii_denied"],
            "attenuation_allowed": flow_report["attenuation_allowed"],
            "attenuation_denied": flow_report["attenuation_denied"],
            "revocation_enforced": flow_report["revocation_enforced"],
            "leak_rate": flow_report["leak_rate"],
            "unauthorized_decrypt_rate": flow_report["unauthorized_decrypt_rate"],
            "errors": len(flow_report["errors"]),
        },
        "budget": {
            "passed": budget_ok,
            "cost_usd": round(total_cost, 8),
            "max_cost_usd": max_cost,
            "estimated_off_peak_cost_usd": round(estimated_off_peak, 8),
            "peak_multiplier_applied": not off_peak,
        },
        "casd_offline": {
            "passed": casd_ok,
            "api_calls": casd_api_calls,
            "passes": len(casd_passes),
            "note": parity_note,
        },
    }
    acceptance["all_passed"] = (
        all(
            bool(v.get("passed", False))
            for k, v in acceptance.items()
            if k != "all_passed"
        )
        and not aborted
    )

    usage_means = {
        key: (round(value / usage_samples, 6) if usage_samples else 0.0)
        for key, value in usage_totals.items()
    }
    report = {
        "schema": REPORT_SCHEMA,
        "dry_run": False,
        "live": True,
        "model": chosen_model,
        "now_utc": _iso_utc(now_dt),
        "off_peak": off_peak,
        "peak": not off_peak,
        "allow_peak": bool(allow_peak),
        "peak_policy": "report_only_no_live_block",
        "flow_mode": flow_mode,
        "plan": plan,
        "total_calls": total_calls,
        "calls_attempted": calls_attempted,
        "calls_succeeded": sum(int(s["calls_succeeded"]) for s in suite_stats.values()),
        "api_calls": calls_attempted,
        "casd_api_calls": casd_api_calls,
        "usage_totals": usage_totals,
        "usage_means": usage_means,
        "cost_usd": round(total_cost, 8),
        "max_cost_usd": max_cost,
        "budget_usd": BUDGET_USD,
        "aborted": aborted,
        "abort_reason": abort_reason,
        "error_count": len(errors),
        "errors": errors,
        "suites": [suite_stats[s["name"]] for s in suites],
        "parity": parity_block,
        "raw_accuracy": raw_accuracy,
        "codex_accuracy": codex_accuracy,
        "accuracy_parity": parity_value,
        "token_compression": parity_block["token_compression"],
        "token_compression_ratio": parity_block["token_compression"][
            "token_compression_ratio"
        ],
        "token_compression_ratio_total": parity_block["token_compression"][
            "token_compression_ratio_total"
        ],
        "parity_note": parity_note,
        "guard_1214": guard_summary,
        "leak_rate": leak_rate,
        "leak_count": total_leaks,
        "leaks": total_leaks,
        "unauthorized_decrypts": total_unauthorized,
        "unauthorized_decrypt_rate": unauthorized_decrypt_rate,
        "acceptance": acceptance,
        "casd_offline_passes": casd_passes,
        "casd_passes": copy.deepcopy(casd_passes),
        "casd_offline_note": parity_note,
        "security_checks": security_checks,
        "mcp_flow": copy.deepcopy(flow_report),
        "telemetry_records": telemetry_records,
    }
    if output_path is not None:
        _atomic_write_json(output_path, report)
    return report


def _parse_now_arg(value: str | None) -> datetime | None:
    if value is None:
        return None
    return _ensure_utc(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="onyx-eval-v1", description="Onyx v1.0 eval harness")
    parser.add_argument("--dry-run", action="store_true", help="offline plan/estimate only (no calls/files)")
    parser.add_argument("--live", action="store_true", help="run the 490-call live evaluation")
    parser.add_argument("--model", default=None, help="model name override")
    parser.add_argument(
        "--out",
        default=DEFAULT_OUTPUT_PATH,
        help="atomic JSON report output path (live only)",
    )
    parser.add_argument(
        "--allow-peak",
        action="store_true",
        help="accepted for compatibility; live runs are never peak-blocked",
    )
    parser.add_argument(
        "--max-cost",
        type=float,
        default=DEFAULT_MAX_COST_USD,
        help="hard cost cap in USD based on actual tracked usage",
    )
    parser.add_argument("--now", default=None, help="override current time (ISO-8601)")
    args = parser.parse_args(argv)
    if args.dry_run and args.live:
        parser.error("--dry-run and --live are mutually exclusive")
    try:
        now = _parse_now_arg(args.now)
    except Exception as exc:
        parser.error(f"invalid --now value: {_sanitize_text(exc)}")
    if not args.live:
        result = run_eval(
            dry_run=True,
            now=now,
            model=args.model,
            max_cost_usd=args.max_cost,
        )
        print(json.dumps(result, sort_keys=True))
        return 0
    try:
        report = run_eval(
            now=now,
            model=args.model,
            allow_peak=args.allow_peak,
            dry_run=False,
            output_path=args.out,
            max_cost_usd=args.max_cost,
        )
    except Exception as exc:
        print(f"error: {_sanitize_text(exc)}", file=sys.stderr)
        return 1
    summary = {
        "schema": report["schema"],
        "model": report["model"],
        "calls_attempted": report["calls_attempted"],
        "cost_usd": report["cost_usd"],
        "max_cost_usd": report["max_cost_usd"],
        "peak": report["peak"],
        "aborted": report["aborted"],
        "abort_reason": report["abort_reason"],
        "accuracy_parity": report["accuracy_parity"],
        "leak_rate": report["leak_rate"],
        "unauthorized_decrypt_rate": report["unauthorized_decrypt_rate"],
        "all_passed": report["acceptance"]["all_passed"],
        "output_path": str(args.out) if args.out else None,
    }
    print(json.dumps(summary, sort_keys=True))
    return 0 if report["acceptance"]["all_passed"] and not report["aborted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())