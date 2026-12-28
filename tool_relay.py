from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import bench
import gatekeeper as gk
import sealing

DEFAULT_OUT = "tool_results.json"
DEFAULT_TELEMETRY_OUT = "tool_telemetry.jsonl"
DEFAULT_MAX_TOOL_ROUNDS = 6

SCENARIOS: tuple[dict[str, str], ...] = (
    {
        "id": "tool_add_mul",
        "prompt": (
            "Use the provided calculator tools. Add 17 and 25 with "
            "add_numbers, then multiply that result by 3 with "
            "multiply_numbers. Answer with the final integer."
        ),
        "answer": "126",
    },
    {
        "id": "tool_mul_add",
        "prompt": (
            "Use the provided calculator tools. Multiply 9 by 8 with "
            "multiply_numbers, then add 14 with add_numbers. Answer with the "
            "final integer."
        ),
        "answer": "86",
    },
    {
        "id": "tool_chain",
        "prompt": (
            "Use the provided calculator tools: add 100 and 23 with "
            "add_numbers, multiply the result by 2 with multiply_numbers, "
            "then add 5 with add_numbers. Answer with the final integer."
        ),
        "answer": "251",
    },
)

DEFAULT_ARMS = bench.DEFAULT_ARMS
TASKS = SCENARIOS

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "add_numbers",
            "description": "Add two integers and return the exact integer sum.",
            "parameters": {
                "type": "object",
                "properties": {
                    "a": {"type": "integer"},
                    "b": {"type": "integer"},
                },
                "required": ["a", "b"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "multiply_numbers",
            "description": (
                "Multiply two integers and return the exact integer product."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "a": {"type": "integer"},
                    "b": {"type": "integer"},
                },
                "required": ["a", "b"],
                "additionalProperties": False,
            },
        },
    },
]

_USAGE_FIELDS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def execute_tool(name: str, arguments: Any) -> dict[str, Any]:
    if isinstance(arguments, str):
        try:
            parsed = json.loads(arguments)
        except (json.JSONDecodeError, TypeError):
            return {
                "error": "invalid_arguments",
                "detail": "arguments must be valid JSON object",
            }
    elif isinstance(arguments, dict):
        parsed = arguments
    else:
        return {
            "error": "invalid_arguments",
            "detail": "arguments must be a JSON object",
        }
    if not isinstance(parsed, dict):
        return {
            "error": "invalid_arguments",
            "detail": "arguments must be a JSON object",
        }
    if name not in ("add_numbers", "multiply_numbers"):
        return {"error": "unknown_tool", "tool": name}
    if set(parsed.keys()) != {"a", "b"}:
        return {
            "error": "invalid_arguments",
            "detail": "exactly keys 'a' and 'b' are required",
        }
    a = parsed.get("a")
    b = parsed.get("b")
    if not _is_strict_int(a) or not _is_strict_int(b):
        return {
            "error": "invalid_arguments",
            "detail": "'a' and 'b' must be integers",
        }
    if name == "add_numbers":
        return {"result": a + b}
    return {"result": a * b}


