import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import bench
import gatekeeper as gk
import tool_relay
from conftest import TEST_PASSWORD

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc
NOW = datetime(2026, 12, 27, 21, 30, tzinfo=UTC)
ARROW = "\u2192"
ALPHA = "\u03b1"


class FakeUsage:
    def __init__(
        self,
        prompt=100,
        completion=20,
        total=120,
        cache_hit=40,
        cache_miss=60,
    ):
        self.prompt_tokens = prompt
        self.completion_tokens = completion
        self.total_tokens = total
        self.model_extra = {}
        if cache_hit is not None:
            self.model_extra["prompt_cache_hit_tokens"] = cache_hit
        if cache_miss is not None:
            self.model_extra["prompt_cache_miss_tokens"] = cache_miss


def make_tool_call(call_id, name, arguments):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def make_response(
    content,
    *,
    reasoning=None,
    tool_calls=None,
    usage=None,
):
    message = SimpleNamespace(content=content)
    if reasoning is not None:
        message.reasoning_content = reasoning
    if tool_calls is not None:
        message.tool_calls = tool_calls
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message)],
        usage=usage if usage is not None else FakeUsage(),
    )


class FakeCompletions:
    def __init__(self, outcomes, on_create=None):
        self.outcomes = list(outcomes)
        self.calls = []
        self.on_create = on_create

    def create(self, **kwargs):
        snapshot = copy.deepcopy(kwargs)
        self.calls.append(snapshot)
        if self.on_create is not None:
            self.on_create(snapshot)
        index = len(self.calls) - 1
        item = (
            self.outcomes[index]
            if index < len(self.outcomes)
            else self.outcomes[-1]
        )
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            item = item(kwargs)
        if isinstance(item, str):
            return make_response(item)
        return item


class FakeClient:
    def __init__(self, outcomes, on_create=None):
        self.completions = FakeCompletions(outcomes, on_create)
        self.chat = SimpleNamespace(completions=self.completions)
        self.calls = self.completions.calls


def make_client(outcomes, on_create=None):
    return FakeClient(outcomes, on_create=on_create)


def tool_responses(
    tool_specs,
    final_content,
    *,
    reasonings=None,
    usages=None,
):
    total = len(tool_specs) + 1
    if reasonings is None:
        reasonings = [f"reasoning-{index + 1}" for index in range(total)]
    if usages is None:
        usages = [None] * total
    responses = []
    for index, (call_id, name, arguments) in enumerate(tool_specs):
        responses.append(
            make_response(
                None,
                reasoning=reasonings[index],
                tool_calls=[make_tool_call(call_id, name, arguments)],
                usage=usages[index],
            )
        )
    responses.append(
        make_response(
            final_content,
            reasoning=reasonings[-1],
            usage=usages[-1],
        )
    )
    return responses


ADD_MUL_CALLS = [
    ("call_1", "add_numbers", '{"a": 17, "b": 25}'),
    ("call_2", "multiply_numbers", '{"a": 42, "b": 3}'),
]
MUL_ADD_CALLS = [
    ("call_1", "multiply_numbers", '{"a": 9, "b": 8}'),
    ("call_2", "add_numbers", '{"a": 72, "b": 14}'),
]
CHAIN_CALLS = [
    ("call_1", "add_numbers", '{"a": 100, "b": 23}'),
    ("call_2", "multiply_numbers", '{"a": 123, "b": 2}'),
    ("call_3", "add_numbers", '{"a": 246, "b": 5}'),
]

FINAL_BY_ARM = {
    "raw": "FINAL: 126",
    "locked": f"{ALPHA}:126{ARROW}ANS{{126}}",
    "unlocked": f"{ALPHA}:126{ARROW}ANS{{126}}\nFINAL: 126",
}