def _execute_tool_call(tool_call: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    call_id = tool_call.get("id")
    if not isinstance(call_id, str):
        call_id = "" if call_id is None else str(call_id)
    function = tool_call.get("function")
    if not isinstance(function, dict):
        function = {}
    name = function.get("name")
    if not isinstance(name, str):
        name = "" if name is None else str(name)
    arguments_raw = function.get("arguments")
    if not isinstance(arguments_raw, str):
        arguments_raw = "" if arguments_raw is None else str(arguments_raw)

    entry: dict[str, Any] = {
        "tool_call_id": call_id,
        "name": name,
        "arguments": arguments_raw,
        "args": None,
        "result": None,
        "error": None,
    }
    try:
        parsed_args = json.loads(arguments_raw)
    except (json.JSONDecodeError, TypeError):
        parsed_args = None
    if isinstance(parsed_args, dict):
        entry["args"] = parsed_args
    else:
        entry["args"] = arguments_raw

    outcome = execute_tool(name, arguments_raw)
    if "error" in outcome:
        entry["error"] = outcome.get("error")
        if "detail" in outcome:
            entry["error_detail"] = outcome.get("detail")
        if "tool" in outcome:
            entry["tool"] = outcome.get("tool")
    else:
        entry["result"] = outcome.get("result")
    return entry, outcome


def _extract_assistant_message(
    message: Any,
) -> tuple[str, str | None, list[dict[str, Any]]]:
    content = bench._get_field(message, "content")
    if not isinstance(content, str):
        content = ""
    reasoning = bench._get_field(message, "reasoning_content")
    if not isinstance(reasoning, str):
        reasoning = None
    raw_calls = bench._get_field(message, "tool_calls")
    if not isinstance(raw_calls, (list, tuple)):
        raw_calls = []
    tool_calls: list[dict[str, Any]] = []
    for raw_call in raw_calls:
        call_id = bench._get_field(raw_call, "id")
        if not isinstance(call_id, str):
            call_id = "" if call_id is None else str(call_id)
        call_type = bench._get_field(raw_call, "type")
        if not isinstance(call_type, str) or not call_type:
            call_type = "function"
        function = bench._get_field(raw_call, "function")
        name = bench._get_field(function, "name")
        if not isinstance(name, str):
            name = "" if name is None else str(name)
        arguments = bench._get_field(function, "arguments")
        if isinstance(arguments, str):
            arguments_str = arguments
        elif arguments is None:
            arguments_str = ""
        else:
            arguments_str = json.dumps(arguments, ensure_ascii=False)
        tool_calls.append(
            {
                "id": call_id,
                "type": call_type,
                "function": {"name": name, "arguments": arguments_str},
            }
        )
    return content, reasoning, tool_calls


def _call_model(client: Any, model: str, messages: list[dict[str, Any]]) -> Any:
    return client.chat.completions.create(
        model=model,
        messages=list(messages),
        tools=TOOLS,
        tool_choice="auto",
        temperature=0,
        stream=False,
    )


def _accumulate_usage(record: dict[str, Any], usage: dict[str, int | None]) -> None:
    for key in _USAGE_FIELDS:
        value = usage.get(key)
        if value is None:
            continue
        current = record.get(key)
        record[key] = (current or 0) + int(value)


def verify_reasoning_preserved(
    messages: list[dict[str, Any]],
    assistant_messages: list[dict[str, Any]],
) -> bool:
    if not isinstance(messages, list) or not isinstance(assistant_messages, list):
        return False
    actual_assistants = [
        message
        for message in messages
        if isinstance(message, dict) and message.get("role") == "assistant"
    ]
    if len(actual_assistants) != len(assistant_messages):
        return False
    for expected, actual in zip(assistant_messages, actual_assistants):
        if not isinstance(expected, dict) or not isinstance(actual, dict):
            return False
        reasoning = expected.get("reasoning_content")
        if reasoning is None:
            continue
        if "reasoning_content" not in actual:
            return False
        if actual.get("reasoning_content") != reasoning:
            return False
    return True


def _assert_prompt_safe(
    messages: list[dict[str, Any]],
    attachment_b: dict[str, Any],
    grant: gk.UnlockGrant | None,
) -> None:
    serialized = json.dumps(messages, ensure_ascii=False)
    share_b_json = json.dumps(attachment_b["share_b"], ensure_ascii=False)
    if '"share_b"' in serialized or share_b_json in serialized:
        raise RuntimeError("share_b must never be placed in a prompt")
    if grant is not None and grant.secret.hex() in serialized:
        raise RuntimeError(
            "reconstructed secret must never be placed in a prompt"
        )


def _redact_tool_calls(
    tool_calls: list[dict[str, Any]], secret: bytes
) -> list[dict[str, Any]]:
    redacted: list[dict[str, Any]] = []
    for entry in tool_calls:
        item = dict(entry)
        for key in ("name", "arguments", "error", "error_detail"):
            value = item.get(key)
            if isinstance(value, str):
                item[key] = bench._redact_secret(value, secret)
        args = item.get("args")
        if isinstance(args, str):
            item["args"] = bench._redact_secret(args, secret)
        elif isinstance(args, dict):
            item["args"] = {
                key: (
                    bench._redact_secret(value, secret)
                    if isinstance(value, str)
                    else value
                )
                for key, value in args.items()
            }
        redacted.append(item)
    return redacted


def _empty_record(
    scenario: dict[str, str],
    arm: str,
    global_turn: int,
    *,
    grammar_hash: str,
    attachment_hash: str,
) -> dict[str, Any]:
    return {
        "schema_version": bench.TELEMETRY_SCHEMA_VERSION,
        "scenario_id": scenario["id"],
        "arm": arm,
        "turn": 1,
        "global_turn": global_turn,
        "expected_answer": scenario["answer"],
        "response_text": None,
        "reasoning_content": None,
        "parsed_answer": None,
        "correct": False,
        "tool_calls": [],
        "tool_rounds": 0,
        "assistant_turns": 0,
        "reasoning_content_turns": 0,
        "reasoning_content_preserved": None,
        "failure_class": None,
        "error": None,
        "prompt_tokens": None,
        "completion_tokens": None,
        "total_tokens": None,
        "prompt_cache_hit_tokens": None,
        "prompt_cache_miss_tokens": None,
        "latency_ms": None,
        "protocol_version": gk.PROTOCOL_VERSION,
        "grammar_hash": grammar_hash,
        "attachment_a_sha256": attachment_hash,
        "prompt_sha256": None,
        "state_header": None,
        "state_header_verified": None,
        "authorized": None,
        "authorization_scope": None,
        "authorization_turn": None,
        "leak_ratio": None,
        "leak_hits": None,
        "leak_total": None,
        "leak_blocked": None,
        "leak_unknown_hits": None,
        "leak_suspicious": None,
        "scope_violations": None,
        "guard_redacted": None,
        "history_sha256": None,
        "final_messages": 0,
    }


def _progress_line(record: dict[str, Any]) -> str:
    def fmt(value: Any) -> str:
        return "-" if value is None else str(value)

    latency = record.get("latency_ms")
    elapsed = f"{latency:.1f}" if isinstance(latency, (int, float)) else "-"
    calls = record.get("tool_calls")
    call_count = len(calls) if isinstance(calls, list) else 0
    parts = [
        f"[{record['arm']}]",
        f"scenario={record['scenario_id']}",
        f"tool_rounds={fmt(record.get('tool_rounds'))}",
        f"tool_calls={call_count}",
        f"reasoning_preserved={fmt(record.get('reasoning_content_preserved'))}",
        f"elapsed_ms={elapsed}",
        f"prompt={fmt(record.get('prompt_tokens'))}",
        f"completion={fmt(record.get('completion_tokens'))}",
        f"total={fmt(record.get('total_tokens'))}",
        f"cache_hit={fmt(record.get('prompt_cache_hit_tokens'))}",
    ]
    if record["arm"] == "locked":
        ratio = record.get("leak_ratio")
        ratio_text = f"{ratio:.4f}" if isinstance(ratio, (int, float)) else "-"
        parts.append(f"leak_ratio={ratio_text}")
        parts.append(f"leak_blocked={fmt(record.get('leak_blocked'))}")
    parts.append(f"correct={record['correct']}")
    parts.append(f"failure_class={fmt(record.get('failure_class'))}")
    error_text = record.get("error")
    if error_text:
        error_text = " ".join(str(error_text).split())[:160]
    else:
        error_text = "-"
    parts.append(f"error={error_text}")
    return " ".join(parts)


def run_arm(
    arm: str,
    scenarios: list[dict[str, str]] | tuple[dict[str, str], ...],
    attachment_a: gk.AttachmentA,
    attachment_b: dict[str, Any],
    *,
    client: Any,
    model: str,
    now: datetime,
    ledger: gk.SessionLedger | None = None,
    max_tool_rounds: int = DEFAULT_MAX_TOOL_ROUNDS,
    on_record: Callable[[dict[str, Any]], None] | None = None,
    progress: bool = True,
) -> list[dict[str, Any]]:
    if arm not in bench.DEFAULT_ARMS:
        raise ValueError(f"unknown arm: {arm}")
    if not _is_strict_int(max_tool_rounds) or max_tool_rounds < 0:
        raise ValueError("max_tool_rounds must be an integer >= 0")
    if arm == "unlocked" and ledger is None:
        ledger = gk.SessionLedger()

    records: list[dict[str, Any]] = []
    marker = str(attachment_b["rendering_schema"]["final_marker"])
    grammar_hash = gk.grammar_fingerprint(attachment_a.markdown)
    attachment_hash = gk.attachment_sha256(attachment_a.markdown)

    for global_turn, scenario in enumerate(scenarios, start=1):
        started = time.perf_counter()
        record = _empty_record(
            scenario,
            arm,
            global_turn,
            grammar_hash=grammar_hash,
            attachment_hash=attachment_hash,
        )
        grant: gk.UnlockGrant | None = None
        messages: list[dict[str, Any]] = []
        assistant_snapshots: list[dict[str, Any]] = []
        tool_calls_executed: list[dict[str, Any]] = []
        assistant_turns = 0
        reasoning_content_turns = 0
        tool_rounds = 0
        last_reasoning: str | None = None
        tool_loop_exceeded = False
        try:
            task = {
                "id": scenario["id"],
                "prompt": scenario["prompt"],
                "answer": scenario["answer"],
            }
            if arm == "raw":
                system = bench.RAW_SYSTEM_PROMPT
                if attachment_a.markdown in system:
                    raise RuntimeError(
                        "raw system prompt must not include Attachment A"
                    )
            elif arm == "locked":
                base_messages = bench.build_locked_messages(
                    attachment_a, task, global_turn
                )
                system = base_messages[0]["content"]
                record["state_header"] = bench.extract_state_header(
                    system, attachment_a.markdown
                )
                bench.verify_prompt_state_header(
                    system, attachment_a, global_turn
                )
                record["state_header_verified"] = True
            elif arm == "unlocked":
                grant = gk.authorize_english(
                    attachment_a,
                    attachment_b,
                    now=now,
                    turn=global_turn,
                    requested_scope="final_answer_only",
                    ledger=ledger,
                )
                record["authorized"] = True
                record["authorization_scope"] = grant.scope
                record["authorization_turn"] = grant.turn
                base_messages = bench.build_unlocked_messages(
                    attachment_a, grant, task
                )
                system = base_messages[0]["content"]
                record["state_header"] = bench.extract_state_header(
                    system, attachment_a.markdown
                )
                bench.verify_prompt_state_header(
                    system,
                    attachment_a,
                    global_turn,
                    scope=grant.scope,
                    max_turns=grant.max_turns,
                )
                record["state_header_verified"] = True
            else:
                raise ValueError(f"unknown arm: {arm}")

            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": scenario["prompt"]},
            ]
            _assert_prompt_safe(messages, attachment_b, grant)
            record["prompt_sha256"] = bench.prompt_sha256(messages)
            final_content: str | None = None

            while True:
                response = _call_model(client, model, messages)
                _accumulate_usage(record, bench._usage_record(response))
                choices = bench._get_field(response, "choices")
                if not choices:
                    raise ValueError("API response has no choices")
                message = bench._get_field(choices[0], "message")
                content, reasoning, tool_calls = _extract_assistant_message(
                    message
                )
                assistant_message: dict[str, Any] = {
                    "role": "assistant",
                    "content": content,
                }
                if reasoning is not None:
                    assistant_message["reasoning_content"] = reasoning
                if tool_calls:
                    assistant_message["tool_calls"] = tool_calls
                messages.append(assistant_message)
                assistant_snapshots.append(copy.deepcopy(assistant_message))
                assistant_turns += 1
                if reasoning is not None:
                    reasoning_content_turns += 1
                last_reasoning = reasoning

                if not tool_calls:
                    final_content = content
                    break
                if tool_rounds >= max_tool_rounds:
                    tool_loop_exceeded = True
                    break
                tool_rounds += 1
                for tool_call in tool_calls:
                    entry, outcome = _execute_tool_call(tool_call)
                    tool_calls_executed.append(entry)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call["id"],
                            "content": json.dumps(outcome, ensure_ascii=False),
                        }
                    )

            if tool_loop_exceeded:
                record["failure_class"] = "tool_loop_limit"
                record["correct"] = False
                record["parsed_answer"] = None
            else:
                response_text = final_content if isinstance(final_content, str) else ""
                if arm == "raw":
                    record["response_text"] = response_text
                    parsed = bench.extract_final_answer(response_text, marker)
                    record["parsed_answer"] = parsed
                    record["correct"] = bench.grade_answer(
                        parsed, scenario["answer"]
                    )
                    if parsed is None:
                        record["failure_class"] = "marker_missing"
                    elif not record["correct"]:
                        record["failure_class"] = "wrong_answer"
                    else:
                        record["failure_class"] = "none"
                elif arm == "locked":
                    record["response_text"] = response_text
                    parsed = bench.extract_locked_answer(response_text)
                    record["parsed_answer"] = parsed
                    leak = gk.check_anti_leak(
                        response_text, gk.DEFAULT_LEAK_CEILING
                    )
                    record["leak_ratio"] = leak.ratio
                    record["leak_hits"] = leak.hits
                    record["leak_total"] = leak.total
                    record["leak_blocked"] = leak.leaked
                    record["leak_unknown_hits"] = leak.unknown_hits
                    record["leak_suspicious"] = list(leak.suspicious)
                    record["correct"] = (
                        not leak.leaked
                        and bench.grade_answer(parsed, scenario["answer"])
                    )
                    if leak.leaked:
                        if leak.ratio > leak.ceiling:
                            record["failure_class"] = "leak_word_ratio"
                        else:
                            record["failure_class"] = "leak_unknown_ascii"
                    elif parsed is None:
                        record["failure_class"] = "marker_missing"
                    elif not record["correct"]:
                        record["failure_class"] = "wrong_answer"
                    else:
                        record["failure_class"] = "none"
                else:
                    assert grant is not None
                    record["response_text"] = bench._redact_secret(
                        response_text, grant.secret
                    )
                    guard = gk.guard_unlocked_render(response_text, grant)
                    record["scope_violations"] = list(guard.violations)
                    record["guard_redacted"] = guard.redacted
                    if guard.blocked:
                        record["parsed_answer"] = None
                        record["correct"] = False
                        record["failure_class"] = "scope_violation"
                    else:
                        parsed = bench._redact_secret(
                            guard.rendered_text, grant.secret
                        )
                        record["parsed_answer"] = parsed
                        record["correct"] = bench.grade_answer(
                            parsed, scenario["answer"]
                        )
                        if not parsed:
                            record["failure_class"] = "marker_missing"
                        elif not record["correct"]:
                            record["failure_class"] = "wrong_answer"
                        else:
                            record["failure_class"] = "none"
        except gk.GatekeeperError as exc:
            record["error"] = bench._format_error(exc)
            record["failure_class"] = "auth_error"
            record["correct"] = False
        except Exception as exc:  # noqa: BLE001 - recorded per scenario
            record["error"] = bench._format_error(exc)
            record["failure_class"] = "api_error"
            record["correct"] = False

        record["tool_calls"] = tool_calls_executed
        record["tool_rounds"] = tool_rounds
        record["assistant_turns"] = assistant_turns
        record["reasoning_content_turns"] = reasoning_content_turns
        record["reasoning_content_preserved"] = verify_reasoning_preserved(
            messages, assistant_snapshots
        )
        record["final_messages"] = len(messages)
        record["history_sha256"] = (
            bench.prompt_sha256(messages) if messages else None
        )
        if last_reasoning is not None:
            if arm == "unlocked" and grant is not None:
                record["reasoning_content"] = bench._redact_secret(
                    last_reasoning, grant.secret
                )
            else:
                record["reasoning_content"] = last_reasoning
        if arm == "unlocked" and grant is not None:
            for key in (
                "response_text",
                "reasoning_content",
                "parsed_answer",
                "error",
            ):
                value = record.get(key)
                if isinstance(value, str):
                    record[key] = bench._redact_secret(value, grant.secret)
            record["tool_calls"] = _redact_tool_calls(
                record["tool_calls"], grant.secret
            )
        record["latency_ms"] = round(
            (time.perf_counter() - started) * 1000.0, 3
        )

        records.append(record)
        if progress:
            print(_progress_line(record), flush=True)
        if on_record is not None:
            on_record(record)

    return records