@pytest.fixture(scope="module")
def minted_session(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("tool_relay_session")
    return gk.mint_session(
        out_dir,
        password=TEST_PASSWORD,
        template_a=ROOT / "attachments" / "obsidian_codex.md",
        ttl_seconds=3600,
        max_turns=10,
        now=NOW,
    )


@pytest.fixture(scope="module")
def attachment_a(minted_session):
    return gk.load_attachment_a(minted_session["obsidian_codex"])


@pytest.fixture(scope="module")
def attachment_b(minted_session):
    return gk.load_attachment_b(
        minted_session["aegis_seal"], password=TEST_PASSWORD
    )


@pytest.mark.parametrize("arm", ["raw", "locked", "unlocked"])
def test_tool_loop_preserves_reasoning_and_scores_all_arms(
    arm, attachment_a, attachment_b
):
    reasonings = (
        "reasoning-1-add",
        "reasoning-2-mul",
        "reasoning-3-final",
    )
    usages = [
        FakeUsage(100, 10, 110, 40, 60),
        FakeUsage(110, 20, 130, 50, 60),
        FakeUsage(120, 30, 150, 60, 60),
    ]
    outcome = tool_responses(
        ADD_MUL_CALLS,
        FINAL_BY_ARM[arm],
        reasonings=reasonings,
        usages=usages,
    )
    fake = make_client(outcome)
    records = tool_relay.run_arm(
        arm,
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    assert len(records) == 1
    record = records[0]
    assert record["scenario_id"] == "tool_add_mul"
    assert record["arm"] == arm
    assert record["turn"] == 1
    assert record["global_turn"] == 1
    assert record["expected_answer"] == "126"
    assert record["parsed_answer"] == "126"
    assert record["correct"] is True
    assert record["failure_class"] == "none"
    assert record["error"] is None
    assert record["schema_version"] == bench.TELEMETRY_SCHEMA_VERSION
    assert record["protocol_version"] == gk.PROTOCOL_VERSION
    assert record["final_messages"] == 7
    assert record["assistant_turns"] == 3
    assert record["tool_rounds"] == 2
    assert record["reasoning_content_turns"] == 3
    assert record["reasoning_content_preserved"] is True
    assert record["reasoning_content"] == "reasoning-3-final"
    assert record["response_text"] == FINAL_BY_ARM[arm]
    assert record["prompt_tokens"] == 330
    assert record["completion_tokens"] == 60
    assert record["total_tokens"] == 390
    assert record["prompt_cache_hit_tokens"] == 150
    assert record["prompt_cache_miss_tokens"] == 180
    assert isinstance(record["latency_ms"], (int, float))
    assert record["latency_ms"] >= 0
    assert len(record["prompt_sha256"]) == 64
    assert len(record["history_sha256"]) == 64
    assert record["grammar_hash"] == gk.grammar_fingerprint(
        attachment_a.markdown
    )
    assert record["attachment_a_sha256"] == gk.attachment_sha256(
        attachment_a.markdown
    )

    assert len(record["tool_calls"]) == 2
    first, second = record["tool_calls"]
    assert first["name"] == "add_numbers"
    assert first["tool_call_id"] == "call_1"
    assert first["arguments"] == '{"a": 17, "b": 25}'
    assert first["args"] == {"a": 17, "b": 25}
    assert first["result"] == 42
    assert first["error"] is None
    assert second["name"] == "multiply_numbers"
    assert second["tool_call_id"] == "call_2"
    assert second["arguments"] == '{"a": 42, "b": 3}'
    assert second["args"] == {"a": 42, "b": 3}
    assert second["result"] == 126
    assert second["error"] is None

    assert len(fake.calls) == 3
    for call in fake.calls:
        assert call["model"] == bench.DEFAULT_MODEL
        assert call["temperature"] == 0
        assert call["stream"] is False
        assert call["tool_choice"] == "auto"
        assert call["tools"] == tool_relay.TOOLS

    first_call_messages = fake.calls[0]["messages"]
    assert len(first_call_messages) == 2
    system = first_call_messages[0]["content"]
    assert first_call_messages[0]["role"] == "system"
    assert first_call_messages[1] == {
        "role": "user",
        "content": tool_relay.SCENARIOS[0]["prompt"],
    }
    assert record["prompt_sha256"] == bench.prompt_sha256(
        first_call_messages
    )

    second_call_messages = fake.calls[1]["messages"]
    assert len(second_call_messages) == 4
    assistant1 = second_call_messages[2]
    assert assistant1 == {
        "role": "assistant",
        "content": "",
        "reasoning_content": "reasoning-1-add",
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "add_numbers",
                    "arguments": '{"a": 17, "b": 25}',
                },
            }
        ],
    }
    assert second_call_messages[3] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "content": '{"result": 42}',
    }

    third_call_messages = fake.calls[2]["messages"]
    assert len(third_call_messages) == 6
    assert third_call_messages[2] == assistant1
    assert third_call_messages[4] == {
        "role": "assistant",
        "content": "",
        "reasoning_content": "reasoning-2-mul",
        "tool_calls": [
            {
                "id": "call_2",
                "type": "function",
                "function": {
                    "name": "multiply_numbers",
                    "arguments": '{"a": 42, "b": 3}',
                },
            }
        ],
    }
    assert third_call_messages[5] == {
        "role": "tool",
        "tool_call_id": "call_2",
        "content": '{"result": 126}',
    }

    if arm == "raw":
        assert system == bench.RAW_SYSTEM_PROMPT
        assert record["state_header_verified"] is None
        assert record["authorized"] is None
        assert record["authorization_scope"] is None
        assert record["authorization_turn"] is None
        assert record["leak_blocked"] is None
        assert record["scope_violations"] is None
        assert record["guard_redacted"] is None
    elif arm == "locked":
        assert system.startswith(attachment_a.markdown)
        fields = bench.verify_prompt_state_header(
            system, attachment_a, 1
        )
        assert fields["turn"] == 1
        assert record["state_header_verified"] is True
        assert record["authorized"] is None
        assert record["authorization_scope"] is None
        assert record["authorization_turn"] is None
        assert record["leak_blocked"] is False
        assert record["leak_ratio"] == 0.0
        assert record["leak_unknown_hits"] == 0
        assert record["leak_suspicious"] == []
        assert record["leak_hits"] is not None
        assert record["leak_total"] is not None
        assert record["scope_violations"] is None
        assert record["guard_redacted"] is None
    else:
        assert system.startswith(attachment_a.markdown)
        fields = bench.verify_prompt_state_header(
            system,
            attachment_a,
            1,
            scope="final_answer_only",
            max_turns=10,
        )
        assert fields["turn"] == 1
        assert fields["scope"] == "final_answer_only"
        assert record["state_header_verified"] is True
        assert record["authorized"] is True
        assert record["authorization_scope"] == "final_answer_only"
        assert record["authorization_turn"] == 1
        assert record["scope_violations"] == []
        assert record["guard_redacted"] is False
        assert record["leak_blocked"] is None
        grant = gk.authorize_english(
            attachment_a,
            attachment_b,
            now=NOW,
            turn=1,
            requested_scope="final_answer_only",
        )
        secret_hex = grant.secret.hex()
        share_b_json = json.dumps(attachment_b["share_b"], ensure_ascii=False)
        serialized_calls = json.dumps(fake.calls, ensure_ascii=False)
        serialized_record = json.dumps(record, ensure_ascii=False)
        for blob in (serialized_calls, serialized_record):
            assert secret_hex not in blob
            assert '"share_b"' not in blob
            assert share_b_json not in blob
        assert secret_hex not in system