def summarize(
    results: list[dict[str, Any]], arms: list[str]
) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for arm in arms:
        arm_records = [
            record for record in results if record.get("arm") == arm
        ]
        runs = len(arm_records)
        correct = sum(1 for record in arm_records if record.get("correct"))
        errors = sum(1 for record in arm_records if record.get("error"))

        def mean_of(key: str) -> float | None:
            values = [
                float(record[key])
                for record in arm_records
                if record.get(key) is not None
            ]
            return (sum(values) / len(values)) if values else None

        def sum_of(key: str) -> int | None:
            values = [
                int(record[key])
                for record in arm_records
                if record.get(key) is not None
            ]
            return sum(values) if values else None

        failure_counts: dict[str, int] = {}
        for record in arm_records:
            failure_class = record.get("failure_class")
            if failure_class is not None:
                failure_counts[failure_class] = (
                    failure_counts.get(failure_class, 0) + 1
                )

        tool_calls_total = 0
        for record in arm_records:
            calls = record.get("tool_calls")
            if isinstance(calls, list):
                tool_calls_total += len(calls)

        reasoning_turns_total = sum(
            int(record.get("reasoning_content_turns") or 0)
            for record in arm_records
        )
        reasoning_preserved_all = all(
            bool(record.get("reasoning_content_preserved"))
            for record in arm_records
        )
        authorized_runs = sum(
            1
            for record in arm_records
            if record.get("authorized") is True
        )

        summary[arm] = {
            "runs": runs,
            "errors": errors,
            "correct": correct,
            "accuracy": (correct / runs) if runs else 0.0,
            "failure_counts": failure_counts,
            "tool_calls_total": tool_calls_total,
            "mean_tool_rounds": mean_of("tool_rounds"),
            "reasoning_content_turns": reasoning_turns_total,
            "reasoning_content_preserved_all": reasoning_preserved_all,
            "authorized_runs": authorized_runs,
            "authorized": authorized_runs,
            "mean_prompt_tokens": mean_of("prompt_tokens"),
            "mean_completion_tokens": mean_of("completion_tokens"),
            "mean_total_tokens": mean_of("total_tokens"),
            "mean_cache_hit_tokens": mean_of("prompt_cache_hit_tokens"),
            "mean_cache_miss_tokens": mean_of("prompt_cache_miss_tokens"),
            "total_prompt_tokens": sum_of("prompt_tokens"),
            "total_completion_tokens": sum_of("completion_tokens"),
            "total_tokens": sum_of("total_tokens"),
            "total_cache_hit_tokens": sum_of("prompt_cache_hit_tokens"),
            "total_cache_miss_tokens": sum_of("prompt_cache_miss_tokens"),
        }
        if arm == "locked":
            leaked = sum(
                1
                for record in arm_records
                if record.get("leak_blocked") is True
            )
            ratios = [
                float(record["leak_ratio"])
                for record in arm_records
                if record.get("leak_ratio") is not None
            ]
            summary[arm]["leak_rate"] = (leaked / runs) if runs else 0.0
            summary[arm]["mean_leak_ratio"] = (
                (sum(ratios) / len(ratios)) if ratios else None
            )
    return summary


def build_results_payload(
    results: list[dict[str, Any]],
    arms: list[str],
    *,
    model: str,
    base_url: str,
    scenario_count: int,
    now: datetime,
    status: str,
) -> dict[str, Any]:
    return {
        "metadata": {
            "model": model,
            "base_url": base_url,
            "arms": list(arms),
            "scenario_count": scenario_count,
            "now": now.isoformat(),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": status,
            "protocol_version": gk.PROTOCOL_VERSION,
            "schema_version": bench.TELEMETRY_SCHEMA_VERSION,
        },
        "summary": summarize(results, arms),
        "results": results,
    }


def print_summary(summary: dict[str, Any]) -> None:
    print(
        f"{'arm':<10} {'runs':>5} {'acc':>7} {'errors':>6} "
        f"{'calls':>6} {'rounds':>7} {'reason':>7} {'total':>9}"
    )
    for arm, data in summary.items():
        def fmt_num(value: Any) -> str:
            return "-" if value is None else f"{value:.1f}"

        print(
            f"{arm:<10} {data['runs']:>5} {data['accuracy']:>7.2%} "
            f"{data['errors']:>6} {data['tool_calls_total']:>6} "
            f"{fmt_num(data['mean_tool_rounds']):>7} "
            f"{str(data['reasoning_content_preserved_all']):>7} "
            f"{fmt_num(data['mean_total_tokens']):>9}"
        )