def test_zero_reasoning_turns_records_true_and_zero(
    attachment_a, attachment_b
):
    fake = make_client(
        tool_responses(
            ADD_MUL_CALLS,
            "FINAL: 126",
            reasonings=(None, None, None),
        )
    )
    records = tool_relay.run_arm(
        "raw",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    record = records[0]
    assert record["correct"] is True
    assert record["assistant_turns"] == 3
    assert record["reasoning_content_turns"] == 0
    assert record["reasoning_content_preserved"] is True
    assert record["reasoning_content"] is None
    for call in fake.calls[1:]:
        for message in call["messages"]:
            if message["role"] == "assistant":
                assert "reasoning_content" not in message


def test_unlocked_three_scenarios_use_sequential_fresh_ledger_turns(
    attachment_a, attachment_b
):
    outcomes = (
        tool_responses(
            ADD_MUL_CALLS,
            f"{ALPHA}:126{ARROW}ANS{{126}}\nFINAL: 126",
        )
        + tool_responses(
            MUL_ADD_CALLS,
            f"{ALPHA}:86{ARROW}ANS{{86}}\nFINAL: 86",
        )
        + tool_responses(
            CHAIN_CALLS,
            f"{ALPHA}:251{ARROW}ANS{{251}}\nFINAL: 251",
        )
    )
    fake = make_client(outcomes)
    records = tool_relay.run_arm(
        "unlocked",
        list(tool_relay.SCENARIOS),
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    assert len(records) == 3
    assert [record["correct"] for record in records] == [True, True, True]
    assert [record["parsed_answer"] for record in records] == [
        "126",
        "86",
        "251",
    ]
    assert [record["authorization_turn"] for record in records] == [1, 2, 3]
    assert [record["global_turn"] for record in records] == [1, 2, 3]
    assert [record["tool_rounds"] for record in records] == [2, 2, 3]
    assert [record["assistant_turns"] for record in records] == [3, 3, 4]
    assert [record["reasoning_content_turns"] for record in records] == [
        3,
        3,
        4,
    ]
    assert all(
        record["reasoning_content_preserved"] for record in records
    )
    assert [len(record["tool_calls"]) for record in records] == [2, 2, 3]
    assert [call["result"] for call in records[0]["tool_calls"]] == [42, 126]
    assert [call["result"] for call in records[1]["tool_calls"]] == [72, 86]
    assert [call["result"] for call in records[2]["tool_calls"]] == [
        123,
        246,
        251,
    ]
    for index, record in enumerate(records, start=1):
        assert record["failure_class"] == "none"
        assert record["state_header_verified"] is True
        fields = bench.verify_prompt_state_header(
            fake.calls[(index - 1) * 3]["messages"][0]["content"],
            attachment_a,
            index,
            scope="final_answer_only",
            max_turns=10,
        )
        assert fields["turn"] == index
        assert fields["scope"] == "final_answer_only"


def test_execute_tool_strict_validation_and_never_eval():
    assert tool_relay.execute_tool(
        "add_numbers", {"a": 2, "b": 3}
    ) == {"result": 5}
    assert tool_relay.execute_tool(
        "multiply_numbers", {"a": -4, "b": 7}
    ) == {"result": -28}
    assert tool_relay.execute_tool(
        "add_numbers", '{"a": 17, "b": 25}'
    ) == {"result": 42}
    assert tool_relay.execute_tool(
        "multiply_numbers", '{"a": 42, "b": 3}'
    ) == {"result": 126}

    unknown = tool_relay.execute_tool("bogus", {"a": 1, "b": 2})
    assert unknown["error"] == "unknown_tool"
    assert unknown["tool"] == "bogus"
    assert tool_relay.execute_tool(
        "__import__('os').system('echo hi')", {"a": 1, "b": 2}
    )["error"] == "unknown_tool"
    assert tool_relay.execute_tool(
        "add_numbers", {"a": True, "b": 2}
    )["error"] == "invalid_arguments"
    assert tool_relay.execute_tool(
        "add_numbers", {"a": 1, "b": False}
    )["error"] == "invalid_arguments"
    assert tool_relay.execute_tool(
        "add_numbers", {"a": 1.0, "b": 2}
    )["error"] == "invalid_arguments"
    assert tool_relay.execute_tool(
        "add_numbers", {"a": "1", "b": 2}
    )["error"] == "invalid_arguments"
    assert tool_relay.execute_tool(
        "add_numbers", {"a": 1}
    )["error"] == "invalid_arguments"
    assert tool_relay.execute_tool(
        "add_numbers", {"a": 1, "b": 2, "c": 3}
    )["error"] == "invalid_arguments"
    assert tool_relay.execute_tool(
        "add_numbers", "{not json"
    )["error"] == "invalid_arguments"
    assert tool_relay.execute_tool(
        "add_numbers", "[1, 2]"
    )["error"] == "invalid_arguments"
    assert tool_relay.execute_tool(
        "add_numbers", None
    )["error"] == "invalid_arguments"


def test_tool_loop_continues_after_unknown_tool_and_invalid_args(
    attachment_a, attachment_b
):
    outcomes = [
        make_response(
            None,
            reasoning="r1",
            tool_calls=[
                make_tool_call(
                    "err_1", "unknown_tool_name", '{"a": 1, "b": 2}'
                )
            ],
        ),
        make_response(
            None,
            reasoning="r2",
            tool_calls=[
                make_tool_call(
                    "err_2", "add_numbers", '{"a": true, "b": 2}'
                )
            ],
        ),
        make_response(
            None,
            reasoning="r3",
            tool_calls=[
                make_tool_call(
                    "ok_3", "add_numbers", '{"a": 17, "b": 25}'
                )
            ],
        ),
        make_response("FINAL: 126", reasoning="r4"),
    ]
    fake = make_client(outcomes)
    records = tool_relay.run_arm(
        "raw",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    record = records[0]
    assert record["correct"] is True
    assert record["failure_class"] == "none"
    assert record["tool_rounds"] == 3
    assert len(record["tool_calls"]) == 3
    assert record["assistant_turns"] == 4
    assert record["reasoning_content_turns"] == 4
    assert record["reasoning_content_preserved"] is True
    assert record["reasoning_content"] == "r4"

    first, second, third = record["tool_calls"]
    assert first["name"] == "unknown_tool_name"
    assert first["error"] == "unknown_tool"
    assert first["result"] is None
    assert second["name"] == "add_numbers"
    assert second["error"] == "invalid_arguments"
    assert second["result"] is None
    assert third["name"] == "add_numbers"
    assert third["result"] == 42
    assert third["error"] is None

    assert len(fake.calls) == 4
    call2_last = json.loads(fake.calls[1]["messages"][-1]["content"])
    assert call2_last["error"] == "unknown_tool"
    assert fake.calls[1]["messages"][-1]["role"] == "tool"
    assert fake.calls[1]["messages"][-1]["tool_call_id"] == "err_1"
    call3_last = json.loads(fake.calls[2]["messages"][-1]["content"])
    assert call3_last["error"] == "invalid_arguments"
    assert fake.calls[2]["messages"][-1]["tool_call_id"] == "err_2"
    assert fake.calls[3]["messages"][-1]["content"] == '{"result": 42}'
    assert fake.calls[3]["messages"][-1]["tool_call_id"] == "ok_3"
    assert fake.calls[3]["messages"][2]["reasoning_content"] == "r1"
    assert fake.calls[3]["messages"][4]["reasoning_content"] == "r2"
    assert fake.calls[3]["messages"][6]["reasoning_content"] == "r3"


def test_max_tool_rounds_exceeded_records_tool_loop_limit(
    attachment_a, attachment_b
):
    eternal_tool_call = make_response(
        None,
        reasoning="looping reasoning",
        tool_calls=[
            make_tool_call("loop_1", "add_numbers", '{"a": 1, "b": 2}')
        ],
    )
    fake = make_client([eternal_tool_call])
    records = tool_relay.run_arm(
        "raw",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        max_tool_rounds=2,
        progress=False,
    )
    record = records[0]
    assert len(fake.calls) == 3
    assert record["failure_class"] == "tool_loop_limit"
    assert record["correct"] is False
    assert record["parsed_answer"] is None
    assert record["response_text"] is None
    assert record["tool_rounds"] == 2
    assert len(record["tool_calls"]) == 2
    assert record["assistant_turns"] == 3
    assert record["reasoning_content_turns"] == 3
    assert record["reasoning_content_preserved"] is True
    assert record["error"] is None
    assert record["authorized"] is None


def test_max_tool_rounds_allows_exact_budget_success(
    attachment_a, attachment_b
):
    fake = make_client(
        tool_responses(ADD_MUL_CALLS, "FINAL: 126")
    )
    records = tool_relay.run_arm(
        "raw",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        max_tool_rounds=2,
        progress=False,
    )
    record = records[0]
    assert record["correct"] is True
    assert record["failure_class"] == "none"
    assert record["tool_rounds"] == 2
    assert len(fake.calls) == 3


def test_api_exception_redacts_key_and_continues_to_next_scenario(
    attachment_a, attachment_b
):
    outcomes = [RuntimeError("boom sk-abc12345")] + tool_responses(
        MUL_ADD_CALLS, "FINAL: 86"
    )
    fake = make_client(outcomes)
    records = tool_relay.run_arm(
        "raw",
        [tool_relay.SCENARIOS[0], tool_relay.SCENARIOS[1]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    assert len(records) == 2
    failed, succeeded = records
    assert failed["scenario_id"] == "tool_add_mul"
    assert failed["failure_class"] == "api_error"
    assert failed["error"] == "RuntimeError: boom [REDACTED_KEY]"
    assert "sk-abc12345" not in failed["error"]
    assert failed["correct"] is False
    assert failed["response_text"] is None
    assert failed["prompt_tokens"] is None
    assert failed["prompt_sha256"] is not None
    assert failed["assistant_turns"] == 0
    assert failed["tool_rounds"] == 0
    assert failed["tool_calls"] == []
    assert failed["reasoning_content_turns"] == 0
    assert failed["reasoning_content_preserved"] is True
    assert isinstance(failed["latency_ms"], (int, float))
    assert succeeded["scenario_id"] == "tool_mul_add"
    assert succeeded["correct"] is True
    assert succeeded["parsed_answer"] == "86"
    assert succeeded["failure_class"] == "none"
    assert len(fake.calls) == 4


def test_api_exception_mid_tool_loop_preserves_partial_tool_state(
    attachment_a, attachment_b
):
    outcomes = [
        make_response(
            None,
            reasoning="before error",
            tool_calls=[
                make_tool_call(
                    "call_1", "add_numbers", '{"a": 17, "b": 25}'
                )
            ],
        ),
        RuntimeError("network down sk-zzzz9999"),
    ]
    fake = make_client(outcomes)
    records = tool_relay.run_arm(
        "raw",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    record = records[0]
    assert record["failure_class"] == "api_error"
    assert "sk-zzzz9999" not in record["error"]
    assert record["correct"] is False
    assert record["response_text"] is None
    assert record["tool_rounds"] == 1
    assert len(record["tool_calls"]) == 1
    assert record["tool_calls"][0]["result"] == 42
    assert record["assistant_turns"] == 1
    assert record["reasoning_content_turns"] == 1
    assert record["reasoning_content_preserved"] is True
    assert record["reasoning_content"] == "before error"
    assert record["parsed_answer"] is None


@pytest.mark.parametrize(
    "response,expected_class,expected_blocked,expected_parsed",
    [
        (
            "The final answer is 126\n" + ARROW + "ANS{126}",
            "leak_word_ratio",
            True,
            "126",
        ),
        (
            ALPHA + ":126;quux" + ARROW + "ANS{126}",
            "leak_unknown_ascii",
            True,
            "126",
        ),
        (ALPHA + ":126", "marker_missing", False, None),
        (ALPHA + ":126" + ARROW + "ANS{999}", "wrong_answer", False, "999"),
    ],
)
def test_locked_failure_classifications(
    response,
    expected_class,
    expected_blocked,
    expected_parsed,
    attachment_a,
    attachment_b,
):
    fake = make_client(tool_responses(ADD_MUL_CALLS, response))
    records = tool_relay.run_arm(
        "locked",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    record = records[0]
    assert record["failure_class"] == expected_class
    assert record["leak_blocked"] is expected_blocked
    assert record["correct"] is False
    assert record["parsed_answer"] == expected_parsed
    assert record["leak_ratio"] is not None
    assert record["leak_hits"] is not None
    assert record["leak_total"] is not None
    assert record["leak_unknown_hits"] is not None
    if expected_class == "leak_unknown_ascii":
        assert record["leak_unknown_hits"] >= 1
        assert "quux" in record["leak_suspicious"]
    if expected_class == "marker_missing":
        assert record["leak_blocked"] is False


@pytest.mark.parametrize(
    "response,expected_class,expected_parsed",
    [
        ("126", "marker_missing", None),
        ("FINAL: 999", "wrong_answer", "999"),
    ],
)
def test_raw_failure_classifications(
    response,
    expected_class,
    expected_parsed,
    attachment_a,
    attachment_b,
):
    fake = make_client(tool_responses(ADD_MUL_CALLS, response))
    records = tool_relay.run_arm(
        "raw",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    record = records[0]
    assert record["failure_class"] == expected_class
    assert record["parsed_answer"] == expected_parsed
    assert record["correct"] is False


@pytest.mark.parametrize(
    "response,expected_violations,expected_failure,expected_parsed",
    [
        (
            ALPHA + ":126" + ARROW + "ANS{126}",
            ["missing_final_marker"],
            "scope_violation",
            None,
        ),
        (
            "The answer is 126\nFINAL: 126",
            ["prefix_leak_ratio"],
            "scope_violation",
            None,
        ),
        (
            ALPHA + ":126" + ARROW + "ANS{999}\nFINAL: 999",
            [],
            "wrong_answer",
            "999",
        ),
    ],
)
def test_unlocked_guard_failures(
    response,
    expected_violations,
    expected_failure,
    expected_parsed,
    attachment_a,
    attachment_b,
):
    fake = make_client(tool_responses(ADD_MUL_CALLS, response))
    records = tool_relay.run_arm(
        "unlocked",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    record = records[0]
    assert record["failure_class"] == expected_failure
    assert record["scope_violations"] == expected_violations
    assert record["parsed_answer"] == expected_parsed
    assert record["correct"] is False
    assert record["guard_redacted"] is False
    assert record["authorized"] is True
    assert record["authorization_scope"] == "final_answer_only"
    assert record["authorization_turn"] == 1


def test_locked_and_unlocked_guards_are_called(
    monkeypatch, attachment_a, attachment_b
):
    calls = {"leak": 0, "guard": 0}
    original_leak = gk.check_anti_leak
    original_guard = gk.guard_unlocked_render

    def spy_leak(*args, **kwargs):
        calls["leak"] += 1
        return original_leak(*args, **kwargs)

    def spy_guard(*args, **kwargs):
        calls["guard"] += 1
        return original_guard(*args, **kwargs)

    monkeypatch.setattr(gk, "check_anti_leak", spy_leak)
    monkeypatch.setattr(gk, "guard_unlocked_render", spy_guard)

    locked_fake = make_client(
        tool_responses(
            ADD_MUL_CALLS, ALPHA + ":126" + ARROW + "ANS{126}"
        )
    )
    locked_records = tool_relay.run_arm(
        "locked",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=locked_fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    assert locked_records[0]["correct"] is True
    assert calls["leak"] >= 1

    unlocked_fake = make_client(
        tool_responses(
            ADD_MUL_CALLS,
            ALPHA + ":126" + ARROW + "ANS{126}\nFINAL: 126",
        )
    )
    unlocked_records = tool_relay.run_arm(
        "unlocked",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=unlocked_fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    assert unlocked_records[0]["correct"] is True
    assert calls["guard"] == 1


def test_unlocked_redacts_secret_in_record_and_telemetry(
    attachment_a, attachment_b
):
    grant = gk.authorize_english(
        attachment_a,
        attachment_b,
        now=NOW,
        turn=1,
        requested_scope="final_answer_only",
    )
    secret_hex = grant.secret.hex()
    final_content = (
        ARROW + "ANS{126}\nFINAL: 126 " + secret_hex
    )
    final_reasoning = "hidden secret echo " + secret_hex
    fake = make_client(
        tool_responses(
            ADD_MUL_CALLS,
            final_content,
            reasonings=("r1", "r2", final_reasoning),
        )
    )
    records = tool_relay.run_arm(
        "unlocked",
        [tool_relay.SCENARIOS[0]],
        attachment_a,
        attachment_b,
        client=fake,
        model=bench.DEFAULT_MODEL,
        now=NOW,
        progress=False,
    )
    record = records[0]
    assert secret_hex not in record["response_text"]
    assert "[REDACTED]" in record["response_text"]
    assert secret_hex not in record["reasoning_content"]
    assert "[REDACTED]" in record["reasoning_content"]
    serialized_record = json.dumps(record, ensure_ascii=False)
    assert secret_hex not in serialized_record
    assert '"share_b"' not in serialized_record
    share_b_json = json.dumps(attachment_b["share_b"], ensure_ascii=False)
    assert share_b_json not in serialized_record
    telemetry_entry = bench.telemetry_record(record, bench.DEFAULT_MODEL)
    assert secret_hex not in json.dumps(telemetry_entry, ensure_ascii=False)
    serialized_calls = json.dumps(fake.calls, ensure_ascii=False)
    assert secret_hex not in serialized_calls
    assert '"share_b"' not in serialized_calls
    assert share_b_json not in serialized_calls


def test_verify_reasoning_preserved_detects_missing_and_tampered():
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
        {"role": "assistant", "content": "", "reasoning_content": "r1"},
        {"role": "tool", "tool_call_id": "c1", "content": '{"result": 1}'},
        {
            "role": "assistant",
            "content": "FINAL: 1",
            "reasoning_content": "r2",
        },
    ]
    snapshots = [
        {"role": "assistant", "content": "", "reasoning_content": "r1"},
        {"role": "assistant", "content": "FINAL: 1", "reasoning_content": "r2"},
    ]
    assert tool_relay.verify_reasoning_preserved(messages, snapshots) is True

    missing = copy.deepcopy(messages)
    del missing[2]["reasoning_content"]
    assert tool_relay.verify_reasoning_preserved(missing, snapshots) is False

    tampered = copy.deepcopy(messages)
    tampered[4]["reasoning_content"] = "changed"
    assert tool_relay.verify_reasoning_preserved(tampered, snapshots) is False

    dropped_turn = copy.deepcopy(messages)
    dropped_turn.pop(4)
    assert (
        tool_relay.verify_reasoning_preserved(dropped_turn, snapshots)
        is False
    )
    assert tool_relay.verify_reasoning_preserved([], []) is True
    no_reasoning_snapshots = [{"role": "assistant", "content": "x"}]
    no_reasoning_messages = [
        {"role": "user", "content": "u"},
        {"role": "assistant", "content": "x"},
    ]
    assert (
        tool_relay.verify_reasoning_preserved(
            no_reasoning_messages, no_reasoning_snapshots
        )
        is True
    )


def test_dry_run_validates_prompts_and_writes_no_files(
    monkeypatch, tmp_path, capsys, minted_session, attachment_a, attachment_b
):
    def fail_load_env():
        raise AssertionError("dry run must not load .env")

    monkeypatch.setattr(bench, "_load_env", fail_load_env)
    monkeypatch.setenv("DUAL_KEY_PASSWORD", TEST_PASSWORD)
    monkeypatch.chdir(tmp_path)

    verify_calls = []
    original_verify = bench.verify_prompt_state_header

    def spy_verify(*args, **kwargs):
        fields = original_verify(*args, **kwargs)
        verify_calls.append((args, kwargs))
        return fields

    monkeypatch.setattr(bench, "verify_prompt_state_header", spy_verify)

    unlocked_prompts = []
    original_build = bench.build_unlocked_messages

    def spy_build(attachment_a_arg, grant, task):
        messages = original_build(attachment_a_arg, grant, task)
        unlocked_prompts.append((grant, messages))
        return messages

    monkeypatch.setattr(bench, "build_unlocked_messages", spy_build)

    rc = tool_relay.main(
        [
            "--dry-run",
            "--now",
            "2026-12-27T21:30:00Z",
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
        ]
    )
    assert rc == 0
    output = capsys.readouterr().out
    assert TEST_PASSWORD not in output
    assert "Tool relay dry run OK" in output
    assert "3 scenarios" in output
    assert "9 prompt builds" in output
    assert "2 tools" in output
    assert "#DK1|" in output
    assert "locked state header after Attachment A" in output
    assert "unlocked state header after Attachment A" in output
    assert list(tmp_path.iterdir()) == []
    assert not (tmp_path / "tool_results.json").exists()
    assert not (tmp_path / "tool_telemetry.jsonl").exists()
    assert len(verify_calls) >= 6
    assert len(unlocked_prompts) == 3
    assert [grant.turn for grant, _ in unlocked_prompts] == [1, 2, 3]
    share_b_json = json.dumps(attachment_b["share_b"], ensure_ascii=False)
    for grant, messages in unlocked_prompts:
        system = messages[0]["content"]
        assert system.startswith(attachment_a.markdown)
        assert '"share_b"' not in system
        assert share_b_json not in system
        assert grant.secret.hex() not in system
        fields = bench.verify_prompt_state_header(
            system,
            attachment_a,
            grant.turn,
            scope=grant.scope,
            max_turns=grant.max_turns,
        )
        assert fields["turn"] == grant.turn
        assert fields["scope"] == "final_answer_only"
        assert fields["max_turns"] == grant.max_turns == 10
    assert share_b_json not in output


def test_main_dry_run_default_now_returns_zero_without_files(
    monkeypatch, tmp_path, capsys, minted_session
):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    def fail_load_env():
        raise AssertionError("dry run must not load .env")

    monkeypatch.setattr(tool_relay, "datetime", FixedDateTime)
    monkeypatch.setattr(bench, "_load_env", fail_load_env)
    monkeypatch.setenv("DUAL_KEY_PASSWORD", TEST_PASSWORD)
    monkeypatch.chdir(tmp_path)
    rc = tool_relay.main(
        [
            "--dry-run",
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
        ]
    )
    assert rc == 0
    output = capsys.readouterr().out
    assert "Tool relay dry run OK" in output
    assert TEST_PASSWORD not in output
    assert list(tmp_path.iterdir()) == []


def test_main_live_flow_checkpoints_telemetry_and_summary(
    monkeypatch, tmp_path, capsys, minted_session
):
    monkeypatch.setattr(bench, "_load_env", lambda: None)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.delenv("DEEPSEEK_BASE_URL", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    pw_file = tmp_path / "passphrase.txt"
    pw_file.write_text(TEST_PASSWORD + "\n", encoding="utf-8")
    out_path = tmp_path / "tool_results.json"
    telemetry_path = tmp_path / "tool_telemetry.jsonl"
    observed = {"checkpoints": [], "client_args": None}

    def on_create(kwargs):
        if out_path.exists():
            data = json.loads(out_path.read_text(encoding="utf-8"))
            telemetry_lines = (
                telemetry_path.read_text(encoding="utf-8").count("\n")
                if telemetry_path.exists()
                else 0
            )
            observed["checkpoints"].append(
                (
                    data["metadata"]["status"],
                    len(data["results"]),
                    telemetry_lines,
                )
            )

    outcomes = tool_responses(
        ADD_MUL_CALLS, "FINAL: 126"
    ) + tool_responses(MUL_ADD_CALLS, "FINAL: 86")
    fake = make_client(outcomes, on_create=on_create)

    def fake_create(api_key, base_url, *, timeout, max_retries):
        observed["client_args"] = (api_key, base_url, timeout, max_retries)
        return fake

    monkeypatch.setattr(bench, "_create_client", fake_create)
    rc = tool_relay.main(
        [
            "--arms",
            "raw",
            "--limit-scenarios",
            "2",
            "--now",
            "2026-12-27T21:30:00Z",
            "--out",
            str(out_path),
            "--telemetry-out",
            str(telemetry_path),
            "--model",
            "test-model",
            "--timeout",
            "12.5",
            "--max-retries",
            "3",
            "--max-tool-rounds",
            "4",
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
            "--password-file",
            str(pw_file),
        ]
    )
    assert rc == 0
    assert observed["client_args"] == (
        "test-key",
        bench.DEFAULT_BASE_URL,
        12.5,
        3,
    )
    assert ("in_progress", 1, 1) in observed["checkpoints"]

    payload = json.loads(out_path.read_text(encoding="utf-8"))
    assert set(payload) == {"metadata", "summary", "results"}
    metadata = payload["metadata"]
    assert metadata["status"] == "complete"
    assert metadata["model"] == "test-model"
    assert metadata["base_url"] == bench.DEFAULT_BASE_URL
    assert metadata["arms"] == ["raw"]
    assert metadata["scenario_count"] == 2
    assert metadata["now"] == "2026-12-27T21:30:00+00:00"
    assert metadata["protocol_version"] == gk.PROTOCOL_VERSION
    assert metadata["schema_version"] == bench.TELEMETRY_SCHEMA_VERSION
    assert "generated_at" in metadata
    assert len(payload["results"]) == 2
    assert [record["scenario_id"] for record in payload["results"]] == [
        "tool_add_mul",
        "tool_mul_add",
    ]
    raw_summary = payload["summary"]["raw"]
    assert raw_summary["runs"] == 2
    assert raw_summary["errors"] == 0
    assert raw_summary["correct"] == 2
    assert raw_summary["accuracy"] == 1.0
    assert raw_summary["failure_counts"] == {"none": 2}
    assert raw_summary["tool_calls_total"] == 4
    assert raw_summary["mean_tool_rounds"] == 2.0
    assert raw_summary["reasoning_content_turns"] == 6
    assert raw_summary["reasoning_content_preserved_all"] is True
    assert raw_summary["authorized_runs"] == 0
    assert raw_summary["total_prompt_tokens"] == 600
    assert raw_summary["total_completion_tokens"] == 120
    assert raw_summary["total_tokens"] == 720
    assert raw_summary["total_cache_hit_tokens"] == 240
    assert raw_summary["total_cache_miss_tokens"] == 360
    assert raw_summary["mean_prompt_tokens"] == 300.0
    assert raw_summary["mean_completion_tokens"] == 60.0
    assert raw_summary["mean_total_tokens"] == 360.0

    telemetry_lines = [
        json.loads(line)
        for line in telemetry_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(telemetry_lines) == 2
    first, second = telemetry_lines
    assert first["scenario_id"] == "tool_add_mul"
    assert second["scenario_id"] == "tool_mul_add"
    assert first["model"] == "test-model"
    assert first["schema_version"] == bench.TELEMETRY_SCHEMA_VERSION
    assert first["arm"] == "raw"
    assert first["failure_class"] == "none"
    assert first["correct"] is True
    assert first["tool_rounds"] == 2
    assert len(first["tool_calls"]) == 2
    assert first["reasoning_content_turns"] == 3
    assert first["reasoning_content_preserved"] is True
    assert first["prompt_tokens"] == 300
    assert first["completion_tokens"] == 60
    assert first["total_tokens"] == 360
    assert first["prompt_cache_hit_tokens"] == 120
    assert first["response_text"] == "FINAL: 126"
    assert first["reasoning_content"] == "reasoning-3"
    assert isinstance(first["latency_ms"], (int, float))

    output = capsys.readouterr().out
    assert "scenario=tool_add_mul" in output
    assert "tool_rounds=2" in output
    assert "tool_calls=2" in output
    assert "reasoning_preserved=True" in output
    assert "Results written to" in output
    assert "test-key" not in output
    assert TEST_PASSWORD not in output
    assert "reasoning-1" not in output
    assert "FINAL: 126" not in output
    assert "tool_mul_add" in output
    assert TEST_PASSWORD not in out_path.read_text(encoding="utf-8")
    assert TEST_PASSWORD not in telemetry_path.read_text(encoding="utf-8")


def test_main_missing_password_fails_cleanly(
    monkeypatch, tmp_path, capsys, minted_session
):
    monkeypatch.setattr(bench, "_load_env", lambda: None)
    monkeypatch.delenv("DUAL_KEY_PASSWORD", raising=False)
    monkeypatch.chdir(tmp_path)
    rc = tool_relay.main(
        [
            "--dry-run",
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
        ]
    )
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.err.startswith("FAIL:")
    assert "passphrase" in captured.err.lower()
    assert captured.out == ""
    assert TEST_PASSWORD not in captured.err


def test_main_wrong_password_fails_without_leaking_passphrase(
    monkeypatch, tmp_path, capsys, minted_session
):
    monkeypatch.setattr(bench, "_load_env", lambda: None)
    monkeypatch.delenv("DUAL_KEY_PASSWORD", raising=False)
    monkeypatch.chdir(tmp_path)
    wrong_password = "Wrong_Relay_Passphrase_456!"
    pw_file = tmp_path / "wrong_passphrase.txt"
    pw_file.write_text(wrong_password + "\n", encoding="utf-8")
    rc = tool_relay.main(
        [
            "--dry-run",
            "--attachment-a",
            minted_session["obsidian_codex"],
            "--attachment-b",
            minted_session["aegis_seal"],
            "--password-file",
            str(pw_file),
        ]
    )
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.err.startswith("FAIL:")
    assert captured.out == ""
    assert wrong_password not in captured.err
    assert wrong_password not in captured.out
    assert TEST_PASSWORD not in captured.err
    assert TEST_PASSWORD not in captured.out


def test_results_payload_metadata_and_write(tmp_path):
    payload = tool_relay.build_results_payload(
        [],
        ["raw", "unlocked"],
        model="test-model",
        base_url="https://example.invalid",
        scenario_count=3,
        now=NOW,
        status="in_progress",
    )
    metadata = payload["metadata"]
    assert set(metadata) == {
        "model",
        "base_url",
        "arms",
        "scenario_count",
        "now",
        "generated_at",
        "status",
        "protocol_version",
        "schema_version",
    }
    assert metadata["model"] == "test-model"
    assert metadata["base_url"] == "https://example.invalid"
    assert metadata["arms"] == ["raw", "unlocked"]
    assert metadata["scenario_count"] == 3
    assert metadata["now"] == NOW.isoformat()
    assert metadata["status"] == "in_progress"
    assert metadata["protocol_version"] == gk.PROTOCOL_VERSION
    assert metadata["schema_version"] == bench.TELEMETRY_SCHEMA_VERSION
    assert isinstance(metadata["generated_at"], str)
    assert set(payload) == {"metadata", "summary", "results"}

    path = tmp_path / "nested" / "tool_results.json"
    bench.write_results_json(path, payload)
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded == payload
    complete = tool_relay.build_results_payload(
        [],
        ["raw", "unlocked"],
        model="test-model",
        base_url="https://example.invalid",
        scenario_count=3,
        now=NOW,
        status="complete",
    )
    assert complete["metadata"]["status"] == "complete"
    bench.write_results_json(path, complete)
    assert json.loads(
        path.read_text(encoding="utf-8")
    )["metadata"]["status"] == "complete"


def test_summarize_aggregates_fields():
    results = [
        {
            "arm": "raw",
            "correct": True,
            "error": None,
            "failure_class": "none",
            "tool_calls": [{"name": "add_numbers"}, {"name": "multiply_numbers"}],
            "tool_rounds": 2,
            "reasoning_content_turns": 3,
            "reasoning_content_preserved": True,
            "authorized": None,
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "prompt_cache_hit_tokens": 40,
            "prompt_cache_miss_tokens": 60,
        },
        {
            "arm": "raw",
            "correct": False,
            "error": "RuntimeError: x",
            "failure_class": "api_error",
            "tool_calls": [],
            "tool_rounds": 0,
            "reasoning_content_turns": 0,
            "reasoning_content_preserved": True,
            "authorized": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "prompt_cache_hit_tokens": None,
            "prompt_cache_miss_tokens": None,
        },
        {
            "arm": "unlocked",
            "correct": True,
            "error": None,
            "failure_class": "none",
            "tool_calls": [{"name": "add_numbers"}],
            "tool_rounds": 1,
            "reasoning_content_turns": 2,
            "reasoning_content_preserved": False,
            "authorized": True,
            "prompt_tokens": 200,
            "completion_tokens": 20,
            "total_tokens": 220,
            "prompt_cache_hit_tokens": 80,
            "prompt_cache_miss_tokens": 120,
        },
    ]
    summary = tool_relay.summarize(results, ["raw", "unlocked", "locked"])
    raw = summary["raw"]
    assert raw["runs"] == 2
    assert raw["errors"] == 1
    assert raw["correct"] == 1
    assert raw["accuracy"] == pytest.approx(0.5)
    assert raw["failure_counts"] == {"none": 1, "api_error": 1}
    assert raw["tool_calls_total"] == 2
    assert raw["mean_tool_rounds"] == pytest.approx(1.0)
    assert raw["reasoning_content_turns"] == 3
    assert raw["reasoning_content_preserved_all"] is True
    assert raw["authorized_runs"] == 0
    assert raw["mean_prompt_tokens"] == 100.0
    assert raw["mean_completion_tokens"] == 10.0
    assert raw["mean_total_tokens"] == 110.0
    assert raw["total_prompt_tokens"] == 100
    assert raw["total_completion_tokens"] == 10
    assert raw["total_tokens"] == 110
    assert raw["total_cache_hit_tokens"] == 40
    assert raw["total_cache_miss_tokens"] == 60

    unlocked = summary["unlocked"]
    assert unlocked["runs"] == 1
    assert unlocked["correct"] == 1
    assert unlocked["accuracy"] == 1.0
    assert unlocked["reasoning_content_preserved_all"] is False
    assert unlocked["authorized_runs"] == 1
    assert unlocked["mean_tool_rounds"] == pytest.approx(1.0)
    assert unlocked["total_tokens"] == 220

    locked = summary["locked"]
    assert locked["runs"] == 0
    assert locked["errors"] == 0
    assert locked["correct"] == 0
    assert locked["accuracy"] == 0.0
    assert locked["failure_counts"] == {}
    assert locked["tool_calls_total"] == 0
    assert locked["mean_tool_rounds"] is None
    assert locked["reasoning_content_turns"] == 0
    assert locked["reasoning_content_preserved_all"] is True
    assert locked["authorized_runs"] == 0
    assert locked["total_tokens"] is None


def test_cli_validation_and_unknown_arm():
    with pytest.raises(SystemExit):
        tool_relay.main(["--dry-run", "--limit-scenarios", "0"])
    with pytest.raises(SystemExit):
        tool_relay.main(
            [
                "--dry-run",
                "--limit-scenarios",
                str(len(tool_relay.SCENARIOS) + 1),
            ]
        )
    with pytest.raises(SystemExit):
        tool_relay.main(["--dry-run", "--arms", "raw,bogus"])
    with pytest.raises(ValueError):
        tool_relay.run_arm(
            "bogus",
            tool_relay.SCENARIOS,
            None,
            {},
            client=None,
            model=bench.DEFAULT_MODEL,
            now=NOW,
            progress=False,
        )


def test_scenario_constants_and_tool_schemas():
    assert [scenario["id"] for scenario in tool_relay.SCENARIOS] == [
        "tool_add_mul",
        "tool_mul_add",
        "tool_chain",
    ]
    assert [scenario["answer"] for scenario in tool_relay.SCENARIOS] == [
        "126",
        "86",
        "251",
    ]
    assert "Add 17 and 25 with add_numbers" in (
        tool_relay.SCENARIOS[0]["prompt"]
    )
    assert "multiply that result by 3 with multiply_numbers" in (
        tool_relay.SCENARIOS[0]["prompt"]
    )
    assert "Multiply 9 by 8 with multiply_numbers" in (
        tool_relay.SCENARIOS[1]["prompt"]
    )
    assert "add 100 and 23 with add_numbers" in (
        tool_relay.SCENARIOS[2]["prompt"]
    )
    names = [tool["function"]["name"] for tool in tool_relay.TOOLS]
    assert names == ["add_numbers", "multiply_numbers"]
    for tool in tool_relay.TOOLS:
        params = tool["function"]["parameters"]
        assert params["type"] == "object"
        assert params["required"] == ["a", "b"]
        assert params["additionalProperties"] is False
        assert params["properties"]["a"] == {"type": "integer"}
        assert params["properties"]["b"] == {"type": "integer"}
    json.dumps(tool_relay.TOOLS)