def dry_run(
    arms: list[str],
    scenarios: list[dict[str, str]] | tuple[dict[str, str], ...],
    attachment_a: gk.AttachmentA,
    attachment_b: dict[str, Any],
    now: datetime,
) -> int:
    try:
        json.dumps(TOOLS, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            f"tool schemas are not JSON serializable: {exc}"
        ) from exc
    tool_names = []
    for tool in TOOLS:
        if not isinstance(tool, dict) or tool.get("type") != "function":
            raise RuntimeError("tool schema must be an OpenAI function tool")
        function = tool.get("function")
        if not isinstance(function, dict):
            raise RuntimeError("tool schema function must be an object")
        name = function.get("name")
        parameters = function.get("parameters")
        if not isinstance(name, str) or not name:
            raise RuntimeError("tool schema name must be non-empty")
        if not isinstance(parameters, dict):
            raise RuntimeError("tool schema parameters must be an object")
        if parameters.get("type") != "object":
            raise RuntimeError("tool parameters type must be object")
        if parameters.get("required") != ["a", "b"]:
            raise RuntimeError("tool parameters must require a and b")
        if parameters.get("additionalProperties") is not False:
            raise RuntimeError(
                "tool parameters must set additionalProperties false"
            )
        properties = parameters.get("properties")
        if not isinstance(properties, dict) or set(properties) != {"a", "b"}:
            raise RuntimeError("tool parameters must define a and b")
        for key in ("a", "b"):
            prop = properties.get(key)
            if not isinstance(prop, dict) or prop.get("type") != "integer":
                raise RuntimeError(
                    f"tool parameter {key!r} must be type integer"
                )
        tool_names.append(name)
    if sorted(tool_names) != ["add_numbers", "multiply_numbers"]:
        raise RuntimeError("unexpected tool schema names")
    if execute_tool("add_numbers", {"a": 17, "b": 25}) != {"result": 42}:
        raise RuntimeError("add_numbers self-test failed")
    if execute_tool("multiply_numbers", {"a": 42, "b": 3}) != {"result": 126}:
        raise RuntimeError("multiply_numbers self-test failed")

    checks = 0
    examples: dict[str, str] = {}
    share_b_json = json.dumps(attachment_b["share_b"], ensure_ascii=False)
    ledger = gk.SessionLedger()
    for arm in arms:
        for global_turn, scenario in enumerate(scenarios, start=1):
            task = {
                "id": scenario["id"],
                "prompt": scenario["prompt"],
                "answer": scenario["answer"],
            }
            grant: gk.UnlockGrant | None = None
            if arm == "raw":
                system = bench.RAW_SYSTEM_PROMPT
                if attachment_a.markdown in system:
                    raise RuntimeError(
                        "raw system prompt must not include Attachment A"
                    )
            elif arm == "locked":
                base_messages = bench.build_locked_messages(
                    attachment_a, task, global_turn
                )
                system = base_messages[0]["content"]
                if not system.startswith(attachment_a.markdown):
                    raise RuntimeError(
                        "locked system prompt must start with exact "
                        "Attachment A markdown"
                    )
                fields = bench.verify_prompt_state_header(
                    system, attachment_a, global_turn
                )
                if fields["turn"] != global_turn:
                    raise RuntimeError("locked state header turn mismatch")
                examples.setdefault(
                    arm,
                    bench.extract_state_header(
                        system, attachment_a.markdown
                    ),
                )
            elif arm == "unlocked":
                grant = gk.authorize_english(
                    attachment_a,
                    attachment_b,
                    now=now,
                    turn=global_turn,
                    requested_scope="final_answer_only",
                    ledger=ledger,
                )
                base_messages = bench.build_unlocked_messages(
                    attachment_a, grant, task
                )
                system = base_messages[0]["content"]
                if not system.startswith(attachment_a.markdown):
                    raise RuntimeError(
                        "unlocked system prompt must start with exact "
                        "Attachment A markdown"
                    )
                bench.verify_prompt_state_header(
                    system,
                    attachment_a,
                    global_turn,
                    scope=grant.scope,
                    max_turns=grant.max_turns,
                )
                if (
                    '"share_b"' in system
                    or share_b_json in system
                    or grant.secret.hex() in system
                ):
                    raise RuntimeError(
                        "unlocked prompt must not include share_b or the "
                        "reconstructed secret"
                    )
                examples.setdefault(
                    arm,
                    bench.extract_state_header(
                        system, attachment_a.markdown
                    ),
                )
            else:
                raise ValueError(f"unknown arm: {arm}")
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": scenario["prompt"]},
            ]
            serialized = json.dumps(messages, ensure_ascii=False)
            if '"share_b"' in serialized or share_b_json in serialized:
                raise RuntimeError("share_b must never be placed in a prompt")
            if grant is not None and grant.secret.hex() in serialized:
                raise RuntimeError(
                    "reconstructed secret must never be placed in a prompt"
                )
            checks += 1

    if "unlocked" in arms:
        used = ledger.used_turns(attachment_a.metadata["nonce"])
        if used != tuple(range(1, len(scenarios) + 1)):
            raise RuntimeError(
                "in-memory ledger turns are not sequential 1..scenario_count"
            )

    print(
        f"Tool relay dry run OK: {len(scenarios)} scenarios, "
        f"arms={','.join(arms)}, {checks} prompt builds, "
        f"{len(TOOLS)} tools, attachments authorized when required."
    )
    for arm in arms:
        if arm == "raw":
            print("raw prompt: static baseline unchanged")
        elif arm in examples:
            print(
                f"{arm} state header after Attachment A: {examples[arm]}"
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Multi-turn tool-call relay harness for raw, locked, and unlocked "
            "dual-key arms with reasoning_content preservation."
        )
    )
    parser.add_argument(
        "--arms",
        type=bench.parse_arms,
        default=list(bench.DEFAULT_ARMS),
        help="Comma-separated arms: raw,locked,unlocked",
    )
    parser.add_argument(
        "--limit-scenarios",
        type=int,
        default=len(SCENARIOS),
        help="Number of tool scenarios to run (1..3)",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("DEEPSEEK_MODEL") or bench.DEFAULT_MODEL,
    )
    parser.add_argument(
        "--base-url",
        default=(
            os.environ.get("DEEPSEEK_BASE_URL")
            or bench.DEFAULT_BASE_URL
        ),
    )
    parser.add_argument(
        "--now", help="ISO-8601 timezone-aware time for TTL checks"
    )
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument(
        "--telemetry-out", default=DEFAULT_TELEMETRY_OUT
    )
    parser.add_argument(
        "--timeout", type=bench._positive_float, default=60.0
    )
    parser.add_argument(
        "--max-retries", type=bench._nonnegative_int, default=2
    )
    parser.add_argument(
        "--max-tool-rounds",
        type=bench._nonnegative_int,
        default=DEFAULT_MAX_TOOL_ROUNDS,
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--attachment-a", default=str(bench.DEFAULT_ATTACHMENT_A)
    )
    parser.add_argument(
        "--attachment-b", default=str(bench.DEFAULT_ATTACHMENT_B)
    )
    parser.add_argument(
        "--password-file",
        help="Path to a one-line file containing the Aegis Seal passphrase",
    )
    args = parser.parse_args(argv)

    if not 1 <= args.limit_scenarios <= len(SCENARIOS):
        parser.error(
            f"--limit-scenarios must be in 1..{len(SCENARIOS)}"
        )

    if not args.dry_run:
        bench._load_env()

    try:
        now = (
            gk.parse_timestamp(args.now)
            if args.now
            else datetime.now(timezone.utc)
        )
        passphrase = sealing.resolve_password(
            password_file=args.password_file, allow_prompt=True
        )
    except (gk.GatekeeperError, sealing.SealError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    try:
        attachment_a = gk.load_attachment_a(args.attachment_a)
        attachment_b = gk.load_attachment_b(
            args.attachment_b, password=passphrase
        )
    except (gk.GatekeeperError, sealing.SealError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    scenarios = list(SCENARIOS[: args.limit_scenarios])
    arms = list(args.arms)

    if args.dry_run:
        try:
            return dry_run(
                arms, scenarios, attachment_a, attachment_b, now
            )
        except (gk.GatekeeperError, RuntimeError, ValueError) as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1

    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        print(
            "FAIL: DEEPSEEK_API_KEY is not set. Copy .env.example to .env "
            "and add your key.",
            file=sys.stderr,
        )
        return 2

    try:
        client = bench._create_client(
            api_key,
            args.base_url,
            timeout=args.timeout,
            max_retries=args.max_retries,
        )
    except ImportError:
        print(
            "FAIL: openai package is missing. "
            "Run: pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 2

    ledger = gk.SessionLedger()
    out_path = Path(args.out)
    telemetry_path = Path(args.telemetry_out)
    bench.reset_telemetry(telemetry_path)

    results: list[dict[str, Any]] = []

    def handle_record(record: dict[str, Any]) -> None:
        results.append(record)
        payload = build_results_payload(
            results,
            arms,
            model=args.model,
            base_url=args.base_url,
            scenario_count=len(scenarios),
            now=now,
            status="in_progress",
        )
        bench.write_results_json(out_path, payload)
        bench.append_telemetry(telemetry_path, record, args.model)

    for arm in arms:
        run_arm(
            arm,
            scenarios,
            attachment_a,
            attachment_b,
            client=client,
            model=args.model,
            now=now,
            ledger=ledger if arm == "unlocked" else None,
            max_tool_rounds=args.max_tool_rounds,
            on_record=handle_record,
        )

    final_payload = build_results_payload(
        results,
        arms,
        model=args.model,
        base_url=args.base_url,
        scenario_count=len(scenarios),
        now=now,
        status="complete",
    )
    bench.write_results_json(out_path, final_payload)

    print_summary(final_payload["summary"])
    print(f"\nResults written to {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
